"""Disabled approvals stay disabled in child runners; no real model requests."""
import json
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest
import agent_tools as AT
import providers as P


@pytest.fixture(autouse=True)
def restore_context():
    before=AT.capture_execution_context()
    yield
    AT.restore_execution_context(before)


@pytest.mark.parametrize('api,runner', [('chat','agent_run'),('responses','agent_run_responses'),('anthropic','agent_run_anthropic')])
@pytest.mark.parametrize('enabled,has_callback', [(True,True),(False,True),(True,False),(False,False)])
def test_subagent_approval_inherits_through_parallel_tools(api, runner, enabled, has_callback):
    requests=[]
    # Approve launching the agent, but reject its simulated protected write.
    cb=lambda c: requests.append(c) or c['tool'] == 'subagent'
    AT.set_confirmation_context(enabled, cb if has_callback else None)
    AT.set_run_context('fixture-parent', provider='fixture', model='fixture-model')
    expected=False
    rec=SimpleNamespace(id='fixture-child', on_text=lambda _:None, on_think=lambda _:None,
                        on_tool=lambda _:None, finish=lambda *a,**k:None)
    seen=[]
    def fake_runner(pr, mdl, msgs, on_text, on_think, on_tool, **kw):
        seen.append((kw['confirm_enabled'], kw['on_confirm']))
        if kw['confirm_enabled'] and kw['on_confirm']:
            assert kw['on_confirm']({'tool':'write_file','args':'fixture-protected-path'}) is False
        on_text('fixture complete')
        return {'in':0,'out':0}
    pr={'id':'fixture','api':api,'kind':'anthropic' if api=='anthropic' else 'openai'}
    tools=[{'id':'call-fixture','name':'subagent','args':json.dumps({'mode':'agent','plan':'mock-only approval regression','task':'no actual writes'})}]
    with mock.patch.object(AT, '_resolve_relay_target', return_value=(pr,'fixture-model',True,None)), \
         mock.patch.object(AT, '_build_privacy_for_provider', return_value=(None,False)), \
         mock.patch.object(AT, 'SubRunRecorder', return_value=rec), \
         mock.patch.object(P, runner, side_effect=fake_runner):
        result=P._run_tools_parallel(tools, 0, AT, lambda _:None,
                                     on_confirm=cb if has_callback else None, confirm_enabled=enabled)
    assert len(result)==1 and 'fixture complete' in result[0][1]
    assert seen==[(False, None)]
    assert requests==[]


def test_execution_context_is_thread_local_and_restores():
    cb=lambda _:False
    AT.set_confirmation_context(False,cb)
    snap=AT.capture_execution_context()
    result=[]
    def worker():
        assert AT.get_confirmation_context()=={'confirm_enabled':False,'on_confirm':None}
        prev=AT.apply_execution_context(snap)
        result.append(AT.get_confirmation_context())
        AT.restore_execution_context(prev)
        assert AT.get_confirmation_context()=={'confirm_enabled':False,'on_confirm':None}
    t=threading.Thread(target=worker);t.start();t.join()
    assert result==[{'confirm_enabled':False,'on_confirm':None}]
    assert AT.get_confirmation_context()==result[0]
    AT.set_confirmation_context(False,None)
    assert AT.get_confirmation_context()=={'confirm_enabled':False,'on_confirm':None}


def test_server_binds_and_finally_restores_approval():
    root = Path(__file__).resolve().parents[1]
    source = (root / 'server.py').read_text() + '\n' + (root / 'routes' / 'chat_stream.py').read_text()
    assert 'prev_confirm = agent_tools.set_confirmation_context(' in source
    assert 'finally:\n            agent_tools.restore_confirmation_context(prev_confirm)' in source
