"""Production-asset browser regressions; synthetic origin, no login or model API."""
import re
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright
from _frontend_helpers import resolve_chrome_executable, studio_bundle_text

ROOT = Path(__file__).resolve().parents[1]
ORIGIN = 'http://render-fixes.invalid'


@pytest.fixture(scope='module')
def browser():
    exe = resolve_chrome_executable()
    if not exe:
        pytest.skip('COMPOSER_CHROME required')
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=exe, headless=True,
                              args=['--no-sandbox', '--disable-dev-shm-usage'])
        yield b
        b.close()


@pytest.fixture(params=['index.html', 'index_classic.html'])
def page(browser, request):
    source = (ROOT / request.param).read_text()
    m_style = re.search(r'<style>(.*?)</style>', source, re.S)
    if m_style:
        css = m_style.group(1)
    else:
        m_base = re.search(r'<link[^>]+href="(/static/base\.css)(?:\?[^"]*)?"[^>]*>', source)
        assert m_base, f'Neither <style> nor /static/base.css found in {request.param}'
        css = (ROOT / m_base.group(1).lstrip('/')).read_text(encoding='utf-8')
    scripts = '\n'.join(re.findall(r'<script src="/static/(?:vendor/(?:markdown-it.min.js|katex/[^\"]+)|math-render.js\?v=5)" defer></script>', source))
    html = '<!doctype html><meta charset="utf-8"><link rel="stylesheet" href="/static/vendor/katex/katex.min.css"><style>' + css + '''
body{display:block;overflow:auto}#log{height:700px;overflow:auto;padding:12px;width:100%}
.msg,.bub{max-width:100%;width:100%;box-sizing:border-box}
</style>''' + scripts + '<main id="log"><div class="msg a"><div class="bub" id="answer"></div></div></main>'
    ctx = browser.new_context(viewport={'width':1024, 'height':900}, service_workers='block')
    p = ctx.new_page()
    def route(r):
        path = r.request.url.split(ORIGIN, 1)[-1].split('?', 1)[0]
        if path == '/':
            return r.fulfill(body=html, content_type='text/html')
        if path.startswith('/static/'):
            asset = ROOT / path.lstrip('/')
            if asset.is_file():
                mime = {'.js':'text/javascript', '.css':'text/css', '.woff2':'font/woff2', '.woff':'font/woff', '.ttf':'font/ttf'}.get(asset.suffix, 'application/octet-stream')
                return r.fulfill(body=asset.read_bytes(), content_type=mime)
        return r.fulfill(status=404, body='')
    p.route('**/*', route)
    p.goto(ORIGIN, wait_until='load')
    p.wait_for_function('window.AgMath && window.katex')
    p.evaluate('AgMath.configureImages({})')
    yield p
    ctx.close()


def render(page, text):
    page.evaluate('s=>document.querySelector("#answer").innerHTML=AgMath.render(s)', text)
    return page.evaluate('AgMath.auditPresentation(document.querySelector("#answer"))')


def test_mhchem_and_math(page):
    qa = render(page, r'硫酸：$\ce{H2SO4}$；$\frac{1}{2}+x^2$。' + '\n\n' + r'\[\sum_{i=1}^{n}i=\frac{n(n+1)}{2}\]')
    assert qa['mathErrors'] == qa['texWarnings'] == 0
    assert page.locator('#answer .katex').count() == 3
    assert page.locator('#answer').inner_text().find('H') >= 0


@pytest.mark.parametrize('tex', [r'\unknownAgCommand', r'\frac{', r'\unknownAgOne+\unknownAgTwo'])
def test_audit_finds_katex_errors(page, tex):
    assert render(page, '$' + tex + '$')['mathErrors'] >= 1


def test_audit_rgb_hex_and_no_plain_red_false_positive(page):
    page.evaluate('''() => document.querySelector('#answer').innerHTML =
      '<span style="color:#cc0000">ordinary red text</span>' +
      '<span class="katex"><span style="color:#cc0000">bad</span></span>' +
      '<span class="katex"><span style="color:rgb(204, 0, 0)">bad</span></span>' ''')
    assert page.evaluate('AgMath.auditPresentation(document.querySelector("#answer"))')['mathErrors'] == 2


@pytest.mark.parametrize('width', [390, 768, 1024])
def test_compact_spacing_and_horizontal_scroll(page, width):
    page.set_viewport_size({'width':width, 'height':900})
    render(page, '上文\n\n$$x^2+y^2=1$$\n\n下文\n\n$$' + '+'.join(['x_i'] * 100) + '$$')
    sizes = page.evaluate('''() => {
      const w=document.querySelector('.math-block-wrap'), k=w.querySelector('.katex-display');
      const a=getComputedStyle(w), b=getComputedStyle(k), p=getComputedStyle(document.querySelector('#answer p'));
      const last=document.querySelectorAll('.math-block-wrap')[1];
      return {margin:parseFloat(a.marginTop)/parseFloat(a.fontSize),padding:a.paddingTop,
        innerMargin:parseFloat(b.marginTop)/parseFloat(b.fontSize),paragraph:parseFloat(p.marginBottom)/parseFloat(p.fontSize),
        overflow:a.overflowX,wide:last.scrollWidth>last.clientWidth,bodyOverflow:document.documentElement.scrollWidth>innerWidth+2};
    }''')
    assert sizes['margin'] == pytest.approx(.35, abs=.01)
    assert sizes['innerMargin'] == pytest.approx(.25, abs=.01)
    assert sizes['paragraph'] == pytest.approx(.55, abs=.01)
    assert sizes['padding'] == '2px' and sizes['overflow'] == 'auto'
    assert sizes['wide'] and not sizes['bodyOverflow']


