import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import agent_tools as AT
import providers as PR
from relay import transport as RELAY_TRANSPORT
import runtime_ctl as RT
import server as SRV


class _FakeStreamResp:
    def __init__(self, status_code=200, lines=None):
        self.status_code = status_code
        self._lines = list(lines or [])

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def iter_lines(self):
        for ln in self._lines:
            yield ln

    def read(self):
        return b""

    def close(self):
        pass


class _FakeHttpxClient:
    def __init__(self, resps):
        self._resps = list(resps)
        self.calls = 0

    def stream(self, method, url, **kw):
        idx = self.calls
        self.calls += 1
        return self._resps[idx]


class TestPhase1BugsB4AndB9(unittest.TestCase):
    def test_b4_generation_takeover_after_stop_timeout_never_locks_409(self):
        sid = "s-b4-takeover-" + str(time.time_ns())
        old_req = "req_old_" + str(time.time_ns())
        new_req = "req_new_" + str(time.time_ns())
        try:
            ev1, busy1 = RT.try_register_exclusive(old_req, sid)
            self.assertIsNotNone(ev1)
            self.assertEqual(busy1, "")
            g1 = RT.req_generation(old_req)
            self.assertTrue(RT.is_current_owner(sid, old_req, g1))

            # Active (not stopped) request still blocks concurrent caller
            ev_blocked, busy_rid = RT.try_register_exclusive("req_blocked", sid)
            self.assertIsNone(ev_blocked)
            self.assertEqual(busy_rid, old_req)

            # Stop requested, but old request hangs past wait timeout: takeover must succeed!
            RT.stop_by_session(sid)
            self.assertFalse(RT.wait_session_stopped_idle(sid, timeout=0.02))
            ev2, busy2 = RT.try_register_exclusive(new_req, sid)
            self.assertIsNotNone(ev2)
            self.assertEqual(busy2, "")
            g2 = RT.req_generation(new_req)
            self.assertGreater(g2, g1)

            # Ownership has cleanly moved to new_req; old_req must know it is superseded
            self.assertFalse(RT.is_current_owner(sid, old_req, g1))
            self.assertTrue(RT.is_current_owner(sid, new_req, g2))

            # Old request unregistering late must not wipe new_req ownership
            RT.unregister(old_req)
            self.assertTrue(RT.is_current_owner(sid, new_req, g2))
        finally:
            RT.unregister(old_req)
            RT.unregister(new_req)

    def test_b4_cancel_pending_asks_respects_req_id_isolation(self):
        sid = "s-b4-ask-" + str(time.time_ns())
        ev_old = threading.Event()
        ev_new = threading.Event()
        with SRV.ASK_LOCK:
            SRV.PENDING_ASK["q_old"] = {
                "ev": ev_old, "sid": sid, "req_id": "req_old", "decided": False, "cancelled": False,
            }
            SRV.PENDING_ASK["q_new"] = {
                "ev": ev_new, "sid": sid, "req_id": "req_new", "decided": False, "cancelled": False,
            }
        try:
            SRV.cancel_pending_asks(sid, req_id="req_old")
            self.assertTrue(ev_old.is_set())
            self.assertFalse(ev_new.is_set(), "old req cleanup must never cancel new req's pending ask")
        finally:
            with SRV.ASK_LOCK:
                SRV.PENDING_ASK.pop("q_old", None)
                SRV.PENDING_ASK.pop("q_new", None)

    def test_b4_wait_happens_before_history_read_and_unregister_after_cleanup(self):
        src = (ROOT / "routes" / "chat_stream.py").read_text(encoding="utf-8")
        fn_start = src.index("def handle_relay_prompt(h, ctx, replay=None):")
        fn_end = src.index("def handle_relay_btw(h, ctx):", fn_start)
        body = src[fn_start:fn_end]
        wait_pos = body.index("rtctl.wait_session_stopped_idle(sid")
        hist_pos = body.index("unified = ctx.trans_messages_for_ui(sid)")
        self.assertLess(wait_pos, hist_pos, "wait_session_stopped_idle must precede reading history")

        fin_pos = body.rindex("    finally:")
        fin_body = body[fin_pos:]
        self.assertLess(
            fin_body.index("cancel_pending_asks("),
            fin_body.index("rtctl.unregister(req_id)"),
            "unregister must happen after ask/steer cleanup in finally",
        )
        self.assertLess(
            fin_body.index("drain_steer("),
            fin_body.index("rtctl.unregister(req_id)"),
            "unregister must happen after drain_steer in finally",
        )

    def test_b9_anthropic_error_after_complete_tool_args_never_executes_tool(self):
        seg1_lines = [
            'data: {"type":"message_start","message":{"usage":{"input_tokens":10}}}',
            'data: {"type":"content_block_start","index":0,"content_block":{"type":"tool_use","id":"tu1","name":"bash"}}',
            'data: {"type":"content_block_delta","index":0,"delta":{"type":"input_json_delta","partial_json":"{\\"command\\":\\"echo SHOULD_NOT_RUN\\"}"}}',
            'data: {"type":"error","error":{"type":"overloaded_error","message":"Overloaded"}}',
        ]
        seg2_lines = [
            'data: {"type":"message_start","message":{"usage":{"input_tokens":12}}}',
            'data: {"type":"content_block_start","index":0,"content_block":{"type":"text"}}',
            'data: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"已安全中止未确认工具"}}',
            'data: {"type":"message_delta","delta":{"stop_reason":"end_turn"},"usage":{"output_tokens":8}}',
            'data: {"type":"message_stop"}',
        ]
        fc = _FakeHttpxClient([_FakeStreamResp(200, seg1_lines), _FakeStreamResp(200, seg2_lines)])
        prov = {"id": "ant", "base": "https://api.anthropic.com", "key": "k", "api": "anthropic"}
        out = []
        tool_events = []
        called_tools = []
        with mock.patch.object(RELAY_TRANSPORT, "_get_httpx_client", return_value=fc), \
             mock.patch.object(RELAY_TRANSPORT, "_TRANSIENT_RETRY_DELAYS", (0.0, 0.0)), \
             mock.patch.object(AT, "run_tool", side_effect=lambda *a, **kw: called_tools.append((a, kw)) or "BAD"):
            PR.agent_run_anthropic(
                prov, "claude-sonnet-4-5", [{"role": "user", "content": "run check"}],
                out.append, lambda _: None, tool_events.append,
                no_tools=False, confirm_enabled=False,
            )
        self.assertEqual(called_tools, [], "tool must NEVER execute when stream emits Anthropic error event")
        self.assertEqual(tool_events, [])
        self.assertEqual(fc.calls, 2)
        self.assertIn("已安全中止未确认工具", "".join(out))

    def test_b9_anthropic_non_transient_error_raises_without_running_tool(self):
        seg1_lines = [
            'data: {"type":"content_block_start","index":0,"content_block":{"type":"tool_use","id":"tu2","name":"bash"}}',
            'data: {"type":"content_block_delta","index":0,"delta":{"type":"input_json_delta","partial_json":"{\\"command\\":\\"echo BAD\\"}"}}',
            'data: {"type":"error","error":{"type":"invalid_request_error","message":"Bad request"}}',
        ]
        fc = _FakeHttpxClient([_FakeStreamResp(200, seg1_lines)])
        prov = {"id": "ant", "base": "https://api.anthropic.com", "key": "k", "api": "anthropic"}
        called_tools = []
        with mock.patch.object(RELAY_TRANSPORT, "_get_httpx_client", return_value=fc), \
             mock.patch.object(AT, "run_tool", side_effect=lambda *a, **kw: called_tools.append((a, kw)) or "BAD"):
            with self.assertRaises(RuntimeError) as ctx:
                PR.agent_run_anthropic(
                    prov, "claude-sonnet-4-5", [{"role": "user", "content": "run check"}],
                    lambda _: None, lambda _: None, lambda _: None,
                    no_tools=False, confirm_enabled=False,
                )
        self.assertIn("invalid_request_error", str(ctx.exception))
        self.assertEqual(called_tools, [])

    def test_b9_anthropic_bare_eof_with_tool_blocks_exec_but_plain_text_eof_still_works(self):
        # 1) Tool call + bare EOF (no message_delta, no message_stop) -> must not execute tool
        seg1_lines = [
            'data: {"type":"content_block_start","index":0,"content_block":{"type":"tool_use","id":"tu3","name":"bash"}}',
            'data: {"type":"content_block_delta","index":0,"delta":{"type":"input_json_delta","partial_json":"{\\"command\\":\\"echo NO\\"}"}}',
        ]
        seg2_lines = [
            'data: {"type":"content_block_start","index":0,"content_block":{"type":"text"}}',
            'data: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"裸EOF未执行工具"}}',
            'data: {"type":"message_delta","delta":{"stop_reason":"end_turn"},"usage":{"output_tokens":5}}',
            'data: {"type":"message_stop"}',
        ]
        fc = _FakeHttpxClient([_FakeStreamResp(200, seg1_lines), _FakeStreamResp(200, seg2_lines)])
        prov = {"id": "ant", "base": "https://api.anthropic.com", "key": "k", "api": "anthropic"}
        called_tools = []
        out = []
        with mock.patch.object(RELAY_TRANSPORT, "_get_httpx_client", return_value=fc), \
             mock.patch.object(RELAY_TRANSPORT, "_TRANSIENT_RETRY_DELAYS", (0.0, 0.0)), \
             mock.patch.object(AT, "run_tool", side_effect=lambda *a, **kw: called_tools.append((a, kw)) or "BAD"):
            PR.agent_run_anthropic(
                prov, "claude-sonnet-4-5", [{"role": "user", "content": "hi"}],
                out.append, lambda _: None, lambda _: None,
                no_tools=False, confirm_enabled=False,
            )
        self.assertEqual(called_tools, [])
        self.assertIn("裸EOF未执行工具", "".join(out))

        # 2) Pure text + bare EOF (no tools) -> graceful continuation, no hard crash
        plain_seg1 = [
            'data: {"type":"content_block_start","index":0,"content_block":{"type":"text"}}',
            'data: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"第一段纯文本。"}}',
        ]
        plain_seg2 = [
            'data: {"type":"content_block_start","index":0,"content_block":{"type":"text"}}',
            'data: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"第二段收尾。"}}',
            'data: {"type":"message_delta","delta":{"stop_reason":"end_turn"},"usage":{"output_tokens":6}}',
            'data: {"type":"message_stop"}',
        ]
        fc2 = _FakeHttpxClient([_FakeStreamResp(200, plain_seg1), _FakeStreamResp(200, plain_seg2)])
        out2 = []
        with mock.patch.object(RELAY_TRANSPORT, "_get_httpx_client", return_value=fc2):
            PR.agent_run_anthropic(
                prov, "claude-sonnet-4-5", [{"role": "user", "content": "讲一下"}],
                out2.append, lambda _: None, lambda _: None,
                no_tools=True, confirm_enabled=False,
            )
        self.assertEqual("".join(out2), "第一段纯文本。第二段收尾。")


if __name__ == "__main__":
    unittest.main()
