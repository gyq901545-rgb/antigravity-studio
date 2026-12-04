"""Offline parity tests: temp files/state, no network, ACP and relay intercepted before send."""
import copy
import inspect
import os
from pathlib import Path
from types import SimpleNamespace
import threading
from unittest.mock import Mock

import fitz
from PIL import Image
import pytest
import attachment_pipeline as A
import server as S


@pytest.fixture
def files(tmp_path, monkeypatch):
    monkeypatch.setenv('AGWEB_STAGING_ROOT', str(tmp_path/'cache'))
    def image(name):
        path=tmp_path/name;Image.new('RGB',(160,100),'red').save(path)
        return {'name':name,'path':str(path),'url':'/uploads/'+name,'mime':'image/png'}
    return tmp_path,image


def build(files, history=(), current=(), query='继续', vision=True, chat=True):
    path,_=files
    return A.assemble(history,current,query,upload_dir=str(path),
        allowed=lambda p: Path(p).is_file() and Path(p).resolve().is_relative_to(path),
        vision=vision,chat_only=chat)


@pytest.mark.parametrize('chat',[True,False])
def test_six_images_not_silently_capped(files,chat):
    _,image=files
    batch=[image('p%d.png'%i) for i in range(6)]
    out=build(files,current=batch,chat=chat)
    assert len(out['images'])==6
    assert len(out['user_files'])==6
    old=build(files,history=[{'role':'user','files':batch}]+[{'role':'assistant','text':'ok'}]*12,query='请查看刚才的图片',chat=chat)
    assert len(old['images'])==6
    acp=[p['data'] for p in A.acp_blocks(old) if p['type']=='image']
    relay=[p['image_url']['url'].split(',',1)[1] for p in A.relay_content('hi',old) if p['type']=='image_url']
    assert acp==relay


@pytest.mark.parametrize('query',[
    '有办法节省上下文吗？', '好的', '谢谢', '不要继续发图片',
    '我们继续讨论如何节省上下文', 'continue discussing context savings', '',
])
def test_plain_text_keeps_index_without_reassembling_history(files,query):
    path,image=files
    batch=[image('saved%d.png'%i) for i in range(7)]
    doc=path/'saved.txt';doc.write_text('HISTORICAL_BODY_MUST_NOT_REPLAY',encoding='utf-8')
    batch.append({'path':str(doc),'name':doc.name,'mime':'text/plain'})
    history=[{'role':'user','text':'原始附件','files':batch}]
    before=copy.deepcopy(history)
    out=build(files,history=history,query=query)
    assert not out['images'] and not out['reports'] and not out['user_files']
    notes='\n'.join(out['notes'])
    assert '仅索引，非正文' in notes
    assert '还有8份历史附件' in notes
    assert sum(item['name'] in notes for item in batch) <= 3
    assert str(path) not in notes
    assert 'HISTORICAL_BODY_MUST_NOT_REPLAY' not in A.prompt_text(query,out)
    assert A.acp_blocks(out)==[]
    assert isinstance(A.relay_content(A.prompt_text(query,out),out),str)
    assert A.image_budget(out)==0
    assert history==before


@pytest.mark.parametrize('query',[
    '继续', '请继续', '继续吧！', '接着', '请接着一下。',
    'continue', 'Please continue.', 'go on!',
])
def test_bare_continuation_does_not_replay_latest_batch(files,query):
    _,image=files
    first=image('earliest.png');batch=[image('latest%d.png'%i) for i in range(6)]
    history=[{'role':'user','files':[first]},{'role':'user','files':batch}]
    out=build(files,history=history,query=query)
    assert not out['images'] and not out['reports']
    assert '还有7份历史附件' in '\n'.join(out['notes'])


def test_plain_turns_do_not_accumulate_and_files_remain_recoverable(files):
    _,image=files
    batch=[image('original%d.png'%i) for i in range(7)]
    history=[{'role':'user','files':batch}]
    for query in ['有办法节省上下文吗？','好的','谢谢']:
        out=build(files,history=history,query=query)
        assert out['images']==out['reports']==out['user_files']==[]
        history.extend([{'role':'user','text':query,'files':out['user_files']},
                        {'role':'assistant','text':'普通回答'}])
    assert len(A.history_files(history,str(files[0]),lambda p:True))==1
    continued=build(files,history=history,query='继续查看之前的图片')
    assert len(continued['images'])==7
    named=build(files,history=history,query='请重新看original0.png')
    assert [im['label'] for im in named['images']]==['original0.png']
    # Continuation with a new upload must not silently add the old batch.
    current=build(files,history=history,current=[image('new.png')],query='继续')
    assert [im['label'] for im in current['images']]==['new.png']


