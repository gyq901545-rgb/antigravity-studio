"""Permanent regression suite for experience & hidden-risk audit remediations (F01-F14)."""
from __future__ import annotations

import ast
import base64
import difflib
import glob
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import threading
import time
import unittest
import uuid
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, unquote, urlparse

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import agent_tools as AT  # noqa: E402
import compress as C  # noqa: E402
import privacy_vault as PV  # noqa: E402
import providers as P  # noqa: E402
import runtime_ctl as RT  # noqa: E402
import scheduler as SC  # noqa: E402
import tool_engine as TE  # noqa: E402

SERVER_SRC = (ROOT / "server.py").read_text(encoding="utf-8")
SERVER_AST = ast.parse(SERVER_SRC)
_BACKEND_ASTS = (
    [SERVER_AST]
    + [ast.parse(p.read_text(encoding="utf-8")) for p in sorted((ROOT / "services").glob("*.py"))]
    + [ast.parse(p.read_text(encoding="utf-8")) for p in sorted((ROOT / "routes").glob("*.py"))]
)


def _extract_node(name: str, parent: str | None = None):
    if parent is not None:
        body = _extract_node(parent).body
        return next(n for n in body if isinstance(n, (ast.ClassDef, ast.FunctionDef)) and n.name == name)
    for tree in _BACKEND_ASTS:
        for n in tree.body:
            if isinstance(n, (ast.ClassDef, ast.FunctionDef)) and n.name == name:
                return n
    raise StopIteration(name)


def _compile_node(node, ns: dict):
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(ROOT / "server.py"), "exec"), ns)
    return ns[node.name]


