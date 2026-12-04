"""Tests for true per-upstream-LLM-call timing & token telemetry across Relay runners."""
import json
from unittest.mock import patch

import providers as P
import server
from transcript_db import TranscriptDB


class _FakeClock:
    def __init__(self, start=100.0):
        self.now = float(start)

    def monotonic(self):
        return self.now

    def advance(self, delta):
        self.now += float(delta)


class _TimedResp:
    def __init__(self, status_code, steps, clock, headers=None, on_enter_advance=0.0):
        self.status_code = status_code
        self._steps = steps  # list of (delay_sec, line_str)
        self._clock = clock
        self.headers = headers or {}
        self._on_enter_advance = on_enter_advance
        self._closed = False

    def __enter__(self):
        if self._on_enter_advance:
            self._clock.advance(self._on_enter_advance)
        return self

    def __exit__(self, *a):
        self._closed = True
        return False

    def iter_lines(self):
        for delay, line in self._steps:
            if delay:
                self._clock.advance(delay)
            yield line

    def iter_raw(self):
        for delay, line in self._steps:
            if delay:
                self._clock.advance(delay)
            yield (line + "\n").encode("utf-8")

    def read(self):
        return b'{"error":{"message":"bad gateway"}}'

    def close(self):
        self._closed = True


class _FakeClient:
    def __init__(self, resps):
        self._resps = list(resps)
        self.calls = 0

    def stream(self, method, url, **kw):
        idx = self.calls
        self.calls += 1
        return self._resps[idx]


def test_chat_multi_tool_turn_excludes_tool_exec_time_and_records_per_call_metrics(tmp_path):
    clock = _FakeClock(1000.0)
    # Round 1: TTFT=1.2s (tool_calls delta), stream=2.5s, then local tool takes 25.0s!
    r1_steps = [
        (1.2, 'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"call_1","type":"function","function":{"name":"read_file","arguments":"{\\"path\\":"}}]},"finish_reason":null}]}'),
        (1.5, 'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"\\"a.txt\\"}"}}]},"finish_reason":null}]}'),
        (1.0, 'data: {"choices":[{"delta":{},"finish_reason":"tool_calls"}],"usage":{"prompt_tokens":5000,"completion_tokens":250,"prompt_tokens_details":{"cached_tokens":3000}}}'),
        (0.0, 'data: [DONE]'),
    ]
    # Round 2: TTFT=0.8s (reasoning_content), stream=4.0s, cacheRead=8000, in=10000, out=400, think=120
    r2_steps = [
        (0.8, 'data: {"choices":[{"delta":{"reasoning_content":"step by step"},"finish_reason":null}]}'),
        (2.0, 'data: {"choices":[{"delta":{"content":"final answer"},"finish_reason":null}]}'),
        (2.0, 'data: {"choices":[{"delta":{},"finish_reason":"stop"}],"usage":{"prompt_tokens":10000,"completion_tokens":400,"prompt_tokens_details":{"cached_tokens":8000},"completion_tokens_details":{"reasoning_tokens":120}}}'),
        (0.0, 'data: [DONE]'),
    ]
    fc = _FakeClient([_TimedResp(200, r1_steps, clock), _TimedResp(200, r2_steps, clock)])

    def fake_run_tools(tcs, rnd, AT, on_tool, *a, **kw):
        clock.advance(25.0)  # Simulate slow local tool execution
        return [(t["id"], "file content ok") for t in tcs]

    prov = {"id": "wanjia", "name": "wanjia", "base": "https://api.example.com/v1", "key": "k", "distill": False}
    with patch.object(P, "_get_httpx_client", return_value=fc), \
         patch.object(P, "_run_tools_parallel", side_effect=fake_run_tools), \
         patch.object(P.time, "monotonic", side_effect=clock.monotonic):
        total = P.agent_run(
            prov, "gpt-6.1-sol", [{"role": "user", "content": "check a.txt"}],
            lambda _: None, lambda _: None, lambda _: None,
            confirm_enabled=False,
        )

    assert len(total["llmCalls"]) == 2
    c1, c2 = total["llmCalls"]
    assert c1["api"] == "chat" and c1["round"] == 1
    assert c1["ttftSec"] == 1.2 and c1["streamSec"] == 2.5 and c1["elapsedSec"] == 3.7
    assert c1["hasTools"] is True and c1["toolsCount"] == 1
    assert c1["in"] == 5000 and c1["inUncached"] == 2000 and c1["cacheRead"] == 3000 and c1["out"] == 250

    assert c2["api"] == "chat" and c2["round"] == 2
    assert c2["ttftSec"] == 0.8 and c2["streamSec"] == 4.0 and c2["elapsedSec"] == 4.8
    assert c2["hasTools"] is False and c2["toolsCount"] == 0
    assert c2["in"] == 10000 and c2["inUncached"] == 2000 and c2["cacheRead"] == 8000 and c2["out"] == 400 and c2["think"] == 120

    # Verify _build_turn_usage_record keeps schema v2 compatibility while embedding llmCalls
    rec = server._build_turn_usage_record("relay", "wanjia · gpt-6.1-sol", total, 33.5, first_content_sec=1.2)
    assert rec["schemaVersion"] == 2
    assert rec["generationSec"] is None
    assert rec["tpsKind"] == "turn_average"
    assert rec["elapsedSec"] == 33.5
    assert rec["cacheReadTokens"] == 11000
    assert rec["thinkingTokens"] == 120
    assert rec["llmCallsCount"] == 2
    assert rec["llmStreamSec"] == 6.5
    assert rec["llmElapsedSec"] == 8.5
    assert len(rec["llmCalls"]) == 2

    # Roundtrip persistence in TranscriptDB
    db = TranscriptDB(str(tmp_path / "transcripts.db"))
    try:
        db.append_message("s1", {"role": "assistant", "text": "ok", "ts": 1700000000, "model": "wanjia · gpt-6.1-sol", "relay": True, "usageRecord": rec})
        saved = db.load_transcript("s1")["messages"][-1]["usageRecord"]
        assert saved == rec
    finally:
        db.close()


