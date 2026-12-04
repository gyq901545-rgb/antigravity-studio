"""Task spaces isolated browser contract. No live server or model endpoints.
Run with COMPOSER_CHROME and optionally TASK_SPACES_HOST_ROOT for dispatch JS.
The two editions use mock shells, never rewrite production HTML.
"""
import os
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from playwright.sync_api import sync_playwright
from _frontend_helpers import resolve_chrome_executable

ROOT = Path(__file__).resolve().parents[1]
HOST = Path(os.environ.get('TASK_SPACES_HOST_ROOT', '/srv/antigravity-web'))
RESULT = '<script>window.XSS=true</script>\n' + '完整结果不可截断。' * 4000
SHELL = r'''<!doctype html><html lang="zh"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Task space mock</title><style>
:root{--bg2:#171c23;--bg3:#242d38;--text:#edf2f7;--dim:#c2ccd6;--line:#4c5969;--err:#ff9c9c}
body{margin:0;background:#10151c;color:#edf2f7;font:14px system-ui}button{min-height:44px}
</style><body><div id="modeBar"></div><textarea id="draft">只处理当前草稿</textarea>
<script src="/static/model-dispatch.js"></script><script src="/static/task-spaces.js"></script>
<script>
window.state={sid:'parent-A',provider:'',model:'official-high',effort:'high',text:'只处理当前草稿',
 files:[{name:'private.pdf',path:'/tmp/private.pdf'}],history:'SECRET_PARENT_HISTORY',busy:false,enters:[],receipts:[],toasts:[]};
window.spaces=AGYTaskSpaces.create({current:()=>state,draft:()=>({text:state.text,files:state.files}),
 headers:()=>({'X-Test-Auth':'mock-auth'}),toast:t=>state.toasts.push(t),isBusy:()=>state.busy,
 enterChild:async(s,p)=>{state.enters.push({space:s,providers:p});state.sid=s.session;state.provider=s.route.provider;
 state.model=s.route.model;state.effort=s.route.effort;document.querySelector('#draft').value='请点击发送开始执行任务';},
 insertReceipt:(text,parent)=>{if(parent!==state.sid)return false;state.receipts.push({text,parent});state.text+='\n'+text;return true;}});
window.dispatch=AGYDispatchBoard.create({current:()=>state,catalog:()=>[
 {provider:'p1',model:'worker',name:'供应商一',label:'Worker',meta:{reasoning_modes:['high','xhigh']}},
 {provider:'',model:'official-high',name:'官方',label:'Official'}],busy:()=>false,toast:t=>state.toasts.push(t),apply:()=>{throw Error('must not apply parent route')}});
window.bootDone=false;
(async()=>{window.isChild=await spaces.bootChild();window.bootDone=true})();
</script></body></html>'''


@pytest.fixture(scope='module')
def browser():
    exe = resolve_chrome_executable()
    if not exe:
        pytest.skip('COMPOSER_CHROME required')
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=exe, args=['--no-sandbox', '--disable-dev-shm-usage'])
        yield b
        b.close()


@pytest.fixture(params=['studio', 'classic'])
def edition(request):
    return request.param


