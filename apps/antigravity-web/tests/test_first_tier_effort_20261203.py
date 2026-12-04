"""First-tier effort contracts. Mock transports only; never send a model request."""
import copy
import json
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest
import agent_tools as AT
import continuation_engine as CE
import providers as P

EFFORTS = [None, '', 'standard', 'none', 'low', 'medium', 'high', 'xhigh', 'max']
APIS = [('chat', 'agent_run'), ('responses', 'agent_run_responses'), ('anthropic', 'agent_run_anthropic')]


@pytest.fixture(autouse=True)
def isolated_context(monkeypatch):
    prev = AT.capture_execution_context()
    AT.restore_run_context(None)
    AT.set_stoptest(None)
    AT._DEPTH_LOCAL.depth = 0
    monkeypatch.setattr(AT, '_build_privacy_for_provider', lambda *a, **k: (None, False))
    yield
    AT.restore_execution_context(prev)


@pytest.mark.parametrize('model', ['deepseek-fixture', 'kimi-fixture', 'glm-fixture', 'qwen-fixture', 'minimax-fixture', 'gpt-fixture'])
@pytest.mark.parametrize('kind', ['content', 'converge', 'hard_cap'])
def test_planner_never_overrides_selected_effort(model, kind):
    c = CE.ContinuationController(on_text=lambda _: None, enable_monitor=False,
        profile=CE.get_profile({}, model), budget_tokens=10000)
    c.begin_segment()
    if kind == 'content':
        c.text_cb('Unique initial answer text.\n')
    if kind == 'converge':
        c.converge_stage = 1
    plan = c.finish_segment(finish_reason='length', saw_done=False,
        text='Unique initial answer text.\n' if kind == 'content' else '', tcs=[],
        reasoning='Pending reasoning without a completed answer.',
        usage={'out': 10000 if kind == 'hard_cap' else 100})
    assert plan['action'] == 'continue'
    assert plan.get('effort') is None, 'None means inherit, not request reasoning=none'
    if kind == 'hard_cap':
        assert plan['max_tokens'] <= 16000
        assert plan['degraded'] == 'budget_exhausted'


@pytest.mark.parametrize('api,runner', APIS)
@pytest.mark.parametrize('effort', EFFORTS)
@pytest.mark.parametrize('mode', ['agent', 'chat'])
def test_subagent_inherits_exact_effort_in_parallel_tools(api, runner, effort, mode):
    pr = {'id': 'fixture', 'kind': 'anthropic' if api == 'anthropic' else 'openai', 'api': api}
    AT.set_run_context('parent', provider=pr, model='fixture-model', effort=effort)
    parent = AT.get_run_context()
    rec = SimpleNamespace(id='child', on_text=lambda _: None, on_think=lambda _: None,
        on_tool=lambda _: None, finish=lambda *a, **k: None, _think_acc=0)
    seen = []
    def runner_stub(pr, mdl, msgs, on_text, on_think, on_tool, **kw):
        seen.append((copy.deepcopy(AT.get_run_context()), kw, msgs))
        assert kw['effort'] == effort
        assert kw.get('no_tools', False) == (mode == 'chat')
        assert any('fixture plan boundary' in str(m.get('content')) for m in msgs)
        on_text('fixture result')
        return {'in': 0, 'out': 0}
    tools = [{'id': 'child-call', 'name': 'subagent', 'args': json.dumps({
        'plan': 'fixture plan boundary', 'task': 'mock only', 'mode': mode})}]
    with mock.patch.object(AT, '_resolve_relay_target', return_value=(pr, 'fixture-model', True, None)), \
         mock.patch.object(AT, 'SubRunRecorder', return_value=rec), \
         mock.patch.object(P, runner, side_effect=runner_stub):
        result = P._run_tools_parallel(tools, 0, AT, lambda _: None, on_confirm=None, confirm_enabled=False)
    assert len(seen) == 1 and 'fixture result' in result[0][1]
    assert seen[0][0]['effort'] == effort
    assert AT.get_run_context() == parent


