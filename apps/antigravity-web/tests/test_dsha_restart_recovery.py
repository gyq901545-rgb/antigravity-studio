"""Regression tests for DSHA restart recovery:
1. Official models never wiped to '需要重新登录' on /api/session/load after server restart;
2. Live streaming checkpoints flush to disk and salvage thinking/text/tools on SIGKILL restart;
3. Both official ACP (status=2 & crashSalvaged fallback) and relay resume from salvaged thinking without restarting from scratch.
"""
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = Path(__file__).resolve().parent
for _p in (str(ROOT), str(TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import server  # noqa: E402
from _frontend_helpers import load_edition_runtime_view, studio_bundle_path  # noqa: E402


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


class DshaRestartRecoveryTests(unittest.TestCase):
    def test_live_checkpoint_flush_salvage_and_official_acp_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            ckpt_dir = os.path.join(tmp, "live_checkpoints")
            conv_dir = os.path.join(tmp, "conversations")
            brain_dir = os.path.join(tmp, "brain")
            os.makedirs(conv_dir, exist_ok=True)
            os.makedirs(brain_dir, exist_ok=True)

            sid = "dsha-crash-sid-001"
            acc_think = ["Step 1: audited nftables and tool_broker.\n" * 4]
            acc_text = ["正在汇总第 2 阶段核查结论："]
            acc_tools = {"t1": {"id": "t1", "title": "read_file: server.py", "status": "completed"}}

            # Simulate an active streaming turn flushing to disk before SIGKILL
            server._live_begin(
                sid, model="Gemini 4 Neon", req_id="req-old",
                acc_text=acc_text, acc_think=acc_think, acc_tools=acc_tools,
                think_sec_fn=lambda: 14.2, relay=False, acp_sid=sid,
            )
            flushed = server._live_checkpoint_flush(sid, force=True, ckpt_dir=ckpt_dir)
            self.assertTrue(flushed)
            ckpt_file = server._live_ckpt_path(sid, ckpt_dir=ckpt_dir)
            self.assertTrue(os.path.isfile(ckpt_file))

            # Simulate process SIGKILL (do NOT call _live_end); clear RAM only
            with server._LIVE_LOCK:
                server._LIVE_RUNS.pop(sid, None)

            # Intercept trans_add / trans_load / trans_save into an in-memory store
            store = {sid: {"messages": [], "usage": {}}}
            orig_add = server.trans_add
            orig_load = server.trans_load
            orig_save = server.trans_save

            def fake_add(s, role, text, usage=None, model=None, think=None, tools=None,
                         files=None, relay=False, checkpoint=None, aborted=False,
                         is_error=False, turn_trace=None, resume_draft=None,
                         think_sec=None, elapsed_sec=None, crash_salvaged=False):
                entry = {"role": role, "text": text, "ts": int(time.time()), "model": model or ""}
                if think:
                    entry["think"] = think
                if tools:
                    entry["tools"] = tools
                if relay:
                    entry["relay"] = True
                if aborted:
                    entry["aborted"] = True
                if is_error:
                    entry["isError"] = True
                if resume_draft:
                    entry["resumeDraft"] = resume_draft
                if crash_salvaged:
                    entry["crashSalvaged"] = True
                store.setdefault(s, {"messages": [], "usage": {}})["messages"].append(entry)

            server.trans_add = fake_add
            server.trans_load = lambda s: dict(store.get(s, {"messages": [], "usage": {}}))
            server.trans_save = lambda s, d: store.__setitem__(s, dict(d))
            try:
                # Server restarts with a NEW bootId -> salvages orphaned checkpoint
                salvaged = server._salvage_interrupted_checkpoints(
                    ckpt_dir=ckpt_dir, current_boot_id="new-boot-999"
                )
                self.assertEqual(salvaged, 1)
                self.assertFalse(os.path.exists(ckpt_file))

                msgs = store[sid]["messages"]
                self.assertEqual(len(msgs), 1)
                m = msgs[0]
                self.assertTrue(m.get("crashSalvaged"))
                self.assertFalse(m.get("isError", False))
                self.assertIn("nftables and tool_broker", m.get("think", ""))
                self.assertIn("nftables and tool_broker", m.get("resumeDraft", ""))
                self.assertIn("已自动抢救中断前进度", m.get("text", ""))

                # Next official ACP turn picks up salvaged checkpoint even when conv DB is empty
                prefix, marker = server._build_interrupted_recovery_prefix(
                    sid, acp_sid=sid, conv_dir=conv_dir, brain_dir=brain_dir
                )
                self.assertLess(marker, 0)
                self.assertTrue(prefix.startswith(server._RECOVERY_HEAD))
                self.assertIn("nftables and tool_broker", prefix)
                self.assertIn("read_file: server.py", prefix)

                # Once marked recovered, same checkpoint is NOT injected a second time
                server._mark_interrupted_recovered(sid, marker)
                prefix2, marker2 = server._build_interrupted_recovery_prefix(
                    sid, acp_sid=sid, conv_dir=conv_dir, brain_dir=brain_dir
                )
                self.assertEqual(prefix2, "")
                self.assertEqual(marker2, 0)
            finally:
                server.trans_add = orig_add
                server.trans_load = orig_load
                server.trans_save = orig_save

    def test_live_end_removes_checkpoint_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            ckpt_dir = os.path.join(tmp, "live_checkpoints")
            sid = "normal-finish-sid"
            server._live_begin(sid, model="m", req_id="r1", acc_text=["hello"], acc_think=["deep thought text here"])
            self.assertTrue(server._live_checkpoint_flush(sid, force=True, ckpt_dir=ckpt_dir))
            fp = server._live_ckpt_path(sid, ckpt_dir=ckpt_dir)
            self.assertTrue(os.path.isfile(fp))
            server._live_end(sid, "r1", ckpt_dir=ckpt_dir)
            self.assertFalse(os.path.exists(fp))

    def test_status_2_sigkilled_acp_step_is_recovered(self):
        with tempfile.TemporaryDirectory() as tmp:
            conv_dir = os.path.join(tmp, "conversations")
            brain_dir = os.path.join(tmp, "brain")
            os.makedirs(conv_dir, exist_ok=True)
            sid = "sigkill-status2-sid"
            payload = (
                b"\x00\x01" + ("Already verified all 5 firewall rules and moving to step 6 next.\n" * 3).encode("utf-8")
            )
            _make_conv_db(
                os.path.join(conv_dir, sid + ".db"),
                [(0, 14, 3, b"user msg", None), (5, 15, 2, payload, None)],
            )
            store = {}
            orig_load, orig_save = server.trans_load, server.trans_save
            server.trans_load = lambda s: dict(store.get(s, {}))
            server.trans_save = lambda s, d: store.__setitem__(s, dict(d))
            try:
                prefix, step_idx = server._build_interrupted_recovery_prefix(
                    sid, acp_sid=sid, conv_dir=conv_dir, brain_dir=brain_dir
                )
                self.assertEqual(step_idx, 5)
                self.assertIn("status=2", prefix)
                self.assertIn("verified all 5 firewall rules", prefix)
            finally:
                server.trans_load, server.trans_save = orig_load, orig_save

    def test_frontend_fillmodels_does_not_wipe_official_models_on_empty_array(self):
        bundle_path = studio_bundle_path(ROOT)
        cp = subprocess.run(["node", "--check", str(bundle_path)], capture_output=True, text=True)
        self.assertEqual(cp.returncode, 0, msg=cp.stderr)

        runtime_src = load_edition_runtime_view("index.html", root=ROOT)
        self.assertIn("syncServerAfterRestart", runtime_src)
        self.assertIn("modelsReady", runtime_src)
        self.assertIn("opts.forceClear", runtime_src)
        self.assertIn("官方模型：正在重连加载…", runtime_src)
        self.assertNotIn("if (c.models) fillModels(c.models);", runtime_src)


if __name__ == "__main__":
    unittest.main()
