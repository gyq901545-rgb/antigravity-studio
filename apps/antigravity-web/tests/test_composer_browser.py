"""Composer geometry regression. Set COMPOSER_CHROME to a Chromium executable."""
import os
from pathlib import Path
import re
import subprocess

import pytest
from _frontend_helpers import inline_studio_bundle_for_file_uri, resolve_chrome_executable

ROOT = Path(__file__).resolve().parents[1]


def _inline_static_scripts(html):
    def repl(m):
        src = m.group(1).split('?', 1)[0].lstrip('/')
        if src in (
            'static/model-dispatch.js',
            'static/model-selection.js',
            'static/task-spaces.js',
            'static/account-quota.js',
        ):
            p = ROOT / src
            if p.is_file():
                return '<script>\n' + p.read_text(encoding='utf-8') + '\n</script>'
        return ''
    return re.sub(r'<script\b[^>]*\bsrc="([^"]*)"[^>]*></script>', repl, html)


def test_studio_composer_geometry(tmp_path):
    chrome = resolve_chrome_executable()
    if not chrome:
        pytest.skip('COMPOSER_CHROME not configured')
    html = (ROOT / 'index.html').read_text()
    studio = ROOT / 'static/studio'
    html = re.sub(r'<link[^>]+href="/static/studio/studio.css[^>]+>',
                  lambda _: '<style>' + (studio / 'studio.css').read_text() + '</style>', html)
    html = re.sub(r'<link[^>]+href="/static/base\.css[^>]+>',
                  lambda _: '<style>' + (ROOT / 'static/base.css').read_text() + '</style>', html)
    html = re.sub(r'<link[^>]+href="/static/themes\.css[^>]+>',
                  lambda _: '<style>' + (ROOT / 'static/themes.css').read_text() + '</style>', html)
    mock_viewport = '''<script>
    const testVv = new EventTarget();
    Object.assign(testVv, {height: innerHeight, scale: 1});
    Object.defineProperty(window, 'visualViewport', {value: testVv});
    // dump-dom virtual time does not drive compositor frames reliably.
    window.requestAnimationFrame = cb => setTimeout(() => cb(performance.now()), 16);
    window.cancelAnimationFrame = clearTimeout;
    </script>'''
    html = html.replace('</head>', mock_viewport + '</head>', 1)
    checks = '''
    document.addEventListener('DOMContentLoaded', () => setTimeout(async () => {
      const assert = (ok, label) => { if (!ok) throw new Error(label); };
      const rect = () => {const r = inp.getBoundingClientRect(); return [r.x,r.y,r.width,r.height];};
      const frame = () => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
      const status = document.createElement('pre');
      document.body.appendChild(status);
      try {
        assert($('stComposerDock'), 'studio composer mounted');
        CTX = normalizeSessionCtx({used:54033, size:1048576, source:'estimate'});
        updateUsageBar();
        assert($('uCtx').textContent === '历史估算 54.0k', 'estimate shown as measured capacity');
        saveSessionCtx('ctx-test', {source:'unreported', model:'relay:test:model'});
        CTX = loadSessionCtx('ctx-test');
        updateUsageBar();
        assert($('uCtx').textContent === '未上报', 'missing usage resurrected an old estimate');
        CTX = normalizeSessionCtx({used:123456, size:1048576, source:'reported'});
        updateUsageBar();
        assert($('uCtx').textContent === '123.5k/1.05M', 'reported context not shown');
        sel.add(new Option('model A', 'relay:mock:model-a'));
        sel.add(new Option('model B', 'relay:mock:model-b'));
        RELAY.list = [{id: 'mock', name: 'mock', models: ['model-a', 'model-b'], modelMeta: {}}];
        sel.value = 'relay:mock:model-a';
        CTX = normalizeSessionCtx({used:148409, size:0, source:'reported', model:sel.value});
        updateUsageBar();
        assert($('uCtx').textContent === '148.4k' && $('uCtx').title.includes('上限未知'), 'unknown limit discarded reported input');
        sel.value = 'relay:mock:model-b';
        await sel.onchange();
        assert($('uCtx').textContent === '上次实测 148.4k', 'model switch erased the reported context');
        const cRect = $('uCtxWrap').getBoundingClientRect(), barRect = $('usageBar').getBoundingClientRect();
        assert(cRect.left >= barRect.left && cRect.right <= barRect.right && cRect.width > 0, 'context is offscreen');
        assert($('usageBar').firstElementChild === $('uCtxWrap'), 'context is not first');
        const idle = String(rect());
        assert(rect()[3] === 44, 'empty input is one row');
        session = 'composer-test'; useRelay = {provider: 'mock'};
        LIVE_STREAMS[session] = {};
        syncStreamUI();
        assert(String(rect()) === idle, 'idle-to-running moved textarea: '+idle+' -> '+rect());
        assert(getComputedStyle(stopBtn).display !== 'none', 'stop button visible');
        const busyBar = $('busyBar');
        const observer = new MutationObserver(() => {});
        observer.observe(busyBar, {attributes: true});
        observer.observe(inp, {attributes: true});
        for (let i=0; i<20; i++) syncStreamUI();
        assert(!observer.takeRecords().length && String(rect()) === idle, 'heartbeat mutated composer');
        observer.disconnect();
        inp.focus();
        testVv.height = innerHeight - 25;
        testVv.dispatchEvent(new Event('resize'));
        await frame();
        assert(String(rect()) === idle, 'small viewport fluctuation moved textarea');
        testVv.height = innerHeight - 200;
        testVv.dispatchEvent(new Event('resize'));
        await frame();
        assert(rect()[1] < Number(idle.split(',')[1]) - 150, 'keyboard avoidance did not move input');
        testVv.height = innerHeight;
        testVv.dispatchEvent(new Event('resize'));
        await frame();
        assert(String(rect()) === idle, 'keyboard close did not restore position');
        inp.value = 'one\\ntwo\\nthree'; autoGrow();
        assert(rect()[3] > 44, 'multiline input did not grow');
        inp.value = ''; autoGrow();
        delete LIVE_STREAMS[session]; syncStreamUI();
        assert(String(rect()) === idle, 'return to idle changed input geometry');
        status.id = 'COMPOSER_PASS'; status.textContent = idle;
      } catch (e) {status.id = 'COMPOSER_FAIL'; status.textContent = String(e);}
    }, 0));
    '''
    html = inline_studio_bundle_for_file_uri(html, checks, replace_boot=True)
    html = _inline_static_scripts(html)
    html = html.replace('</body>', '<script>' + (studio / 'studio-ui.js').read_text() + '</script></body>', 1)
    page = tmp_path / 'composer.html'
    page.write_text(html)
    for width, height in ((1024, 768), (390, 844)):
        out = subprocess.run([
            chrome, '--headless', '--no-sandbox', '--disable-gpu',
            f'--user-data-dir={tmp_path / ("profile-" + str(width))}',
            f'--window-size={width},{height}', '--virtual-time-budget=3000',
            '--dump-dom', page.as_uri(),
        ], capture_output=True, text=True, timeout=25, check=True)
        match = re.search(r'<pre id="COMPOSER_(PASS|FAIL)">([^<]*)</pre>', out.stdout)
        assert match and match[1] == 'PASS', (width, match and match[2], out.stderr[-1500:])


