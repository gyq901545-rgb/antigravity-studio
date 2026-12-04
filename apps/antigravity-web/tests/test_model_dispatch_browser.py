"""Dispatch preflight: real pages with intercepted APIs. Never hits production or models."""
import os
from pathlib import Path
from urllib.parse import urlparse
import pytest
from playwright.sync_api import sync_playwright
from _frontend_helpers import inject_edition_boot_hook, resolve_chrome_executable
ROOT=Path(__file__).resolve().parents[1]

@pytest.fixture(scope='module')
def browser():
    exe=resolve_chrome_executable()
    if not exe: pytest.skip('COMPOSER_CHROME required')
    with sync_playwright() as p:
        b=p.chromium.launch(executable_path=exe,args=['--no-sandbox','--disable-dev-shm-usage'])
        yield b
        b.close()

@pytest.fixture(params=['index.html','index_classic.html'])
def edition(request):return request.param

@pytest.fixture(params=[(1024,768),(390,844)])
def ui(browser,request,edition):
    hook='''  window.__dispatch={
      prime:()=>{session='test-session';relaySid=null;useRelay=null;
        RELAY.list=[{id:'p1',name:'测试中转',models:['strong-high','plain'],
          modelMeta:{'strong-high':{reasoning_modes:['none','high','xhigh']},plain:{reasoning_modes:[]}}},
          {id:'p2',name:'备用中转',models:['alternate'],modelMeta:{alternate:{reasoning_modes:['high']}}}];
        sel.innerHTML='<option value="official-high">官方 High</option><option value="relay:p1:strong-high">strong-high</option><option value="relay:p1:plain">plain</option><option value="relay:p2:alternate">alternate</option>';
        sel.value='official-high';allSessions=[{sessionId:session}];CHAT_MODE='agent';NEXT_COUNCIL=false;
        if(typeof syncSessionComposeBucket==='function')syncSessionComposeBucket(session);
        attached.length=0;attached.push({path:'/tmp/test.pdf',name:'test.pdf',mime:'application/pdf'});
        inp.value='请修改 antigravity-web 的代码';autoGrow();},
      send:send, text:t=>{inp.value=t;autoGrow();},
      state:()=>({sid:session,model:sel.value,relay:useRelay,text:inp.value,files:attached.slice(),mode:CHAT_MODE,council:NEXT_COUNCIL,
        saved:loadSessionModel(session)}),
      jump:()=>{session='other-session';},
      empty:()=>{session=null;relaySid=null;},
      clearProviders:()=>{RELAY.list=[];},
      relay:()=>applyDispatchRoute({provider:'p1',name:'测试中转',model:'strong-high',effort:'high'})
    };'''
    html,script_overrides=inject_edition_boot_hook(edition,hook,replace_boot=True)
    ctx=browser.new_context(viewport={'width':request.param[0],'height':request.param[1]},has_touch=True,is_mobile=True)
    calls=[];errors=[]
    def route(r):
        u=urlparse(r.request.url)
        if u.hostname!='dispatch.invalid':r.abort();raise AssertionError('External request blocked')
        data=r.request.post_data_json if r.request.method=='POST' else None
        calls.append({'path':u.path,'data':data})
        if u.path=='/':return r.fulfill(body=html,content_type='text/html')
        if u.path in script_overrides:return r.fulfill(body=script_overrides[u.path],content_type='application/javascript')
        if u.path.startswith('/static/'):
            p=ROOT/u.path.lstrip('/')
            return r.fulfill(body=p.read_bytes(),content_type='application/javascript' if p.suffix=='.js' else 'text/css') if p.is_file() else r.fulfill(status=404)
        if u.path in ('/api/prompt','/api/relay/prompt'):
            return r.fulfill(body='data: {"x":"模拟完成"}\n\ndata: {"done":true}\n\n',content_type='text/event-stream')
        return r.fulfill(json={})
    ctx.route('**/*',route)
    page=ctx.new_page();page.on('pageerror',lambda e:errors.append(str(e)))
    page.goto('https://dispatch.invalid/')
    page.wait_for_function('!!window.__dispatch');page.evaluate('__dispatch.prime()')
    yield page,calls
    assert not errors,errors
    ctx.close()

def send(page):page.evaluate('()=>{void __dispatch.send();}')
def state(page):return page.evaluate('__dispatch.state()')
def requests(calls):
    # Existing 1.5s/1.8s read-only background prefetches are unrelated to dispatch or generation.
    return [c for c in calls if c['path'].startswith('/api/') and c['path'] not in ('/api/workbench', '/api/quota')]
def prompt(calls):return [c for c in calls if c['path'] in ('/api/prompt','/api/relay/prompt')]
def open_preflight(page):
    send(page);page.wait_for_function('document.getElementById("dispatchBoard").open')
