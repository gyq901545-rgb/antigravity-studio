"""Tests for activity-aware ACP request timeout and interrupted-turn recovery handoff."""
import os
import sqlite3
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
from tests.test_acp_replay_boundary import make_client, update  # noqa: E402


def _make_conv_db(path, steps):
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE steps (idx integer PRIMARY KEY, step_type integer, "
        "status integer, step_payload blob, error_details blob)"
    )
    for row in steps:
        conn.execute("INSERT INTO steps VALUES (?, ?, ?, ?, ?)", row)
    conn.commit()
    conn.close()


class ActivityTimeoutAndRecoveryTests(unittest.TestCase):
    def test_activity_refreshes_idle_timeout(self):
        c = make_client()
        p = c.proc
        c.loaded_sessions.add("s")

        def reply(d):
            def worker():
                # 5 updates spaced 0.04s apart = 0.20s > idle timeout (0.09s), < hard cap (0.6s)
                for i in range(5):
                    time.sleep(0.04)
                    p.emit(update("s", f"chunk-{i}", kind="agent_thought_chunk"))
                p.emit(update("s", "DONE"))
                p.result(d, {"stopReason": "end_turn"})
            threading.Thread(target=worker, daemon=True).start()

        p.on_send = reply
        chunks = []
        try:
            r = c.request(
                "session/prompt",
                {"sessionId": "s", "prompt": []},
                timeout=0.09,
                max_total_timeout=0.6,
                on_update=lambda d: chunks.append(d["params"]["update"]["content"]["text"]),
            )
            self.assertEqual(r["stopReason"], "end_turn")
            self.assertEqual(chunks[-1], "DONE")
        finally:
            p.stdout.items.put(None)
            c._thread.join(2)

    def test_idle_silence_still_times_out(self):
        c = make_client()
        p = c.proc
        c.loaded_sessions.add("s")
        try:
            with self.assertRaises(TimeoutError):
                c.request(
                    "session/prompt",
                    {"sessionId": "s", "prompt": []},
                    timeout=0.05,
                    max_total_timeout=0.5,
                )
        finally:
            p.stdout.items.put(None)
            c._thread.join(2)

    def test_hard_cap_enforced_even_with_updates(self):
        c = make_client()
        p = c.proc
        c.loaded_sessions.add("s")
        stop = threading.Event()

        def reply(d):
            def worker():
                while not stop.is_set():
                    time.sleep(0.02)
                    p.emit(update("s", "tick", kind="agent_thought_chunk"))
            threading.Thread(target=worker, daemon=True).start()

        p.on_send = reply
        try:
            with self.assertRaises(TimeoutError):
                c.request(
                    "session/prompt",
                    {"sessionId": "s", "prompt": []},
                    timeout=0.2,
                    max_total_timeout=0.10,
                    on_update=lambda _d: None,
                )
        finally:
            stop.set()
            p.stdout.items.put(None)
            c._thread.join(2)

    def test_interrupted_recovery_extracts_db_and_scratch_and_dedups(self):
        with tempfile.TemporaryDirectory() as tmp:
            conv_dir = os.path.join(tmp, "conversations")
            brain_dir = os.path.join(tmp, "brain")
            sid = "test-recovery-sid-" + str(int(time.time() * 1000))
            os.makedirs(conv_dir, exist_ok=True)
            sdir = os.path.join(brain_dir, sid, "scratch")
            os.makedirs(sdir, exist_ok=True)
            with open(os.path.join(sdir, "01_tables.md"), "w", encoding="utf-8") as f:
                f.write("# Tables\nA={1,4,7,10}\n")

            long_body = (
                "Initial combinatorial structure splits 84 skeletons into 15 groups.\n"
                + ("Intermediate working notes line about permutations.\n" * 60)
                + "Group 11 yielded a total of 90. Partial sum now stands at 547.\n"
                + "Group 13 total is 120.\n"
                + ("More detailed derivations on Group 14.\n" * 80)
                + "Split 14.3 is now 12. Next step is Group 15."
            ).encode("utf-8")
            _make_conv_db(
                os.path.join(conv_dir, sid + ".db"),
                [
                    (0, 14, 3, b"user prompt", None),
                    (2, 15, 7, b"\x00\x01b$11111111-2222-3333-4444-555555555555\x00" + long_body, b"(response exceeded the output token limit"),
                ],
            )
            orig_load = server.trans_load
            orig_save = server.trans_save
            store = {}
            server.trans_load = lambda s: dict(store.get(s, {}))
            server.trans_save = lambda s, d: store.__setitem__(s, dict(d))
            try:
                prefix, step_idx = server._build_interrupted_recovery_prefix(
                    sid, acp_sid=sid, conv_dir=conv_dir, brain_dir=brain_dir
                )
                self.assertEqual(step_idx, 2)
                self.assertTrue(prefix.startswith(server._RECOVERY_HEAD))
                self.assertIn("262K", prefix)
                self.assertIn("01_tables.md", prefix)
                self.assertIn("547", prefix)
                self.assertIn("Group 13 total is 120", prefix)
                self.assertIn("Next step is Group 15", prefix)

                # Strip helper removes relay sync + recovery + mode prefixes cleanly
                composed = (
                    server._RELAY_SYNC_HEAD + "\nsync" + server._RELAY_SYNC_MARKER
                    + prefix
                    + server._apply_mode_prefix("继续", mode="chat")
                )
                self.assertEqual(server._strip_relay_sync_prefix(composed), "继续")

                # After marking recovered, same step is not re-injected
                server._mark_interrupted_recovered(sid, step_idx)
                prefix2, step_idx2 = server._build_interrupted_recovery_prefix(
                    sid, acp_sid=sid, conv_dir=conv_dir, brain_dir=brain_dir
                )
                self.assertEqual((prefix2, step_idx2), ("", 0))

                # Completed step (status=3) does not trigger recovery
                _make_conv_db(
                    os.path.join(conv_dir, sid + "-ok.db"),
                    [(0, 14, 3, b"u", None), (1, 15, 3, long_body, None)],
                )
                self.assertEqual(
                    server._build_interrupted_recovery_prefix(
                        sid + "-ok", acp_sid=sid + "-ok", conv_dir=conv_dir, brain_dir=brain_dir
                    ),
                    ("", 0),
                )
            finally:
                server.trans_load = orig_load
                server.trans_save = orig_save


if __name__ == "__main__":
    unittest.main()