def test_old_named_image_survives_latest_batch(files):
    _,image=files;old=image('first.png');new=image('last.png')
    out=build(files,history=[{'role':'user','files':[old]},{'role':'user','files':[new]}],query='请重新看first.png')
    assert [p['label'] for p in out['images']]==['first.png']
    assert 'last.png' in '\n'.join(out['notes'])


def test_compare_current_and_previous_batch(files):
    _,image=files
    out=build(files,history=[{'role':'user','files':[image('old.png')]}],current=[image('new.png')],query='和上一张对比')
    assert [p['label'] for p in out['images']]==['new.png','old.png']


def test_history_assistant_files_never_imported(files):
    _,image=files
    out=build(files,history=[{'role':'assistant','files':[image('not-user.png')]}])
    assert not out['images'] and not out['reports']


@pytest.mark.parametrize('count,query,expected',[(3,'看看这个',[1,2,3]),(15,'第14页',[14]),(15,'第10至15页',list(range(10,16))),(15,'继续',list(range(1,13))),(3,'第三页',[3])])
def test_scanned_pdf_rendered_and_coverage_honest(files,count,query,expected):
    path,image=files;im=image('scan.png');pdf=path/'scan.pdf'
    with fitz.open() as doc:
        for _ in range(count):
            page=doc.new_page(width=300,height=400)
            page.insert_image(fitz.Rect(0,0,300,400),filename=im['path'])
        doc.save(pdf)
    item={'path':str(pdf),'name':'scan.pdf','mime':'application/pdf'}
    out=build(files,current=[item],query=query)
    assert out['reports'][0]['pages']==expected
    assert out['reports'][0]['images']==len(expected)
    assert len(out['images'])==len(expected)
    notes='\n'.join(out['notes'])
    assert '当前为纯聊天模式(无本地工具权限)' not in notes
    assert '模型未看到该文件正文' not in notes
    assert str(pdf) not in notes
    assert A.image_budget(out)>0


def test_document_cross_turn_restores_body(files):
    path,_=files
    text=path/'rules.txt';text.write_text('UNIQUE_CONDITION_789 仅在确认后允许执行',encoding='utf-8')
    item={'path':str(text),'name':'rules.txt','mime':'text/plain'}
    for current,history in [([item],[]),([],[{'role':'user','text':'原先官方上传','files':[item]}])]:
        out=build(files,current=current,history=history,query='请读取rules.txt')
        assert 'UNIQUE_CONDITION_789' in A.prompt_text('继续',out)
        assert str(text) not in A.prompt_text('继续',out)


@pytest.mark.parametrize('ext',['docx','xlsx','pptx'])
def test_office_text_same_in_both_protocols(files,ext):
    path,_=files;fp=path/('example.'+ext)
    marker='ATTACHMENT_BODY_369'
    if ext=='docx':
        import docx
        obj=docx.Document();obj.add_paragraph(marker);obj.save(fp)
    elif ext=='xlsx':
        import openpyxl
        obj=openpyxl.Workbook();obj.active['A1']=marker;obj.save(fp);obj.close()
    else:
        from pptx import Presentation
        from pptx.util import Inches
        obj=Presentation();slide=obj.slides.add_slide(obj.slide_layouts[6]);slide.shapes.add_textbox(Inches(1),Inches(1),Inches(5),Inches(2)).text=marker;obj.save(fp)
    out=build(files,current=[{'path':str(fp),'name':fp.name}])
    text=A.prompt_text('读文件',out)
    assert marker in text
    assert out['reports'][0]['status']=='text'
    assert A.relay_content(text,out)==text


def test_missing_and_denied_are_visible_not_read(files):
    path,_=files
    secret=path/'denied.txt';secret.write_text('DO_NOT_READ_THIS')
    out=A.assemble([], [{'path':str(secret),'name':'denied.txt'},{'path':str(path/'missing.pdf'),'name':'missing.pdf'}],
        '继续',upload_dir=str(path),allowed=lambda p:False,vision=True,chat_only=True)
    assert len(out['reports'])==2
    assert all(r.get('reason')=='missing_or_denied' for r in out['reports'])
    assert 'DO_NOT_READ_THIS' not in str(out)
    assert not out['images']


def test_vision_disabled_is_explicit_and_no_stealth_model_switch(files):
    _,image=files;out=build(files,current=[image('p.png')],vision=False)
    assert not out['images']
    assert out['reports'][0]['reason']=='vision_disabled'


def test_upload_url_only_and_history_dedup(files):
    _,image=files;item=image('url.png');item.pop('path')
    out=build(files,current=[item],history=[{'role':'user','files':[item]}],query='之前的同一张')
    assert len(out['images'])==1 and len(out['user_files'])==1


