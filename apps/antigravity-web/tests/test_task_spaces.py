"""No network/model calls; fake sessions plus temporary files only."""
import copy
import json
from pathlib import Path
import uuid
from unittest.mock import Mock, patch

import pytest
import task_spaces as T
import server as S


@pytest.fixture
def env(tmp_path):
    sessions={'parent':{'messages':[{'role':'user','text':'SECRET PLAN DO NOT SEND'}], 'acpSessionId':'native', 'lastModel':'official-high','preferredModel':'official-high'}}
    active=set()
    store=T.TaskSpaces(tmp_path/'spaces',lambda sid:copy.deepcopy(sessions.get(sid,{})),
       lambda sid,d:sessions.__setitem__(sid,copy.deepcopy(d)),
       lambda pid:{'id':'p','models':['m']} if pid=='p' else None,
       lambda sid:sid in active, lambda fp:str(fp).startswith(str(tmp_path)))
    payload={'parent':'parent','provider':'p','model':'m','effort':'high','task':'keep original complete task',
             'constraints':'No automatic restart; never reduce model; condition at end.',
             'targets':[],'files':[],'requestKey':str(uuid.uuid4())}
    return store,sessions,active,payload,tmp_path


def test_parent_unchanged_and_no_secret_history(env):
    store,sessions,active,p,_=env
    original=copy.deepcopy(sessions['parent'])
    child=store.create(p)
    assert sessions['parent']==original
    assert child['session']!='parent' and child['route']['effort']=='high'
    prompt=sessions[child['session']]['messages'][0]['text']
    assert 'SECRET PLAN' not in prompt
    assert p['constraints'] in prompt and p['task'] in prompt
    assert child['status']=='created' and not child['active']
    assert store.list('other')==[] and len(store.list('parent'))==1
    assert store.root.stat().st_mode & 0o777==0o700
    assert (store.path(child['id'])/'space.json').stat().st_mode & 0o777==0o600


def test_idempotence_no_duplicate_session(env):
    store,sessions,_,p,_=env
    a=store.create(p); b=store.create(p)
    assert a['id']==b['id'] and len(sessions)==2
    p['task']='different'
    with pytest.raises(T.SpaceError,match='内容已变化'):store.create(p)


@pytest.mark.parametrize('override',[{'provider':''},{'provider':'official'},{'model':'missing'},{'effort':'unlimited'}, {'task':''}, {'parent':'../../x'}, {'requestKey':'x'}])
def test_bad_routes_never_auto_replaced(env,override):
    store,sessions,_,p,_=env;p.update(override)
    with pytest.raises(T.SpaceError):store.create(p)
    assert len(sessions)==1


def test_busy_parent_no_create(env):
    store,sessions,active,p,_=env;active.add('parent')
    with pytest.raises(T.SpaceError,match='仍在运行'):store.create(p)
    assert len(sessions)==1


def test_new_parent_null_and_full_large_handoff(env):
    store,sessions,_,p,_=env;p['parent']=None;p['task']='t'*180000+'END-CONDITION'
    s=store.create(p)
    assert s['parent'] is None
    assert 'END-CONDITION' in sessions[s['session']]['messages'][0]['text']
    p['task']='t'*600000;p['requestKey']=str(uuid.uuid4())
    with pytest.raises(T.SpaceError,match='未截断'):store.create(p)


def test_apply_then_rollback_preserves_parent(env):
    store,sessions,_,p,tmp=env
    original=tmp/'SKILL.md';original.write_text('old'); original.chmod(0o640)
    p['targets']=[str(original)]
    parent=copy.deepcopy(sessions['parent']);s=store.create(p)
    staged=Path(s['targets'][0]['staged']);staged.write_text('new')
    assert original.read_text()=='old'
    assert store.change(s['id'])['applyState']=='applied'
    assert original.read_text()=='new' and original.stat().st_mode & 0o777==0o640
    assert store.change(s['id'])['applyState']=='applied'
    assert store.change(s['id'],rollback=True)['applyState']=='rolled-back'
    assert original.read_text()=='old' and sessions['parent']==parent


def test_apply_checks_all_targets_before_writing(env):
    store,_,_,p,tmp=env
    a,b=tmp/'a.py',tmp/'b.py';a.write_text('a');b.write_text('b')
    p['targets']=[str(a),str(b)];s=store.create(p)
    for t in s['targets']:Path(t['staged']).write_text('new')
    b.write_text('other task')
    with pytest.raises(T.SpaceError,match='其他任务'):store.change(s['id'])
    assert a.read_text()=='a' and b.read_text()=='other task'