def consent(page):page.locator('#dispatchConsent').check()
def choose_model(page,model='strong-high',provider='p1'):
    import json
    page.locator('#dispatchModels').select_option(json.dumps([provider,model],ensure_ascii=False,separators=(',',':')))
def finish(page,calls):page.wait_for_function('document.querySelector("#inp").value===""');page.wait_for_timeout(120);assert len(prompt(calls))==1

@pytest.mark.parametrize('cancel',['button','escape','close'])
def test_preflight_zero_requests_and_cancel_preserves(ui,cancel):
    p,c=ui;before=state(p);open_preflight(p)
    assert not requests(c)
    send(p);assert not requests(c)
    if cancel=='button':p.locator('#dispatchCancel').tap()
    elif cancel=='escape':p.keyboard.press('Escape')
    else:p.locator('#dispatchClose').tap()
    p.wait_for_function('!document.getElementById("dispatchBoard").open')
    assert state(p)==before and not requests(c)


def test_once_relay_does_not_change_default(ui):
    p,c=ui;open_preflight(p);choose_model(p)
    p.locator('#dispatchEffort').select_option('xhigh')
    p.locator('#dispatchOnce').tap()
    assert '确认' in p.locator('#dispatchError').inner_text() and not requests(c)
    consent(p);p.locator('#dispatchOnce').tap();finish(p,c)
    req=prompt(c)[0];assert req['path']=='/api/relay/prompt'
    assert req['data']['provider']=='p1' and req['data']['model']=='strong-high'
    assert req['data']['effort']=='xhigh' and req['data']['files'][0]['path']=='/tmp/test.pdf'
    after=state(p);assert after['model']=='official-high' and after['relay'] is None
    assert after['saved']['model']=='official-high'
    p.evaluate('__dispatch.text("正常聊天")');send(p)
    p.wait_for_timeout(150)
    assert len(prompt(c))==2 and prompt(c)[1]['path']=='/api/prompt'
    assert prompt(c)[1]['data']['model']=='official-high'


def test_continue_keeps_model_and_mutes_only_explicitly(ui):
    p,c=ui;open_preflight(p);p.locator('#dispatchMute').check();p.locator('#dispatchContinue').tap();finish(p,c)
    assert prompt(c)[0]['path']=='/api/prompt'
    p.evaluate('__dispatch.text("再次修改 SKILL.md")');send(p);p.wait_for_timeout(150)
    assert len(prompt(c))==2 and not p.locator('#dispatchBoard').evaluate('d=>d.open')


def test_session_choice_preserves_mode_and_files(ui):
    p,c=ui;open_preflight(p);choose_model(p);p.locator('#dispatchEffort').select_option('high');consent(p)
    p.locator('#dispatchSession').tap();finish(p,c)
    s=state(p);assert s['model']=='relay:p1:strong-high' and s['relay']['effort']=='high'
    assert s['mode']=='agent' and not s['council'] and s['saved']['model']==s['model']
    assert prompt(c)[0]['data']['files'][0]['name']=='test.pdf'


def test_manual_search_favorite_default_and_next_only(ui):
    p,c=ui;p.locator('#dispatchOpen').tap()
    p.locator('#dispatchChannel').select_option('relay');p.locator('#dispatchSearch').fill('plain')
    assert p.locator('#dispatchModels option').count()==1
    choose_model(p,'plain')
    assert p.locator('#dispatchEffort option').count()==1
    p.locator('#dispatchFavorite').tap();p.locator('#dispatchFilter').select_option('favorite')
    assert p.locator('#dispatchModels option').count()==1
    consent(p);p.locator('#dispatchOnce').tap()
    assert not requests(c) and state(p)['text'].startswith('请修改')
    send(p);finish(p,c)
    assert prompt(c)[0]['data']['model']=='plain' and prompt(c)[0]['data']['effort'] is None
    assert state(p)['model']=='official-high'
    assert p.evaluate('JSON.parse(localStorage.getItem("agy_dispatch_recent")).length')==1


def test_ordinary_chat_not_blocked_and_relay_not_prompted(ui):
    p,c=ui;p.evaluate('__dispatch.text("你好，解释一下惯性")');send(p);finish(p,c)
    assert not p.locator('#dispatchBoard').evaluate('d=>d.open')
    assert prompt(c)[0]['path']=='/api/prompt'
    p.evaluate('__dispatch.relay();__dispatch.text("修改 SKILL.md")');send(p);p.wait_for_timeout(150)
    assert len(prompt(c))==2 and prompt(c)[1]['data']['effort']=='high'


def test_no_provider_no_auto_fallback(ui):
    p,c=ui;p.evaluate('__dispatch.clearProviders()');open_preflight(p)
    assert p.locator('#dispatchOnce').is_disabled() and not requests(c)
    p.locator('#dispatchCancel').tap();assert not requests(c)


