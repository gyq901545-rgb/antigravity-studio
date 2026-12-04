"""Second-tier losslessness contracts. Synthetic local commands/data only."""
import copy
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
import agent_tools as AT
import continuation_engine as CE
import tool_engine as TE


@pytest.fixture
def bash_env(monkeypatch, tmp_path):
    previous = AT.capture_execution_context()
    AT.set_workdir(str(tmp_path))
    AT.set_stoptest(None)
    monkeypatch.setattr(AT, 'STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setattr(AT, '_broker_enforced', lambda: False)
    yield tmp_path
    AT.restore_execution_context(previous)


@pytest.mark.parametrize('flag', [True, False, None])
def test_explicit_tool_error_survives_normalization(flag):
    msg = {'role': 'tool', 'tool_call_id': 'x', 'content': '错误只是被读取的文档内容'}
    if flag is not None:
        msg['is_error'] = flag
    before = copy.deepcopy(msg)
    result = TE.normalize_to_canonical([msg])[0]['parts'][0]
    assert result['is_error'] is (flag is True)
    assert result['content'] == msg['content'] and msg == before


def history(flag):
    return [{'role': 'assistant', 'tool_calls': [{'id': 'x', 'function': {'name': 'bash', 'arguments': '{}'}}]},
            {'role': 'tool', 'tool_call_id': 'x', 'content': 'fixture output', 'is_error': flag}]


@pytest.mark.parametrize('target', ['anthropic', 'chat', 'responses', 'xml', 'acp'])
def test_tool_failure_reaches_target_without_unsupported_fields(target):
    compiled = TE.compile_messages_for_target(history(True), target)
    assert 'fixture output' in str(compiled)
    if target == 'anthropic':
        results = [p for m in compiled['messages'] for p in m.get('content', []) if isinstance(p, dict) and p.get('type') == 'tool_result']
        assert results and results[0]['is_error'] is True
    elif target == 'acp':
        results = [p for m in compiled['messages'] for p in m.get('parts', []) if p.get('type') == 'tool_result']
        assert results and results[0]['is_error'] is True
    else:
        assert 'tool_error' in str(compiled), compiled
        if target in ('chat', 'responses'):
            assert all('is_error' not in m for m in compiled['messages'])
    success = TE.compile_messages_for_target(history(False), target)
    assert '[tool_error]' not in str(success)


@pytest.mark.parametrize('kind', ['table', 'derivation', 'code', 'greeting', 'partial'])
@pytest.mark.parametrize('chunk', [1, 7, 10000])
def test_natural_repetition_is_byte_exact(kind, chunk):
    bodies = {
        'table': '| same row | 0 | condition unchanged |\n' * 40,
        'derivation': '$$a=a+0$$\n' * 70,
        'code': '```python\n' + '    values.append(0)\n' * 40 + '```\n',
        'greeting': '继续分析这个条件。\n' * 40,
        'partial': 'unique prefix xyzwABCDEFGHIJKLMN12345678 then end',
    }
    text = bodies[kind]
    if kind == 'partial':
        cut = text.index('ABCDEFGHIJKLMN') + 8
        segments = [text[:cut], text[cut:]]
    else:
        lines = text.splitlines(keepends=True)
        segments = [''.join(lines[:10]), ''.join(lines[10:20]), ''.join(lines[20:])]
    emitted = []
    st = CE.Stitcher(emitted.append)
    for n, seg in enumerate(segments):
        st.begin_segment(n > 0, n + 1)
        for i in range(0, len(seg), chunk):
            st.feed(seg[i:i+chunk])
        st.end_segment()
    assert st.canonical == text
    assert ''.join(emitted) == text
    assert all(s['overlap_chars'] == 0 for s in st.seams)


def test_ambiguous_replayed_prefix_is_kept_not_guessed_away():
    anchor = 'a unique-looking line still may legitimately recur\n'
    st = CE.Stitcher(lambda _: None)
    st.begin_segment(False); st.feed(anchor); st.end_segment()
    st.begin_segment(True, 2); st.feed(anchor[:35]); st.end_segment()
    assert st.canonical == anchor + anchor[:35]


def test_cancel_keeps_stdout_stderr_and_reaps_group(bash_env):
    AT.set_stoptest(lambda: True)
    result = AT.t_bash({'command': "printf 'STDOUT_KEEP\\n'; printf 'STDERR_KEEP\\n' >&2; sleep 30", 'timeout': 30})
    assert 'STDOUT_KEEP' in result and 'STDERR_KEEP' in result
    assert 'cancelled' in result and '用户中断' in result
    assert 'read_artifact' in result
    aid = re.search(r'id="([^"]+)"', result).group(1)
    stored = (bash_env / 'state' / 'tool_artifacts' / (aid + '.txt')).read_text()
    assert 'STDOUT_KEEP' in stored and 'STDERR_KEEP' in stored


def test_real_timeout_preserves_output_and_kills_descendants(bash_env):
    script = "printf 'START_KEEP\\n'; printf 'ERR_KEEP\\n' >&2; sleep 30 & child=$!; printf '%s' $child > child.pid; wait"
    started = time.monotonic()
    result = AT.t_bash({'command': script, 'timeout': 5})
    assert time.monotonic() - started < 10
    assert 'timed_out' in result and '超时' in result
    assert 'START_KEEP' in result and 'ERR_KEEP' in result and 'read_artifact' in result
    pid = int((bash_env / 'child.pid').read_text())
    stat = Path('/proc') / str(pid) / 'stat'
    assert not stat.exists() or stat.read_text().split()[2] == 'Z'


def test_large_cancel_output_has_recoverable_middle_and_tail(bash_env, monkeypatch):
    monkeypatch.setattr(AT, 'MAX_OUT', 300)
    AT.set_stoptest(lambda: True)
    result = AT.t_bash({'command': "printf 'HEAD'; printf 'x%.0s' {1..2000}; printf 'MIDDLE'; printf 'y%.0s' {1..2000}; printf 'TAIL'; sleep 30", 'timeout': 30})
    aid = re.search(r'id="([^"]+)"', result).group(1)
    AT.set_stoptest(None)
    recovered = AT.t_read_artifact({'id': aid, 'offset': 0, 'max_chars': 12000})
    assert 'MIDDLE' in recovered and 'TAIL' in recovered and 'cancelled' in recovered


def test_cancel_term_ignoring_process_is_killed(bash_env):
    AT.set_stoptest(lambda: True)
    started = time.monotonic()
    result = AT.t_bash({'command': "trap '' TERM; printf 'IGNORE_TERM_KEEP'; while :; do sleep 1; done", 'timeout': 30})
    assert time.monotonic() - started < 8
    assert 'cancelled' in result and 'IGNORE_TERM_KEEP' in result


def test_normal_exit_and_document_error_word_not_misclassified(bash_env):
    result = AT.t_bash({'command': "printf '文档包含错误二字'; printf 'err' >&2; exit 7"})
    assert 'exit=7' in result and '文档包含错误二字' in result and '[stderr]' in result
    assert 'cancelled' not in result and 'timed_out' not in result


def test_bounded_drain_preserves_latest_bytes_and_closes_stuck_pipes(monkeypatch):
    class Pipe:
        closed = False

        def close(self):
            self.closed = True

    class StuckProcess:
        pid = 424242
        stdout = Pipe()
        stderr = Pipe()
        calls = 0

        def communicate(self, timeout):
            assert timeout == 1.5
            self.calls += 1
            raise subprocess.TimeoutExpired('fixture', timeout,
                output=b'HEAD\nLATEST_STDOUT\n', stderr=b'LATEST_STDERR\n')

        def wait(self, timeout):
            assert timeout == 0.2
            return -9

    signals = []
    monkeypatch.setattr(AT.os, 'killpg', lambda pid, sig: signals.append((pid, sig)))
    process = StuckProcess()
    out, err, drained = AT._stop_bash_and_collect(process, True, b'HEAD\n', b'')
    assert out == 'HEAD\nLATEST_STDOUT\n' and err == 'LATEST_STDERR\n'
    assert drained is False and process.calls == 2
    assert process.stdout.closed and process.stderr.closed
    assert signals[0] == (process.pid, signal.SIGTERM)
    assert all(sig == signal.SIGKILL for _, sig in signals[1:])


def test_cancel_collects_output_from_term_handler(bash_env):
    AT.set_stoptest(lambda: True)
    result = AT.t_bash({'command': "trap 'printf TERM_HANDLER_STDERR >&2; exit 0' TERM; printf BEFORE_TERM; while :; do sleep 0.1; done", 'timeout': 30})
    assert 'cancelled' in result and 'BEFORE_TERM' in result
    assert 'TERM_HANDLER_STDERR' in result and 'read_artifact' in result


def test_broker_route_remains_fail_closed(bash_env, monkeypatch):
    monkeypatch.setattr(AT, '_broker_enforced', lambda: True)
    monkeypatch.setattr(AT, '_run_bash_via_broker', lambda cmd, to: 'broker-only')
    monkeypatch.setattr(AT.subprocess, 'Popen', lambda *a, **k: pytest.fail('local fallback forbidden'))
    assert AT.t_bash({'command': 'printf ok'}) == 'broker-only'


def test_rules_use_evidence_and_soft_checkpoints():
    fast = Path('/root/.gemini/config/plugins/agy-fast/rules/AGENTS.md').read_text()
    deep = Path('/root/.gemini/config/skills/deep-research/SKILL.md').read_text()
    frontend = Path('/root/.gemini/config/skills/gemini-frontend-design/SKILL.md').read_text()
    assert 'text-only' not in fast and 'Rule 3 `>150k`/bulk image delegation' not in fast
    assert 'soft checkpoint' in deep and 'hard budget' not in deep
    assert 'at most one targeted follow-up' not in deep
    assert '>150k`-token sessions delegate' not in frontend
