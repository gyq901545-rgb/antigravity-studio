"""Performance refactor unit & benchmark tests (isolated, no live ACP spawn)."""
import ast
import gzip
import io
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import providers as providers_mod
from session_titles import safe_session_title

SERVER_SRC = ROOT / "server.py"
TREE = ast.parse(SERVER_SRC.read_text(encoding="utf-8"))
_SERVICE_TREES = [
    ast.parse((ROOT / "services" / nm).read_text(encoding="utf-8"))
    for nm in ("transcript_repo.py", "interaction_service.py", "acp_client.py")
]


def _extract_server_ns():
    want_funcs = {
        "_file_stat_sig",
        "_summarize_transcript_file",
        "_scan_local_transcript_index",
        "_paginate_messages",
        "_live_begin",
        "_live_end",
        "_live_snapshot",
        "_trans_path",
        "trans_load",
        "trans_save",
        "trans_add",
        "_trim_think_for_storage",
        "trans_messages_for_ui",
        "_agy_transcript_path",
        "_load_agy_transcript",
    }
    want_classes = {"AcpClient"}
    want_assigns = {
        "_LOCAL_SID_RE", "_TRANS_INDEX_LOCK", "_TRANS_INDEX_CACHE",
        "_LIVE_LOCK", "_LIVE_RUNS", "_TRANS_LOCK",
        "_UI_TRANS_CACHE_LOCK", "_UI_TRANS_CACHE", "_UI_TRANS_CACHE_MAX",
        "AGY_BRAIN_DIR",
    }
    body = []
    seen_funcs = set()
    seen_classes = set()
    seen_assigns = set()
    for tree in _SERVICE_TREES + [TREE]:
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name in want_funcs and node.name not in seen_funcs:
                seen_funcs.add(node.name)
                body.append(node)
            elif isinstance(node, ast.ClassDef) and node.name in want_classes and node.name not in seen_classes:
                seen_classes.add(node.name)
                body.append(node)
            elif isinstance(node, ast.Assign):
                targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
                if any(t in want_assigns and t not in seen_assigns for t in targets):
                    seen_assigns.update(t for t in targets if t in want_assigns)
                    body.append(node)
    handler_ast = next(n for n in TREE.body if isinstance(n, ast.ClassDef) and n.name == "Handler")
    send_ast = next(n for n in handler_ast.body if isinstance(n, ast.FunctionDef) and n.name == "_send")
    body.append(send_ast)

    ns = {
        "os": os,
        "re": re,
        "json": json,
        "time": time,
        "gzip": gzip,
        "threading": threading,
        "WORKDIR": "/tmp",
        "TRANS_DIR": "/tmp",
        "_meta": lambda: {},
        "safe_session_title": safe_session_title,
    }
    exec(compile(ast.Module(body=body, type_ignores=[]), str(SERVER_SRC), "exec"), ns)
    return ns


NS = _extract_server_ns()


class FakeHandler:
    def __init__(self, ae=""):
        self.headers = {"accept-encoding": ae}
        self.status = None
        self.resp_headers = []
        self.wfile = io.BytesIO()

    def send_response(self, code):
        self.status = code

    def send_header(self, k, v):
        self.resp_headers.append((k.lower(), v))

    def end_headers(self):
        pass

    _send = NS["_send"]