def test_responses_stream_records_hidden_reasoning_and_decode_timing():
    clock = _FakeClock(500.0)
    steps = [
        (1.5, 'data: {"type":"response.output_item.added","item":{"id":"rs_1","type":"reasoning"}}'),
        (2.0, 'data: {"type":"response.reasoning_summary_text.delta","delta":"thinking..."}'),
        (1.5, 'data: {"type":"response.output_text.delta","delta":"hello world"}'),
        (1.0, 'data: {"type":"response.completed","response":{"output":[],"usage":{"input_tokens":4000,"output_tokens":360,"input_tokens_details":{"cached_tokens":3200},"output_tokens_details":{"reasoning_tokens":200}}}}'),
    ]
    fc = _FakeClient([_TimedResp(200, steps, clock)])
    prov = {"id": "vulcan-gpt", "name": "vulcan", "api": "responses", "base": "https://api.example.com/v1", "key": "k"}

    with patch.object(P, "_get_httpx_client", return_value=fc), \
         patch.object(P.time, "monotonic", side_effect=clock.monotonic):
        total = P.agent_run_responses(
            prov, "gpt-6.1-sol", [{"role": "user", "content": "hi"}],
            lambda _: None, lambda _: None, lambda _: None,
            no_tools=True, confirm_enabled=False,
        )

    assert len(total["llmCalls"]) == 1
    c = total["llmCalls"][0]
    assert c["api"] == "responses"
    assert c["ttftSec"] == 1.5
    assert c["streamSec"] == 4.5
    assert c["elapsedSec"] == 6.0
    assert c["in"] == 4000 and c["inUncached"] == 800 and c["cacheRead"] == 3200
    assert c["out"] == 360 and c["think"] == 200


def test_anthropic_stream_records_timing_and_uncached_input_convention():
    clock = _FakeClock(200.0)
    steps = [
        (0.1, 'data: {"type":"message_start","message":{"usage":{"input_tokens":150,"cache_read_input_tokens":5000,"cache_creation_input_tokens":350}}}'),
        (1.4, 'data: {"type":"content_block_start","index":0,"content_block":{"type":"thinking"}}'),
        (1.0, 'data: {"type":"content_block_delta","index":0,"delta":{"type":"thinking_delta","thinking":"hmm"}}'),
        (1.5, 'data: {"type":"content_block_delta","index":1,"delta":{"type":"text_delta","text":"done"}}'),
        (0.5, 'data: {"type":"message_delta","delta":{"stop_reason":"end_turn"},"usage":{"output_tokens":240}}'),
        (0.0, 'data: {"type":"message_stop"}'),
    ]
    fc = _FakeClient([_TimedResp(200, steps, clock)])
    prov = {"id": "ant", "name": "ant", "kind": "anthropic", "api": "anthropic", "base": "https://api.example.com", "key": "k"}

    with patch.object(P, "_get_httpx_client", return_value=fc), \
         patch.object(P.time, "monotonic", side_effect=clock.monotonic):
        total = P.agent_run_anthropic(
            prov, "claude-opus-4.6", [{"role": "user", "content": "hi"}],
            lambda _: None, lambda _: None, lambda _: None,
            no_tools=True, confirm_enabled=False,
        )

    assert len(total["llmCalls"]) == 1
    c = total["llmCalls"][0]
    assert c["api"] == "anthropic"
    assert c["ttftSec"] == 1.5
    assert c["streamSec"] == 3.0
    assert c["elapsedSec"] == 4.5
    # Anthropic input_tokens is already uncached; ctxIn = 150 + 5000 + 350 = 5500
    assert c["in"] == 150 and c["inUncached"] == 150 and c["cacheRead"] == 5000 and c["cacheWrite"] == 350
    assert c["ctxIn"] == 5500 and c["out"] == 240


def test_oai_stream_502_retry_resets_clock_and_tracks_deepseek_cache_miss():
    clock = _FakeClock(10.0)
    bad = _TimedResp(502, [], clock, on_enter_advance=5.0)
    ok_steps = [
        (0.6, 'data: {"choices":[{"delta":{"content":"ok"},"finish_reason":null}]}'),
        (1.4, 'data: {"choices":[{"delta":{},"finish_reason":"stop"}],"usage":{"prompt_tokens":3000,"completion_tokens":140,"prompt_cache_hit_tokens":2400,"prompt_cache_miss_tokens":600}}'),
        (0.0, 'data: [DONE]'),
    ]
    fc = _FakeClient([bad, _TimedResp(200, ok_steps, clock)])

    def fake_sleep(delay, **kw):
        clock.advance(1.0)

    with patch.object(P, "_get_httpx_client", return_value=fc), \
         patch.object(P, "_sleep_with_stop", side_effect=fake_sleep), \
         patch.object(P, "_TRANSIENT_RETRY_DELAYS", (1.0,)), \
         patch.object(P.time, "monotonic", side_effect=clock.monotonic):
        _, _, u = P._oai_stream("https://api.example.com/v1/chat/completions", {}, {"model": "deepseek-chat"},
                                lambda _: None, lambda _: None)

    assert u["_call_timing"]["ttftSec"] == 0.6
    assert u["_call_timing"]["streamSec"] == 1.4
    assert u["_call_timing"]["elapsedSec"] == 2.0
    assert u["_in_uncached"] == 600
    assert u["cacheRead"] == 2400
