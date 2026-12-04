import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import agent_tools as AT
import server as SRV


class TestCacheStabilityFixes(unittest.TestCase):
    def test_session_full_profile_stays_sticky_across_non_followup_turns(self):
        sid = "sess-kv-sticky-test"
        AT.select_profile("chat", "reset", session_id=sid)
        self.assertEqual(AT.select_profile("agent", "帮我开个多模型议会讨论", session_id=sid), "full")
        # Subsequent unrelated non-followup questions must stay full so tools/system prefix don't flip
        self.assertEqual(AT.select_profile("agent", "那这个桌面版和网页版区别是什么", session_id=sid), "full")
        self.assertEqual(AT.select_profile("agent", "写个二分查找", session_id=sid), "full")
        self.assertEqual(AT.select_profile("agent", "另外你有什么副作用吗", session_id=sid), "full")
        # Explicit chat revokes sticky full and prevents stale history_texts resurrection
        self.assertEqual(AT.select_profile("chat", "切回纯聊", session_id=sid), "chat")
        self.assertEqual(
            AT.select_profile("agent", "写个二分查找", session_id=sid, history_texts=["帮我开个多模型议会讨论"]),
            "code",
        )

    def test_session_full_profile_recovers_after_cold_restart_from_history(self):
        sid = "sess-cold-restart-sticky"
        with AT._TASK_PROFILE_LOCK:
            AT._TASK_PROFILE_STATE.pop(f"sid:{sid}", None)
        self.assertEqual(
            AT.select_profile(
                "agent",
                "为什么缓存突然变低了",
                session_id=sid,
                history_texts=["你好", "请找子智能体一起核对一下", "普通问题"],
            ),
            "full",
        )

    def test_clean_raw_history_drops_orphan_users_before_empty_errors(self):
        unified = [
            {"role": "user", "text": "第一问"},
            {"role": "assistant", "text": "第一答"},
            {"role": "user", "text": "把你的方法写成文档。"},
            {"role": "assistant", "text": "> ⚠️ 请求未完成：上游 500", "isError": True},
            {"role": "user", "text": "把你的方法写成文档。"},
            {"role": "assistant", "text": "> ⚠️ 请求未完成：上游 500", "isError": True},
            {"role": "user", "text": "> **引用（前文提问）**：\n> 把你的方法写成文档。"},
            {"role": "assistant", "text": "已整理文档。"},
        ]
        raw = SRV._extract_clean_raw_history(unified, rescue_err_draft=True, new_user_text="继续优化")
        self.assertEqual(
            raw,
            [
                {"role": "user", "text": "第一问"},
                {"role": "assistant", "text": "第一答"},
                {"role": "user", "text": "> **引用（前文提问）**：\n> 把你的方法写成文档。"},
                {"role": "assistant", "text": "已整理文档。"},
            ],
        )

    def test_clean_raw_history_preserves_failed_user_if_next_turn_is_bare_retry(self):
        unified = [
            {"role": "user", "text": "帮我分析这份日志报错"},
            {"role": "assistant", "text": "> ⚠️ 请求未完成：502", "isError": True},
        ]
        # Bare retry/continue preserves the failed user request so model knows what to retry
        raw_retry = SRV._extract_clean_raw_history(unified, rescue_err_draft=True, new_user_text="重试")
        self.assertEqual(raw_retry, [{"role": "user", "text": "帮我分析这份日志报错"}])

        # Resending the prompt or asking something new drops the orphaned failed user turn
        raw_resend = SRV._extract_clean_raw_history(unified, rescue_err_draft=True, new_user_text="帮我分析这份日志报错")
        self.assertEqual(raw_resend, [])

    def test_clean_raw_history_keeps_partial_resume_draft_and_paired_user(self):
        unified = [
            {"role": "user", "text": "推导第三问"},
            {
                "role": "assistant",
                "text": "> ⚠️ 请求未完成：stream_incomplete",
                "isError": True,
                "resumeDraft": "已证切线放缩成立",
            },
        ]
        raw = SRV._extract_clean_raw_history(unified, rescue_err_draft=True, new_user_text="继续")
        self.assertEqual(len(raw), 2)
        self.assertEqual(raw[0], {"role": "user", "text": "推导第三问"})
        self.assertIn("已证切线放缩成立", raw[1]["text"])

    def test_strict_tools_false_unlocks_protected_files_while_keeping_agy_quota_guard(self):
        import tempfile
        from unittest import mock
        import privacy_vault as PV

        with tempfile.TemporaryDirectory() as td:
            prev = AT.set_run_context("s-open", provider={"id": "p1"}, model="m1", privacy_strict_tools=False)
            try:
                self.assertFalse(AT.is_strict_tools_enabled())
                sp_code = AT.system_prompt(profile="code", include_memory=False)
                sp_full = AT.system_prompt(profile="full", include_memory=False)
                self.assertIn("主人已关闭受保护文件与路径拦截", sp_code)
                self.assertNotIn("翻找 `providers.json`", sp_code)
                self.assertNotIn("翻看 `providers.json`", sp_full)

                with mock.patch.dict(AT.HANDLERS, {"read_file": mock.Mock(return_value="READ_OK")}):
                    res = AT.run_tool("read_file", '{"path": "/root/.antigravity-web/providers.json"}')
                    self.assertEqual(res, "READ_OK")

                with mock.patch.dict(AT.HANDLERS, {"bash": mock.Mock(return_value="BASH_OK")}):
                    res_cat = AT.run_tool("bash", '{"command": "cat /root/.antigravity-web/providers.json"}')
                    self.assertEqual(res_cat, "BASH_OK")
                    res_agy = AT.run_tool("bash", '{"command": "agy --print hello"}')
                    self.assertIn("agy --print", res_agy)
            finally:
                AT.restore_run_context(prev)

        # Even with strict=True, harmless env templates and plugins are never false-positive blocked
        self.assertFalse(PV.is_hard_sensitive_path("/srv/antigravity-web/.env.example", td)[0])
        self.assertFalse(PV.is_hard_sensitive_path("/root/.gemini/config/plugins/relay-agents/server.py", td)[0])


if __name__ == "__main__":
    unittest.main()
