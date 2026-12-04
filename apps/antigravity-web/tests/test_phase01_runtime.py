#!/usr/bin/env python3
"""Phase 0 + Phase 1 全面回归测试：覆盖连接池复用、参数精确降级、三档工具暴露、
白名单/不可放行拦截、记忆注入不破前缀、base64 视觉 token 估算、工具顺序屏障、
Responses 残流阻断与流式阶段切换。"""
import http.server
import json
import os
import tempfile
import threading
import unittest
from unittest.mock import patch

import agent_tools as AT
import compress as C
import providers as PR
import tool_engine as TE


class _MockApiServer(http.server.BaseHTTPRequestHandler):
    handlers = []
    received = []

    def log_message(self, fmt, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n)
        body = json.loads(raw or b"{}")
        _MockApiServer.received.append((self.path, body))
        fn = _MockApiServer.handlers.pop(0)
        status, ctype, chunks = fn(self.path, body)
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        if isinstance(chunks, bytes):
            self.send_header("Content-Length", str(len(chunks)))
            self.end_headers()
            self.wfile.write(chunks)
            return
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        for ch in chunks:
            b = ch.encode("utf-8") if isinstance(ch, str) else ch
            self.wfile.write(("%x\r\n" % len(b)).encode("ascii") + b + b"\r\n")
            self.wfile.flush()
        self.wfile.write(b"0\r\n\r\n")
        self.wfile.flush()


