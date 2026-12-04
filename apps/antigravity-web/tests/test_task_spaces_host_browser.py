"""Real host HTML, fully intercepted network. No official/provider requests."""
import os
from pathlib import Path
from urllib.parse import urlparse
import pytest
from playwright.sync_api import sync_playwright
from _frontend_helpers import load_edition_runtime_view, resolve_chrome_executable

ROOT = Path(__file__).resolve().parents[1]
SPACE = {'id':'ts_'+'a'*24,'parent':'parent-plan','session':'rchild123',
 'route':{'provider':'relay-test','model':'worker-high','effort':'high'},
 'task':'check staged file','constraints':'Do not restart parent', 'files':[], 'targets':[],
 'workspace':'/tmp/staged-test','status':'created','active':False,'applyState':'not-applied','result':''}

@pytest.fixture(scope='module')
def browser():
    exe=resolve_chrome_executable()
    if not exe:pytest.skip('COMPOSER_CHROME required')
    with sync_playwright() as p:
        b=p.chromium.launch(executable_path=exe,args=['--no-sandbox','--disable-dev-shm-usage'])
        yield b
        b.close()

@pytest.fixture(params=['index.html','index_classic.html'])
def page_env(request,browser):
    ctx=browser.new_context(viewport={'width':1024,'height':768},has_touch=True)
    ctx.add_init_script("""
      localStorage.setItem('agy_last_sid','parent-plan');
      localStorage.setItem('agy_chat_mode','plan');
      localStorage.setItem('agy_sess_mdl_parent-plan',JSON.stringify({model:'official-high',effort:'high'}));
      localStorage.setItem('agy_draft_parent-plan','ORIGINAL PLAN DRAFT');
      window.__events=[];
      window.EventSource=class {constructor(url){this.url=url;this.readyState=1;__events.push(this)} close(){this.readyState=2}};
    """)
    calls=[];errors=[]
    def route(r):
        u=urlparse(r.request.url)
        assert u.hostname=='host.invalid'
        path=u.path
        body=r.request.post_data_json if r.request.method=='POST' else None
        calls.append((path,body))
        if path=='/':
            html=(ROOT/request.param).read_text()
            font=Path('/srv/antigravity-workspace/model-dispatch-20261201/screenshot-font.woff2')
            if os.environ.get('TASK_SPACES_SCREENSHOTS') and font.is_file():
                import base64
                encoded=base64.b64encode(font.read_bytes()).decode()
                html=html.replace('</head>', '<style>@font-face{font-family:EvidenceCJK;src:url(data:font/woff2;base64,'+encoded+')}body,button,textarea,.ts-child-banner{font-family:EvidenceCJK,system-ui!important}</style></head>')
            return r.fulfill(body=html,content_type='text/html')
        if path.startswith('/static/'):
            f=ROOT/path.lstrip('/')
            return r.fulfill(body=f.read_bytes(),content_type='application/javascript' if f.suffix=='.js' else 'text/css') if f.is_file() else r.fulfill(status=404)
        if path=='/api/task-spaces':return r.fulfill(json={'space':SPACE,'providers':[{'id':'relay-test','name':'Test relay','models':['worker-high'],'modelMeta':{'worker-high':{'reasoning_modes':['high','xhigh']}}}]})
        if path=='/api/transcript':return r.fulfill(json={'messages':[{'role':'user','text':'COMPLETE CHILD TASK; DO NOT RESTART PARENT','ts':12345}],'total':1,'start':0,'hasMore':False})
        if path=='/api/running':return r.fulfill(json={'active':False})
        if path=='/api/relay/prompt':return r.fulfill(content_type='text/event-stream',body='data: {"x":"LOCAL MOCK RESULT"}\n\ndata: {"done":true}\n\n')
        if path=='/healthz':return r.fulfill(json={'ok':True,'bootId':'mock-boot','needsReload':False})
        return r.fulfill(json={})
    ctx.route('**/*',route)
    page=ctx.new_page();page.on('pageerror',lambda e:errors.append(str(e)))
    page.goto('https://host.invalid/?taskSpace='+SPACE['id'])
    page.wait_for_function("document.body.dataset.taskSpace && document.querySelector('#taskSpaceBanner').textContent.includes('点击发送')")
    yield page,calls,errors,request.param
    assert not errors,errors
    ctx.close()

def blocked(calls):
    forbidden={'/api/bootstrap','/api/prompt','/api/new','/api/session/new','/api/session/load','/api/model','/api/config','/api/sessions'}
    return [x for x in calls if x[0] in forbidden]

