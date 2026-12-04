import json
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import providers as PR
from relay import transport as RELAY_TRANSPORT


CF_502_HTML = b"""<!DOCTYPE html>
<!--[if lt IE 7]> <html class="no-js ie6 oldie" lang="en-US"> <![endif]-->
<!--[if gt IE 8]><!--> <html class="no-js" lang="en-US"> <!--<![endif]-->
<head><title>example.com | 502: Bad gateway</title></head>
<body>Cloudflare Ray ID: <strong>9ab12345cdef6789</strong></body></html>"""


class _FakeResp:
    def __init__(self, status_code, body_bytes=b"", lines=None, headers=None):
        self.status_code = status_code
        self._body = body_bytes
        self._lines = list(lines or [])
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def iter_bytes(self, chunk_size=1024):
        for i in range(0, len(self._body), chunk_size):
            yield self._body[i:i + chunk_size]

    def iter_lines(self):
        for ln in self._lines:
            yield ln

    def close(self):
        pass


class _FakeClient:
    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = 0

    def stream(self, method, url, **kwargs):
        self.calls += 1
        return self._responses.pop(0)


class TestTransient502Retry(unittest.TestCase):
    def test_clean_cloudflare_html_error(self):
        exc = PR._parse_http_err(502, CF_502_HTML)
        self.assertEqual(exc.status, 502)
        self.assertNotIn("<!DOCTYPE html>", str(exc))
        self.assertIn("502: Bad gateway", str(exc))
        self.assertIn("9ab12345cdef6789", str(exc))

    def test_json_error_preserved_untouched(self):
        raw = json.dumps({"error": {"code": "model_catalog_unavailable", "message": "no accounts"}}).encode()
        exc = PR._parse_http_err(503, raw)
        self.assertEqual(exc.status, 503)
        self.assertEqual(exc.code, "model_catalog_unavailable")
        self.assertFalse(PR._is_transient_http_err(exc))

    def test_oai_stream_retries_502_and_succeeds(self):
        ok_lines = [
            'data: {"choices":[{"delta":{"content":"恢复成功"},"finish_reason":null}]}',
            'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}',
            "data: [DONE]",
        ]
        fc = _FakeClient([
            _FakeResp(502, CF_502_HTML),
            _FakeResp(504, b"<html><title>504 Gateway Time-out</title></html>"),
            _FakeResp(200, lines=ok_lines),
        ])
        chunks = []
        with patch.object(RELAY_TRANSPORT, "_get_httpx_client", return_value=fc), \
             patch.object(RELAY_TRANSPORT, "_TRANSIENT_RETRY_DELAYS", (0.0, 0.0, 0.0)):
            txt, tcs, usage = PR._oai_stream(
                "https://relay.test/v1/chat/completions",
                {}, {"model": "test"}, chunks.append, lambda _: None,
            )
        self.assertEqual(fc.calls, 3)
        self.assertEqual(txt, "恢复成功")
        self.assertEqual(chunks, ["恢复成功"])

    def test_oai_stream_exhausted_502_raises_clean_error(self):
        fc = _FakeClient([_FakeResp(502, CF_502_HTML) for _ in range(4)])
        with patch.object(RELAY_TRANSPORT, "_get_httpx_client", return_value=fc), \
             patch.object(RELAY_TRANSPORT, "_TRANSIENT_RETRY_DELAYS", (0.0, 0.0, 0.0)):
            with self.assertRaises(PR.UpstreamHTTPError) as ctx:
                PR._oai_stream(
                    "https://relay.test/v1/chat/completions",
                    {}, {"model": "test"}, lambda _: None, lambda _: None,
                )
        self.assertEqual(fc.calls, 4)
        self.assertEqual(ctx.exception.status, 502)
        self.assertIn("已自动重试 3 次", str(ctx.exception))
        self.assertNotIn("<!DOCTYPE html>", str(ctx.exception))

    def test_oai_stream_does_not_retry_400_or_429(self):
        for st in (400, 429):
            fc = _FakeClient([_FakeResp(st, b'{"error":{"code":"rate_limit"}}')])
            with patch.object(RELAY_TRANSPORT, "_get_httpx_client", return_value=fc), \
                 patch.object(RELAY_TRANSPORT, "_TRANSIENT_RETRY_DELAYS", (0.0, 0.0, 0.0)):
                with self.assertRaises(PR.UpstreamHTTPError) as ctx:
                    PR._oai_stream(
                        "https://relay.test/v1/chat/completions",
                        {}, {"model": "test"}, lambda _: None, lambda _: None,
                    )
            self.assertEqual(fc.calls, 1)
            self.assertEqual(ctx.exception.status, st)

    def test_oai_stream_stop_cancels_retry_immediately(self):
        fc = _FakeClient([_FakeResp(502, CF_502_HTML), _FakeResp(200, lines=[])])
        stopped = [False]
        def should_stop():
            if fc.calls >= 1:
                stopped[0] = True
            return stopped[0]
        with patch.object(RELAY_TRANSPORT, "_get_httpx_client", return_value=fc), \
             patch.object(RELAY_TRANSPORT, "_TRANSIENT_RETRY_DELAYS", (5.0,)):
            with self.assertRaises(PR.StopRequested):
                PR._oai_stream(
                    "https://relay.test/v1/chat/completions",
                    {}, {"model": "test"}, lambda _: None, lambda _: None,
                    should_stop=should_stop,
                )
        self.assertEqual(fc.calls, 1)

    def test_responses_stream_retries_502_and_succeeds(self):
        ok_lines = [
            'data: {"type":"response.output_text.delta","delta":"OK"}',
            'data: {"type":"response.completed","response":{"status":"completed","usage":{"input_tokens":1,"output_tokens":1}}}',
        ]
        fc = _FakeClient([
            _FakeResp(502, CF_502_HTML),
            _FakeResp(200, lines=ok_lines),
        ])
        chunks = []
        with patch.object(RELAY_TRANSPORT, "_get_httpx_client", return_value=fc), \
             patch.object(RELAY_TRANSPORT, "_TRANSIENT_RETRY_DELAYS", (0.0, 0.0, 0.0)):
            txt, calls, usage = PR._responses_stream(
                "https://relay.test/v1/responses",
                {}, {"model": "test"}, chunks.append, lambda _: None,
            )
        self.assertEqual(fc.calls, 2)
        self.assertEqual(txt, "OK")

    def test_stream_incomplete_zero_output_retries_and_recovers(self):
        err_lines = [
            'data: {"error":{"code":"stream_incomplete","message":"The upstream stream ended without a finish_reason; the response may be incomplete. Retry the request."}}',
        ]
        ok_lines = [
            'data: {"choices":[{"delta":{"content":"续命成功"},"finish_reason":null}]}',
            'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}',
            "data: [DONE]",
        ]
        fc = _FakeClient([
            _FakeResp(200, lines=err_lines),
            _FakeResp(200, lines=err_lines),
            _FakeResp(200, lines=ok_lines),
        ])
        chunks = []
        with patch.object(RELAY_TRANSPORT, "_get_httpx_client", return_value=fc), \
             patch.object(RELAY_TRANSPORT, "_TRANSIENT_RETRY_DELAYS", (0.0, 0.0, 0.0)):
            txt, tcs, usage = PR._oai_stream(
                "https://relay.test/v1/chat/completions",
                {}, {"model": "gemini-4-carbon"}, chunks.append, lambda _: None,
            )
        self.assertEqual(fc.calls, 3)
        self.assertEqual(txt, "续命成功")
        self.assertFalse(usage.get("_stream_incomplete"))

    def test_stream_incomplete_zero_output_exhausted_raises_clean_error(self):
        err_lines = [
            'data: {"error":{"code":"stream_incomplete","message":"The upstream stream ended without a finish_reason; the response may be incomplete. Retry the request."}}',
        ]
        fc = _FakeClient([_FakeResp(200, lines=err_lines) for _ in range(4)])
        with patch.object(RELAY_TRANSPORT, "_get_httpx_client", return_value=fc), \
             patch.object(RELAY_TRANSPORT, "_TRANSIENT_RETRY_DELAYS", (0.0, 0.0, 0.0)):
            with self.assertRaises(RuntimeError) as ctx:
                PR._oai_stream(
                    "https://relay.test/v1/chat/completions",
                    {}, {"model": "gemini-4-carbon"}, lambda _: None, lambda _: None,
                )
        self.assertEqual(fc.calls, 4)
        self.assertIn("stream_incomplete", str(ctx.exception))
        self.assertIn("已自动重试 3 次", str(ctx.exception))

    def test_non_transient_stream_error_raises_immediately(self):
        err_lines = [
            'data: {"error":{"code":"invalid_api_key","message":"bad key"}}',
        ]
        fc = _FakeClient([_FakeResp(200, lines=err_lines)])
        with patch.object(RELAY_TRANSPORT, "_get_httpx_client", return_value=fc), \
             patch.object(RELAY_TRANSPORT, "_TRANSIENT_RETRY_DELAYS", (0.0, 0.0, 0.0)):
            with self.assertRaises(RuntimeError) as ctx:
                PR._oai_stream(
                    "https://relay.test/v1/chat/completions",
                    {}, {"model": "test"}, lambda _: None, lambda _: None,
                )
        self.assertEqual(fc.calls, 1)
        self.assertIn("invalid_api_key", str(ctx.exception))

    def test_4c_long_thinking_stream_incomplete_auto_handoffs_seamlessly(self):
        # 精确复现 4C：思考 49,353 字后上游发出 stream_incomplete，必须自动走 ContinuationController 交接完成，不报错、不丢失思考！
        big_think = ("Step audit finding x = 42, verified rule #7.\n" * 1200)[:49353]
        seg1_lines = [
            "data: " + json.dumps({"choices": [{"delta": {"reasoning_content": big_think[:25000]}, "finish_reason": None}]}),
            "data: " + json.dumps({"choices": [{"delta": {"reasoning_content": big_think[25000:]}, "finish_reason": None}]}),
            'data: {"error":{"code":"stream_incomplete","message":"The upstream stream ended without a finish_reason; the response may be incomplete. Retry the request."}}',
        ]
        seg2_lines = [
            'data: {"choices":[{"delta":{"content":"已承接前 49353 字推导，最终结论：全部通过。"},"finish_reason":null}]}',
            'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}',
            "data: [DONE]",
        ]
        seen_bodies = []

        class _CapClient(_FakeClient):
            def stream(self, method, url, **kwargs):
                seen_bodies.append(kwargs.get("json"))
                return super().stream(method, url, **kwargs)

        fc = _CapClient([_FakeResp(200, lines=seg1_lines), _FakeResp(200, lines=seg2_lines)])
        prov = {"id": "surplus", "base": "https://api.surplusintelligence.ai", "key": "k", "distill": False}
        out, thinks = [], []
        with patch.object(RELAY_TRANSPORT, "_get_httpx_client", return_value=fc), \
             patch.object(RELAY_TRANSPORT, "_TRANSIENT_RETRY_DELAYS", (0.0, 0.0, 0.0)):
            total = PR.agent_run(
                prov, "gemini-4-carbon", [{"role": "user", "content": "请深度审计"}],
                out.append, thinks.append, lambda _: None,
                no_tools=True, confirm_enabled=False,
            )
        self.assertEqual(fc.calls, 2)
        self.assertIn("最终结论：全部通过", "".join(out))
        self.assertEqual(len("".join(thinks)), 49353)
        self.assertEqual(total.get("segments"), 2)
        handoff_msg = seen_bodies[1]["messages"][-1]["content"]
        self.assertIn("RUNTIME HANDOFF", handoff_msg)
        self.assertIn("verified rule #7", handoff_msg)

    def test_partial_text_stream_incomplete_auto_stitches_without_error(self):
        seg1 = "第一章：完整安全审计结论。\n第二章：关键安全修复清单如下："
        seg2 = "第二章：关键安全修复清单如下：1) 修 cgroup；2) 修护盾。"
        seg1_lines = [
            "data: " + json.dumps({"choices": [{"delta": {"content": seg1}, "finish_reason": None}]}),
            'data: {"error":{"code":"stream_incomplete","message":"The upstream stream ended without a finish_reason"}}',
        ]
        seg2_lines = [
            "data: " + json.dumps({"choices": [{"delta": {"content": seg2}, "finish_reason": None}]}),
            'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}',
            "data: [DONE]",
        ]
        fc = _FakeClient([_FakeResp(200, lines=seg1_lines), _FakeResp(200, lines=seg2_lines)])
        prov = {"id": "surplus", "base": "https://api.surplusintelligence.ai", "key": "k", "distill": False}
        out = []
        with patch.object(RELAY_TRANSPORT, "_get_httpx_client", return_value=fc), \
             patch.object(RELAY_TRANSPORT, "_TRANSIENT_RETRY_DELAYS", (0.0, 0.0, 0.0)):
            PR.agent_run(
                prov, "gemini-4-carbon", [{"role": "user", "content": "写报告"}],
                out.append, lambda _: None, lambda _: None,
                no_tools=True, confirm_enabled=False,
            )
        self.assertEqual(fc.calls, 2)
        # SeamAligner follows lossless preserve_unverified contract (no speculative deletion
        # without an authenticated replay offset; see test_continuation_engine.py &
        # test_continuation_integration.py). Verify automatic seamless continuation without error.
        self.assertEqual("".join(out), seg1 + seg2)
        self.assertIn("1) 修 cgroup；2) 修护盾。", "".join(out))

    def test_stream_incomplete_never_executes_unconfirmed_tool_call(self):
        # 即使工具参数恰好凑成了合法 JSON，只要流以 stream_incomplete 异常结束，绝不可直接执行未确认工具
        seg1_lines = [
            'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"c1","type":"function","function":{"name":"bash","arguments":"{\\"command\\":\\"rm -rf /tmp/nope\\"}"}}]},"finish_reason":null}]}',
            'data: {"error":{"code":"stream_incomplete","message":"The upstream stream ended without a finish_reason"}}',
        ]
        seg2_lines = [
            'data: {"choices":[{"delta":{"content":"已安全中止未确认调用"},"finish_reason":null}]}',
            'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}',
            "data: [DONE]",
        ]
        fc = _FakeClient([_FakeResp(200, lines=seg1_lines), _FakeResp(200, lines=seg2_lines)])
        prov = {"id": "surplus", "base": "https://api.surplusintelligence.ai", "key": "k", "distill": False}
        tool_events = []
        out = []
        with patch.object(RELAY_TRANSPORT, "_get_httpx_client", return_value=fc), \
             patch.object(RELAY_TRANSPORT, "_TRANSIENT_RETRY_DELAYS", (0.0, 0.0, 0.0)):
            PR.agent_run(
                prov, "gemini-4-carbon", [{"role": "user", "content": "检查"}],
                out.append, lambda _: None, tool_events.append,
                no_tools=False, confirm_enabled=False,
            )
        self.assertEqual(fc.calls, 2)
        self.assertEqual(tool_events, [])
        self.assertIn("已安全中止未确认调用", "".join(out))

    def test_midstream_network_drop_after_thinking_is_salvaged_and_handed_off(self):
        import httpx

        class _DropResp(_FakeResp):
            def iter_lines(self):
                yield "data: " + json.dumps({"choices": [{"delta": {"reasoning_content": "deep check " * 2000}, "finish_reason": None}]})
                raise httpx.ReadError("connection reset mid-stream")

        ok_lines = [
            'data: {"choices":[{"delta":{"content":"断连后成功接力完成"},"finish_reason":null}]}',
            'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}',
            "data: [DONE]",
        ]
        fc = _FakeClient([_DropResp(200), _FakeResp(200, lines=ok_lines)])
        prov = {"id": "surplus", "base": "https://api.surplusintelligence.ai", "key": "k", "distill": False}
        out = []
        with patch.object(RELAY_TRANSPORT, "_get_httpx_client", return_value=fc), \
             patch.object(RELAY_TRANSPORT, "_TRANSIENT_RETRY_DELAYS", (0.0, 0.0, 0.0)):
            PR.agent_run(
                prov, "gemini-4-carbon", [{"role": "user", "content": "继续分析"}],
                out.append, lambda _: None, lambda _: None,
                no_tools=True, confirm_enabled=False,
            )
        self.assertEqual(fc.calls, 2)
        self.assertIn("断连后成功接力完成", "".join(out))

    def test_server_partial_resume_draft_and_legacy_iserror_rescue(self):
        import server as SRV

        # 1) 纯空报错不生成草稿
        self.assertEqual(SRV._build_partial_resume_draft("> ⚠️ 请求未完成：502", "", []), "")
        # 2) 4C 历史已落盘的 isError + 49,353 字思考能被完整抽成断点草稿
        big_think = ("关键结论 A：cgroup 递归嵌套必须平级隔离。\n" * 1500)[:49353]
        draft = SRV._build_partial_resume_draft(
            "> ⚠️ 请求未完成：上游流错误: [stream_incomplete]",
            big_think,
            [{"title": "read_file: tool_broker.py", "status": "completed"}],
        )
        self.assertIn("read_file: tool_broker.py", draft)
        self.assertIn("cgroup 递归嵌套", draft)
        self.assertLessEqual(len(draft), 16000)
        # 3) 剥离尾部报错横幅但保留其前已输出正文
        cleaned = SRV._strip_error_banner("已有正文结论\n\n> ⚠️ 请求未完成：502 Bad Gateway")
        self.assertEqual(cleaned, "已有正文结论")


if __name__ == "__main__":
    unittest.main()
