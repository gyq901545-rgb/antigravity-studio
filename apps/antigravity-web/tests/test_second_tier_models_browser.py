"""Real-page model recovery contracts. All APIs intercepted; no production/models."""
import json
import os
from pathlib import Path
from urllib.parse import urlparse

import pytest
from playwright.sync_api import sync_playwright
from _frontend_helpers import inject_edition_boot_hook, resolve_chrome_executable

ROOT = Path(__file__).resolve().parents[1]
PROVIDERS = [{'id': 'p1', 'name': 'Fixture relay', 'models': ['strong', 'minimal'],
    'modelMeta': {'strong': {'reasoning_modes': ['none', 'high', 'xhigh']},
                  'minimal': {'reasoning_modes': ['minimal', 'high']}}}]
MODELS = [{'id': 'official-high', 'name': 'Official fixture'}]


@pytest.fixture(scope='module')
def browser():
    exe = resolve_chrome_executable()
    if not exe:
        pytest.skip('COMPOSER_CHROME required')
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=exe,
            args=['--no-sandbox', '--disable-dev-shm-usage'])
        yield b
        b.close()


@pytest.fixture(params=['index.html', 'index_classic.html'])
def edition(request):
    return request.param


@pytest.fixture(params=[(1024, 768), (390, 844)])
def ui(request, browser, edition):
    hook = '''  window.__modelGuard={
      state:()=>({sid:session,model:sel.value,relay:useRelay,effort:$('effortSel').value,
        missing:modelSelection.isMissing(),text:inp.value,files:attached.slice(),saved:loadSessionModel(session)}),
      restore:value=>{saveSessionModel(session,value,'high');return applySavedSessionModel(session);},
      open:openSession, send:send,
      draft:()=>{inp.value='正常问题请继续';attached.length=0;attached.push({path:'/tmp/fixture.png',name:'fixture.png'});},
      catalog:providers=>{RELAY.list=providers;fillModels(null);},
      select:value=>{sel.value=value;return sel.onchange();},
      options:()=>Array.from($('effortSel').options).map(o=>o.value),
      clearSaved:()=>localStorage.removeItem('agy_sess_mdl_'+session)
    };
'''
    html, script_overrides = inject_edition_boot_hook(edition, hook, replace_boot=False)
    ctx = browser.new_context(viewport={'width': request.param[0], 'height': request.param[1]},
        has_touch=True, is_mobile=True, service_workers='block')
    ctx.add_init_script('''window.EventSource=class{constructor(){this.readyState=1;}close(){}};
      localStorage.setItem('atok','fixture-local-only');
      localStorage.setItem('agy_last_sid','test-session');''')
    p = ctx.new_page(); p.set_default_timeout(4000)
    errors = []; calls = []; server = {'model': 'official-high'}
    p.on('pageerror', lambda error: errors.append(str(error)))
    def route(r):
        u = urlparse(r.request.url)
        assert u.hostname == 'selection.invalid', r.request.url
        body = r.request.post_data_json if r.request.method == 'POST' else None
        calls.append({'path': u.path, 'body': body})
        if u.path == '/':
            return r.fulfill(body=html, content_type='text/html')
        if u.path in script_overrides:
            return r.fulfill(body=script_overrides[u.path], content_type='text/javascript')
        if u.path.startswith('/static/'):
            asset = ROOT / u.path.lstrip('/')
            mime = {'.js':'text/javascript', '.css':'text/css', '.woff2':'font/woff2', '.woff':'font/woff'}.get(asset.suffix, 'application/octet-stream')
            return r.fulfill(body=asset.read_bytes(), content_type=mime) if asset.is_file() else r.fulfill(status=404)
        if u.path == '/api/bootstrap':
            return r.fulfill(json={'models': MODELS, 'providers': PROVIDERS, 'settings': {}, 'runtime': {},
                'slashCommands': [], 'sessions': [{'sessionId':'test-session','title':'Fixture session'}],
                'bootId':'fixture-boot'})
        if u.path == '/api/session/load':
            return r.fulfill(json={'models': MODELS, 'messages': [], 'lastModel':server['model'],
                'lastEffort':'high', 'total':0, 'start':0, 'hasMore':False})
        if u.path in ('/api/prompt', '/api/relay/prompt'):
            return r.fulfill(body='data: {"x":"MOCK RESULT"}\n\ndata: {"done":true}\n\n', content_type='text/event-stream')
        if u.path == '/api/running':
            return r.fulfill(json={'active':False})
        if u.path == '/healthz':
            return r.fulfill(json={'ok':True, 'bootId':'fixture-boot', 'needsReload':False})
        return r.fulfill(json={})
    ctx.route('**/*', route)
    p.goto('https://selection.invalid/')
    p.wait_for_function('window.__modelGuard && __modelGuard.state().sid==="test-session" && __modelGuard.state().saved?.model==="official-high"')
    p.evaluate('__modelGuard.draft()')
    calls.clear()
    yield p, calls, server
    assert not errors, errors
    ctx.close()


def state(p):
    return p.evaluate('__modelGuard.state()')


def prompts(calls):
    return [c for c in calls if c['path'] in ('/api/prompt', '/api/relay/prompt')]