@pytest.fixture(params=[(1024, 768), (390, 844)])
def ui(browser, request, edition):
    ctx = browser.new_context(viewport={'width': request.param[0], 'height': request.param[1]}, has_touch=True)
    calls, errors = [], []
    backend = {'spaces': [], 'conflict': False}

    def route(r):
        u = urlparse(r.request.url)
        assert u.hostname == 'spaces.invalid', 'Unexpected external request'
        if u.path.startswith('/static/'):
            root = ROOT if u.path.endswith('task-spaces.js') else HOST
            return r.fulfill(body=(root / u.path.lstrip('/')).read_bytes(), content_type='application/javascript')
        if not u.path.startswith('/api/'):
            return r.fulfill(body=SHELL, content_type='text/html')
        payload = r.request.post_data_json if r.request.method == 'POST' else None
        calls.append({'path': u.path, 'query': parse_qs(u.query), 'data': payload, 'headers': r.request.headers})
        assert r.request.headers.get('x-test-auth') == 'mock-auth'
        assert u.path.startswith('/api/task-spaces'), 'Generation or unrelated API was called'
        if u.path == '/api/task-spaces/create':
            space = dict(id='space-1', parent=payload['parent'], session='child-session',
                         route={k: payload[k] for k in ('provider', 'model', 'effort')},
                         task=payload['task'], constraints=payload['constraints'], files=payload['files'],
                         targets=[{'original': x, 'staged': '/copy' + x} for x in payload['targets']],
                         active=False, status='created', result=RESULT, lastActivity='now', applyState='not-applied')
            backend['spaces'] = [space]
            return r.fulfill(json={'space': space})
        if u.path in ('/api/task-spaces/apply', '/api/task-spaces/rollback'):
            if backend['conflict']:
                return r.fulfill(status=409, json={'error': '原文件已修改，冲突'})
            space = backend['spaces'][0]
            space['applyState'] = 'applied' if u.path.endswith('apply') else 'rolled-back'
            return r.fulfill(json={'space': space})
        q = parse_qs(u.query)
        if 'id' in q:
            return r.fulfill(json={'space': backend['spaces'][0], 'providers': [{'id': 'p1', 'name': '供应商一', 'models': ['worker']}]})
        return r.fulfill(json={'spaces': backend['spaces']})

    ctx.route('**/*', route)
    page = ctx.new_page()
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.goto(f'https://spaces.invalid/panel?ui={edition}&token=DO_NOT_PROPAGATE&other=discard')
    page.wait_for_function('bootDone')
    yield page, calls, backend
    assert not errors, errors
    ctx.close()


def review(p):
    p.evaluate("void spaces.openCreate({provider:'p1',model:'worker',effort:'xhigh'})")
    p.wait_for_selector('#tsReview:visible')


def create(p):
    review(p)
    p.locator('#tsConsent').check()
    p.locator('#tsCreate').click()
    p.wait_for_selector('#tsFrameWrap iframe')
    p.wait_for_function("document.querySelector('iframe').contentWindow.bootDone")


def creations(c):
    return [x for x in c if x['path'].endswith('/create')]


def rows(p):
    p.locator('#tsList').click()
    p.wait_for_selector('#tsRows article')


@pytest.mark.parametrize('how', ['cancel', 'escape', 'close'])
def test_cancel_zero_api(ui, how):
    p, c, _ = ui
    before = p.evaluate('JSON.stringify(state)')
    review(p)
    assert not c
    assert p.locator('#tsTask').input_value() == '只处理当前草稿'
    assert not p.locator('#tsFiles input').is_checked()
    if how == 'escape':
        p.keyboard.press('Escape')
    else:
        p.locator('#tsCancel' if how == 'cancel' else '#taskSpacesClose').click()
    assert not p.evaluate('spaces.isOpen()')
    assert not c and before == p.evaluate('JSON.stringify(state)')


def test_payload_parent_and_iframe(ui, edition):
    p, c, _ = ui
    p.evaluate("localStorage.setItem('parent-model','official-high')")
    review(p)
    p.locator('#tsCreate').click()
    assert not c and '勾选' in p.locator('#tsError').inner_text()
    p.locator('#tsTask').fill('改过的任务')
    p.locator('#tsConstraints').fill('不删除原文件')
    p.locator('#tsTargets').fill('/tmp/a.js\n/tmp/b.js')
    p.locator('#tsConsent').check()
    p.locator('#tsCreate').evaluate('(b)=>{b.click();b.click()}')
    p.wait_for_selector('iframe')
    p.wait_for_function("document.querySelector('iframe').contentWindow.bootDone")
    assert len(creations(c)) == 1
    data = creations(c)[0]['data']
    assert set(data) == {'parent', 'provider', 'model', 'effort', 'task', 'constraints', 'files', 'targets', 'requestKey'}
    assert data['parent'] == 'parent-A' and data['task'] == '改过的任务'
    assert data['constraints'] == '不删除原文件' and data['effort'] == 'xhigh'
    assert data['files'] == [] and data['targets'] == ['/tmp/a.js', '/tmp/b.js'] and data['requestKey']
    assert 'SECRET_PARENT_HISTORY' not in str(data)
    assert p.locator('iframe').get_attribute('src') == f'/panel?ui={edition}&taskSpace=space-1'
    assert p.evaluate('state.sid') == 'parent-A' and p.evaluate('state.model') == 'official-high'
    assert p.evaluate('state.text') == '只处理当前草稿'
    assert p.evaluate("localStorage.getItem('parent-model')") == 'official-high'