def test_rollback_refuses_later_work(env):
    store,_,_,p,tmp=env;a=tmp/'a';a.write_text('old');p['targets']=[str(a)]
    s=store.create(p);Path(s['targets'][0]['staged']).write_text('new');store.change(s['id'])
    a.write_text('later work')
    with pytest.raises(T.SpaceError):store.change(s['id'],rollback=True)
    assert a.read_text()=='later work'


def test_new_file_only_removed_when_unchanged(env):
    store,_,_,p,tmp=env;a=tmp/'new.py';p['targets']=[str(a)]
    s=store.create(p);Path(s['targets'][0]['staged']).write_text('created')
    store.change(s['id']);assert a.read_text()=='created'
    store.change(s['id'],rollback=True);assert not a.exists()


def test_missing_staged_not_delete_permission(env):
    store,_,_,p,tmp=env;a=tmp/'a';a.write_text('important');p['targets']=[str(a)]
    s=store.create(p);Path(s['targets'][0]['staged']).unlink()
    with pytest.raises(T.SpaceError,match='副本缺失'):store.change(s['id'])
    assert a.read_text()=='important'


def test_symlink_refused_before_create_and_apply(env):
    store,_,_,p,tmp=env;a=tmp/'a';a.write_text('important');link=tmp/'link';link.symlink_to(a);p['targets']=[str(link)]
    with pytest.raises(T.SpaceError,match='软链'):store.create(p)
    p['targets']=[str(a)];s=store.create(p);staged=Path(s['targets'][0]['staged']);staged.unlink();staged.symlink_to(a)
    with pytest.raises(T.SpaceError):store.change(s['id'])
    assert a.read_text()=='important'


def test_busy_child_blocks_apply(env):
    store,_,active,p,tmp=env;a=tmp/'a';a.write_text('old');p['targets']=[str(a)];s=store.create(p)
    active.add(s['session'])
    with pytest.raises(T.SpaceError,match='仍在运行'):store.change(s['id'])


def test_results_full_not_auto_inserted(env):
    store,sessions,active,p,_=env;s=store.create(p)
    text='report '*20000+'LAST-CONDITION'
    sessions[s['session']]['messages'].append({'role':'assistant','text':text,'ts':9999999999})
    assert store.get(s['id'])['result']==text
    assert store.get(s['id'])['status']=='reported'
    assert len(sessions['parent']['messages'])==1
    active.add(s['session']);assert store.get(s['id'])['status']=='running'


def test_one_failure_compensates_earlier_file(env):
    store,_,_,p,tmp=env;a,b=tmp/'a',tmp/'b';a.write_text('a');b.write_text('b');p['targets']=[str(a),str(b)]
    s=store.create(p)
    for t in s['targets']:Path(t['staged']).write_text('new')
    real=store.write
    def fail(path,raw,mode=0o600):
        if Path(path)==b:raise OSError('test disk failure')
        return real(path,raw,mode)
    with patch.object(store,'write',side_effect=fail):
        with pytest.raises(T.SpaceError,match='未成功'):store.change(s['id'])
    assert a.read_text()=='a' and b.read_text()=='b'
    assert store.get(s['id'])['applyState']=='not-applied'


def handler(body):
    h=object.__new__(S.Handler);h._body=Mock(return_value=body);h._json=Mock(side_effect=lambda status,data:(status,data));return h


def test_official_prompt_rejects_child_before_any_acp():
    h=handler({'session':'child','text':'continue'})
    with patch.object(S,'trans_load_meta',return_value={'taskSpaceId':'ts_x'}),patch.object(S, 'ACP') as acp:
        assert h._prompt()[0]==409
        assert not acp.mock_calls


def test_child_relay_pin_rejects_different_model_without_saving():
    h=handler({'session':'child','provider':'p','model':'changed','effort':'high'})
    with patch.object(S,'trans_load_meta',return_value={'taskSpaceId':'ts_x'}), \
         patch.object(S.TASK_SPACES,'route_for_session',return_value={'provider':'p','model':'m','effort':'high'}), \
         patch.object(S,'_save_session_model_meta') as save:
        assert h._relay_prompt()[0]==409;save.assert_not_called()