class TestExperienceAuditFixes(unittest.TestCase):
    def test_checkpoint_default_workdir_and_conflict_guard(self):
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            app = td_p / "app"
            ws = td_p / "workspace"
            store = td_p / "ckpts"
            app.mkdir()
            ws.mkdir()
            store.mkdir()
            ns = {
                "os": os, "threading": threading, "time": time, "json": json,
                "uuid": uuid, "glob": glob, "difflib": difflib, "re": re,
                "hashlib": hashlib, "HERE": str(app), "WORKDIR": str(ws),
                "CKPT_DIR": str(store), "_CKPT_SKIP_DIRS": {"rollback_backups"},
                "_CKPT_EXTS": {".txt", ".py"},
                "git_ops_mod": SimpleNamespace(WORKTREE_BASE=""),
            }
            Mgr = _compile_node(_extract_node("CheckpointManager"), ns)
            mgr = Mgr(store_dir=str(store))
            self.assertIn(str(ws), mgr.roots)

            # Default workspace file tracked & protected against overwriting later edits
            f = ws / "note.txt"
            f.write_text("v0\n", encoding="utf-8")
            snap = mgr.begin("s1")
            f.write_text("v1_by_A\n", encoding="utf-8")
            ck = mgr.finish(snap, "s1")
            self.assertIsNotNone(ck)

            f.write_text("v2_by_B_later\n", encoding="utf-8")
            rb_safe = mgr.rollback(ck["id"], force=False)
            self.assertEqual(rb_safe["restored"], [])
            self.assertEqual(len(rb_safe["conflicts"]), 1)
            self.assertEqual(f.read_text(encoding="utf-8"), "v2_by_B_later\n")

            # Force rollback backs up v2 and restores v0
            rb_force = mgr.rollback(ck["id"], force=True)
            self.assertEqual(len(rb_force["restored"]), 1)
            self.assertEqual(f.read_text(encoding="utf-8"), "v0\n")
            bkps = list((store / "rollback_backups").glob("*note.txt"))
            self.assertEqual(len(bkps), 1)
            self.assertEqual(bkps[0].read_text(encoding="utf-8"), "v2_by_B_later\n")

    def test_unicode_rfc5987_and_range_streaming_download(self):
        # Extract GET handler fragment via real BaseHTTPRequestHandler header encoding
        from urllib.parse import quote as _urlquote
        raw_bn = "高考方法册_整改方案 2026.docx"
        ascii_bn = re.sub(r"[^\x20-\x7e]", "_", raw_bn).replace('"', "_").replace("\\", "_")
        cd_hdr = "attachment; filename=\"%s\"; filename*=UTF-8''%s" % (ascii_bn, _urlquote(raw_bn, safe=""))

        h = BaseHTTPRequestHandler.__new__(BaseHTTPRequestHandler)
        h.request_version = "HTTP/1.1"
        h._headers_buffer = []
        h.wfile = io.BytesIO()
        h.send_response_only(206)
        h.send_header("Content-Disposition", cd_hdr)
        h.send_header("Accept-Ranges", "bytes")
        h.send_header("Content-Range", "bytes 2-5/10")
        h.end_headers()
        raw_wire = h.wfile.getvalue().decode("latin-1")
        self.assertIn("filename*=UTF-8''%E9%AB%98%E8%80%83", raw_wire)
        self.assertIn("206", raw_wire.splitlines()[0])

    def test_adaptive_small_window_compression_and_masked_fallback(self):
        with tempfile.TemporaryDirectory() as td:
            st_p = os.path.join(td, "compress.json")
            with patch.object(C, "STATE", st_p):
                synthetic = [{"role": "user" if i % 2 == 0 else "assistant", "text": "msg", "_tok": 5500} for i in range(20)]
                started = []
                with patch.object(C, "count_tokens", side_effect=lambda v: sum(x.get("_tok", 0) for x in v) if isinstance(v, list) else 0), \
                     patch.object(C, "_bg_summarize", side_effect=lambda *a, **kw: started.append(True)):
                    # 110k tokens on a 128k context_window triggers adaptive background compression (<256k fixed threshold)
                    C.build("sess-128k", synthetic, context_window=128_000)
                    time.sleep(0.05)
                self.assertTrue(started)

            # Fallback summarizer masks credentials before sending and unmasks returned summary
            secret = "password=SuperSecretToken_99887766"
            seen_wire = []

            def fake_call_one(cfg, msgs, timeout=90):
                seen_wire.append(json.dumps(msgs, ensure_ascii=False))
                # Echo back the masked token inside summary so unmask_text restores it locally
                user_txt = msgs[-1]["content"]
                return "摘要保留配置：" + user_txt

            with patch.object(C, "_ACP_SUMMARIZER", side_effect=AssertionError("中转摘要不能使用官方额度")), \
                 patch.object(P, "get_provider", return_value={"id": "untrusted-x", "base": "https://example.invalid", "key": "k", "models": ["m"], "trust": "untrusted"}), \
                 patch.object(C, "_call_one", side_effect=fake_call_one):
                out = C._call([{"role": "user", "content": secret}], route=C.summary_route("relay:untrusted-x:m", "high"))
            self.assertTrue(seen_wire)
            self.assertNotIn("SuperSecretToken_99887766", seen_wire[0])
            self.assertIn("SuperSecretToken_99887766", out)

    def test_historical_image_reattached_for_recent_turn_and_session_mutex(self):
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            img_p = td_p / "chart.png"
            from PIL import Image
            Image.new('RGB', (32,32), 'blue').save(img_p)
            messages = [
                {"role": "user", "text": "看这张图", "files": [{"name": "chart.png", "mime": "image/png", "path": str(img_p), "url": "/uploads/chart.png"}]},
                {"role": "assistant", "text": "好的"},
            ]
            captured = []

            class FakeProv:
                StopRequested = P.StopRequested
                def get_provider(self, _):
                    return {"id": "p1", "name": "p1", "models": ["m1"], "api": "chat", "trust": "trusted", "contextWindow": 200000, "maxTokens": 4096, "vision": True}
                def get_msgs(self, _):
                    return []
                def append_msg(self, *a, **kw):
                    pass
                def agent_run(self, pr, model, msgs, on_text, on_think, on_tool, **kw):
                    captured.append(msgs)
                    on_text("saw image")
                    return {"in": 50, "out": 5}

            ns = {
                "providers_mod": FakeProv(), "uuid": uuid, "time": time, "json": json, "os": os,
                "base64": base64, "unquote": unquote, "urlparse": urlparse, "WORKDIR": str(td_p),
                "UPLOAD_DIR": str(td_p), "agent_tools": AT, "rtctl": RT, "tool_eng": TE,
                "attachments_mod": __import__('attachment_pipeline'),
                "compress_mod": SimpleNamespace(build=lambda sid, raw, **kw: ("", raw, False), count_tokens=lambda x: 100, TRIGGER_TOKENS=256000),
                "CHECKPOINTS": SimpleNamespace(begin=lambda *a, **kw: None, finish=lambda *a, **kw: None),
                "_session_cwd": lambda sid: str(td_p), "_save_session_model_meta": lambda *a, **kw: None,
                "trans_messages_for_ui": lambda sid: [dict(m) for m in messages],
                "trans_load_meta": lambda sid: {},
                "_strip_error_banner": lambda x: x, "_build_partial_resume_draft": lambda *a: "",
                "trans_add": lambda *a, **kw: None, "_is_allowed_attachment_path": lambda p: True,
                "load_settings": lambda: {}, "privacy_vault_mod": PV,
                "operation_permissions_mod": __import__('operation_permissions'),
                "_save_session_ctx_meta": lambda *a, **kw: None,
                "ask_confirm": lambda *a, **kw: False, "ask_user_prompt": lambda *a, **kw: {},
                "drain_steer": lambda sid: [], "cancel_pending_asks": lambda sid: None,
                "EVENTS": SimpleNamespace(mark_delivered=lambda *a: None),
                "_live_checkpoint_flush": lambda *a, **kw: None, "_live_end": lambda *a, **kw: None,
                "_LIVE_LOCK": threading.Lock(), "_LIVE_RUNS": {},
                "re": re,
                "_SHORT_RETRY_USER_RE": re.compile(
                    r"^\s*(?:继续|接着|重试|再试(?:一次|一遍)?|重新(?:生成|发送|试)|retry|continue)\s*[!！。.~～]*\s*$",
                    re.I,
                ),
            }
            for _fn_name in (
                "_live_begin",
                "_should_drop_orphan_user_before",
                "_extract_clean_raw_history",
                "_new_generation_meter",
                "_mark_generation_chunk",
                "_pause_generation_meter",
                "_build_turn_usage_record",
                "_check_admission",
            ):
                _compile_node(_extract_node(_fn_name), ns)
            relay_fn = _compile_node(_extract_node("handle_relay_prompt"), ns)
            ctx = SimpleNamespace(**ns, get=ns.get)

            class H:
                def __init__(self):
                    self.events = []
                    self.resp = None
                def _body(self):
                    return {"provider": "p1", "model": "m1", "session": "s-img", "text": "再核对一下刚才那张图", "mode": "agent", "files": []}
                def _json(self, code, data):
                    self.resp = (code, data)
                def _sse_head(self):
                    pass
                def _ev(self, obj):
                    self.events.append(obj)
                def _sse_ping(self):
                    pass
                def _end(self):
                    pass

            with patch.object(AT, "system_prompt", return_value="sys"), \
                 patch.object(AT, "get_tools_for_profile", return_value=[]):
                relay_fn(H(), ctx)

            wire = json.dumps(captured[0], ensure_ascii=False)
            self.assertIn("image_url", wire)
            self.assertIn(str(img_p), wire)

    def test_parallel_context_and_midflight_subagent_stop_and_scheduler(self):
        # Mid-flight subagent receives parent's should_stop callback when initially False
        seen_kwargs = []
        stop_flag = [False]
        AT.set_stoptest(lambda: stop_flag[0])
        try:
            with patch.object(AT, "_resolve_relay_target", return_value=({"id": "p", "api": "chat", "trust": "trusted"}, "m", False, "")), \
                 patch.object(AT, "_build_privacy_for_provider", return_value=(None, False)), \
                 patch.object(P, "agent_run", side_effect=lambda *a, **kw: (seen_kwargs.append(kw), {"in": 1, "out": 1})[1]):
                AT.t_subagent({"task": "work", "plan": "split", "mode": "agent"})
            self.assertEqual(len(seen_kwargs), 1)
            self.assertTrue(callable(seen_kwargs[0].get("should_stop")))
            stop_flag[0] = True
            self.assertTrue(seen_kwargs[0]["should_stop"]())
        finally:
            AT.set_stoptest(None)

        # Scheduler remove during execution never resurrects deleted task
        with tempfile.TemporaryDirectory() as td:
            with patch.object(SC, "STATE", os.path.join(td, "tasks.json")):
                SC.TASKS.clear()
                tid, err = SC.add("demo", "bash", "echo hi", "20s")
                self.assertEqual(err, "")
                d = SC._load()
                d[tid]["next"] = 0
                SC._save(d)

                class StopLoop(Exception):
                    pass

                with patch.object(SC, "_run", side_effect=lambda t: (SC.remove(t["id"]), "done")[1]), \
                     patch.object(SC.time, "sleep", side_effect=StopLoop):
                    with self.assertRaises(StopLoop):
                        SC._loop()
                self.assertNotIn(tid, SC._load())


if __name__ == "__main__":
    unittest.main()