def test_child_boot_no_prompt_no_nested_surfaces(ui):
    p, c, _ = ui
    create(p)
    f = p.frames[1]
    assert f.evaluate('isChild') is True
    assert f.evaluate('state.enters.length') == 1
    assert f.evaluate('state.sid') == 'child-session'
    assert f.evaluate('state.enters[0].providers[0].id') == 'p1'
    assert f.locator('#taskSpacesOpen').is_hidden()
    assert f.locator('#taskSpacesDialog').is_hidden()
    assert '点击发送才运行' in f.locator('#taskSpaceBanner').inner_text()
    assert f.locator('#draft').input_value() == '请点击发送开始执行任务'
    assert f.evaluate('spaces.bootChild().then(()=>state.enters.length)') == 1
    assert len(c) == 2  # create + child detail, never a prompt
    assert p.evaluate('state.receipts.length') == 0


def test_copy_full_result_no_prompt_and_no_reload(ui):
    p, c, _ = ui
    create(p)
    p.frames[1].evaluate('window.keepStream=123')
    rows(p)
    p.locator('#tsRows details').evaluate('(e)=>e.open=true')
    assert p.locator('.ts-result').inner_text() == RESULT
    assert p.evaluate('window.XSS') is None
    p.get_by_role('button', name='复制回主草稿（不发送）').click()
    assert p.evaluate('state.receipts[0]') == {'text': RESULT, 'parent': 'parent-A'}
    assert p.evaluate('state.text').endswith(RESULT)
    assert not any('prompt' in x['path'] for x in c)
    p.get_by_role('button', name='查看 / 继续').click()
    assert p.frames[1].evaluate('keepStream') == 123
    p.locator('#taskSpacesClose').click()
    p.locator('#taskSpacesOpen').click()
    p.get_by_role('button', name='查看 / 继续').click()
    assert p.frames[1].evaluate('keepStream') == 123
    assert len([x for x in c if 'id' in x['query']]) == 1


def test_files_opt_in_and_absolute_targets(ui):
    p, c, _ = ui
    review(p)
    p.locator('#tsConsent').check()
    p.locator('#tsTargets').fill('relative/file.js')
    p.locator('#tsCreate').click()
    assert not c and '绝对路径' in p.locator('#tsError').inner_text()
    p.locator('#tsTargets').fill('')
    p.locator('#tsFiles input').check()
    p.locator('#tsCreate').click()
    p.wait_for_selector('iframe')
    assert creations(c)[0]['data']['files'] == [{'name': 'private.pdf', 'path': '/tmp/private.pdf'}]


def test_parent_change_rejects_create_and_copy(ui):
    p, c, _ = ui
    review(p)
    p.locator('#tsConsent').check()
    p.evaluate("state.sid='parent-B'")
    p.locator('#tsCreate').click()
    assert not c and '父会话已改变' in p.locator('#tsError').inner_text()
    p.locator('#tsCancel').click()
    p.evaluate("state.sid='parent-A'")
    create(p)
    rows(p)
    p.evaluate("state.sid='parent-B'")
    p.get_by_role('button', name='复制回主草稿（不发送）').click()
    assert p.evaluate('state.receipts.length') == 0
    assert '父会话已改变' in p.locator('#tsError').inner_text()


def test_create_parent_changes_while_request_pending(ui):
    p, c, _ = ui
    pending = []
    p.route('**/api/task-spaces/create', lambda r: pending.append(r))
    review(p)
    p.locator('#tsConsent').check()
    p.locator('#tsCreate').click()
    p.wait_for_timeout(80)
    assert len(pending) == 1
    p.evaluate("state.sid='parent-B'")
    pending[0].fulfill(json={'space': {'id': 'late', 'parent': 'parent-A'}})
    p.wait_for_function('state.toasts.some(t=>t.includes("父会话已切换"))')
    assert not p.locator('iframe').count()
    assert p.evaluate('state.sid') == 'parent-B'
    assert p.evaluate('state.text') == '只处理当前草稿'
    assert not c


