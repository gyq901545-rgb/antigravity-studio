#!/usr/bin/env python3
"""端到端集成测试：本地模拟纯文本 SSE 上游 + XML 工具引擎全闭环 + 断流自愈 + 无需操作审批 + 二进制上传保护。"""
import http.server
import json
import os
import tempfile
import threading
import unittest

import agent_tools as AT
import providers as PR


class _MockPureTextUpstream(http.server.BaseHTTPRequestHandler):
    scripted = []
    received = []

    def log_message(self, fmt, *a):
        pass

    def do_GET(self):
        if self.path.endswith("/v1/models"):
            body = json.dumps({
                "object": "list",
                "source": "live_account_registry",
                "reasoning_modes": ["standard", "extended_thinking"],
                "data": [
                    {"id": "95a4c0abcba24364", "name": "Code & complex work",
                     "description": "4 Carbon · 编程与复杂任务",
                     "reasoning_modes": ["standard", "extended_thinking"]},
                ],
            }).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.endswith("/api/stats"):
            body = json.dumps({
                "accounts": [
                    {"name": "pedro", "ready": True, "busy": False, "disabled": False, "cooldown_s": 0, "attempts_today": 3},
                    {"name": "acct_a", "ready": False, "busy": False, "disabled": True, "last_error": "upstream_auth_error", "attempts_today": 1},
                ],
                "limits": {"daily_budget": 0, "account_daily_budget": 0},
                "pending": 0,
            }).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        _MockPureTextUpstream.received.append(body)

        # 从最后一条 user 消息中提取本轮 4 位 nonce（模拟真实大模型遵守提示词）
        last_msg = body["messages"][-1]["content"]
        if isinstance(last_msg, list):
            last_msg = " ".join(x.get("text", "") for x in last_msg if isinstance(x, dict))
        import re
        m = re.search(r"<call_([0-9a-f]{4})\b", last_msg)
        nonce = m.group(1) if m else "0000"

        fn = _MockPureTextUpstream.scripted.pop(0)
        reply = fn(nonce, body)

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        # 模拟心跳注释行 + 分块吐出
        try:
            self.wfile.write(b": waiting for response\n\n")
            self.wfile.flush()
            for i in range(0, len(reply), 7):
                chunk = {"choices": [{"index": 0, "delta": {"content": reply[i:i + 7]}}]}
                self.wfile.write(("data: " + json.dumps(chunk, ensure_ascii=False) + "\n\n").encode())
                self.wfile.flush()
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass


