"""Real host touch tests with all network intercepted. No accounts/models contacted."""
import base64
import copy
import os
from pathlib import Path
import time
from urllib.parse import urlparse
import pytest
from playwright.sync_api import sync_playwright
from _frontend_helpers import inject_edition_boot_hook, resolve_chrome_executable
ROOT=Path(__file__).resolve().parents[1]

@pytest.fixture(scope='module')
def browser():
    exe=resolve_chrome_executable()
    if not exe:pytest.skip('COMPOSER_CHROME required')
    with sync_playwright() as p:
        b=p.chromium.launch(executable_path=exe,args=['--no-sandbox','--disable-dev-shm-usage'])
        yield b;b.close()

@pytest.fixture(params=['index.html','index_classic.html'])
def edition(request):return request.param

@pytest.fixture(params=[(1024,768),(768,1024),(390,844)])
def ui(request,edition,browser):
    html,script_overrides=inject_edition_boot_hook(edition,"  window.__quotaReady=true;",replace_boot=True)
    font=Path('/srv/antigravity-workspace/model-dispatch-20261201/screenshot-font.woff2')
    if os.environ.get('QUOTA_SCREENSHOTS') and font.is_file():
        html=html.replace('</head>','<style>@font-face{font-family:EvidenceCJK;src:url(data:font/woff2;base64,'+base64.b64encode(font.read_bytes()).decode()+')}#accountQuotaDialog{font-family:EvidenceCJK,system-ui!important}</style></head>')
    ctx=browser.new_context(viewport={'width':request.param[0],'height':request.param[1]},has_touch=True,is_mobile=True)
    ctx.add_init_script("localStorage.setItem('atok','test-only');localStorage.setItem('agy_last_sid','unchanged-parent');localStorage.setItem('agy_chat_mode','plan');")
    now=int(time.time());rows=[]
    for i,pct in enumerate([98,64,19,0,None,87],1):
        qs=[{'group':g,'window':w,'pct':p,'resetAt':'2026-12-10T05:20:00Z'} for g in ['Gemini Models','Claude and GPT models'] for w,p in [('5h',pct),('weekly',40 if g=='Gemini Models' else 100)]] if pct is not None else []
        rows.append({'id':f'slot-{i}','name':f'账号 {i} · '+('美国' if i<3 else '日本'),
                     'email':f'test{i}@example.com','active':i==1,'loggedIn':i!=5,'status':'ready' if i!=5 else 'logged_out',
                     'fetchedAt':now if qs else 0,'stale':False,'error':'','quotas':qs,'retryAfter':180,'lockedCountryLabel':'美国' if i<3 else '日本'})
    state={'ok':True,'slots':rows,'refreshing':False,'cooldownSec':180};calls=[];errors=[];posts=[]
    def route(r):
        u=urlparse(r.request.url);assert u.hostname=='quota.invalid'
        path=u.path;calls.append((path,r.request.method))
        if path=='/':return r.fulfill(content_type='text/html',body=html)
        if path in script_overrides:return r.fulfill(body=script_overrides[path],content_type='application/javascript')
        if path.startswith('/static/'):
            p=ROOT/path.lstrip('/')
            return r.fulfill(body=p.read_bytes(),content_type='application/javascript' if p.suffix=='.js' else 'text/css') if p.is_file() else r.fulfill(status=404)
        if path=='/api/quota/accounts':return r.fulfill(json=state)
        if path=='/api/quota/accounts/refresh':
            posts.append(r.request.post_data_json)
            return r.fulfill(status=202,json=state)
        return r.fulfill(json={})
    ctx.route('**/*',route);page=ctx.new_page();page.on('pageerror',lambda e:errors.append(str(e)))
    page.goto('https://quota.invalid/');page.wait_for_function('window.__quotaReady')
    yield page,calls,state,posts,edition,request.param
    assert not errors,errors
    ctx.close()