def test_confirm_apply_rollback_and_conflict(ui):
    p, c, backend = ui
    create(p)
    rows(p)
    p.once('dialog', lambda dialog: dialog.dismiss())
    p.get_by_role('button', name='应用副本', exact=True).click()
    assert not any(x['path'].endswith('/apply') for x in c)
    backend['conflict'] = True
    p.once('dialog', lambda dialog: dialog.accept())
    p.get_by_role('button', name='应用副本', exact=True).click()
    p.wait_for_function('document.querySelector("#tsError").textContent.includes("409")')
    backend['conflict'] = False
    p.once('dialog', lambda dialog: dialog.accept())
    p.get_by_role('button', name='应用副本', exact=True).click()
    p.wait_for_function('document.querySelector("#tsRows").textContent.includes("applied")')
    p.once('dialog', lambda dialog: dialog.dismiss())
    p.get_by_role('button', name='回滚应用', exact=True).click()
    assert not any(x['path'].endswith('/rollback') for x in c)
    p.once('dialog', lambda dialog: dialog.accept())
    p.get_by_role('button', name='回滚应用', exact=True).click()
    p.wait_for_function('document.querySelector("#tsRows").textContent.includes("rolled-back")')
    assert [x['data'] for x in c if x['path'].endswith('/apply')] == [{'id': 'space-1'}, {'id': 'space-1'}]
    assert p.evaluate('state.receipts.length') == 0


def test_poll_only_visible_and_full_dynamic_result(ui):
    p, c, backend = ui
    p.clock.install()
    p.locator('#taskSpacesOpen').click()
    p.wait_for_function('document.querySelector("#tsRows").textContent.includes("尚无")')
    assert len(c) == 1
    p.clock.fast_forward(5100)
    p.wait_for_timeout(20)
    assert len(c) == 2
    p.evaluate("Object.defineProperty(document,'hidden',{configurable:true,get:()=>true});document.dispatchEvent(new Event('visibilitychange'))")
    p.clock.fast_forward(11000)
    assert len(c) == 2
    p.evaluate("Object.defineProperty(document,'hidden',{configurable:true,get:()=>false});document.dispatchEvent(new Event('visibilitychange'))")
    p.wait_for_timeout(20)
    assert len(c) == 3
    p.locator('#taskSpacesClose').click()
    p.clock.fast_forward(11000)
    assert len(c) == 3


def test_failed_create_retry_reuses_request_key(ui):
    p, c, _ = ui
    payloads = []
    def fail(r):
        payloads.append(r.request.post_data_json)
        r.fulfill(status=503, json={'error': 'temporary failure'})
    p.route('**/api/task-spaces/create', fail)
    review(p)
    p.locator('#tsConsent').check()
    for _ in range(2):
        p.locator('#tsCreate').click()
        p.wait_for_function('!document.querySelector("#tsCreate").disabled')
    assert len(payloads) == 2 and payloads[0]['requestKey'] == payloads[1]['requestKey']
    assert '503' in p.locator('#tsError').inner_text()
    p.locator('#tsTask').fill('新的审核任务')
    p.locator('#tsCreate').click()
    p.wait_for_function('!document.querySelector("#tsCreate").disabled')
    assert payloads[2]['requestKey'] != payloads[1]['requestKey']


def test_dispatch_adapter_uses_selected_route_no_api(ui):
    p, c, _ = ui
    p.locator('#dispatchOpen').click()
    p.wait_for_timeout(420)
    p.locator('#dispatchTaskSpace').click()
    assert not c and not p.locator('#taskSpacesDialog').evaluate('(d)=>d.open')
    p.locator('#dispatchChannel').select_option('relay')
    p.locator('#dispatchModels').select_option('["p1","worker"]')
    p.locator('#dispatchEffort').select_option('xhigh')
    p.locator('#dispatchTaskSpace').click()
    assert p.locator('#tsReview').is_visible() and not c
    assert 'xhigh' in p.locator('#tsRoute').inner_text()
    assert p.evaluate('state.model') == 'official-high'


def test_review_layout_and_screenshot(ui, edition):
    p, _, _ = ui
    review(p)
    assert p.evaluate('document.documentElement.scrollWidth<=innerWidth+1')
    assert p.locator('#taskSpacesDialog').evaluate('(d)=>d.scrollWidth<=d.clientWidth+1')
    for selector in ('#tsCancel', '#tsCreate', '#tsTask', '#tsConstraints', '#tsTargets', '#taskSpacesClose'):
        assert p.locator(selector).bounding_box()['height'] >= 44
    folder = os.environ.get('TASK_SPACES_SCREENSHOTS')
    if folder:
        Path(folder).mkdir(parents=True, exist_ok=True)
        p.screenshot(path=str(Path(folder) / f'{edition}-{p.viewport_size["width"]}.png'))
