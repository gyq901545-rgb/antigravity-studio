"""Subagent self-inheritance, plan-first check, live thinking persistence, and UI hooks tests."""
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import agent_tools as AT
import providers as providers_mod


class SubagentTransparencyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.orig_sub_dir = AT.SUBAGENT_DIR
        AT.SUBAGENT_DIR = os.path.join(self.tmp.name, "subagents")
        self.fake_providers = [
            {
                "id": "surplus-deepseek",
                "name": "Surplus DeepSeek",
                "kind": "openai",
                "api": "chat",
                "base": "https://example.invalid/v1",
                "key": "sk-test",
                "models": ["deepseek-v4.1-flash", "glm-5.3"],
            },
            {
                "id": "vulcan-gpt",
                "name": "Vulcan GPT",
                "kind": "openai",
                "api": "responses",
                "base": "https://example.invalid/v1",
                "key": "sk-test2",
                "models": ["gpt-6.1-sol"],
            },
        ]

    def tearDown(self):
        AT.SUBAGENT_DIR = self.orig_sub_dir
        AT.restore_run_context(None)
        self.tmp.cleanup()

    def test_self_model_inheritance_and_explicit_override(self):
        with mock.patch.object(providers_mod, "load_providers", return_value=self.fake_providers), \
             mock.patch.object(providers_mod, "get_provider", side_effect=lambda pid: next((p for p in self.fake_providers if p["id"] == pid), None)):
            prev = AT.set_run_context(
                session_id="sess_abc",
                provider={"id": "surplus-deepseek", "name": "Surplus"},
                model="deepseek-v4.1-flash",
            )
            try:
                pr, mdl, is_self, err = AT._resolve_relay_target("", None)
                self.assertIsNone(err)
                self.assertEqual(pr["id"], "surplus-deepseek")
                self.assertEqual(mdl, "deepseek-v4.1-flash")
                self.assertTrue(is_self)

                pr2, mdl2, is_self2, err2 = AT._resolve_relay_target("self", None)
                self.assertIsNone(err2)
                self.assertEqual(pr2["id"], "surplus-deepseek")
                self.assertEqual(mdl2, "deepseek-v4.1-flash")
                self.assertTrue(is_self2)

                pr3, mdl3, is_self3, err3 = AT._resolve_relay_target("vulcan-gpt", None)
                self.assertIsNone(err3)
                self.assertEqual(pr3["id"], "vulcan-gpt")
                self.assertEqual(mdl3, "gpt-6.1-sol")
                self.assertFalse(is_self3)
            finally:
                AT.restore_run_context(prev)

    def test_plan_required_before_subagent_dispatch(self):
        res = AT.t_subagent({"task": "帮我把整道题做出来"})
        self.assertIn("必须先填写 plan", res)

    def test_subagent_records_live_thinking_and_parallel_execution(self):
        seen_threads = set()
        seen_lock = threading.Lock()

        def fake_runner(pr, mdl, msgs, on_text, on_think, on_tool, **kw):
            self.assertTrue(kw.get("no_tools"))
            with seen_lock:
                seen_threads.add(threading.get_ident())
            on_think("先分析当前分片边界：\n第一步检查 mod 4 约束。")
            time.sleep(0.15)
            on_text("分片结果 = 42")
            return {"in": 100, "out": 25, "think": 40}

        with mock.patch.object(providers_mod, "load_providers", return_value=self.fake_providers), \
             mock.patch.object(providers_mod, "get_provider", side_effect=lambda pid: next((p for p in self.fake_providers if p["id"] == pid), None)), \
             mock.patch.object(providers_mod, "agent_run", side_effect=fake_runner):
            prev = AT.set_run_context(
                session_id="sess_par_1",
                provider={"id": "surplus-deepseek", "name": "Surplus"},
                model="deepseek-v4.1-flash",
            )
            try:
                tcs = [
                    {"id": "c1", "name": "subagent", "args": json.dumps({
                        "plan": "按余数骨架分 2 片并行计算",
                        "role": "分片#1",
                        "task": "计算骨架 1..10",
                    })},
                    {"id": "c2", "name": "subagent", "args": json.dumps({
                        "plan": "按余数骨架分 2 片并行计算",
                        "role": "分片#2",
                        "task": "计算骨架 11..20",
                    })},
                ]
                events = []
                results = providers_mod._run_tools_parallel(
                    tcs, 0, AT, events.append, on_confirm=None, confirm_enabled=False,
                )
            finally:
                AT.restore_run_context(prev)

        self.assertEqual(len(results), 2)
        self.assertEqual(len(seen_threads), 2, "chat 模式 subagent 分片应在并发线程池中执行")
        for _tid, out in results:
            self.assertIn("同款自己 surplus-deepseek/deepseek-v4.1-flash", out)
            self.assertIn("分片结果 = 42", out)

        runs = AT.list_subruns_for_session("sess_par_1")
        self.assertEqual(len(runs), 2)
        for r in runs:
            self.assertTrue(r["isSelfModel"])
            self.assertEqual(r["status"], "done")
            self.assertGreater(r["thinkChars"], 10)
            full = AT.load_subrun(r["id"])
            self.assertIn("第一步检查 mod 4 约束", full["think"])
            self.assertEqual(full["plan"], "按余数骨架分 2 片并行计算")

    def test_council_records_both_rounds_thinking(self):
        def fake_runner(pr, mdl, msgs, on_text, on_think, on_tool, **kw):
            self.assertTrue(kw.get("no_tools"))
            rnd = 2 if len(msgs) > 2 else 1
            on_think(f"{pr['id']} 第{rnd}轮思考中")
            time.sleep(0.05)
            on_text(f"{pr['id']} 第{rnd}轮结论")
            return {"in": 50, "out": 20}

        with mock.patch.object(providers_mod, "load_providers", return_value=self.fake_providers), \
             mock.patch.object(providers_mod, "get_provider", side_effect=lambda pid: next((p for p in self.fake_providers if p["id"] == pid), None)), \
             mock.patch.object(providers_mod, "agent_run", side_effect=fake_runner):
            prev = AT.set_run_context(
                session_id="sess_council_1",
                provider={"id": "surplus-deepseek", "name": "Surplus"},
                model="deepseek-v4.1-flash",
            )
            try:
                out = AT.t_council({
                    "targets": [
                        {"provider": "surplus-deepseek", "role": "结构派"},
                        {"provider": "surplus-deepseek", "model": "glm-5.3", "role": "排雷派"},
                    ],
                    "task": "评审这套分片架构",
                    "rounds": 2,
                })
            finally:
                AT.restore_run_context(prev)

        self.assertIn("第 1 轮并发意见", out)
        self.assertIn("第 2 轮交叉反驳与收敛", out)
        runs = AT.list_subruns_for_session("sess_council_1")
        self.assertEqual(len(runs), 2)
        for r in runs:
            self.assertEqual(r["kind"], "council")
            self.assertEqual(r["roundsCount"], 2)
            full = AT.load_subrun(r["id"])
            self.assertEqual(len(full["rounds"]), 2)
            self.assertIn("第1轮思考中", full["rounds"][0]["think"])
            self.assertIn("第2轮思考中", full["rounds"][1]["think"])

    def test_select_profile_keeps_simple_math_code_and_unlocks_sharding(self):
        self.assertEqual(AT.select_profile("agent", "帮我解一道排列组合题"), "code")
        self.assertEqual(AT.select_profile("agent", "把这题拆成4个分片叫同款子智能体一起算"), "full")


if __name__ == "__main__":
    unittest.main()