def install_stream_harness(page):
    source = studio_bundle_text()
    m_helper_start = re.search(r'(?:let|var) logRepaintPending = false;', source)
    assert m_helper_start, 'missing logRepaintPending helper marker'
    helper_start = m_helper_start.start()
    helper_end = re.search(r'(?:const|var) sel = \$\(["\']model["\']\)', source[helper_start:]).start() + helper_start
    helper = source[helper_start:helper_end]
    stream_start = source.index('let frozenBlocks =')
    stream_end = source.index('const scheduleMd = () => {', stream_start)
    stream = source[stream_start:stream_end]
    page.evaluate('''() => {
      window.fontCalls=[];const load=document.fonts.load.bind(document.fonts);
      document.fonts.load=(...args)=>{fontCalls.push(args[0]);return load(...args)};
    }''')
    page.evaluate('''() => {
      const log=document.querySelector('#log'), b=document.querySelector('#answer');
      let out='',mdDirty=false,mdRaf=0,mdLastAt=0;
      const isViewingMine=()=>true, normTextSig=s=>s;
      const md=s=>AgMath.render(s);
    ''' + helper + stream + '''
      window.harness={flush(text,force){out=text;mdDirty=true;flushMd(force)},repaint:repaintVisibleLog,warm:warmMathFonts};
    }''')


def test_stream_final_keeps_math_nodes_and_duplicate_done(page):
    install_stream_harness(page)
    text = '\n\n'.join('段落%d：$x_%d^2+1$。' % (i,i) for i in range(200))
    page.evaluate('s=>{harness.flush(s,false);window.oldMath=[...document.querySelectorAll(".md-frozen .katex")]}', text)
    assert page.evaluate('oldMath.length') >= 190
    page.evaluate('s=>harness.flush(s+"末尾收束。",true)', text)
    assert page.evaluate('oldMath.every(n=>n.isConnected)')
    page.evaluate('s=>{window.finalNode=document.querySelector("#answer").firstChild;harness.flush(s+"末尾收束。",true)}', text)
    assert page.evaluate('finalNode===document.querySelector("#answer").firstChild')
    assert page.evaluate('AgMath.auditPresentation(document.querySelector("#answer"))')['mathErrors'] == 0


def test_final_reference_semantics_and_prefix_rollback(page):
    install_stream_harness(page)
    text = ('重复文本 ' * 90) + '\n\n[link][target]\n\nending'
    page.evaluate('s=>harness.flush(s,false)', text)
    final = text + '\n\n[target]: https://example.com'
    page.evaluate('s=>harness.flush(s,true)', final)
    assert page.locator('#answer a').get_attribute('href') == 'https://example.com'
    final = final.replace('重复文本', '修改文本', 1)
    page.evaluate('s=>harness.flush(s,true)', final)
    assert page.locator('#answer').inner_text().startswith('修改文本')


def test_font_prewarm_and_repaint_restore(page):
    install_stream_harness(page)
    page.evaluate('harness.warm()')
    page.wait_for_function('fontCalls.length>=6 && document.fonts.status==="loaded"')
    faces = page.evaluate('fontCalls')
    for name in ['KaTeX_Main','KaTeX_Math','KaTeX_AMS','KaTeX_Size1','KaTeX_Size2']:
        assert any(name in f for f in faces)
    page.wait_for_function('!document.querySelector("#log").style.transform')
    before = page.evaluate('''() => {const l=document.querySelector('#log');l.style.setProperty('transform','translateX(0px)','important');l.scrollTop=20;window.oldScroll=l.scrollTop;return l.style.cssText}''')
    page.evaluate('''async () => {
      harness.repaint();harness.repaint();
      await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
    }''')
    assert page.evaluate('document.querySelector("#log").style.cssText') == before
    assert page.evaluate('document.querySelector("#log").scrollTop===oldScroll')
    loaded=page.evaluate('Array.from(document.fonts).filter(f=>f.status==="loaded").map(f=>f.family.replace(/[\"\']/g,""))')
    assert set(['KaTeX_Main','KaTeX_Math','KaTeX_AMS','KaTeX_Size1','KaTeX_Size2']) <= set(loaded)
    assert page.evaluate('document.fonts.check("italic 16px KaTeX_Math")')


def test_versions_and_defer_order():
    for name in ['index.html','index_classic.html']:
        text=(ROOT/name).read_text()
        assert text.index('katex/katex.min.js') < text.index('katex/contrib/mhchem.min.js') < text.index('math-render.js?v=5')
    sw_text = (ROOT/'static/sw.js').read_text()
    m_sw = re.search(r"const CACHE = 'agweb-v(\d+)'", sw_text)
    assert m_sw and int(m_sw.group(1)) >= 15
    assert "const CACHE_PREFIX = 'agweb-'" in sw_text
