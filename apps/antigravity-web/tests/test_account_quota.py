"""Multi-account quota regression: fake CLI/slots/temp state only."""
import ast
import copy
import json
from pathlib import Path
from types import SimpleNamespace
import threading
import time
from urllib.parse import urlparse, parse_qs
import pytest
import quota_dashboard as Q

ROOT=Path(__file__).resolve().parents[1]


def raw(pct=.42):
    return json.dumps({'status':'SUCCESS','num_turns':0,'usage':{'total_tokens':0},
        'command':{'name':'usage','data':{'groups':[{'name':'Gemini Models','buckets':[
            {'window':'5h','name':'Five Hour','remaining_fraction':pct,'reset_time':'future'},
            {'window':'weekly','remaining_fraction':1,'reset_time':'1970-01-01T00:00:00Z'}]}]}}})


def slots():
    return [{'id':f'slot-{i}','name':f'账号 {i}','loggedIn':True,'active':i==1,
             'email':f'account{i}@example.invalid','regionLabel':'test','lockedCountryLabel':'测试',
             '_slot':{'appDataDir':f'slot{i}','lockedCountry':'JP','region':'jp'}} for i in (1,2,3)]


def test_parse_zero_is_known_and_epoch_reset_is_unknown():
    d=Q.parse_usage(raw(0))
    assert d['quotas'][0]['pct']==0
    assert d['quotas'][1]['resetAt']==''


@pytest.mark.parametrize('value',[None,True,-1,2,'50',float('nan'),float('inf')])
def test_invalid_fraction_not_fake_zero(value):
    d=Q.parse_usage(raw(value))
    assert len(d['quotas'])==1
    assert d['quotas'][0]['window']=='weekly'


@pytest.mark.parametrize('changes',[{'status':'ERROR'},{'command':{'name':'prompt'}},
                                     {'num_turns':1},{'usage':{'total_tokens':100}}])
def test_never_accept_generation_or_error_as_quota(changes):
    d=json.loads(raw());d.update(changes)
    with pytest.raises(ValueError):Q.parse_usage(json.dumps(d))


def manager(tmp_path,query=None,now=None,rows=None):
    rows=rows if rows is not None else slots()
    now=now if now is not None else [10000]
    calls=[]
    def ask(row):
        calls.append(row['id'])
        return query(row) if query else {'ok':True,'quotas':[{'group':'Gemini','window':'5h','pct':int(row['id'][-1])*10}], 'fetchedAt':now[0]}
    return Q.QuotaDashboard(tmp_path,lambda:copy.deepcopy(rows),ask,clock=lambda:now[0]),calls,rows,now


def wait(m):
    if m.worker:m.worker.join(3)
    assert not m.busy()


def test_snapshot_never_queries_and_has_no_internal_config(tmp_path):
    m,c,_,_=manager(tmp_path)
    d=m.snapshot();assert not c
    assert all(s['status']=='unknown' and not s['quotas'] for s in d['slots'])
    assert '_slot' not in json.dumps(d) and 'appDataDir' not in json.dumps(d)


def test_all_slots_separate_active_unchanged_and_cache_persisted(tmp_path):
    m,c,rows,now=manager(tmp_path);original=copy.deepcopy(rows)
    m.refresh();wait(m)
    assert c==['slot-1','slot-2','slot-3'] and rows==original
    assert [s['quotas'][0]['pct'] for s in m.snapshot()['slots']]==[10,20,30]
    assert m.path.stat().st_mode & 0o777==0o600
    m2,c2,_,_=manager(tmp_path,rows=rows,now=now)
    m2.refresh();wait(m2);assert not c2
    now[0]+=181;m2.refresh('slot-2');wait(m2);assert c2==['slot-2']


def test_duplicate_refresh_is_coalesced_and_sequential(tmp_path):
    gate=threading.Event();active=[0];peak=[0]
    def query(s):
        active[0]+=1;peak[0]=max(peak[0],active[0]);gate.wait(2);active[0]-=1
        return {'ok':True,'quotas':[{'pct':70}], 'fetchedAt':10000}
    m,c,_,_=manager(tmp_path,query=query)
    m.refresh();m.refresh();m.refresh('slot-2')
    assert m.busy();gate.set();wait(m)
    assert len(c)==3 and peak==[1]


def test_query_failure_keeps_snapshot_and_does_not_block_other_slots(tmp_path):
    m,c,_,now=manager(tmp_path);m.refresh();wait(m);now[0]+=200
    def bad(s):raise RuntimeError('查询失败')
    m.query=bad;m.refresh();wait(m)
    d=m.snapshot()
    assert all(s['status']=='error' and s['stale'] and s['quotas'] for s in d['slots'])
    assert not m.busy()


def test_logged_out_and_country_lock_skip_without_network(tmp_path):
    rows=slots();rows[0]['loggedIn']=False;rows[1]['countryAlert']={'level':'error'}
    m,c,_,_=manager(tmp_path,rows=rows);m.refresh();wait(m)
    assert c==['slot-3']
    assert [s['status'] for s in m.snapshot()['slots']]==['logged_out','blocked','ready']