def test_session_changed_refuses_stale_selection(ui):
    p,c=ui;open_preflight(p);choose_model(p);p.evaluate('__dispatch.jump()');consent(p);p.locator('#dispatchOnce').tap()
    assert '会话已改变' in p.locator('#dispatchError').inner_text() and not requests(c)


def test_draft_changed_refuses_send(ui):
    p,c=ui;open_preflight(p);choose_model(p);p.evaluate('__dispatch.text("被异步修改的新草稿")')
    consent(p);p.locator('#dispatchOnce').tap();p.wait_for_timeout(100)
    assert not requests(c) and state(p)['text']=='被异步修改的新草稿'


def test_touch_layout_and_screenshot(ui,edition):
    p,c=ui;open_preflight(p)
    assert p.evaluate('document.documentElement.scrollWidth<=innerWidth+1')
    for id in ('dispatchCancel','dispatchOnce','dispatchSession','dispatchSearch'):
        assert p.locator('#'+id).bounding_box()['height']>=44
    folder=os.environ.get('DISPATCH_SCREENSHOTS')
    if folder:
        Path(folder).mkdir(parents=True,exist_ok=True)
        p.screenshot(path=str(Path(folder)/f'{edition}-{p.viewport_size["width"]}.png'))


def test_same_model_preserves_high_and_explicit_default(ui):
    p,c=ui;p.evaluate('__dispatch.relay()');p.locator('#dispatchOpen').tap()
    assert p.locator('#dispatchEffort').input_value()=='high'
    p.locator('#dispatchEffort').select_option('')
    p.locator('#dispatchSearch').fill('strong')
    assert p.locator('#dispatchEffort').input_value()==''
    p.locator('#dispatchSession').tap()
    assert not requests(c) and state(p)['relay']['effort'] is None
    send(p);finish(p,c)
    assert prompt(c)[0]['data']['effort'] is None


def test_once_official_from_relay_restores_high_default(ui):
    p,c=ui;p.evaluate('__dispatch.relay()');p.locator('#dispatchOpen').tap()
    p.locator('#dispatchChannel').select_option('official');choose_model(p,'official-high','')
    consent(p);p.locator('#dispatchOnce').tap();assert not requests(c)
    send(p);finish(p,c)
    assert prompt(c)[0]['path']=='/api/prompt' and prompt(c)[0]['data']['model']=='official-high'
    assert state(p)['relay']['effort']=='high' and state(p)['model']=='relay:p1:strong-high'
    p.evaluate('__dispatch.text("继续")');send(p);p.wait_for_timeout(150)
    assert len(prompt(c))==2 and prompt(c)[1]['path']=='/api/relay/prompt'
    assert prompt(c)[1]['data']['effort']=='high'


def test_empty_session_cancel_creates_no_official_session(ui):
    p,c=ui;p.evaluate('__dispatch.empty()')
    # Cancelling a maintenance draft must not create even an ACP session.
    open_preflight(p);p.locator('#dispatchCancel').tap()
    assert not requests(c)


@pytest.mark.parametrize('text',[
    '在 AGENTS.md 里加上这么一段：\n\n用户如此信任你，把重要的工作都交给了你。',
    '把这段写进 SKILL.md：保留必要的验收要求。',
    'AGENTS.md 追加下面的内容。',
    'append this paragraph to AGENTS.md',
])
def test_natural_maintenance_wording_blocks_before_any_request(ui,text):
    p,c=ui
    p.evaluate('(t)=>__dispatch.text(t)',text)
    before=state(p)
    send(p)
    p.wait_for_function('document.getElementById("dispatchBoard").open',timeout=1500)
    assert not requests(c),c
    p.locator('#dispatchCancel').tap()
    assert state(p)==before and not requests(c)


def test_maintenance_classifier_variants_and_plain_questions(ui):
    p,c=ui
    positive=[
        '给 AGENTS.md 加入这段规则','向 SKILL.md 添加说明','在 SKILL.md 中补充一段',
        '给 AGENTS.md 增加内容','SKILL.md 里写入下面内容','把这句话加到 AGENTS.md',
        'AGENTS.md 删掉这一段','reload antigravity-web','insert this into SKILL.md',
        '修改 SKILL.md','重启服务','systemctl restart antigravity-web',
    ]
    negative=['你好，解释一下惯性','AGENTS.md 是什么文件？','SKILL.md 和 AGENTS.md 有什么区别？','写完这张试卷','讲解一下加法']
    result=p.evaluate('({positive,negative})=>({positive:positive.map(t=>AGYDispatchBoard.maintenance(t)),negative:negative.map(t=>AGYDispatchBoard.maintenance(t))})',{'positive':positive,'negative':negative})
    assert all(result['positive']),list(zip(positive,result['positive']))
    assert not any(result['negative']),list(zip(negative,result['negative']))
    assert not requests(c)