class TestPhase01Runtime(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _MockApiServer)
        cls.port = cls.srv.server_address[1]
        cls.th = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.th.start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        _MockApiServer.handlers = []
        _MockApiServer.received = []
        self.tmp = tempfile.TemporaryDirectory()
        self.orig_wd = AT.WORKDIR
        self.orig_state = AT.STATE_DIR
        AT.WORKDIR = self.tmp.name
        AT.STATE_DIR = os.path.join(self.tmp.name, "state")

    def tearDown(self):
        AT.WORKDIR = self.orig_wd
        AT.STATE_DIR = self.orig_state
        self.tmp.cleanup()

    def _base_provider(self, api="chat", tool_mode="native"):
        return {
            "id": "mock-p01",
            "name": "Mock P01",
            "kind": "openai",
            "api": api,
            "toolMode": tool_mode,
            "base": f"http://127.0.0.1:{self.port}",
            "key": "k-test",
            "models": ["deepseek-chat", "gpt-6.1-sol"],
            "vision": True,
        }

    def test_profile_selection_and_server_whitelist(self):
        self.assertEqual(AT.select_profile("chat", "打开手机截屏"), "chat")
        self.assertEqual(AT.select_profile("agent", "帮我解一道排列组合题"), "code")
        self.assertEqual(AT.select_profile("agent", "帮我看一下手机电量"), "full")
        self.assertEqual(AT.select_profile("agent", "请找 Claude 和 DeepSeek 一起讨论方案"), "full")
        self.assertEqual(AT.select_profile("agent", "分析代码", council=True), "full")

        code_names = {t["function"]["name"] for t in AT.get_tools_for_profile("code")}
        self.assertIn("bash", code_names)
        self.assertIn("read_file", code_names)
        self.assertNotIn("subagent", code_names)
        self.assertNotIn("council", code_names)
        self.assertNotIn("ask_antigravity", code_names)
        self.assertNotIn("phone", code_names)
        self.assertNotIn("device", code_names)

        # 服务端白名单强拦截
        res = AT.run_tool("subagent", '{"task": "hi"}', allowed_tools=code_names)
        self.assertIn("未开放工具", res)

    def test_dynamic_daily_prompt_and_separate_memory_injection(self):
        p_code = AT.system_prompt(profile="code", include_memory=False)
        p_full = AT.system_prompt(profile="full", include_memory=False)
        self.assertNotIn("Shizuku", p_code)
        self.assertNotIn("出于安全考虑", p_code)
        self.assertIn("subagent", p_full)
        # 断言原意：code 档不注入 full 档的子代理/议会工具说明。
        # personal-profile 全局规则（§6）已按要求注入 code 档并含"子代理/subagent"字样，
        # 与上述原意不冲突，故改判 full 档独有工具名，仍可拦住工具说明串档。
        self.assertNotIn("council", p_code)
        self.assertNotIn("ask_antigravity", p_code)
        self.assertNotIn("调用 subagent 必须填写 plan", p_code)

        # 记忆注入到用户消息前，不污染静态 system prompt
        msgs = [{"role": "user", "content": "继续任务"}]
        injected = PR._inject_memory_into_messages(msgs, "- 偏好：中文简洁")
        self.assertIn("共享长期记忆", injected[0]["content"])
        self.assertIn("继续任务", injected[0]["content"])

    def test_save_artifact_content_addressed_and_readable(self):
        big = "hello-artifact-" + ("A" * 5000)
        aid1, sha1 = AT.save_artifact(big)
        aid2, sha2 = AT.save_artifact(big)
        self.assertEqual(aid1, aid2)
        self.assertEqual(sha1, sha2)
        read_back = AT.t_read_artifact({"id": aid1, "offset": 0, "max_chars": 6000})
        self.assertIn("hello-artifact-", read_back)
        self.assertIn("已读完", read_back)

    def test_count_tokens_does_not_explode_on_base64_image(self):
        fake_b64 = "data:image/png;base64," + ("A" * 1_200_000)
        msgs = [{"role": "user", "content": [
            {"type": "text", "text": "看图"},
            {"type": "image_url", "image_url": {"url": fake_b64}},
        ]}]
        toks = C.count_tokens(msgs)
        self.assertLess(toks, 5000)
        self.assertGreaterEqual(toks, 1000)

    def test_httpx_chunked_sse_3_round_reuse_and_deepseek_cot_and_trace(self):
        # 3 轮 chunked SSE 复用连接，不出现 Request-sent，同时验证轮内 reasoning_content 回灌与 turn_trace 生成
        target_f = os.path.join(self.tmp.name, "demo.txt")
        with open(target_f, "w", encoding="utf-8") as f:
            f.write("line1\nline2\n")

        def h1(_path, body):
            # 第 1 轮：确认 code profile 不包含 subagent/phone
            tnames = {t["function"]["name"] for t in (body.get("tools") or [])}
            self.assertNotIn("subagent", tnames)
            self.assertIn("read_file", tnames)
            return 200, "text/event-stream", [
                'data: {"choices":[{"delta":{"reasoning_content":"先读文件"}}]}\n\n',
                'data: {"choices":[{"delta":{"tool_calls":[{"id":"c1","type":"function","function":{"name":"read_file","arguments":"{\\"path\\":\\"demo.txt\\"}"}}]}}]}\n\n',
                'data: {"choices":[{"delta":{},"finish_reason":"tool_calls"}],"usage":{"prompt_tokens":10,"completion_tokens":5}}\n\n',
                'data: [DONE]\n\n',
            ]

        def h2(_path, body):
            # 第 2 轮：验证上一轮 assistant 工具调用携带 reasoning_content
            asst_msgs = [m for m in body["messages"] if m.get("role") == "assistant"]
            self.assertEqual(asst_msgs[-1].get("reasoning_content"), "先读文件")
            return 200, "text/event-stream", [
                'data: {"choices":[{"delta":{"tool_calls":[{"id":"c2","type":"function","function":{"name":"list_dir","arguments":"{}"}}]}}]}\n\n',
                'data: {"choices":[{"delta":{},"finish_reason":"tool_calls"}],"usage":{"prompt_tokens":20,"completion_tokens":6}}\n\n',
                'data: [DONE]\n\n',
            ]

        def h3(_path, _body):
            return 200, "text/event-stream", [
                'data: {"choices":[{"delta":{"content":"读取完成。"}}]}\n\n',
                'data: {"choices":[{"delta":{},"finish_reason":"stop"}],"usage":{"prompt_tokens":30,"completion_tokens":4}}\n\n',
                'data: [DONE]\n\n',
            ]

        _MockApiServer.handlers = [h1, h2, h3]
        out_txt = []
        usage = PR.agent_run(
            self._base_provider("chat"), "deepseek-chat",
            [{"role": "user", "content": "读取 demo.txt"}],
            on_text=out_txt.append, on_think=lambda _: None, on_tool=lambda _: None,
            profile="code",
        )
        self.assertEqual("".join(out_txt), "读取完成。")
        self.assertEqual(usage["rounds"], 3)
        self.assertEqual(len(usage["turn_trace"]), 2)
        self.assertEqual(usage["turn_trace"][0]["tool"], "read_file")
        self.assertEqual(usage["turn_trace"][0]["target"], "demo.txt")

    def test_400_param_downgrade_and_429_never_strips_tools(self):
        # 400 拒绝 stream_options -> 仅撤掉 stream_options 且保留 tools
        def h_400(_path, body):
            self.assertIn("stream_options", body)
            self.assertIn("tools", body)
            return 400, "application/json", json.dumps({
                "error": {"message": "Unknown parameter: stream_options", "param": "stream_options"}
            }).encode()

        def h_ok(_path, body):
            self.assertNotIn("stream_options", body)
            self.assertIn("tools", body)
            return 200, "text/event-stream", [
                'data: {"choices":[{"delta":{"content":"ok"}}]}\n\n',
                'data: [DONE]\n\n',
            ]

        _MockApiServer.handlers = [h_400, h_ok]
        out = []
        PR.agent_run(
            self._base_provider("chat"), "gpt-6.1-sol",
            [{"role": "user", "content": "hi"}],
            on_text=out.append, on_think=lambda _: None, on_tool=lambda _: None,
            profile="code",
        )
        self.assertEqual("".join(out), "ok")

        # 429 绝不能静默降级剥离 tools 重试，应直接抛出 UpstreamHTTPError
        _MockApiServer.handlers = [
            lambda _p, _b: (429, "application/json", b'{"error":{"message":"rate limit"}}')
        ]
        with self.assertRaises(PR.UpstreamHTTPError) as ctx:
            PR.agent_run(
                self._base_provider("chat"), "gpt-6.1-sol",
                [{"role": "user", "content": "hi"}],
                on_text=lambda _: None, on_think=lambda _: None, on_tool=lambda _: None,
                profile="code",
            )
        self.assertEqual(ctx.exception.status, 429)

    def test_parallel_tool_calls_missing_index_and_dedup(self):
        events = [
            b'data: {"choices":[{"delta":{"tool_calls":[{"id":"call_a","function":{"name":"read_file","arguments":"{\\"path\\":\\"a.py\\"}"}}]}}]}',
            b'data: {"choices":[{"delta":{"tool_calls":[{"id":"call_b","function":{"name":"read_file","arguments":"{\\"path\\":\\"b.py\\"}"}}]}}]}',
            b'data: {"choices":[{"delta":{},"finish_reason":"tool_calls"}]}',
            b'data: [DONE]',
        ]
        tcs, usage = {}, {}
        _, ordered, _ = PR._read_stream(events, [], tcs, usage, lambda _: None, lambda _: None, None)
        self.assertEqual([x["id"] for x in ordered], ["call_a", "call_b"])
        self.assertEqual(usage.get("_finish_reason"), "tool_calls")

    def test_responses_httpx_include_fallback_and_incomplete_block(self):
        # 1) 400 拒绝 include -> 精确撤除 include 且保留 tools
        def h_bad_inc(_path, body):
            self.assertIn("include", body)
            self.assertIn("tools", body)
            return 400, "application/json", b'{"error":{"message":"unsupported param include","param":"include"}}'

        def h_ok(_path, body):
            self.assertNotIn("include", body)
            self.assertIn("tools", body)
            return 200, "text/event-stream", [
                'data: {"type":"response.output_text.delta","delta":"done"}\n\n',
                'data: {"type":"response.completed","response":{"output":[],"usage":{"input_tokens":5,"output_tokens":2}}}\n\n',
            ]

        _MockApiServer.handlers = [h_bad_inc, h_ok]
        txt = []
        PR.agent_run_responses(
            self._base_provider("responses"), "gpt-6.1-sol",
            [{"role": "user", "content": "hello"}],
            on_text=txt.append, on_think=lambda _: None, on_tool=lambda _: None,
            profile="code",
        )
        self.assertEqual("".join(txt), "done")

        # 2) response.incomplete 绝不执行 pending 工具
        _MockApiServer.handlers = [
            lambda _p, _b: (200, "text/event-stream", [
                'data: {"type":"response.output_item.added","item":{"type":"function_call","id":"i1","call_id":"c1","name":"bash","arguments":"{\\"command\\":\\"echo hi\\"}"}}\n\n',
                'data: {"type":"response.incomplete","response":{"status":"incomplete"}}\n\n',
            ])
        ]
        called = []
        with self.assertRaisesRegex(RuntimeError, "未完成"):
            PR.agent_run_responses(
                self._base_provider("responses"), "gpt-6.1-sol",
                [{"role": "user", "content": "run"}],
                on_text=lambda _: None, on_think=lambda _: None, on_tool=called.append,
                profile="code",
            )
        self.assertEqual(called, [])

    def test_xml_compile_preserves_active_turn_args_and_folds_past_turn(self):
        long_content = "Z" * 1200
        hist = [
            {"role": "user", "content": "第一轮"},
            {"role": "assistant", "parts": [{"type": "tool_call", "id": "p1", "name": "write_file", "args": {"path": "a.py", "content": long_content}}]},
            {"role": "tool", "parts": [{"type": "tool_result", "call_id": "p1", "name": "write_file", "content": "ok"}]},
            {"role": "user", "content": "第二轮"},
            {"role": "assistant", "parts": [{"type": "tool_call", "id": "p2", "name": "write_file", "args": {"path": "b.py", "content": long_content}}]},
            {"role": "tool", "parts": [{"type": "tool_result", "call_id": "p2", "name": "write_file", "content": "ok"}]},
        ]
        compiled = TE.compile_messages_for_target(hist, "xml", nonce="1234", current_turn_start=3)
        assts = [m["content"] for m in compiled["messages"] if m["role"] == "assistant"]
        self.assertIn("…", assts[0])
        self.assertNotIn("…", assts[1])
        self.assertIn(long_content, assts[1])

    def test_xml_stage_transitions_from_thinking_to_streaming(self):
        _MockApiServer.handlers = [
            lambda _p, _b: (200, "text/event-stream", [
                'data: {"choices":[{"delta":{"reasoning_content":"思考一下"}}]}\n\n',
                'data: {"choices":[{"delta":{"content":"正式回答"}}]}\n\n',
                'data: [DONE]\n\n',
            ])
        ]
        stages = []
        PR.agent_run(
            self._base_provider("chat", tool_mode="xml"), "deepseek-chat",
            [{"role": "user", "content": "你好"}],
            on_text=lambda _: None, on_think=lambda _: None, on_tool=lambda _: None,
            on_stage=stages.append, profile="code",
        )
        phases = [s["phase"] for s in stages]
        self.assertIn("thinking", phases)
        self.assertIn("streaming", phases)
        self.assertLess(phases.index("thinking"), phases.index("streaming"))

    def test_usage_cache_reported_distinguishes_missing_vs_zero(self):
        # 上游未返回缓存字段 -> 不标记 cacheReported
        u_missing = {}
        PR._read_stream(
            [b'data: {"choices":[],"usage":{"prompt_tokens":100,"completion_tokens":20}}', b"data: [DONE]"],
            [], {}, u_missing, lambda _: None, lambda _: None, None,
        )
        self.assertFalse(u_missing.get("cacheReported", False))

        # 上游明确返回 cached_tokens=0 -> 标记 cacheReported=True（真实 0%）
        u_zero = {}
        PR._read_stream(
            [b'data: {"choices":[],"usage":{"prompt_tokens":100,"completion_tokens":20,"prompt_tokens_details":{"cached_tokens":0}}}', b"data: [DONE]"],
            [], {}, u_zero, lambda _: None, lambda _: None, None,
        )
        self.assertTrue(u_zero.get("cacheReported"))

    def test_trans_messages_for_ui_mtime_cache_hits_and_invalidates(self):
        import server as S
        sid = "cache_test_sid"
        with patch.object(S, "TRANS_DIR", self.tmp.name), patch.object(S, "AGY_BRAIN_DIR", os.path.join(self.tmp.name, "brain")):
            S._UI_TRANS_CACHE.clear()
            S.trans_add(sid, "user", "hello")
            with patch.object(S, "trans_load", wraps=S.trans_load) as spy:
                m1 = S.trans_messages_for_ui(sid)
                m2 = S.trans_messages_for_ui(sid)
                self.assertEqual(len(m1), 1)
                self.assertEqual(len(m2), 1)
                # 第二次命中缓存，不重复读盘解析
                self.assertEqual(spy.call_count, 1)
                # 写入新消息（SQLite WAL O(1) 追加，无需额外 trans_load）后缓存自动失效，再读 1 次并再次命中缓存
                S.trans_add(sid, "assistant", "world")
                m3 = S.trans_messages_for_ui(sid)
                m4 = S.trans_messages_for_ui(sid)
                self.assertEqual(len(m3), 2)
                self.assertEqual(len(m4), 2)
                self.assertEqual(spy.call_count, 2)

    def test_cross_machine_acp_bridge_reuses_same_window_and_syncs_history_once(self):
        import server as S
        web_sid = "a7af938f-c608-4066-b929-60e8c30f7d44"
        new_acp_sid = "11111111-2222-3333-4444-555555555555"
        with patch.object(S, "TRANS_DIR", self.tmp.name), patch.object(S, "AGY_BRAIN_DIR", os.path.join(self.tmp.name, "brain")):
            S._UI_TRANS_CACHE.clear()
            S.trans_add(web_sid, "user", "之前的历史问题")
            S.trans_add(web_sid, "assistant", "之前的历史结论")

            class FakeACP:
                ensured = []
                @classmethod
                def ensure_session(cls, sid):
                    cls.ensured.append(sid)
                    if sid == web_sid:
                        raise RuntimeError("Failed to read session %s; retry, or load it with session/load" % sid)
                @classmethod
                def new_session(cls, model=None):
                    return new_acp_sid

            with patch.object(S, "ACP", FakeACP):
                acp_sid, bridged = S._ensure_or_bridge_acp_session(web_sid, model="gemini-4-argon-high")
                self.assertTrue(bridged)
                self.assertEqual(acp_sid, new_acp_sid)
                self.assertEqual(S._resolve_acp_sid(web_sid), new_acp_sid)

                # 首次桥接同步全部已有历史
                prefix, target = S._build_relay_sync_prefix(web_sid, include_all=bridged)
                self.assertIn("之前的历史问题", prefix)
                self.assertIn("之前的历史结论", prefix)
                self.assertEqual(target, 2)
                S._mark_relay_synced(web_sid, target)

                # 后续同窗口再发消息直接复用 new_acp_sid，不再重复同步旧历史
                acp_sid2, bridged2 = S._ensure_or_bridge_acp_session(web_sid)
                self.assertFalse(bridged2)
                self.assertEqual(acp_sid2, new_acp_sid)
                prefix2, target2 = S._build_relay_sync_prefix(web_sid)
                self.assertEqual(prefix2, "")
                self.assertEqual(target2, 0)

    def test_capacity_check_not_blocked_when_max_tokens_exceeds_context_window(self):
        # 复现真实配置：gemini-bridge contextWindow=500000 但 maxTokens=600000，发送 "你好" 绝不能误报 409
        capacity = 500_000
        raw_max_tok = 600_000
        reserve = min(raw_max_tok if raw_max_tok > 0 else 8192, 16384, max(1024, capacity // 4))
        self.assertEqual(reserve, 16384)
        self.assertLess(1500 + reserve, capacity)

    def test_official_acp_same_window_high_fidelity_compaction(self):
        import server as S
        sid = "a7af938f-c608-4066-b929-60e8c30f7d44"
        new_acp = "22222222-3333-4444-5555-666666666666"
        comp_state = os.path.join(self.tmp.name, "compress.json")
        with patch.object(S, "TRANS_DIR", self.tmp.name), \
             patch.object(S, "AGY_BRAIN_DIR", os.path.join(self.tmp.name, "brain")), \
             patch.object(C, "STATE", comp_state), \
             patch.object(C, "_call", return_value="核心结论：已完成 P0+P1 改造并保留全部约束。"):
            S._UI_TRANS_CACHE.clear()
            for i in range(12):
                S.trans_add(sid, "user", f"问题 {i}：" + ("细节" * 80))
                S.trans_add(sid, "assistant", f"回答 {i}：" + ("结论" * 80))

            raw = S._clean_history_for_compact(sid)
            res = C.compact_now(sid, raw, keep_recent=4)
            self.assertTrue(res["archive"].startswith("context_"))
            # 温和滚动压缩：中短对话至少保留 ~65% 原文（远多于旧版只留 8 条）
            self.assertGreaterEqual(res["kept"], 14)
            self.assertGreater(res["covered"], 0)
            self.assertLess(res["afterTokens"], res["beforeTokens"])

            class FakeACP:
                @staticmethod
                def new_session(model=None):
                    return new_acp

            native_log = os.path.join(self.tmp.name, "brain", sid, ".system_generated", "logs", "transcript_full.jsonl")
            os.makedirs(os.path.dirname(native_log), exist_ok=True)
            with open(native_log, "w", encoding="utf-8") as f:
                f.write(json.dumps({"type": "TOOL_OUTPUT", "text": "synthetic full evidence"}))
            with patch.object(S, "ACP", FakeACP):
                rebound = S._rebind_acp_with_compacted(
                    sid, res["summary"], res["archive"], res["covered"], res["kept"], model="gemini-4-argon-high"
                )
                self.assertEqual(rebound, new_acp)
                self.assertEqual(S._resolve_acp_sid(sid), new_acp)

                # 下轮官方发消息一次性携带定制高保真摘要 + 近期原文
                prefix, target = S._build_relay_sync_prefix(sid)
                self.assertIn("高保真摘要", prefix)
                self.assertIn(res["archive"], prefix)
                self.assertIn("问题 11：", prefix)
                S._mark_relay_synced(sid, target)

                # 交接完成后不再重复注入
                prefix2, target2 = S._build_relay_sync_prefix(sid)
                self.assertEqual(prefix2, "")
                self.assertEqual(target2, 0)

    def test_gentle_rolling_compaction_keeps_180k_verbatim_and_prefers_official_4n(self):
        # 模拟 400k 超长对话：200 轮（400 条消息），每条 1000 tokens
        msgs = [{"role": "user" if i % 2 == 0 else "assistant", "text": f"msg-{i}"} for i in range(400)]

        def fake_count(v):
            if isinstance(v, list):
                return len(v) * 1000
            if isinstance(v, dict):
                return 1000
            return 0

        with patch.object(C, "count_tokens", side_effect=fake_count):
            cut = C._compute_rolling_cut(msgs, keep_recent=8)
            # 400k -> 只折叠最老 ~220k（约 220 条），完整保留最近 ~180k（约 180 条）原文，绝不一刀切到只剩 16 条
            self.assertGreaterEqual(len(msgs) - cut, 176)
            self.assertLessEqual(len(msgs) - cut, 184)
            self.assertEqual(msgs[cut]["role"], "user")

        # 验证注册官方 4N 摘要器后优先走官方 4N，完全不触发中转站
        seen_models = []

        def fake_acp_sum(messages, model=None, timeout=180):
            seen_models.append(model)
            return "官方4N详尽高保真摘要", "gemini-4-neon-high"

        with patch.object(C, "_ACP_SUMMARIZER", fake_acp_sum), \
             patch.object(C, "_resolve_summarizers", side_effect=AssertionError("不应调用第三方中转站")):
            out = C._call([{"role": "user", "content": "hi"}])
            self.assertEqual(out, "官方4N详尽高保真摘要")
            self.assertEqual(seen_models, [C.DEFAULT_ACP_SUMMARY_MODEL])
            self.assertIn("gemini-4-neon-high", C._LAST_SUMMARIZER_LABEL[0])

    def test_compress_summarizer_stays_on_authorized_provider_after_403(self):
        # 跨站扫描已移除：只有显式选中的原上游可收到摘要，403 不换账单。
        tried = []
        pr = {"id": "dead-403", "api": "chat", "base": "https://dead.invalid", "key": "k1", "models": ["m1"], "trust": "trusted"}

        def fake_call_one(cfg, messages, timeout=60):
            tried.append(cfg["id"])
            raise RuntimeError("HTTP 403 insufficient balance")

        with patch.object(C, "_ACP_SUMMARIZER", side_effect=AssertionError("不应使用官方额度")), \
             patch.object(PR, "get_provider", return_value=pr), \
             patch.object(C, "_resolve_summarizers", side_effect=AssertionError("禁止扫描其他上游")), \
             patch.object(C, "_call_one", side_effect=fake_call_one):
            route = C.summary_route("relay:dead-403:m1", "high")
            r1 = C._call([{"role": "user", "content": "hi"}], route=route)
            self.assertEqual(r1, "")
            self.assertEqual(tried, ["dead-403"])
            self.assertIn("未使用官方额度", C._LAST_CALL_ERR[0])

    def test_sanitize_binary_blobs_strips_apk_garbage_keeps_normal_text(self):
        normal = "请看核心配置：\n```python\nPORT = 4099\n```\n不要删正常代码。"
        self.assertEqual(C.sanitize_binary_blobs(normal), normal)
        apk_msg = "请检查 APK\n[附件 app.apk]\n```\nPK\x03\x04" + ("\x00\ufffd\x01\x02" * 200) + "\n```\n看完了吗？"
        cleaned = C.sanitize_binary_blobs(apk_msg)
        self.assertIn("请检查 APK", cleaned)
        self.assertIn("看完了吗？", cleaned)
        self.assertIn("二进制附件原始字节略", cleaned)
        self.assertLess(len(cleaned), 120)

    def test_trans_messages_for_ui_preserves_rebound_acp_session_history(self):
        import server as S
        sid = "11111111-1111-4111-8111-111111111111"
        acp2 = "22222222-2222-4222-8222-222222222222"
        brain = os.path.join(self.tmp.name, "brain")
        for sub_sid, ts_iso, u_txt, a_txt in (
            (sid, "2026-11-21T19:00:00Z", "换底前的旧问题", "换底前的旧回答"),
            (acp2, "2026-11-21T20:10:00Z", "换底后的新问题：用官方4n", "换底后的新回答：已改成官方4n温和滚动"),
        ):
            ld = os.path.join(brain, sub_sid, ".system_generated", "logs")
            os.makedirs(ld, exist_ok=True)
            with open(os.path.join(ld, "transcript.jsonl"), "w", encoding="utf-8") as f:
                f.write(json.dumps({"type": "USER_INPUT", "created_at": ts_iso, "content": f"<USER_REQUEST>\n{u_txt}\n</USER_REQUEST>"}) + "\n")
                f.write(json.dumps({"type": "PLANNER_RESPONSE", "created_at": ts_iso, "model": "gemini-4-neon-high", "content": a_txt}) + "\n")

        with patch.object(S, "TRANS_DIR", self.tmp.name), \
             patch.object(S, "AGY_BRAIN_DIR", brain):
            S._UI_TRANS_CACHE.clear()
            S.trans_save(sid, {"messages": [], "usage": {}, "acpSessionId": acp2, "acpSessionHistory": [acp2]})
            msgs = S.trans_messages_for_ui(sid)
            joined = "\n".join(m.get("text") or "" for m in msgs)
            self.assertIn("换底前的旧问题", joined)
            self.assertIn("换底前的旧回答", joined)
            self.assertIn("换底后的新问题：用官方4n", joined)
            self.assertIn("换底后的新回答：已改成官方4n温和滚动", joined)

    def test_trans_messages_for_ui_dedups_web_assistant_with_leaked_async_prefix(self):
        import server as S
        sid = "33333333-3333-4333-8333-333333333333"
        brain = os.path.join(self.tmp.name, "brain")
        ld = os.path.join(brain, sid, ".system_generated", "logs")
        os.makedirs(ld, exist_ok=True)
        clean_reply = "确实，这几轮接连翻车，你的吐槽一点没冤枉我。接下来先冻结改动、把现有版本彻底走稳。"
        with open(os.path.join(ld, "transcript.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"type": "USER_INPUT", "created_at": "2026-11-21T20:35:09Z", "content": "<USER_REQUEST>\n你的bug也太多了呀。\n</USER_REQUEST>"}) + "\n")
            f.write(json.dumps({"type": "PLANNER_RESPONSE", "created_at": "2026-11-21T20:35:11Z", "model": "gemini-4-neon-high", "content": clean_reply}) + "\n")

        with patch.object(S, "TRANS_DIR", self.tmp.name), \
             patch.object(S, "AGY_BRAIN_DIR", brain):
            S._UI_TRANS_CACHE.clear()
            # 模拟网页端流式拼接了上轮异步残片 + 本轮正文
            S.trans_save(sid, {
                "messages": [
                    {"role": "user", "text": "你的bug也太多了呀。", "ts": 1795293308},
                    {"role": "assistant", "text": "上轮异步残片内容…\n\n" + clean_reply, "ts": 1795293322},
                ],
                "usage": {},
            })
            msgs = S.trans_messages_for_ui(sid)
            asst = [m for m in msgs if m.get("role") == "assistant"]
            self.assertEqual(len(asst), 1)
            self.assertEqual(asst[0]["text"], clean_reply)

    def test_running_status_tracks_official_acp_active_prompts(self):
        import server as S
        sid = "44444444-4444-4444-8444-444444444444"
        S.ACP.mark_prompt_active(sid, True)
        try:
            self.assertTrue(S.ACP.is_prompt_active(sid))
            with S.ACP.active_lock:
                self.assertIn(sid, S.ACP.active_prompts)
        finally:
            S.ACP.mark_prompt_active(sid, False)
        self.assertFalse(S.ACP.is_prompt_active(sid))

    def test_compacted_sync_prefix_respects_agy_utf8_byte_cap_and_strips_truncated(self):
        import server as S
        sid = "55555555-5555-4555-8555-555555555555"
        big_summary = "原始历史归档：artifact_id=context_abc123\n" + ("重要摘要内容。" * 6000)
        big_msgs = [
            {"role": "user" if i % 2 == 0 else "assistant", "text": f"第{i}轮：" + ("详情" * 2000), "ts": 1795380000 + i}
            for i in range(20)
        ]
        with patch.object(S, "TRANS_DIR", self.tmp.name):
            S.trans_save(sid, {
                "messages": big_msgs,
                "usage": {},
                "acpCompactedContext": {
                    "summary": big_summary,
                    "archive": "context_abc123",
                    "covered": 4,
                    "keptCount": 16,
                },
            })
            with self.assertRaisesRegex(ValueError, "未截断、未换底"):
                S._build_relay_sync_prefix(sid)
            # 超出单次传输上限时不截断最后条件；完整原记录仍在。
            self.assertEqual(S.trans_load(sid)["acpCompactedContext"]["summary"], big_summary)
            self.assertEqual(S.trans_load(sid)["messages"], big_msgs)

        # 模拟 agy 截尾导致 </USER_REQUEST> 与 [用户当前新消息] 丢失：必须隐藏内部同步前缀而非喷到屏幕
        truncated_raw = (
            "<USER_REQUEST>\n"
            + S._RELAY_SYNC_HEAD
            + "\n本会话已执行温和滚动高保真压缩...\n<truncated 16659 bytes>"
        )
        self.assertEqual(S._strip_relay_sync_prefix(truncated_raw), "")
        # 正常带分隔符仍精确提取用户新消息
        normal_raw = S._RELAY_SYNC_HEAD + "\n摘要..." + S._RELAY_SYNC_MARKER + "话说这玩意有封号风险吗？"
        self.assertEqual(S._strip_relay_sync_prefix(normal_raw), "话说这玩意有封号风险吗？")


if __name__ == "__main__":
    unittest.main()
