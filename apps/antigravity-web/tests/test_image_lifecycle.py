"""Production renderer integration: real md() entry, detached DOM and HTTP cookies.
All credentials and responses are fixtures. Never contact the live service/model.
"""
import io
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PIL import Image
from _frontend_helpers import load_edition_script_bundle
from test_render_fixes_20261203 import browser, page, ROOT

PATH = '/srv/antigravity-workspace/image-fixture/ok.png'


def png(width):
    out = io.BytesIO()
    Image.new('RGB', (width, 2), 'red').save(out, format='PNG')
    return out.getvalue()


def install_md(page, edition):
    source = load_edition_script_bundle(edition)
    m_start = re.search(r'(?:let|var) configuredImageRenderer =', source)
    assert m_start, f'missing configuredImageRenderer marker in {edition}'
    start = m_start.start()
    m_end = re.search(r"log\.addEventListener\(['\"]click['\"]", source[start:])
    assert m_end, f'missing click listener boundary in {edition}'
    end = start + m_end.start()
    page.evaluate('''() => {
      const CFG={markdown:true}, hdrs=()=>({'x-fixture':'fixture-A'}), esc=s=>s;
    ''' + source[start:end] + '''
      window.actualMd=md;
    }''')


def local_render(page, path=PATH):
    page.evaluate('p=>{document.querySelector("#answer").innerHTML=AgMath.render("![fixture]("+p+")");AgMath.hydrateImages()}', path)
    page.wait_for_function('document.querySelector("img")?.dataset.agImageState==="ready"')


def test_actual_md_stream_no_reconfigure_or_failure_loop(page):
    # Runs against each edition's actual function, not an independently rewritten entry.
    # The parametrized fixture carries edition CSS; exercise both entry definitions explicitly.
    calls = []
    page.route('**/api/artifact/download?*', lambda r: (calls.append(r.request.url), r.fulfill(status=401, body='fixture'))[-1])
    for edition in ['index.html', 'index_classic.html']:
        install_md(page, edition)
        before = len(calls)
        for _ in range(4):
            page.evaluate('p=>{document.querySelector("#answer").innerHTML=actualMd("![fixture]("+p+")");AgMath.hydrateImages()}', PATH)
            page.wait_for_function('document.querySelector("img")?.dataset.agImageState==="error"')
        assert len(calls) - before == 1


def test_actual_md_keeps_existing_ready_image(page):
    calls = []
    page.route('**/api/artifact/download?*', lambda r: (calls.append(r.request.url), r.fulfill(body=png(2), content_type='image/png'))[-1])
    for edition in ['index.html', 'index_classic.html']:
        install_md(page, edition)
        page.evaluate('p=>document.querySelector("#answer").innerHTML=actualMd("![fixture]("+p+")")', PATH)
        page.wait_for_function('document.querySelector("img")?.dataset.agImageState==="ready"')
        before = len(calls)
        page.evaluate('''() => {
          window.keptImage=document.querySelector('img');window.keptURL=keptImage.src;
          for(let n=0;n<20;n++)actualMd('new streamed tail $x^2$ '+n);
        }''')
        page.wait_for_timeout(80)
        assert len(calls) == before
        assert page.evaluate('keptImage.isConnected && keptImage.src===keptURL && keptImage.dataset.agImageState==="ready"')


def test_detached_dom_returns_after_reclaim(page):
    calls = []
    page.route('**/api/artifact/download?*', lambda r: (calls.append(r.request.url), r.fulfill(body=png(2), content_type='image/png'))[-1])
    local_render(page)
    page.clock.install()
    page.evaluate('window.savedWrap=document.querySelector(".ag-image-wrap");savedWrap.remove()')
    page.clock.fast_forward(65000)
    page.evaluate('document.querySelector("#answer").append(savedWrap);AgMath.hydrateImages(savedWrap.querySelector("img"))')
    page.wait_for_function('document.querySelector("img")?.dataset.agImageState==="ready"')
    assert len(calls) == 2
    assert page.locator('img').evaluate('i=>i.naturalWidth') == 2