@pytest.mark.parametrize('old', ['relay:p1:removed', 'relay:gone:strong', 'relay:p1:strong:old', 'official-removed'])
def test_missing_saved_identity_stays_blocked_and_draft_intact(ui, old, edition):
    p, calls, _ = ui
    p.evaluate('(v)=>__modelGuard.restore(v)', old)
    before = state(p)
    assert before['model'] == old and before['missing']
    p.evaluate('()=>{void __modelGuard.send()}'); p.wait_for_timeout(120)
    assert not prompts(calls) and not [c for c in calls if c['path']=='/api/model']
    assert state(p) == before
    folder = os.environ.get('SECOND_TIER_SCREENSHOTS')
    if folder and old == 'relay:p1:removed':
        Path(folder).mkdir(parents=True, exist_ok=True)
        p.screenshot(path=str(Path(folder) / f'{edition}-{p.viewport_size["width"]}-blocked.png'))


def test_declining_replacement_sends_nothing_and_keeps_original(ui):
    p, calls, _ = ui
    p.evaluate('__modelGuard.restore("relay:p1:removed")'); before = state(p)
    messages = []
    def deny(dialog):
        messages.append(dialog.message); dialog.dismiss()
    p.once('dialog', deny)
    p.evaluate('__modelGuard.select("relay:p1:strong")')
    assert messages and 'removed' in messages[0] and 'strong' in messages[0]
    assert state(p) == before and not prompts(calls)
    assert not [c for c in calls if c['path']=='/api/model']


def test_confirmed_replacement_preserves_files_and_requested_effort(ui):
    p, calls, _ = ui
    p.evaluate('__modelGuard.restore("relay:p1:removed")')
    p.once('dialog', lambda d: d.accept())
    p.evaluate('__modelGuard.select("relay:p1:strong")')
    after = state(p)
    assert not after['missing'] and after['relay']['model'] == 'strong'
    assert after['saved']['model'] == 'relay:p1:strong' and after['effort'] == 'high'
    p.evaluate('()=>{void __modelGuard.send()}')
    p.wait_for_function('document.querySelector("#inp").value===""')
    assert len(prompts(calls)) == 1
    req = prompts(calls)[0]['body']
    assert req['provider'] == 'p1' and req['model'] == 'strong' and req['effort'] == 'high'
    assert req['files'][0]['path'] == '/tmp/fixture.png'


def test_server_only_saved_model_is_restored_without_fallback(ui):
    p, calls, server = ui
    server['model'] = 'relay:p1:server-removed'
    p.evaluate('__modelGuard.open("server-only-session")')
    assert state(p)['model'] == server['model'] and state(p)['missing']
    p.evaluate('__modelGuard.draft();void __modelGuard.send()'); p.wait_for_timeout(100)
    assert not prompts(calls)


def test_async_catalog_removal_and_original_return(ui):
    p, calls, _ = ui
    p.evaluate('__modelGuard.restore("relay:p1:strong")')
    p.evaluate('__modelGuard.catalog([])')
    assert state(p)['missing'] and state(p)['model'] == 'relay:p1:strong'
    p.evaluate('()=>{void __modelGuard.send()}'); p.wait_for_timeout(100)
    assert not prompts(calls)
    p.evaluate('(providers)=>__modelGuard.catalog(providers)', PROVIDERS)
    assert not state(p)['missing'] and state(p)['model'] == 'relay:p1:strong'
    assert state(p)['effort'] == 'high'


def test_advertised_minimal_is_preserved_in_both_editions(ui):
    p, _, _ = ui
    p.evaluate('''() => {localStorage.setItem('agy_sess_mdl_test-session',
      JSON.stringify({model:'relay:p1:minimal',effort:'minimal'}));}''')
    # Same real restore path as opening an existing session.
    p.evaluate('__modelGuard.open("test-session")')
    assert state(p)['effort'] == 'minimal'
    assert p.evaluate('__modelGuard.options()') == ['', 'minimal', 'high']


def test_new_session_recovery_does_not_inherit_other_missing_state(ui):
    p, _, server = ui
    p.evaluate('__modelGuard.restore("relay:p1:removed")')
    server['model'] = 'relay:p1:strong'
    p.evaluate('__modelGuard.open("other-session")')
    assert not state(p)['missing'] and state(p)['model'] == 'relay:p1:strong'


def test_explicit_next_only_route_does_not_unblock_missing_default(ui):
    p, calls, _ = ui
    p.evaluate('__modelGuard.restore("relay:p1:removed")')
    p.locator('#dispatchOpen').tap()
    p.locator('#dispatchModels').select_option(json.dumps(['p1','strong'], separators=(',',':')))
    p.locator('#dispatchEffort').select_option('high')
    p.wait_for_timeout(450)
    p.locator('#dispatchOnce').tap()
    p.evaluate('()=>{void __modelGuard.send()}')
    p.wait_for_function('document.querySelector("#inp").value===""')
    assert len(prompts(calls)) == 1 and prompts(calls)[0]['body']['model'] == 'strong'
    assert state(p)['missing'] and state(p)['saved']['model'] == 'relay:p1:removed'
    p.evaluate('__modelGuard.draft();void __modelGuard.send()'); p.wait_for_timeout(100)
    assert len(prompts(calls)) == 1