def test_relogin_and_route_change_invalidate_cached_identity(tmp_path):
    m,c,rows,_=manager(tmp_path);m.refresh();wait(m)
    rows[0]['email']='replacement@example.invalid';rows[1]['_slot']['region']='direct'
    assert not m.snapshot()['slots'][0]['quotas']
    assert not m.snapshot()['slots'][1]['quotas']
    assert m.snapshot()['slots'][2]['quotas']


def test_unknown_slot_and_bad_body_rejected(tmp_path):
    m,c,_,_=manager(tmp_path)
    for value in ('unknown',[],{},1):
        with pytest.raises(ValueError):m.refresh(value)
    assert not c


def test_changed_queued_account_is_not_queried(tmp_path):
    gate=threading.Event()
    def query(s):
        if s['id']=='slot-1':gate.wait(2)
        return {'ok':True,'quotas':[{'pct':42}], 'fetchedAt':10000}
    m,c,rows,_=manager(tmp_path,query=query);m.refresh()
    rows[1]['email']='new@example.invalid';gate.set();wait(m)
    assert c==['slot-1','slot-3']


def test_api_auth_csrf_and_invalid_slot():
    from routes import UNHANDLED, admin_quota
    tree=ast.parse((ROOT/'server.py').read_text());cl=next(x for x in tree.body if isinstance(x,ast.ClassDef) and x.name=='Handler')
    methods=[next(x for x in cl.body if isinstance(x,ast.FunctionDef) and x.name==name) for name in ('do_GET','_do_POST_impl')]
    calls=[]
    def refresh(s):
        calls.append(s)
        if s=='bad':raise ValueError('invalid')
        return {'ok':True}
    noop_mod=SimpleNamespace(handle_get_public=lambda *a,**k:UNHANDLED,handle_get_authed=lambda *a,**k:UNHANDLED,
                             handle_get=lambda *a,**k:UNHANDLED,handle_post=lambda *a,**k:UNHANDLED)
    ctx=SimpleNamespace(QUOTA_DASHBOARD=SimpleNamespace(snapshot=lambda:{'ok':True},refresh=refresh))
    ns=dict(urlparse=urlparse,parse_qs=parse_qs,_UNHANDLED=UNHANDLED,_ROUTE_CTX=ctx,
            _pages_static=noop_mod,_chat_stream=noop_mod,_workbench=noop_mod,_admin_quota=admin_quota)
    exec(compile(ast.Module(body=methods,type_ignores=[]),'<real quota routes>','exec'),ns)
    h=SimpleNamespace(path='/api/quota/accounts',_prefix=lambda:'',_auth=lambda **kw:False,_json=lambda c,d:(c,d),_drain_body=lambda:None)
    assert ns['do_GET'](h)[0]==401
    h.path='/api/quota/accounts/refresh';assert ns['_do_POST_impl'](h)[0]==401;assert not calls
    h._auth=lambda **kw:True;h._body=lambda:{'slot':'slot-2'}
    assert ns['_do_POST_impl'](h)[0]==202 and calls==['slot-2']
    h._body=lambda:{'slot':'bad'};assert ns['_do_POST_impl'](h)[0]==400
    h._body=lambda:[];assert ns['_do_POST_impl'](h)[0]==400
    h.path='/api/quota/accounts';assert ns['do_GET'](h)==(200,{'ok':True})


def test_real_query_pins_slot_uses_readonly_cli_and_blocks_bad_route(tmp_path):
    tree=ast.parse((ROOT/'services'/'acp_slots.py').read_text());fn=next(x for x in tree.body if isinstance(x,ast.FunctionDef) and x.name=='_query_dashboard_slot')
    calls=[];envs=[]
    def run(args,**kw):calls.append((args,kw));return SimpleNamespace(returncode=0,stdout=raw())
    def env(**kw):envs.append(kw);return {'slot':kw['slot_override']['id']}
    ns=dict(AGY='fake-agy',STATE=str(tmp_path),quota_dashboard_mod=Q,_evaluate_slot_country_health=lambda s:None,
            _agy_subprocess_env=env,subprocess=SimpleNamespace(run=run))
    exec(compile(ast.Module(body=[fn],type_ignores=[]),'<real query>','exec'),ns)
    assert ns['_query_dashboard_slot']({'_slot':{'id':'slot-3'}})['ok']
    assert calls[0][0]==['fake-agy','usage','--json'] and envs[0]['slot_override']['id']=='slot-3'
    assert calls[0][1]['env']=={'slot':'slot-3'} and calls[0][1]['timeout']==15
    ns['_evaluate_slot_country_health']=lambda s:{'level':'error'}
    with pytest.raises(RuntimeError):ns['_query_dashboard_slot']({'_slot':{'id':'slot-4'}})
    assert len(calls)==1


def test_failed_save_does_not_queue_or_poison_retry(tmp_path, monkeypatch):
    m,c,_,_=manager(tmp_path)
    def fail():raise OSError('read-only state')
    original=m._save
    monkeypatch.setattr(m,'_save',fail)
    with pytest.raises(OSError):m.refresh()
    assert not m.busy() and not c and not m.records
    monkeypatch.setattr(m,'_save',original)
    m.refresh();wait(m);assert len(c)==3