def test_detached_error_from_old_context_is_retried(page):
    calls = []
    def response(r):
        calls.append(r.request.url)
        r.fulfill(status=401, body='fixture') if len(calls) == 1 else r.fulfill(body=png(3), content_type='image/png')
    page.route('**/api/artifact/download?*', response)
    page.evaluate('p=>{document.querySelector("#answer").innerHTML=AgMath.render("![fixture]("+p+")");AgMath.hydrateImages()}', PATH)
    page.wait_for_function('document.querySelector("img")?.dataset.agImageState==="error"')
    page.evaluate('''() => {
      window.savedWrap=document.querySelector('.ag-image-wrap');savedWrap.remove();
      AgMath.configureImages({getHeaders:()=>({'x-fixture':'new-context'})});
      document.querySelector('#answer').append(savedWrap);AgMath.hydrateImages();
    }''')
    page.wait_for_function('document.querySelector("img")?.dataset.agImageState==="ready"')
    assert len(calls) == 2
    assert page.locator('img').evaluate('i=>i.naturalWidth') == 3


def test_late_response_after_timeout_is_cancelled(page):
    page.evaluate('''() => {
      window.lateBodyCancelled=0;
      const later=window.setTimeout;
      window.setTimeout=(fn,ms,...args)=>later(fn,ms===20000?30:ms,...args);
      window.fetch=()=>new Promise(resolve=>later(()=>resolve(new Response(new ReadableStream({
        start(){},cancel(){lateBodyCancelled++;}
      }))),150));
    }''')
    page.evaluate('p=>{document.querySelector("#answer").innerHTML=AgMath.render("![fixture]("+p+")");AgMath.hydrateImages()}', PATH)
    page.wait_for_function('document.querySelector("img")?.dataset.agImageState==="error"')
    page.wait_for_function('lateBodyCancelled===1')
    assert not page.locator('img').get_attribute('src')
    assert '超时' in page.locator('.ag-image-status').inner_text()


def test_cookie_only_context_with_real_http(browser):
    # Actual browser cookie jar + localhost HTTP, not header-based identity emulation.
    calls = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_GET(self):
            path = self.path.split('?', 1)[0]
            mime = 'text/html'
            if path == '/':
                data = b'''<!doctype html><script src="/static/vendor/markdown-it.min.js"></script><script src="/static/vendor/katex/katex.min.js"></script><script src="/static/math-render.js"></script><div id="answer"></div>'''
            elif path.startswith('/static/'):
                asset = ROOT / path.lstrip('/')
                if not asset.is_file():
                    self.send_error(404); return
                data = asset.read_bytes(); mime = 'text/javascript'
            elif path == '/api/artifact/download':
                cookie = self.headers.get('Cookie', '')
                calls.append('B' if 'fixture_identity=B' in cookie else 'A')
                data = png(3 if calls[-1] == 'B' else 2); mime = 'image/png'
            else:
                self.send_error(404); return
            self.send_response(200)
            self.send_header('Content-Type', mime)
            self.send_header('Content-Length', str(len(data)))
            self.end_headers(); self.wfile.write(data)
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    ctx = browser.new_context(service_workers='block')
    try:
        p = ctx.new_page(); origin = 'http://127.0.0.1:' + str(server.server_port)
        p.goto(origin); p.wait_for_function('window.AgMath && window.markdownit')
        p.evaluate('document.cookie="fixture_identity=A; path=/";AgMath.configureImages({getHeaders:()=>({})})')
        local_render(p)
        assert p.locator('img').evaluate('i=>i.naturalWidth') == 2
        p.evaluate('''() => {
          document.cookie='fixture_identity=B; path=/';
          AgMath.configureImages({getHeaders:()=>({})});
          window.clearedImmediately=!document.querySelector('img').hasAttribute('src') && !document.querySelector('a').hasAttribute('href');
        }''')
        assert p.evaluate('clearedImmediately')
        p.wait_for_function('document.querySelector("img").dataset.agImageState==="ready"')
        assert p.locator('img').evaluate('i=>i.naturalWidth') == 3
        assert calls == ['A', 'B']
    finally:
        ctx.close(); server.shutdown(); server.server_close(); thread.join(timeout=3)
