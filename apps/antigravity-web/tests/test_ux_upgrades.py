import json
import os
import sys
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import agent_tools as AT
import providers as P
import server as S


class UxUpgradesUnitTests(unittest.TestCase):
    def tearDown(self):
        AT.set_ask_handler(None)
        AT.set_steer_drainer(None)

    def test_static_narration_prompt_in_code_and_full(self):
        self.assertIn("边干边汇报", AT._SYSTEM_PROMPT_CODE)
        self.assertIn("ask_user", AT._SYSTEM_PROMPT_CODE)
        self.assertIn("边干边汇报", AT._SYSTEM_PROMPT_FULL)
        self.assertIn("ask_user", AT._SYSTEM_PROMPT_FULL)
        self.assertNotIn("providers.py", AT._SYSTEM_PROMPT_CODE)
        self.assertNotIn("providers.py", AT._SYSTEM_PROMPT_FULL)
        self.assertIn("providers.json", AT._SYSTEM_PROMPT_CODE)
        self.assertIn("providers.json", AT._SYSTEM_PROMPT_FULL)
        self.assertIn("ask_user", AT.HANDLERS)
        self.assertIn("ask_user", AT.PROFILE_TOOLS["code"])

    def test_ask_user_fallback_without_handler(self):
        AT.set_ask_handler(None)
        out = AT.t_ask_user({"question": "选哪个方案？", "options": ["方案A", "方案B"]})
        self.assertIn("推荐方案继续", out)

    def test_ask_user_prompt_blocking_and_respond(self):
        emitted = []

        def _emit(ev):
            emitted.append(ev)

        res_box = {}

        def _worker():
            res_box["res"] = S.ask_user_prompt(
                _emit,
                {"question": "部署到哪？", "options": ["本地", "VPS"], "multi_select": False, "allow_custom": True},
                sid="sid_ask_1",
            )

        t = threading.Thread(target=_worker, daemon=True)
        t.start()
        for _ in range(40):
            if emitted:
                break
            time.sleep(0.02)
        self.assertTrue(emitted and "ask" in emitted[0])
        qid = emitted[0]["ask"]["qid"]
        with S.ASK_LOCK:
            box = S.PENDING_ASK[qid]
            box["selected"] = ["VPS"]
            box["custom"] = "优先日本节点"
            box["decided"] = True
            box["ev"].set()
        t.join(timeout=3)
        self.assertFalse(res_box["res"]["cancelled"])
        self.assertEqual(res_box["res"]["selected"], ["VPS"])
        self.assertEqual(res_box["res"]["custom"], "优先日本节点")

    def test_ask_user_cancel_on_stop(self):
        emitted = []
        res_box = {}

        def _worker():
            res_box["res"] = S.ask_user_prompt(
                lambda ev: emitted.append(ev),
                {"question": "确认吗？", "options": ["好", "不"]},
                sid="sid_ask_cancel",
            )

        t = threading.Thread(target=_worker, daemon=True)
        t.start()
        for _ in range(40):
            if emitted:
                break
            time.sleep(0.02)
        S.cancel_pending_asks("sid_ask_cancel")
        t.join(timeout=3)
        self.assertTrue(res_box["res"]["cancelled"])

    def test_steer_queue_and_injection_in_run_tools_parallel(self):
        sid = "sid_steer_1"
        S.drain_steer(sid)
        self.assertEqual(S.push_steer(sid, "别动 config.json"), 1)
        self.assertEqual(S.push_steer(sid, "顺便加一个单测"), 2)
        AT.set_steer_drainer(lambda: S.drain_steer(sid))

        tool_events = []
        tcs = [{"id": "c1", "name": "todo", "args": json.dumps({"action": "list"})}]
        res = P._run_tools_parallel(
            tcs, 1, AT, lambda ev: tool_events.append(ev), None,
            confirm_enabled=False,
        )
        self.assertEqual(len(res), 1)
        self.assertIn("用户中途补充/纠偏指令", res[0][1])
        self.assertIn("别动 config.json", res[0][1])
        self.assertIn("顺便加一个单测", res[0][1])
        self.assertEqual(S.drain_steer(sid), [])
        self.assertTrue(any("纠偏" in (e.get("title") or "") for e in tool_events))

    def test_trim_live_tail_eliminates_running_double_bubble(self):
        sid = "sid_live_trim_1"
        now = time.time()
        S._live_begin(sid, "gemini-4-neon", "req_trim_1")
        try:
            msgs = [
                {"role": "user", "text": "帮我重构", "ts": int(now) - 2},
                {"role": "assistant", "text": "", "tools": [{"title": "read_file"}], "ts": int(now) + 1},
            ]
            trimmed = S._trim_live_tail_for_ui(sid, list(msgs))
            self.assertEqual(len(trimmed), 1)
            self.assertEqual(trimmed[0]["role"], "user")
        finally:
            S._live_end(sid, "req_trim_1")
        # 结束后不再裁剪
        done_msgs = S._trim_live_tail_for_ui(sid, [
            {"role": "user", "text": "帮我重构", "ts": int(now) - 2},
            {"role": "assistant", "text": "已完成重构", "ts": int(now) + 30},
        ])
        self.assertEqual(len(done_msgs), 2)

    def test_long_task_dedup_over_5min_gap(self):
        """验证超过 5 分钟（如 12 分钟）的长任务结束后，web_msgs 不会与 native_msgs 重复渲染。"""
        sid = "sid_long_dedup_1"
        base_ts = 1795460000
        long_text = "已经完成了全部底层模块重构，包括多引擎免费搜索容灾、Lightpanda 无头渲染、ask_user 交互卡片以及忙时纠偏功能，所有 170 项单元测试均已通过。"
        native_msgs = [
            {"role": "user", "text": "开始改造", "ts": base_ts},
            {"role": "assistant", "text": long_text + "\n补充一行原生收尾。", "ts": base_ts + 720},
        ]
        web_td = {
            "messages": [
                {"role": "user", "text": "开始改造", "ts": base_ts},
                {"role": "assistant", "text": long_text, "ts": base_ts + 10},
            ]
        }
        with mock.patch.object(S, "trans_load", return_value=web_td), \
             mock.patch.object(S, "_agy_transcript_path", return_value="/tmp/fake_native.jsonl"), \
             mock.patch.object(S, "_file_stat_sig", return_value=(1, 1)), \
             mock.patch.object(S, "_load_agy_transcript", return_value=native_msgs):
            with S._UI_TRANS_CACHE_LOCK:
                S._UI_TRANS_CACHE.pop(sid, None)
            merged = S.trans_messages_for_ui(sid)
        asst = [m for m in merged if m.get("role") == "assistant"]
        self.assertEqual(len(asst), 1)


if __name__ == "__main__":
    unittest.main()