def test_authenticated_routes_and_create_no_acp(env):
    store,_,_,p,_=env
    h=handler(p);h.path='/api/task-spaces/create';h._auth=Mock(return_value=True)
    with patch.object(S,'TASK_SPACES',store),patch.object(S.ACP,'new_session') as new:
        assert h._do_POST_impl()[0]==200;new.assert_not_called()
    h._auth=Mock(return_value=False);h._drain_body=Mock()
    assert h._do_POST_impl()[0]==401


def test_bridge_cannot_bind_child_to_official():
    with patch.object(S,'trans_load',return_value={'taskSpaceId':'ts_x'}),patch.object(S.ACP,'ensure_session') as ensure:
        with pytest.raises(RuntimeError,match='禁止绑定'):S._ensure_or_bridge_acp_session('child')
        ensure.assert_not_called()


def test_full_relay_turn_uses_child_cwd_route_and_no_parent_history(env,monkeypatch):
    store,sessions,_,payload,tmp=env
    child=store.create(payload);sid=child['session']
    parent=copy.deepcopy(sessions['parent']);events=[];calls=[];summary_routes=[]
    monkeypatch.setattr(S,'TASK_SPACES',store)
    monkeypatch.setattr(S,'trans_load_meta',lambda x:copy.deepcopy(sessions.get(x,{})))
    monkeypatch.setattr(S,'trans_messages_for_ui',lambda x:copy.deepcopy(sessions[x]['messages']))
    monkeypatch.setattr(S,'trans_load',lambda x:copy.deepcopy(sessions.get(x,{})))
    monkeypatch.setattr(S,'_save_session_model_meta',Mock())
    monkeypatch.setattr(S,'_save_session_ctx_meta',Mock(return_value={}))
    monkeypatch.setattr(S,'_session_cwd',lambda x:sessions[x]['cwd'])
    monkeypatch.setattr(S,'CHECKPOINTS',Mock(begin=Mock(return_value=None)))
    monkeypatch.setattr(S,'load_settings',lambda:{'highRiskConfirm':True,'privacyShield':True})
    monkeypatch.setattr(S.providers_mod,'get_provider',lambda x:{'id':'p','models':['m'],'trust':'trusted','api':'chat'})
    monkeypatch.setattr(S.providers_mod,'append_msg',Mock())
    monkeypatch.setattr(S.providers_mod,'note_provider_result',Mock())
    def save(s,role,text,*args,**kw):
        sessions[s]['messages'].append({'role':role,'text':text})
    monkeypatch.setattr(S,'trans_add',save)
    def build(s,raw,**kw):
        summary_routes.append(kw['route']);return '',raw,False
    monkeypatch.setattr(S.compress_mod,'build',build)
    monkeypatch.setattr(S.agent_tools,'system_prompt',lambda **kw:'normal policy')
    monkeypatch.setattr(S.agent_tools,'get_tools_for_profile',lambda *a,**kw:[])
    staged=Path(child['workspace'])/'result.txt'
    def run(pr,model,msgs,on_text,on_think,on_tool,**kw):
        calls.append((model,msgs,kw))
        assert S.agent_tools.get_workdir()==child['workspace']
        assert callable(S.agent_tools.get_stoptest())
        assert kw['effort']=='high' and kw['no_tools'] is False
        assert not kw['should_stop']()
        assert 'SECRET PLAN' not in str(msgs)
        assert payload['constraints'] in str(msgs)
        staged.write_text('fake runner local artifact')
        on_text('Child-only result. No parent mutation.')
        return {'in':100,'out':20}
    monkeypatch.setattr(S.providers_mod,'agent_run',run)
    h=handler({'session':sid,'provider':'p','model':'m','effort':'high','text':'start','mode':'agent'})
    h._sse_head=Mock();h._ev=events.append;h._end=Mock();h._sse_ping=Mock()
    with patch.object(S,'ACP') as acp:
        h._relay_prompt()
        assert not acp.mock_calls
    assert len(calls)==1
    assert summary_routes==[{'kind':'relay','provider':'p','model':'m','effort':'high'}]
    assert staged.read_text()=='fake runner local artifact'
    assert sessions['parent']==parent
    assert store.get(child['id'])['result']=='Child-only result. No parent mutation.'
    assert any(e.get('done') for e in events)
    assert not any(e.get('error') for e in events)
