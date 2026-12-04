import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
for _p in (ROOT, TESTS_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import server as srv
import transcript_db
from _frontend_helpers import load_edition_runtime_view, studio_bundle_path


class TestSessionSwitchPerf(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "test_transcripts.db")
        self.db = transcript_db.TranscriptDB(self.db_path)

    def tearDown(self):
        try:
            self.db.close()
        except Exception:
            pass
        self.tmp.cleanup()

    def test_load_session_meta_returns_meta_without_messages(self):
        sid = "sess-meta-1"
        self.db.save_transcript(
            sid,
            {
                "cwd": "/srv/antigravity-workspace",
                "worktree": {"branch": "main"},
                "usage": {"in": 1200, "out": 300, "cacheRead": 800, "cacheReported": True},
                "messages": [{"role": "user", "text": "hello " * 200}],
            },
        )
        meta = self.db.load_session_meta(sid)
        self.assertIsNotNone(meta)
        self.assertNotIn("messages", meta)
        self.assertEqual(meta.get("cwd"), "/srv/antigravity-workspace")
        self.assertEqual(meta.get("worktree"), {"branch": "main"})
        self.assertEqual(meta["usage"]["in"], 1200)
        self.assertEqual(meta["usage"]["cacheRead"], 800)

    def test_slim_messages_for_ui_truncates_long_tool_title_without_mutating_source(self):
        long_title = "run_command: " + ("x" * 1000)
        src = [
            {
                "role": "assistant",
                "text": "ok",
                "tools": [
                    {"name": "run_command", "title": long_title},
                    {"name": "read_file", "title": "short title"},
                ],
            }
        ]
        slim = srv._slim_messages_for_ui(src, max_tool_title=260)
        # Source must stay completely untouched
        self.assertEqual(src[0]["tools"][0]["title"], long_title)
        # UI payload must be slimmed
        slim_title = slim[0]["tools"][0]["title"]
        self.assertLessEqual(len(slim_title), 261)
        self.assertTrue(slim_title.endswith("…"))
        self.assertEqual(slim[0]["tools"][1]["title"], "short title")

    def test_format_usage_payload_computes_totals_and_cache_rate(self):
        u1 = srv._format_usage_payload({"in": 200, "out": 50, "cacheRead": 800, "cacheReported": True})
        self.assertEqual(u1["total"], 250)
        self.assertTrue(u1["cacheReported"])
        self.assertEqual(u1["cacheRate"], 80.0)

        u2 = srv._format_usage_payload({"in": 100, "out": 20})
        self.assertEqual(u2["total"], 120)
        self.assertFalse(u2["cacheReported"])
        self.assertIsNone(u2["cacheRate"])

    def test_session_load_endpoint_embeds_usage_running_and_slims_tools(self):
        sid = "sess-load-e2e"
        huge_title = "echo " + ("A" * 2000)
        self.db.save_transcript(
            sid,
            {
                "cwd": "/srv/antigravity-workspace",
                "usage": {"in": 500, "out": 100, "cacheRead": 500, "cacheReported": True},
                "messages": [
                    {"role": "user", "text": "ping"},
                    {
                        "role": "assistant",
                        "text": "pong",
                        "tools": [{"name": "run_command", "title": huge_title}],
                    },
                ],
            },
        )
        captured = {}

        class DummyHandler:
            path = "/api/session/load"

            def _auth(self, for_mutation=False):
                return True

            def _body(self):
                return {"session": sid, "limit": 20}

            def _json(self, code, payload):
                captured["code"] = code
                captured["payload"] = payload

        h = DummyHandler()
        with patch.object(srv, "_get_trans_db", return_value=self.db), \
             patch.object(srv.ACP, "is_prompt_active", return_value=False):
            srv.Handler._do_POST_impl(h)

        self.assertEqual(captured.get("code"), 200)
        p = captured["payload"]
        self.assertEqual(p["session"], sid)
        self.assertEqual(p["cwd"], "/srv/antigravity-workspace")
        self.assertIn("usage", p)
        self.assertEqual(p["usage"]["total"], 600)
        self.assertEqual(p["usage"]["cacheRate"], 50.0)
        self.assertIn("running", p)
        self.assertFalse(p["running"]["active"])
        self.assertEqual(p["running"]["msgCount"], 2)
        self.assertLessEqual(len(p["messages"][1]["tools"][0]["title"]), 261)

    def test_frontend_inline_scripts_and_sw_version(self):
        html = open(os.path.join(ROOT, "index.html"), encoding="utf-8").read()
        bundle_path = studio_bundle_path(ROOT)
        runtime_src = load_edition_runtime_view("index.html", root=ROOT)
        self.assertIn("_applyOpenSessionData", runtime_src)
        self.assertIn("pointerdown", runtime_src)
        # Check built Studio bundle explicitly with `node --check`
        r_bundle = subprocess.run(["node", "--check", str(bundle_path)], capture_output=True, text=True)
        self.assertEqual(r_bundle.returncode, 0, msg=r_bundle.stderr)
        checked = 1
        scripts = re.findall(r"<script(?:\s[^>]*)?>(.*?)</script>", html, re.S)
        for s in scripts:
            if not s.strip():
                continue
            with tempfile.NamedTemporaryFile("w", suffix=".js", delete=True) as f:
                f.write(s)
                f.flush()
                r = subprocess.run(["node", "--check", f.name], capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, msg=r.stderr)
                checked += 1
        self.assertGreater(checked, 0)
        sw = open(os.path.join(ROOT, "static", "sw.js"), encoding="utf-8").read()
        sw_ver = re.search(r"const\s+CACHE\s*=\s*['\"]agweb-v(\d+)['\"]", sw)
        self.assertIsNotNone(sw_ver)
        self.assertGreaterEqual(int(sw_ver.group(1)), 15)
        self.assertIn("const CACHE_PREFIX = 'agweb-'", sw)
        self.assertIn("const myModelVal", runtime_src)
        self.assertIn("applySavedSessionModel(sid, c.lastModel, c.lastEffort)", runtime_src)
        self.assertIn("saveSessionCtx", runtime_src)
        self.assertIn("appendMsgFiles(userW, userB, files, true)", runtime_src)
        self.assertIn("_STOPPING_PROMISES", runtime_src)
        self.assertTrue("url:a.url" in runtime_src or "url: a.url" in runtime_src)

    def test_session_scoped_last_model_isolated_across_sessions(self):
        self.db.save_transcript("sess-a", {"messages": [{"role": "user", "text": "hi"}]})
        self.db.save_transcript("sess-b", {"messages": [{"role": "user", "text": "hello"}]})
        self.db.update_session_extras("sess-a", {"lastModel": "gemini-4-neon", "preferredModel": "gemini-4-neon", "lastEffort": ""})
        self.db.update_session_extras("sess-b", {"lastModel": "relay:kuaiapi-gpt:gpt-6.1-sol", "lastEffort": "xhigh"})

        def load_sid(sid):
            captured = {}
            class DummyHandler:
                path = "/api/session/load"
                def _auth(self, for_mutation=False): return True
                def _body(self): return {"session": sid, "limit": 20}
                def _json(self, code, payload):
                    captured["code"] = code
                    captured["payload"] = payload
            with patch.object(srv, "_get_trans_db", return_value=self.db), \
                 patch.object(srv.ACP, "is_prompt_active", return_value=False):
                srv.Handler._do_POST_impl(DummyHandler())
            return captured

        ra = load_sid("sess-a")
        rb = load_sid("sess-b")
        self.assertEqual(ra["code"], 200)
        self.assertEqual(rb["code"], 200)
        self.assertEqual(ra["payload"]["lastModel"], "gemini-4-neon")
        self.assertEqual(ra["payload"]["lastEffort"], "")
        self.assertEqual(rb["payload"]["lastModel"], "relay:kuaiapi-gpt:gpt-6.1-sol")
        self.assertEqual(rb["payload"]["lastEffort"], "xhigh")

    def test_session_ctx_persisted_and_never_zeroed_on_reload(self):
        sid = "sess-ctx-keep"
        self.db.save_transcript(sid, {"messages": [{"role": "user", "text": "hi"}]})
        with patch.object(srv, "_get_trans_db", return_value=self.db):
            srv._save_session_ctx_meta(sid, 128400, 1000000)
            # Zero value without force must NEVER wipe an existing non-zero context
            srv._save_session_ctx_meta(sid, 0, 1000000)
            # Updating used with size=0 must preserve existing context window size
            srv._save_session_ctx_meta(sid, 145000, 0)
            captured = {}
            class DummyHandler:
                path = "/api/session/load"
                def _auth(self, for_mutation=False): return True
                def _body(self): return {"session": sid, "limit": 20}
                def _json(self, code, payload):
                    captured["code"] = code
                    captured["payload"] = payload
            with patch.object(srv.ACP, "is_prompt_active", return_value=False):
                srv.Handler._do_POST_impl(DummyHandler())
            self.assertEqual(captured["code"], 200)
            self.assertEqual(captured["payload"]["ctx"], {"used": 145000, "size": 1000000})

    def test_legacy_session_without_last_ctx_backfills_automatically(self):
        sid = "sess-legacy-ctx"
        self.db.save_transcript(sid, {
            "messages": [
                {"role": "user", "text": "Please analyze this architecture " * 40},
                {"role": "assistant", "text": "Here is the detailed analysis " * 40},
            ]
        })
        with patch.object(srv, "_get_trans_db", return_value=self.db), \
             patch.object(srv.ACP, "is_prompt_active", return_value=False):
            captured = {}
            class DummyHandler:
                path = "/api/session/load"
                def _auth(self, for_mutation=False): return True
                def _body(self): return {"session": sid, "limit": 20}
                def _json(self, code, payload):
                    captured["code"] = code
                    captured["payload"] = payload
            srv.Handler._do_POST_impl(DummyHandler())
            self.assertEqual(captured["code"], 200)
            self.assertGreater(captured["payload"]["ctx"]["used"], 100)

    def test_rtctl_wait_session_stopped_idle_orders_stop_before_next(self):
        import threading
        import time
        import runtime_ctl as rtctl

        sid = "sess-stop-race"
        rtctl.register("req-old-1", sid)
        order = []

        def old_worker():
            time.sleep(0.08)
            order.append("old_aborted_saved")
            rtctl.unregister("req-old-1")

        t = threading.Thread(target=old_worker)
        t.start()
        hit = rtctl.stop_by_session(sid)
        self.assertEqual(hit, ["req-old-1"])
        ok = rtctl.wait_session_stopped_idle(sid, timeout=1.5)
        order.append("new_user_saved")
        t.join(timeout=2)
        self.assertTrue(ok)
        self.assertEqual(order, ["old_aborted_saved", "new_user_saved"])

    def test_short_image_user_msg_deduped_and_preserves_files(self):
        sid = "sess-img-dedup"
        f1 = [{"name": "s1.jpg", "url": "/uploads/s1.jpg", "mime": "image/jpeg"}]
        f2 = [{"name": "s2.jpg", "url": "/uploads/s2.jpg", "mime": "image/jpeg"}]
        self.db.save_transcript(sid, {
            "messages": [
                {"role": "user", "text": "这是什么", "ts": 1000, "files": f1},
                {"role": "assistant", "text": "这是向导界面", "ts": 1005},
                {"role": "user", "text": "[附件 1 个]", "ts": 1020, "files": f2},
                {"role": "assistant", "text": "收到图片", "ts": 1025},
            ]
        })
        native = [
            {"role": "user", "text": "这是什么\n[附 1 张图]", "ts": 1000, "model": ""},
            {"role": "assistant", "text": "这是向导界面", "ts": 1005, "model": "gemini-4-neon"},
            {"role": "user", "text": "[附 1 张图]", "ts": 1020, "model": ""},
            {"role": "assistant", "text": "收到图片", "ts": 1025, "model": "gemini-4-neon"},
        ]
        with patch.object(srv, "_get_trans_db", return_value=self.db), \
             patch.object(srv, "_agy_transcript_path", return_value="/tmp/fake_agy_traj.jsonl"), \
             patch.object(srv, "_load_agy_transcript", return_value=native), \
             patch.object(srv, "_file_stat_sig", return_value=(1, 1)):
            with srv._UI_TRANS_CACHE_LOCK:
                srv._UI_TRANS_CACHE.pop(sid, None)
            merged = srv.trans_messages_for_ui(sid)
        users = [m for m in merged if m.get("role") == "user"]
        self.assertEqual(len(users), 2)
        self.assertEqual(users[0]["text"], "这是什么")
        self.assertEqual(users[0].get("files"), f1)
        self.assertEqual(users[1].get("files"), f2)


if __name__ == "__main__":
    unittest.main()
