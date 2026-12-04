"""Regression tests for long-running ACP subagent keepalive and subagent log parsing."""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import server  # noqa: E402
from services import acp_client, workbench_service  # noqa: E402
from tests.test_acp_replay_boundary import make_client, update  # noqa: E402


def _write_jsonl(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


class LongRunningTimeoutKeepaliveTests(unittest.TestCase):
    def test_keepalive_prevents_idle_timeout_while_subagent_runs(self):
        c = make_client()
        p = c.proc
        c.loaded_sessions.add("parent-s")
        alive = {"flag": True}
        ka_calls = {"n": 0}

        def reply(d):
            def worker():
                # Parent stream stays completely silent for 0.22s (> idle timeout 0.08s),
                # while subagent keepalive reports True.
                time.sleep(0.22)
                alive["flag"] = False
                p.emit(update("parent-s", "SUBAGENT_MERGED"))
                p.result(d, {"stopReason": "end_turn"})
            threading.Thread(target=worker, daemon=True).start()

        p.on_send = reply
        chunks = []

        def on_upd(d):
            chunks.append(d["params"]["update"]["content"]["text"])

        def is_alive():
            ka_calls["n"] += 1
            return alive["flag"]

        on_upd._is_alive = is_alive
        try:
            r = c.request(
                "session/prompt",
                {"sessionId": "parent-s", "prompt": []},
                timeout=0.08,
                max_total_timeout=1.0,
                on_update=on_upd,
            )
            self.assertEqual(r["stopReason"], "end_turn")
            self.assertEqual(chunks, ["SUBAGENT_MERGED"])
            self.assertGreaterEqual(ka_calls["n"], 2)
        finally:
            p.stdout.items.put(None)
            c._thread.join(2)

    def test_idle_timeout_still_fires_once_keepalive_turns_false(self):
        c = make_client()
        p = c.proc
        c.loaded_sessions.add("parent-s")
        state = {"alive": True}

        def drop_alive():
            time.sleep(0.06)
            state["alive"] = False

        threading.Thread(target=drop_alive, daemon=True).start()
        try:
            with self.assertRaises(TimeoutError):
                c.request(
                    "session/prompt",
                    {"sessionId": "parent-s", "prompt": []},
                    timeout=0.06,
                    max_total_timeout=1.0,
                    keepalive_fn=lambda: state["alive"],
                )
        finally:
            p.stdout.items.put(None)
            c._thread.join(2)

    def test_zero_max_total_timeout_allows_unbounded_turn(self):
        c = make_client()
        p = c.proc
        c.loaded_sessions.add("unbounded-s")

        def reply(d):
            def worker():
                time.sleep(0.14)
                p.emit(update("unbounded-s", "OK"))
                p.result(d, {"stopReason": "end_turn"})
            threading.Thread(target=worker, daemon=True).start()

        p.on_send = reply
        try:
            r = c.request(
                "session/prompt",
                {"sessionId": "unbounded-s", "prompt": []},
                timeout=0.06,
                max_total_timeout=0,
                keepalive_fn=lambda: True,
            )
            self.assertEqual(r["stopReason"], "end_turn")
        finally:
            p.stdout.items.put(None)
            c._thread.join(2)

    def test_exited_acp_process_fails_fast_instead_of_hanging(self):
        c = make_client()
        p = c.proc
        c.loaded_sessions.add("dead-s")
        dead = {"exited": False}
        p.poll = lambda: (1 if dead["exited"] else None)

        def on_send(_d):
            dead["exited"] = True

        p.on_send = on_send
        try:
            with self.assertRaises(RuntimeError):
                c.request(
                    "session/prompt",
                    {"sessionId": "dead-s", "prompt": []},
                    timeout=0.06,
                    max_total_timeout=10.0,
                    keepalive_fn=lambda: True,
                )
        finally:
            p.stdout.items.put(None)
            c._thread.join(2)

    def test_default_prompt_timeouts_support_multi_hour_runs(self):
        self.assertGreaterEqual(acp_client.ACP_PROMPT_IDLE_TIMEOUT, 3600.0)
        self.assertGreaterEqual(acp_client.ACP_PROMPT_MAX_TOTAL_TIMEOUT, 28800.0)
        self.assertEqual(server.ACP_PROMPT_IDLE_TIMEOUT, acp_client.ACP_PROMPT_IDLE_TIMEOUT)
        self.assertEqual(server.ACP_PROMPT_MAX_TOTAL_TIMEOUT, acp_client.ACP_PROMPT_MAX_TOTAL_TIMEOUT)


class SubagentParsingAndActiveStateTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_wb_brain = workbench_service.AGY_BRAIN_DIR
        self._orig_tr_brain = server._transcript_repo.AGY_BRAIN_DIR
        workbench_service.AGY_BRAIN_DIR = self._tmp.name
        server._transcript_repo.AGY_BRAIN_DIR = self._tmp.name

    def tearDown(self):
        workbench_service.AGY_BRAIN_DIR = self._orig_wb_brain
        server._transcript_repo.AGY_BRAIN_DIR = self._orig_tr_brain
        self._tmp.cleanup()

    def _brain_log(self, cid):
        return os.path.join(self._tmp.name, cid, ".system_generated", "logs", "transcript.jsonl")

    def test_escaped_cid_unquoted_fields_and_active_running_detection(self):
        parent_sid = "11111111-1111-1111-1111-111111111111"
        sub_run = "22222222-2222-2222-2222-222222222222"
        sub_done = "33333333-3333-3333-3333-333333333333"
        sub_killed = "44444444-4444-4444-4444-444444444444"

        _write_jsonl(self._brain_log(parent_sid), [
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "created_at": "2026-12-04T10:00:00Z",
                "tool_calls": [
                    {
                        "name": "invoke_subagent",
                        "args": {
                            "Role": '"Phase 3a Services Extractor"',
                            "TypeName": '"self"',
                            "Model": '"inherit"',
                            "Prompt": '"Extract services\\nwith zero side effects',
                        },
                    },
                    {
                        "name": "invoke_subagent",
                        "args": {
                            "Role": '"Phase 3b Builder"',
                            "TypeName": '"self"',
                            "Model": '"pro"',
                            "Prompt": '"Build routes"',
                        },
                    },
                ],
            },
            {
                "step_index": 2,
                "type": "GENERIC",
                "status": "DONE",
                "content": 'Created the following subagent:\n{\n  "conversationId": "' + sub_done + '"\n}',
            },
            {
                "step_index": 3,
                "type": "GENERIC",
                "status": "DONE",
                "content": 'Created the following subagent:\n{\n  "conversationId": "' + sub_run + '"\n}',
            },
            {
                "step_index": 4,
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "created_at": "2026-12-04T10:01:00Z",
                "tool_calls": [
                    {
                        "name": "invoke_subagent",
                        "args": {
                            "Role": '"Killed Worker"',
                            "TypeName": '"self"',
                            "Model": '"inherit"',
                            "Prompt": '"Do work"',
                        },
                    }
                ],
            },
            {
                "step_index": 5,
                "type": "GENERIC",
                "status": "DONE",
                "content": 'Created the following subagent:\n{"conversationId": "' + sub_killed + '"}',
            },
            {
                "step_index": 6,
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "created_at": "2026-12-04T10:02:00Z",
                "tool_calls": [
                    {
                        "name": "manage_subagents",
                        "args": {"Action": '"kill"', "ConversationIds": [sub_killed]},
                    }
                ],
            },
        ])

        # sub_done finished cleanly with final PLANNER_RESPONSE and no tool calls
        _write_jsonl(self._brain_log(sub_done), [
            {"step_index": 1, "type": "PLANNER_RESPONSE", "status": "DONE",
             "thinking": "done thinking", "content": "all finished"}
        ])
        # sub_run has a background pytest task still RUNNING even though planner yielded waiting text
        _write_jsonl(self._brain_log(sub_run), [
            {"step_index": 10, "type": "GENERIC", "status": "RUNNING",
             "content": "Tool is running as a background task with task id: sub-run/task-10"},
            {"step_index": 11, "type": "PLANNER_RESPONSE", "status": "DONE",
             "thinking": "waiting for pytest", "content": "Waiting for background pytest."},
        ])
        # sub_killed stopped mid-tool, but parent explicitly killed it
        _write_jsonl(self._brain_log(sub_killed), [
            {"step_index": 1, "type": "GENERIC", "status": "DONE", "content": "some read output"}
        ])

        runs = workbench_service.list_subagent_runs(parent_sid)
        by_id = {r["id"]: r for r in runs}
        self.assertIn(sub_done, by_id)
        self.assertIn(sub_run, by_id)
        self.assertIn(sub_killed, by_id)

        self.assertEqual(by_id[sub_done]["role"], "Phase 3a Services Extractor")
        self.assertEqual(by_id[sub_done]["model"], "inherit")
        self.assertTrue(by_id[sub_done]["isSelfModel"])
        self.assertFalse(by_id[sub_done]["prompt"].startswith('"'))
        self.assertEqual(by_id[sub_done]["status"], "done")
        self.assertGreater(by_id[sub_done]["thinkChars"], 0)
        self.assertGreater(by_id[sub_done]["textChars"], 0)

        self.assertEqual(by_id[sub_run]["role"], "Phase 3b Builder")
        self.assertEqual(by_id[sub_run]["status"], "running")
        self.assertTrue(workbench_service.is_agy_subagent_active(sub_run))
        self.assertTrue(workbench_service.has_active_subagent_activity(parent_sid))

        self.assertEqual(by_id[sub_killed]["status"], "done")

        # Once sub_run receives task completion and emits final planner response, it becomes done.
        _write_jsonl(self._brain_log(sub_run), [
            {"step_index": 10, "type": "GENERIC", "status": "RUNNING",
             "content": "Tool is running as a background task with task id: sub-run/task-10"},
            {"step_index": 11, "type": "SYSTEM_MESSAGE", "status": "DONE",
             "content": 'sender=sub-run/task-10 content=Task id "sub-run/task-10" completed'},
            {"step_index": 12, "type": "PLANNER_RESPONSE", "status": "DONE",
             "content": "All tests green."},
        ])
        self.assertFalse(workbench_service.is_agy_subagent_active(sub_run))
        self.assertFalse(workbench_service.has_active_subagent_activity(parent_sid))


if __name__ == "__main__":
    unittest.main()