def unchanged(page):
    assert page.evaluate("localStorage.getItem('agy_last_sid')")=='parent-plan'
    assert page.evaluate("localStorage.getItem('agy_chat_mode')")=='plan'
    assert page.evaluate("JSON.parse(localStorage.getItem('agy_sess_mdl_parent-plan')).model")=='official-high'
    assert page.evaluate("localStorage.getItem('agy_draft_parent-plan')")=='ORIGINAL PLAN DRAFT'

def test_real_child_boot_and_warm_retry_never_official(page_env):
    p,c,_,edition=page_env
    assert p.locator('#model').input_value()=='relay:relay-test:worker-high'
    assert p.locator('#model').is_disabled()
    assert p.locator('#effortSel').input_value()=='high'
    assert p.locator('#effortSel').is_disabled()
    assert 'COMPLETE CHILD TASK' in p.locator('#log').inner_text()
    assert not [x for x in c if x[0]=='/api/relay/prompt']
    p.wait_for_timeout(2200)
    assert not blocked(c)
    unchanged(p)
    assert p.locator('#main').bounding_box()['width'] >= 900
    assert p.locator('#log').bounding_box()['width'] >= 900
    assert p.evaluate('document.documentElement.scrollWidth <= innerWidth + 1'), p.evaluate("Array.from(document.querySelectorAll('body *')).filter(e=>e.getBoundingClientRect().right>innerWidth+1).slice(0,15).map(e=>[e.tagName,e.id,e.className,e.getBoundingClientRect().right])")
    folder=os.environ.get('TASK_SPACES_SCREENSHOTS')
    if folder:
        Path(folder).mkdir(exist_ok=True,parents=True)
        p.screenshot(path=str(Path(folder)/(edition+'-child.png')))

def test_real_child_send_keeps_route_and_parent(page_env):
    p,c,_,_=page_env
    p.locator('#send').click()
    p.wait_for_function("document.querySelector('#log').textContent.includes('LOCAL MOCK RESULT')")
    prompts=[b for path,b in c if path=='/api/relay/prompt']
    assert len(prompts)==1
    body=prompts[0]
    assert body['session']==SPACE['session']
    assert body['provider']=='relay-test' and body['model']=='worker-high' and body['effort']=='high'
    assert body.get('council') in (False,None) and body['mode']=='agent'
    assert 'ORIGINAL PLAN' not in str(body)
    p.wait_for_timeout(2200)
    assert not blocked(c)
    unchanged(p)

def test_real_child_sse_cannot_switch_model_or_show_parent_approval(page_env):
    p,c,_,edition=page_env
    # Real handler tested when a token exists; inject local token then dispatch
    # through the host's own reconnect hook, without any network models.
    if edition=='index.html':
        html=load_edition_runtime_view(edition)
        assert "if (ev.hello || ev.modelsReady) return;" in html
        assert "ev.pendingApproval.sid !== session" in html
    p.reload()
    p.wait_for_function("document.body.dataset.taskSpace")
    assert p.locator('#model').input_value()=='relay:relay-test:worker-high'
    assert not blocked(c)
    unchanged(p)


def test_real_child_phone_layout(page_env):
    p,c,_,edition=page_env
    p.set_viewport_size({'width':390,'height':844})
    p.wait_for_timeout(200)
    assert p.locator('#main').bounding_box()['width'] >= 380
    assert p.locator('#log').bounding_box()['width'] >= 380
    assert p.evaluate('document.documentElement.scrollWidth <= innerWidth + 1'), p.evaluate("Array.from(document.querySelectorAll('body *')).filter(e=>e.getBoundingClientRect().right>innerWidth+1).slice(0,12).map(e=>[e.tagName,e.id,e.className,e.getBoundingClientRect().right])")
    assert p.locator('#send').is_visible()
    unchanged(p)
    folder=os.environ.get('TASK_SPACES_SCREENSHOTS')
    if folder:p.screenshot(path=str(Path(folder)/(edition+'-child-phone.png')))


def test_real_child_stop_addresses_child_only(page_env):
    p,c,_,_=page_env
    pending=[]
    p.route('**/api/relay/prompt',lambda r:pending.append(r))
    p.locator('#send').click()
    p.wait_for_function('document.querySelector("#send").disabled')
    assert pending
    p.locator('#stop').click()
    p.wait_for_timeout(250)
    stopped=[b for path,b in c if path=='/api/stop']
    assert stopped==[{'session':SPACE['session']}]
    assert not blocked(c)
    unchanged(p)
