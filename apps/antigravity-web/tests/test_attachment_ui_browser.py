"""Full HTML touch tests, mocked requests, no running service or credentials."""
import json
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
    if not exe:pytest.skip('COMPOSER_CHROME not set')
    with sync_playwright() as pw:
        b=pw.chromium.launch(executable_path=exe,args=['--no-sandbox','--disable-dev-shm-usage'])
        yield b;b.close()

@pytest.fixture(params=['index.html','index_classic.html'])
def edition(request):return request.param

@pytest.fixture(params=[(1024,768),(768,1024),(390,844)])
def ui(browser,request,edition):
    hook='''  window.__parityTest={
      prime:()=>{session='s-test';useRelay={provider:'mock',model:'same-high',effort:'high'};
        RELAY.list=[{id:'mock',name:'mock',models:['same-high'],modelMeta:{'same-high':{reasoning_modes:['high']}}}];
        sel.innerHTML='<option value="relay:mock:same-high">same-high</option>';
        sel.value='relay:mock:same-high';$('effortSel').value='high';
        MODES=[{id:'default',name:'默认'},{id:'plan',name:'规划'},{id:'accept-edits',name:'允许编辑'}];
        CONFIG=[{id:'mode',current:'default'}];renderModeBadge();inp.value='草稿不应丢失';},
      state:()=>({mode:CHAT_MODE,council:NEXT_COUNCIL,exec:curMode(),model:sel.value,
        effort:$('effortSel').value,text:inp.value}),
      update:checkWebUpdate,show:showUpdateBanner,
      nativeConfig:()=>setConfig('mode','accept-edits'),send:send,
      showReceipt:()=>{inp.value='看附件';return send();},
      sendPlain:()=>{inp.value='有办法节省上下文吗？';return send();}
    };'''
    html,script_overrides=inject_edition_boot_hook(
        edition,hook,replace_boot=True,
        html_transform=lambda s:s.replace('content="__AGY_UI_BUILD__"','content="loaded-ui-test"',1),
    )
    context=browser.new_context(viewport={'width':request.param[0],'height':request.param[1]},has_touch=True,is_mobile=True)
    calls=[];errors=[];health={'ok':True,'bootId':'fake','needsReload':False,
        'uiVersions':{'studio':'loaded-ui-test','classic':'loaded-ui-test'}}
    def route(r):
        u=urlparse(r.request.url)
        if u.hostname!='parity-ui.invalid':r.abort();raise AssertionError('External request blocked')
        calls.append({'path':u.path,'method':r.request.method,'data':r.request.post_data_json if r.request.method=='POST' else None,'headers':r.request.headers})
        if u.path=='/':return r.fulfill(body=html,content_type='text/html')
        if u.path in script_overrides:return r.fulfill(body=script_overrides[u.path],content_type='application/javascript')
        if u.path.startswith('/static/'):
            fp=ROOT/u.path.lstrip('/')
            return r.fulfill(body=fp.read_bytes(),content_type='application/javascript' if fp.suffix=='.js' else 'text/css') if fp.is_file() else r.fulfill(status=404)
        if u.path=='/healthz':return r.fulfill(json=health)
        if u.path=='/api/config':
            value=r.request.post_data_json['value']
            return r.fulfill(json={'config':[{'id':'mode','current':value}]})
        if u.path=='/api/server/reload':return r.fulfill(status=202,json={'ok':True,'queued':True,'activeCount':3})
        if u.path=='/api/relay/prompt':
            attachments=health.get('attachments',[{'name':'old.pdf','history':True,'status':'visual','images':3,'pages':[1,2,3],'totalPages':3}])
            receipt='data: '+json.dumps({'attachments':attachments},ensure_ascii=False)+'\n\n' if attachments else ''
            return r.fulfill(content_type='text/event-stream',body=receipt+'data: {"x":"模拟回答"}\n\ndata: {"done":true}\n\n')
        return r.fulfill(json={})
    context.route('**/*',route)
    page=context.new_page();page.on('pageerror',lambda e:errors.append(str(e)))
    page.goto('https://parity-ui.invalid/')
    page.wait_for_function('!!window.__parityTest');page.evaluate('__parityTest.prime()')
    yield page,calls,health
    assert not errors,errors
    context.close()


def state(page):return page.evaluate('__parityTest.state()')
def config_calls(calls):return [x for x in calls if x['path']=='/api/config']