def open_board(p):
    # The actual sidebar button is reachable through the existing mobile menu.
    button=p.locator('#accountQuotaBtn')
    if p.locator('#side').evaluate("s=>s.classList.contains('hide')"):
        p.locator('#menuBtn').tap()
    button.tap();p.wait_for_function('document.querySelectorAll("#aqGrid .aq-card").length===6')


def test_rings_zero_unknown_and_no_model_calls(ui):
    p,c,d,posts,edition,size=ui;open_board(p)
    assert '98%' in p.locator('[data-slot="slot-1"] .aq-rings').inner_text()
    assert '0%' in p.locator('[data-slot="slot-4"] .aq-rings').inner_text()
    assert '—' in p.locator('[data-slot="slot-5"] .aq-rings').inner_text()
    assert p.locator('[data-slot="slot-5"] button').is_disabled()
    assert p.locator('#aqGrid svg').count()==12
    assert not posts
    assert not [x for x in c if x[1]=='POST']
    assert p.evaluate("localStorage.getItem('agy_last_sid')")=='unchanged-parent'
    assert p.evaluate("localStorage.getItem('agy_chat_mode')")=='plan'
    assert p.evaluate('document.querySelector("#accountQuotaDialog").scrollWidth<=document.querySelector("#accountQuotaDialog").clientWidth+1')
    assert p.locator('#aqRefresh').bounding_box()['height']>=44
    folder=os.environ.get('QUOTA_SCREENSHOTS')
    if folder:
        Path(folder).mkdir(parents=True,exist_ok=True)
        p.screenshot(path=str(Path(folder)/(edition+'-'+str(size[0])+'.png')))


def test_group_switch_and_explicit_per_account_refresh(ui):
    p,c,d,posts,_,_=ui;open_board(p)
    p.locator('#aqGroup').select_option('Claude and GPT models')
    assert '100%' in p.locator('[data-slot="slot-1"] .aq-rings').inner_text()
    p.locator('[data-slot="slot-2"] button').tap()
    p.wait_for_function('document.querySelector("#aqMessage").textContent.includes("3分钟")')
    assert posts==[{'slot':'slot-2'}]
    assert not [x for x in c if x[0] in ('/api/prompt','/api/relay/prompt','/api/account/switch','/api/model')]


def test_failed_snapshot_marked_stale_not_zero(ui):
    p,c,d,posts,_,_=ui
    d['slots'][1].update(status='error',stale=True,error='代理暂不可用')
    d['slots'][0]['name']='<img src=x onerror=alert(1)>'
    open_board(p)
    assert '64%' in p.locator('[data-slot="slot-2"] .aq-rings').inner_text()
    assert '旧快照' in p.locator('[data-slot="slot-2"]').inner_text()
    assert '代理暂不可用' in p.locator('[data-slot="slot-2"]').inner_text()
    assert p.locator('#aqGrid img').count()==0


def test_open_auto_refreshes_only_when_eligible_and_close_stops_poll(ui):
    p,c,d,posts,_,_=ui
    d['slots'][0].update(fetchedAt=0,retryAfter=0,quotas=[],status='unknown')
    d['refreshing']=False;open_board(p)
    p.wait_for_timeout(100);assert posts==[{}]
    p.locator('#aqClose').tap();before=len([x for x in c if x[0]=='/api/quota/accounts'])
    p.wait_for_timeout(1700)
    assert len([x for x in c if x[0]=='/api/quota/accounts'])==before
    assert not p.locator('#accountQuotaDialog').evaluate('d=>d.open')


def test_escape_keeps_draft_and_model(ui):
    p,c,d,posts,_,_=ui
    p.locator('#inp').fill('保留这份草稿')
    model=p.locator('#model').input_value();open_board(p);p.keyboard.press('Escape')
    assert not p.locator('#accountQuotaDialog').evaluate('d=>d.open')
    assert p.locator('#inp').input_value()=='保留这份草稿' and p.locator('#model').input_value()==model