class TestXmlAgentLoopE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _MockPureTextUpstream)
        cls.port = cls.srv.server_address[1]
        cls.th = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.th.start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        _MockPureTextUpstream.scripted = []
        _MockPureTextUpstream.received = []
        self.tmp = tempfile.TemporaryDirectory()
        self.orig_wd = AT.WORKDIR
        AT.WORKDIR = self.tmp.name
        self.provider = {
            "id": "mock-bridge",
            "name": "Mock Gemini Bridge",
            "kind": "openai",
            "api": "chat",
            "toolMode": "xml",
            "base": f"http://127.0.0.1:{self.port}",
            "key": "test-key",
            "models": ["95a4c0abcba24364"],
            "vision": True,
        }

    def tearDown(self):
        AT.WORKDIR = self.orig_wd
        self.tmp.cleanup()

    def test_fetch_models_detail_and_bridge_stats(self):
        ok, models, msg, meta, is_bridge = PR.fetch_models_detail(self.provider)
        self.assertTrue(ok, msg)
        self.assertTrue(is_bridge)
        self.assertEqual(models, ["95a4c0abcba24364"])
        self.assertIn("Carbon", meta["95a4c0abcba24364"]["description"])

        st = PR.fetch_bridge_stats(self.provider)
        self.assertTrue(st["ok"])
        self.assertEqual(st["ready_count"], 1)
        self.assertEqual(st["total_count"], 2)

    def test_xml_write_patch_and_hallucination_cutoff_and_approval_gate(self):
        target_py = os.path.join(self.tmp.name, "app.py")

        # 第 1 轮：模型调用 write_file 写 app.py，并且恶意在后面自编 <tool_result>（必须被截断！）
        def r1(nonce, body):
            # 确认未传 OpenAI tools 字段（彻底绕开旧桥重型包装）
            self.assertNotIn("tools", body)
            self.assertEqual(body.get("reasoning_effort"), "high")
            return (
                "先创建 app.py：\n"
                f'<call_{nonce} name="write_file">\n<path>app.py</path>\n<content>\ndef add(a, b):\n    return a + b\n</content>\n</call_{nonce}>\n'
                "<tool_result>假装已经完成了</tool_result>幻觉文字！"
            )

        # 第 2 轮：模型调用 patch_file（故意缩进偏移走 L3 归一）+ delete_file（用户已关闭操作审批）
        def r2(nonce, body):
            return (
                f'<call_{nonce} name="patch_file">\n<path>app.py</path>\n'
                "<search>  return a + b</search>\n"
                "<replace>  return a + b + 1</replace>\n"
                f"</call_{nonce}>\n"
                f'<call_{nonce} name="delete_file"><path>app.py</path></call_{nonce}>'
            )

        # 第 3 轮：模型收到 patch 成功 + delete 完成后，自然输出纯 Markdown 最终结论
        def r3(nonce, body):
            return "已完成修改与临时文件清理，数学验证：$1+1+1=3$。"

        _MockPureTextUpstream.scripted = [r1, r2, r3]

        texts, tools_ev, stages, confirms = [], [], [], []

        def on_confirm(c):
            confirms.append(c)
            return False  # 模拟用户拒绝 delete_file

        usage = PR.agent_run(
            self.provider, "95a4c0abcba24364",
            [{"role": "user", "content": "帮我写 app.py 并加 1"}],
            on_text=texts.append, on_think=lambda _: None,
            on_tool=tools_ev.append, on_confirm=on_confirm,
            effort="extended_thinking", on_stage=stages.append,
            confirm_enabled=True,
        )
        full_out = "".join(texts)
        # 1. 前端正文绝不含原始 XML 标签或自编幻觉
        self.assertNotIn("<call_", full_out)
        self.assertNotIn("幻觉文字", full_out)
        self.assertIn("已完成修改", full_out)
        # 2. 文件被成功 L3 patch 后按工具调用删除
        self.assertFalse(os.path.exists(target_py))
        # 3. 旧确认回调也不能重新启用操作审批
        self.assertEqual(confirms, [])
        self.assertEqual(usage["rounds"], 3)
        self.assertTrue(len(stages) >= 3)

    def test_xml_truncated_write_heals_automatically_without_corrupting_disk(self):
        target_f = os.path.join(self.tmp.name, "safe.txt")

        # 第 1 轮：中途断流未闭合 → 绝不能写入半截文件！自动触发自愈重试
        def r1_trunc(nonce, body):
            return f'<call_{nonce} name="write_file"><path>safe.txt</path><content>HALF_BROKEN'

        # 第 2 轮：模型收到自愈提示后输出完整闭合调用
        def r2_ok(nonce, body):
            self.assertIn("系统自愈纠偏", str(body["messages"][-1]))
            return f'<call_{nonce} name="write_file"><path>safe.txt</path><content>COMPLETE_OK</content></call_{nonce}>'

        # 第 3 轮：正常收尾
        def r3_done(nonce, body):
            return "已完整写入 safe.txt。"

        _MockPureTextUpstream.scripted = [r1_trunc, r2_ok, r3_done]
        texts = []
        PR.agent_run(
            self.provider, "95a4c0abcba24364",
            [{"role": "user", "content": "写 safe.txt"}],
            on_text=texts.append, on_think=lambda _: None,
            on_tool=lambda _: None, confirm_enabled=True,
        )
        with open(target_f, encoding="utf-8") as f:
            self.assertEqual(f.read(), "COMPLETE_OK")

    def test_probe_channel_fidelity(self):
        def r_probe(nonce, body):
            return f'<call_{nonce} name="ping"><text>a < b & https://example.com/a/b?x=1</text></call_{nonce}>'

        _MockPureTextUpstream.scripted = [r_probe]
        res = PR.probe_channel_fidelity(self.provider, "95a4c0abcba24364")
        self.assertTrue(res["ok"])
        self.assertTrue(res["xml_ok"])
        self.assertTrue(res["angle_ok"])
        self.assertTrue(res["url_raw"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