def test_native_mode_single_tap_never_changes(ui):
    page,calls,_=ui;before=state(page)
    page.locator('#modeBadge').tap()
    assert page.locator('#executionModePicker').evaluate('d=>d.open')
    assert state(page)==before and not config_calls(calls)
    page.locator('#executionModeSelect').select_option('accept-edits')
    page.locator('#executionModeCancel').tap()
    assert state(page)==before and not config_calls(calls)


def test_native_mode_apply_once_preserves_model_effort(ui):
    page,calls,_=ui;before=state(page)
    page.locator('#modeBadge').tap();page.locator('#executionModeSelect').select_option('plan')
    page.locator('#executionModeApply').tap()
    page.wait_for_function('__parityTest.state().exec==="plan"')
    after=state(page)
    assert len(config_calls(calls))==1
    assert after['exec']=='plan'
    assert all(before[k]==after[k] for k in ('model','effort','text','mode'))


def test_settings_native_mode_uses_same_confirmation(ui):
    page,calls,_=ui
    page.evaluate('__parityTest.nativeConfig()')
    assert page.locator('#executionModePicker').evaluate('d=>d.open')
    assert not config_calls(calls)
    page.keyboard.press('Escape')
    assert state(page)['exec']=='default'


def test_both_edition_chat_and_council_require_confirmation(ui):
    page,calls,_=ui;before=state(page)
    page.locator('#modeSwitch').tap()
    page.locator('input[name="next-chat-mode"][value="chat"]').locator('..').tap()
    page.locator('#modeCouncilDraft').locator('..').tap()
    assert state(page)==before
    page.locator('#modePickerCancel').tap()
    assert state(page)==before
    assert page.locator('#modeBar .mpill').count()==0
    page.locator('#modeSwitch').tap()
    assert not page.locator('#modeCouncilDraft').is_checked()
    for id in ('modePickerApply','modePickerCancel'):
        assert page.locator('#'+id).bounding_box()['height']>=44


def test_page_only_update_no_restart(ui):
    page,calls,health=ui
    health['uiVersions']={'studio':'new-ui','classic':'new-ui'}
    page.evaluate('__parityTest.update()')
    assert page.locator('#updRefreshBtn').is_visible()
    assert page.locator('#updReloadBtn').count()==0
    assert '刷新页面即可' in page.locator('#updateBanner').inner_text()
    assert not [c for c in calls if c['path']=='/api/server/reload']
    # Once page is current, even a different server boot's old UI mtime is irrelevant.
    health['uiVersions']={'studio':'loaded-ui-test','classic':'loaded-ui-test'}
    page.evaluate('__parityTest.update()')
    assert page.locator('#updateBanner').count()==0


def test_backend_reload_queues_without_force_dialog(ui):
    page,calls,health=ui;health['needsReload']=True
    page.evaluate('__parityTest.update()')
    assert page.locator('#updReloadBtn').is_visible()
    dialogs=[];page.on('dialog',lambda d:(dialogs.append(d.message),d.dismiss()))
    page.locator('#updReloadBtn').tap()
    page.wait_for_function('document.getElementById("updReloadBtn").textContent==="后台排队中"')
    reloads=[c for c in calls if c['path']=='/api/server/reload']
    assert len(reloads)==1 and reloads[0]['data']=={}
    assert not dialogs


def test_plain_text_without_attachment_event_has_no_receipt(ui):
    page,calls,health=ui
    health['attachments']=[]
    page.evaluate('__parityTest.sendPlain()')
    page.wait_for_function("document.body.innerText.includes('模拟回答')")
    prompts=[call for call in calls if call['path']=='/api/relay/prompt']
    assert len(prompts)==1
    assert prompts[0]['data']['text']=='有办法节省上下文吗？'
    assert not prompts[0]['data'].get('files')
    assert page.locator('.attachment-receipt').count()==0
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth+1')


def test_receipt_visible_for_historical_pdf_and_no_overflow(ui):
    page,calls,_=ui
    page.evaluate('__parityTest.showReceipt()')
    page.wait_for_selector('.attachment-receipt')
    page.locator('.attachment-receipt summary').tap()
    receipt=page.locator('.attachment-receipt').inner_text()
    assert '历史 · old.pdf' in receipt and '图像页 1,2,3/3' in receipt
    assert '不代表模型已理解' in receipt
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth+1')