def test_context_rebind_inherits_only_for_same_run_and_restores_across_threads():
    AT.set_run_context('parent', 'fixture', 'fixture-model', effort='xhigh')
    snap = AT.capture_execution_context()
    values = []
    def worker():
        before = AT.apply_execution_context(snap)
        nested = AT.set_run_context('parent', 'fixture', 'fixture-model')
        values.append(AT.get_run_context().get('effort'))
        AT.restore_run_context(nested)
        AT.set_run_context('unrelated', 'other', 'other-model')
        values.append(AT.get_run_context().get('effort'))
        AT.restore_execution_context(before)
        values.append(AT.get_run_context())
    t = threading.Thread(target=worker); t.start(); t.join()
    assert values == ['xhigh', None, {}]
    assert AT.get_run_context()['effort'] == 'xhigh'


def test_missing_self_context_never_falls_back_to_first_provider():
    first = {'id': 'other', 'models': ['first-model']}
    with mock.patch.object(P, 'load_providers', return_value=[first]), \
         mock.patch.object(P, 'get_provider', return_value=first):
        pr, mdl, is_self, error = AT._resolve_relay_target('', None)
    assert error and pr is None and mdl is None and not is_self


def test_child_failure_restores_parent_context():
    pr = {'id': 'fixture', 'kind': 'openai', 'api': 'chat'}
    AT.set_run_context('parent', pr, 'model', effort='max')
    parent = AT.get_run_context()
    rec = SimpleNamespace(id='child', finish=lambda *a, **k: None,
        on_text=lambda _: None, on_think=lambda _: None, on_tool=lambda _: None)
    with mock.patch.object(AT, '_resolve_relay_target', return_value=(pr, 'model', True, None)), \
         mock.patch.object(AT, 'SubRunRecorder', return_value=rec), \
         mock.patch.object(P, 'agent_run', side_effect=RuntimeError('fixture stop')):
        result = AT.t_subagent({'plan': 'mock plan', 'task': 'mock', 'mode': 'agent'})
    assert 'fixture stop' in result
    assert AT.get_run_context() == parent and AT._cur_depth() == 0


@pytest.mark.parametrize('api', ['chat', 'responses'])
@pytest.mark.parametrize('effort', EFFORTS)
@pytest.mark.parametrize('converge', [False, True])
def test_actual_runner_request_bodies_preserve_effort_through_continuation(monkeypatch, api, effort, converge):
    bodies = []
    contexts = []
    def fake_transport(url, hdr, body, on_text, on_think, *args, **kw):
        bodies.append(copy.deepcopy(body))
        contexts.append(AT.get_run_context())
        if len(bodies) == 1:
            if converge:
                on_think('Unfinished reasoning needs a conclusion.')
                return '', [], {'out': 50, '_finish_reason': 'length', '_saw_done': False,
                    '_reasoning_content': 'Unfinished reasoning needs a conclusion.'}
            on_text('Initial answer block.\n')
            return 'Initial answer block.\n', [], {'out': 50, '_finish_reason': 'length', '_saw_done': False}
        on_text('Remaining answer block.')
        return 'Remaining answer block.', [], {'out': 10, '_finish_reason': 'stop', '_saw_done': True}
    monkeypatch.setattr(AT, 'memory_context_block', lambda: '')
    monkeypatch.setattr(AT, 'system_prompt', lambda *a, **k: 'fixture system')
    monkeypatch.setattr(AT, 'get_tools_for_profile', lambda *a, **k: [])
    monkeypatch.setattr(P, '_responses_stream' if api == 'responses' else '_oai_stream', fake_transport)
    pr = {'id': 'fixture', 'base': 'https://fixture.invalid', 'kind': 'openai',
        'distill': False, 'stallMonitor': False}
    AT.set_run_context('parent', pr, 'deepseek-fixture', effort=effort)
    runner = P.agent_run_responses if api == 'responses' else P.agent_run
    runner(pr, 'deepseek-fixture', [{'role': 'user', 'content': 'fixture question'}],
        lambda _: None, lambda _: None, lambda _: None, no_tools=True, effort=effort,
        session_id='parent', should_converge=lambda: converge)
    key = 'reasoning' if api == 'responses' else 'reasoning_effort'
    assert len(bodies) == 2
    assert bodies[1].get(key) == bodies[0].get(key)
    assert contexts and all(c.get('effort') == effort for c in contexts)


def test_server_explicitly_binds_effort_and_restores_context():
    root = Path(__file__).resolve().parents[1]
    source = (root / 'server.py').read_text() + '\n' + (root / 'routes' / 'chat_stream.py').read_text()
    assert 'prev_run = agent_tools.set_run_context(' in source
    assert 'effort=run_kw["effort"]' in source
    assert 'agent_tools.restore_run_context(prev_run)' in source