def test_base64_not_counted_as_text(files):
    _,image=files;out=build(files,current=[image('small.png')])
    content=A.relay_content('caption',out)
    counted=A.counting_messages([{'role':'user','content':content}])
    assert 'base64' not in str(counted)
    assert 'caption' in str(counted)
    assert A.image_budget(out)>=1024


class Captured(Exception):pass


@pytest.mark.parametrize('chat_mode',['chat','agent','plan'])
@pytest.mark.parametrize('query,has_current,expected',[
    ('和之前的图片对比',True,6),
    ('有办法节省上下文吗？',False,0),
    ('继续',False,0),
    ('请查看刚才的图片',False,5),
    ('请重新看historic0.png',False,1),
])
def test_actual_handlers_share_current_and_historical_payload(files,monkeypatch,chat_mode,query,has_current,expected):
    path,image=files
    batch=[image('historic%d.png'%i) for i in range(5)]
    history=[{'role':'user','text':'先前用官方上传','files':batch}]+[{'role':'assistant','text':'ok'}]*10
    current=[image('current.png')] if has_current else []
    body={'session':'same-visible-session','text':query,'files':current,'mode':chat_mode,'model':'same-high','effort':'high','provider':'fake'}
    monkeypatch.setattr(S,'UPLOAD_DIR',str(path))
    monkeypatch.setattr(S,'trans_messages_for_ui',lambda sid:copy.deepcopy(history))
    monkeypatch.setattr(S,'trans_load',lambda sid:{})
    monkeypatch.setattr(S,'trans_add',Mock())
    monkeypatch.setattr(S,'_session_cwd',lambda sid:str(path))
    monkeypatch.setattr(S,'_save_session_model_meta',Mock())
    monkeypatch.setattr(S,'_ensure_or_bridge_acp_session',lambda *a,**k:('official-new-slot',False))
    monkeypatch.setattr(S,'_build_relay_sync_prefix',lambda *a,**k:('',0))
    monkeypatch.setattr(S,'_build_interrupted_recovery_prefix',lambda *a:('',0))
    monkeypatch.setattr(S,'ACP',SimpleNamespace(modes={},set_model=Mock(),set_mode=Mock()))
    monkeypatch.setattr(S,'CHECKPOINTS',SimpleNamespace(begin=lambda *a,**k:None))
    monkeypatch.setattr(S,'rtctl',SimpleNamespace(wait_session_stopped_idle=lambda *a,**k:True,
        try_register_exclusive=lambda *a:(threading.Event(),''),unregister=Mock()))
    monkeypatch.setattr(S.providers_mod,'get_provider',lambda *a:{'id':'fake','models':['same-high'],'vision':True})
    monkeypatch.setattr(S.providers_mod,'append_msg',Mock())
    monkeypatch.setattr(S.agent_tools,'system_prompt',lambda **k:'system')
    monkeypatch.setattr(S.agent_tools,'get_tools_for_profile',lambda *a,**k:[])
    monkeypatch.setattr(S.compress_mod,'build',lambda sid,raw,**k:('',raw[-2:],0))
    h=S.Handler.__new__(S.Handler);h._body=lambda:copy.deepcopy(body)
    h._json=lambda code,obj:pytest.fail(str((code,obj)))
    captured=[]
    def intercept():
        loc=inspect.currentframe().f_back.f_locals
        captured.append({k:copy.deepcopy(loc[k]) for k in ('attachment_turn','blocks','msgs') if k in loc})
        raise Captured()
    h._sse_head=intercept
    with pytest.raises(Captured):h._prompt()
    with pytest.raises(Captured):h._relay_prompt()
    official,relay=captured
    assert official['attachment_turn']==relay['attachment_turn']
    assert len(official['attachment_turn']['images'])==expected
    if expected==0:
        assert official['attachment_turn']['reports']==[]
    images1=[p['data'] for p in official['blocks'] if p['type']=='image']
    content=relay['msgs'][-1]['content']
    images2=[p['image_url']['url'].split(',',1)[1] for p in content if p['type']=='image_url'] if isinstance(content,list) else []
    assert images1==images2
    assert all(call.args[2]==body['text'] for call in S.trans_add.call_args_list)
    assert body['model']=='same-high' and body['effort']=='high'


def test_ui_fingerprints_and_refresh_do_not_require_backend_restart():
    html='<meta name="agy-ui-build" content="__AGY_UI_BUILD__">'
    assert S._ui_version('studio') in S._inject_asset_hashes(html)
    assert S._ui_version('classic') in S._inject_asset_hashes(html,'classic')
    assert S._ui_version('classic') != S._ui_version('studio')
