import json
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import agent_tools as AT
import providers as PR
import relay
from relay import (
    catalog,
    contracts,
    messages,
    metrics,
    proto_anthropic,
    proto_chat,
    proto_responses,
    proto_xml,
    runtime_support,
    store,
    tools_runtime,
    transport,
    wire,
)


class _FakeResp:
    def __init__(self, status_code=200, lines=None, body=b"", headers=None):
        self.status_code = status_code
        self._lines = list(lines or [])
        self._body = body
        self.headers = dict(headers or {})

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def iter_lines(self):
        for ln in self._lines:
            yield ln

    def iter_bytes(self, n=1024):
        if self._body:
            yield self._body

    def read(self):
        return self._body

    def close(self):
        pass


class _FakeClient:
    def __init__(self, resps):
        self._resps = list(resps)
        self.calls = 0
        self.bodies = []

    def stream(self, method, url, **kw):
        self.bodies.append(kw.get("json"))
        idx = self.calls
        self.calls += 1
        return self._resps[idx]


class TestPhase2RelayModularAndTechDebt(unittest.TestCase):
    def test_module_boundaries_single_exception_classes_and_lock_semantics(self):
        self.assertIs(PR.StopRequested, contracts.StopRequested)
        self.assertIs(PR.UpstreamHTTPError, contracts.UpstreamHTTPError)
        self.assertIs(PR.agent_run, proto_chat.agent_run)
        self.assertIs(PR.agent_run_xml, proto_xml.agent_run_xml)
        self.assertIs(PR.agent_run_responses, proto_responses.agent_run_responses)
        self.assertIs(PR.agent_run_anthropic, proto_anthropic.agent_run_anthropic)
        # Preserve Lock (non-reentrant) for _PROVIDERS_LOCK and RLock for _HISTORY_LOCK
        self.assertIs(type(store._PROVIDERS_LOCK), type(threading.Lock()))
        self.assertIs(type(store._HISTORY_LOCK), type(threading.RLock()))
        # Thin facade line count check
        facade_lines = (ROOT / "providers.py").read_text(encoding="utf-8").splitlines()
        self.assertLess(len(facade_lines), 220, "providers.py must remain a thin facade")

    def test_negative_control_transport_and_facade_patches_both_take_effect(self):
        orig = transport._get_httpx_client
        fc = _FakeClient([_FakeResp(200, lines=[
            'data: {"choices":[{"delta":{"content":"direct-ok"},"finish_reason":null}]}',
            'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}',
            "data: [DONE]",
        ])])
        prov = {"id": "p", "base": "https://example.invalid", "key": "k", "api": "chat"}
        out = []
        with mock.patch.object(transport, "_get_httpx_client", return_value=fc):
            PR.agent_run(prov, "m", [{"role": "user", "content": "hi"}],
                         out.append, lambda _: None, lambda _: None, no_tools=True)
        self.assertEqual(fc.calls, 1)
        self.assertEqual("".join(out), "direct-ok")
        self.assertIs(transport._get_httpx_client, orig)

        # Legacy facade patch still propagates and cleanly restores
        fc2 = _FakeClient([_FakeResp(200, lines=[
            'data: {"choices":[{"delta":{"content":"facade-ok"},"finish_reason":null}]}',
            'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}',
            "data: [DONE]",
        ])])
        out2 = []
        with mock.patch.object(PR, "_get_httpx_client", return_value=fc2):
            self.assertIs(transport._get_httpx_client(), fc2)
            PR.agent_run(prov, "m", [{"role": "user", "content": "hi"}],
                         out2.append, lambda _: None, lambda _: None, no_tools=True)
        self.assertEqual(fc2.calls, 1)
        self.assertEqual("".join(out2), "facade-ok")
        self.assertIs(transport._get_httpx_client, orig)

    def test_tech_debt_1_upstream_http_error_status_vs_code_strictly_separate(self):
        # status (HTTP int) and code (business error str) must NOT alias each other
        err = contracts.UpstreamHTTPError(503, "catalog unavailable", code="model_catalog_unavailable")
        self.assertEqual(err.status, 503)
        self.assertEqual(err.code, "model_catalog_unavailable")
        self.assertFalse(transport._is_transient_http_err(err), "503 + model_catalog_unavailable must not auto-retry")

        # 403 + provider_not_in_key_scope must match exc.status (not exc.code) and drop tool_choice only
        err_403 = contracts.UpstreamHTTPError(
            403, '{"error":{"code":"provider_not_in_key_scope","message":"scope"}}',
            code="provider_not_in_key_scope",
        )
        seen_bodies = []

        def fake_oai(url, hdr, body, *a, **kw):
            seen_bodies.append(dict(body))
            if len(seen_bodies) == 1:
                raise err_403
            return "recovered", [], {"in": 10, "out": 5, "_finish_reason": "stop", "_saw_done": True}

        prov = {"id": "p", "base": "https://example.invalid", "key": "k", "api": "chat"}
        out = []
        with mock.patch.object(wire, "_oai_stream", side_effect=fake_oai):
            PR.agent_run(prov, "m", [{"role": "user", "content": "check"}],
                         out.append, lambda _: None, lambda _: None, no_tools=False, confirm_enabled=False)
        self.assertEqual(len(seen_bodies), 2)
        self.assertIn("tool_choice", seen_bodies[0])
        self.assertNotIn("tool_choice", seen_bodies[1])
        self.assertIn("tools", seen_bodies[1], "tools must never be silently dropped")

    def test_tech_debt_2_anthropic_thinking_and_signature_history_roundtrip(self):
        seg1_lines = [
            'data: {"type":"message_start","message":{"usage":{"input_tokens":20}}}',
            'data: {"type":"content_block_start","index":0,"content_block":{"type":"thinking","thinking":""}}',
            'data: {"type":"content_block_delta","index":0,"delta":{"type":"thinking_delta","thinking":"step 1 reasoning"}}',
            'data: {"type":"content_block_delta","index":0,"delta":{"type":"signature_delta","signature":"sig_abc123"}}',
            'data: {"type":"content_block_start","index":1,"content_block":{"type":"redacted_thinking","data":"red_xyz"}}',
            'data: {"type":"content_block_start","index":2,"content_block":{"type":"tool_use","id":"tu_1","name":"read_file"}}',
            'data: {"type":"content_block_delta","index":2,"delta":{"type":"input_json_delta","partial_json":"{\\"path\\":\\"/tmp/a\\"}"}}',
            'data: {"type":"message_delta","delta":{"stop_reason":"tool_use"},"usage":{"output_tokens":30}}',
            'data: {"type":"message_stop"}',
        ]
        seg2_lines = [
            'data: {"type":"message_start","message":{"usage":{"input_tokens":40}}}',
            'data: {"type":"content_block_start","index":0,"content_block":{"type":"text"}}',
            'data: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"final answer"}}',
            'data: {"type":"message_delta","delta":{"stop_reason":"end_turn"},"usage":{"output_tokens":10}}',
            'data: {"type":"message_stop"}',
        ]
        fc = _FakeClient([_FakeResp(200, lines=seg1_lines), _FakeResp(200, lines=seg2_lines)])
        prov = {"id": "ant", "base": "https://api.anthropic.com", "key": "k", "api": "anthropic"}
        out = []
        with mock.patch.object(transport, "_get_httpx_client", return_value=fc), \
             mock.patch.object(AT, "run_tool", return_value="file content"):
            PR.agent_run_anthropic(
                prov, "claude-sonnet-4-5", [{"role": "user", "content": "read"}],
                out.append, lambda _: None, lambda _: None,
                effort="high", no_tools=False, confirm_enabled=False,
            )
        self.assertEqual(fc.calls, 2)
        self.assertEqual("".join(out), "final answer")
        sent_msgs = fc.bodies[1]["messages"]
        asst_msg = next(m for m in sent_msgs if m.get("role") == "assistant")
        blocks = asst_msg["content"]
        self.assertEqual(blocks[0], {"type": "thinking", "thinking": "step 1 reasoning", "signature": "sig_abc123"})
        self.assertEqual(blocks[1], {"type": "redacted_thinking", "data": "red_xyz"})
        self.assertEqual(blocks[2]["type"], "tool_use")
        self.assertEqual(blocks[2]["id"], "tu_1")

    def test_tech_debt_3_elide_watermark_bounded_and_no_id_seq_pollution(self):
        messages.clear_elide_watermark()
        try:
            seq = [{"role": "user", "content": "x" * 2000}] * 6
            # Without explicit session_id: must never store id(seq) in _ELIDE_WATERMARK
            messages._mask_old_tool_outputs(seq, elide_threshold_chars=1000)
            self.assertEqual(messages._ELIDE_WATERMARK, {})

            # With explicit session_id: stored & cleanable
            messages._mask_old_tool_outputs(seq, session_id="sess-elide-1", elide_threshold_chars=1000)
            self.assertIn("sess-elide-1", messages._ELIDE_WATERMARK)
            messages.clear_elide_watermark("sess-elide-1")
            self.assertNotIn("sess-elide-1", messages._ELIDE_WATERMARK)

            # Bounded at 128 entries
            for i in range(150):
                messages._set_elide_watermark(f"s-{i}", 95000 + i)
            self.assertLessEqual(len(messages._ELIDE_WATERMARK), 128)
            self.assertNotIn("s-0", messages._ELIDE_WATERMARK)
            self.assertIn("s-149", messages._ELIDE_WATERMARK)
        finally:
            messages.clear_elide_watermark()

    def test_tech_debt_4_dead_legacy_conn_pool_removed(self):
        for dead in ("_POOL_LOCAL", "_thread_pool", "_get_conn", "_drop_conn"):
            self.assertFalse(hasattr(transport, dead), f"{dead} should be removed from relay.transport")
            self.assertFalse(hasattr(PR, dead), f"{dead} should be removed from providers")


if __name__ == "__main__":
    unittest.main()