def test_classic_context_on_session_open(tmp_path):
    chrome = resolve_chrome_executable()
    if not chrome:
        pytest.skip('COMPOSER_CHROME not configured')
    html = (ROOT / 'index_classic.html').read_text()
    html = _inline_static_scripts(html)
    checks = '''
    document.addEventListener('DOMContentLoaded', async () => {
      const report = {used:148409, size:0, source:'reported', model:'relay:mock:model-a'};
      window.fetch = async (url, init) => {
        if (url === '/api/session/load'){
          const sid = JSON.parse(init.body).session;
          return {ok:true, json:async () => ({session:sid, ctx:sid === 'classic-a' ? report : {source:'unreported'}, usage:{}, messages:[]})};
        }
        return {ok:true, json:async () => ({})};
      };
      const status = document.createElement('pre');
      document.body.appendChild(status);
      try {
        sel.add(new Option('model A', 'relay:mock:model-a'));
        sel.value = 'relay:mock:model-a';
        await openSession('classic-a');
        if (!$('uCtx').textContent.endsWith('148.4k')) throw new Error('history did not display reported context');
        const item = $('uCtxWrap').getBoundingClientRect(), bar = $('usageBar').getBoundingClientRect();
        if (!(item.width > 0 && item.left >= bar.left && item.right <= bar.right)) throw new Error('context clipped');
        await openSession('classic-b');
        if ($('uCtx').textContent !== '未上报') throw new Error('stale value crossed sessions');
        status.id = 'CLASSIC_CONTEXT_PASS';
      } catch (e) {status.id = 'CLASSIC_CONTEXT_FAIL'; status.textContent = String(e);}
    });
    '''
    assert '  boot();\n})();' in html
    page = tmp_path / 'classic.html'
    page.write_text(html.replace('  boot();\n})();', checks + '\n})();', 1))
    out = subprocess.run([
        chrome, '--headless', '--no-sandbox', '--disable-gpu',
        f'--user-data-dir={tmp_path / "profile"}', '--window-size=390,844',
        '--virtual-time-budget=3000', '--dump-dom', page.as_uri(),
    ], capture_output=True, text=True, timeout=25, check=True)
    match = re.search(r'<pre id="CLASSIC_CONTEXT_(PASS|FAIL)">([^<]*)</pre>', out.stdout)
    assert match and match[1] == 'PASS', (match and match[2], out.stderr[-1500:])