class TestPerfRefactor(unittest.TestCase):
    def test_public_view_trims_unused_model_meta(self):
        big_meta = {
            f"model-{i}": {"name": f"Model {i}", "description": "x" * 120}
            for i in range(500)
        }
        raw = [{
            "id": "surplus",
            "name": "Surplus",
            "kind": "openai",
            "base": "https://api.example.com/v1",
            "key": "sk-1234567890abcdef",
            "models": ["model-1", "model-42"],
            "modelMeta": big_meta,
        }]
        view = providers_mod.public_view(raw)
        self.assertEqual(len(view), 1)
        self.assertEqual(sorted(view[0]["modelMeta"].keys()), ["model-1", "model-42"])
        self.assertLess(len(json.dumps(view)), 1000)

    def test_paginate_messages_and_user_offset(self):
        pag = NS["_paginate_messages"]
        msgs = []
        for i in range(100):
            msgs.append({"role": "user" if i % 2 == 0 else "assistant", "text": f"m{i}"})

        # Full compatibility when limit=0
        all_m, info0 = pag(msgs, limit=0)
        self.assertEqual(len(all_m), 100)
        self.assertFalse(info0["hasMore"])
        self.assertEqual(info0["userBefore"], 0)

        # Initial tail page (30)
        p1, i1 = pag(msgs, limit=30)
        self.assertEqual(len(p1), 30)
        self.assertEqual(p1[0]["text"], "m70")
        self.assertEqual(p1[-1]["text"], "m99")
        self.assertTrue(i1["hasMore"])
        self.assertEqual(i1["start"], 70)
        self.assertEqual(i1["userBefore"], 35)

        # Older page (40 before 70 -> 30..70)
        p2, i2 = pag(msgs, limit=40, before=i1["start"])
        self.assertEqual(len(p2), 40)
        self.assertEqual(p2[0]["text"], "m30")
        self.assertEqual(p2[-1]["text"], "m69")
        self.assertTrue(i2["hasMore"])
        self.assertEqual(i2["start"], 30)
        self.assertEqual(i2["userBefore"], 15)

        # Final older page (40 before 30 -> 0..30)
        p3, i3 = pag(msgs, limit=40, before=i2["start"])
        self.assertEqual(len(p3), 30)
        self.assertEqual(p3[0]["text"], "m0")
        self.assertFalse(i3["hasMore"])
        self.assertEqual(i3["start"], 0)
        self.assertEqual(i3["userBefore"], 0)
        self.assertEqual([m["text"] for m in (p3 + p2 + p1)], [m["text"] for m in msgs])

    def test_transcript_index_incremental_cache(self):
        with tempfile.TemporaryDirectory() as td:
            load_calls = []

            def fake_trans_load(sid):
                load_calls.append(sid)
                with open(os.path.join(td, sid + ".json"), encoding="utf-8") as f:
                    return json.load(f)

            NS["TRANS_DIR"] = td
            NS["trans_load"] = fake_trans_load
            NS["_TRANS_INDEX_CACHE"].clear()

            sid1 = "11111111-2222-3333-4444-555555555555"
            sid2 = "rabcdef1234"
            for sid, txt in ((sid1, "first session hello"), (sid2, "relay session test")):
                with open(os.path.join(td, sid + ".json"), "w", encoding="utf-8") as f:
                    json.dump({"messages": [{"role": "user", "text": txt, "ts": 1700000000, "relay": sid == sid2}]}, f)

            # First scan reads both files
            res1 = dict(NS["_scan_local_transcript_index"]({}))
            self.assertEqual(len(load_calls), 2)
            self.assertEqual(res1[sid1]["title"], "first session hello")
            self.assertTrue(res1[sid2]["relay"])

            # Second scan: 0 disk json reads
            load_calls.clear()
            res2 = dict(NS["_scan_local_transcript_index"]({}))
            self.assertEqual(len(load_calls), 0)
            self.assertEqual(set(res2.keys()), {sid1, sid2})

            # Update only sid1 -> reloads only sid1
            with open(os.path.join(td, sid1 + ".json"), "w", encoding="utf-8") as f:
                json.dump({"messages": [{"role": "user", "text": "updated title here!", "ts": 1700000999}]}, f)
            res3 = dict(NS["_scan_local_transcript_index"]({}))
            self.assertEqual(load_calls, [sid1])
            self.assertEqual(res3[sid1]["title"], "updated title here!")

            # Remove sid2 -> evicted from cache
            os.unlink(os.path.join(td, sid2 + ".json"))
            res4 = dict(NS["_scan_local_transcript_index"]({}))
            self.assertEqual(list(res4.keys()), [sid1])
            self.assertNotIn(sid2, NS["_TRANS_INDEX_CACHE"])

    def test_list_sessions_async_cache_nonblocking(self):
        AcpClient = NS["AcpClient"]
        c = AcpClient.__new__(AcpClient)
        c.ready = True
        c.last_error = ""
        c.internal_sessions = set()
        c._acp_sessions_cache = [{"sessionId": "s1", "title": "cached", "updatedAt": "2026-11-23T01:00:00Z"}]
        c._acp_sessions_ts = time.time() - 60.0  # stale (>30s)
        c._acp_sessions_lock = threading.Lock()
        c._acp_sessions_refreshing = False
        c._local_acp_index_cache = (None, [])

        bg_done = threading.Event()

        def slow_request(method, params, timeout=15):
            time.sleep(0.15)
            bg_done.set()
            return {"sessions": [{"sessionId": "s1", "title": "fresh", "updatedAt": "2026-11-23T02:00:00Z"}]}

        c.request = slow_request
        with tempfile.TemporaryDirectory() as td:
            NS["TRANS_DIR"] = td
            NS["_TRANS_INDEX_CACHE"].clear()
            t0 = time.monotonic()
            out = c.list_sessions()
            dt = time.monotonic() - t0
            # Must return immediately using cached value without waiting 150ms
            self.assertLess(dt, 0.08)
            self.assertEqual(out[0]["title"], "cached")
            self.assertTrue(bg_done.wait(1.0))
            time.sleep(0.02)
            out2 = c.list_sessions()
            self.assertEqual(out2[0]["title"], "fresh")

    def test_gzip_response_compression(self):
        payload = json.dumps({"messages": [{"role": "assistant", "text": "hello world " * 400}]})
        raw_bytes = payload.encode("utf-8")

        h_gz = FakeHandler("gzip, deflate, br")
        h_gz._send(200, raw_bytes)
        hdrs = dict(h_gz.resp_headers)
        self.assertEqual(hdrs.get("content-encoding"), "gzip")
        self.assertEqual(hdrs.get("vary"), "Accept-Encoding")
        gz_bytes = h_gz.wfile.getvalue()
        self.assertLess(len(gz_bytes), len(raw_bytes) // 5)
        self.assertEqual(gzip.decompress(gz_bytes), raw_bytes)

        # Without gzip header -> uncompressed
        h_plain = FakeHandler("")
        h_plain._send(200, raw_bytes)
        self.assertNotIn("content-encoding", dict(h_plain.resp_headers))
        self.assertEqual(h_plain.wfile.getvalue(), raw_bytes)

        # Binary image -> never gzipped
        h_img = FakeHandler("gzip")
        fake_jpg = b"\xff\xd8\xff" + (b"A" * 4096)
        h_img._send(200, fake_jpg, "image/jpeg")
        self.assertNotIn("content-encoding", dict(h_img.resp_headers))
        self.assertEqual(h_img.wfile.getvalue(), fake_jpg)

    def test_think_time_live_and_persisted(self):
        NS["_live_begin"]("s-think", "test-model", "req1", ["hi"], ["step1"], {}, think_sec_fn=lambda: 12.34)
        snap = NS["_live_snapshot"]("s-think")
        self.assertIsNotNone(snap)
        self.assertEqual(snap["thinkSec"], 12.3)
        NS["_live_end"]("s-think", "req1")
        self.assertIsNone(NS["_live_snapshot"]("s-think"))

        with tempfile.TemporaryDirectory() as td:
            NS["TRANS_DIR"] = td
            NS["AGY_BRAIN_DIR"] = os.path.join(td, "brain")
            NS["_UI_TRANS_CACHE"].clear()
            sid = "s-think-persist"
            NS["trans_add"](
                sid, "assistant", "final answer", {}, "model-x",
                think="deep reasoning", think_sec=14.6, elapsed_sec=19.2, relay=True,
            )
            ui_msgs = NS["trans_messages_for_ui"](sid)
            self.assertEqual(len(ui_msgs), 1)
            self.assertEqual(ui_msgs[0]["thinkSec"], 14.6)
            self.assertEqual(ui_msgs[0]["elapsedSec"], 19.2)


if __name__ == "__main__":
    unittest.main()
