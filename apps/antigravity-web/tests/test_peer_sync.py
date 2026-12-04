"""End-to-end integration tests for dual-end real-time full sync (peer_sync.py)."""
from __future__ import annotations

import base64
import http.server
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import peer_sync  # noqa: E402
import transcript_db  # noqa: E402


def _make_node(base_dir: str, name: str):
    state = os.path.join(base_dir, name, "state")
    ws = os.path.join(base_dir, name, "workspace")
    up = os.path.join(state, "uploads")
    os.makedirs(state, exist_ok=True)
    os.makedirs(ws, exist_ok=True)
    os.makedirs(up, exist_ok=True)
    db = transcript_db.TranscriptDB(os.path.join(state, "transcripts.db"))
    meta_file = os.path.join(state, "session_meta.json")
    mem_file = os.path.join(state, "memory.jsonl")
    events = []
    mgr = peer_sync.PeerSyncManager(
        state_dir=state,
        workspace_root=ws,
        upload_dir=up,
        meta_file=meta_file,
        memory_jsonl_path=mem_file,
        get_trans_db=lambda: db,
        trans_load_fn=db.load_transcript,
        trans_save_fn=db.save_transcript,
        on_session_updated=lambda sid: events.append(("session", sid)),
        on_meta_updated=lambda: events.append(("meta", True)),
    )
    return {"mgr": mgr, "db": db, "state": state, "ws": ws, "up": up, "mem": mem_file, "meta": meta_file, "events": events}


def _start_hub_http(hub_mgr: peer_sync.PeerSyncManager, token: str):
    class HubHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _auth_ok(self):
            return self.headers.get("x-local-token") == token

        def _send_json(self, code: int, obj: dict):
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            if not self._auth_ok():
                return self._send_json(401, {"error": "unauthorized"})
            u = urllib.parse.urlparse(self.path)
            p = u.path
            q = urllib.parse.parse_qs(u.query)
            if p == "/agy/api/sync/manifest":
                return self._send_json(200, hub_mgr.build_manifest())
            if p == "/agy/api/sync/session/ids":
                return self._send_json(200, hub_mgr.get_session_ids((q.get("sid") or [""])[0]))
            if p == "/agy/api/sync/upload":
                nm = (q.get("name") or [""])[0]
                raw = hub_mgr.get_upload_bytes(nm)
                if raw is None:
                    return self._send_json(404, {"error": "not found"})
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                return self.wfile.write(raw)
            if p == "/agy/api/sync/files/manifest":
                return self._send_json(200, hub_mgr.get_files_manifest())
            if p == "/agy/api/sync/files/get":
                rel = (q.get("path") or [""])[0]
                try:
                    raw, meta = hub_mgr.get_workspace_file(rel)
                    return self._send_json(200, {"ok": True, **meta, "contentB64": base64.b64encode(raw).decode("ascii")})
                except PermissionError as e:
                    return self._send_json(403, {"error": str(e)})
                except FileNotFoundError:
                    return self._send_json(404, {"error": "not found"})
            return self._send_json(404, {"error": "unknown"})

        def do_POST(self):
            if not self._auth_ok():
                return self._send_json(401, {"error": "unauthorized"})
            u = urllib.parse.urlparse(self.path)
            p = u.path
            q = urllib.parse.parse_qs(u.query)
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n) if n else b""
            if p == "/agy/api/sync/upload":
                b = json.loads(raw or b"{}")
                return self._send_json(200, hub_mgr.put_upload_bytes(b["name"], base64.b64decode(b["contentB64"])))
            b = json.loads(raw or b"{}")
            if p == "/agy/api/sync/session/exchange":
                return self._send_json(200, hub_mgr.exchange_session(b["sid"], b.get("push") or [], b.get("wantIds") or []))
            if p == "/agy/api/sync/meta/exchange":
                return self._send_json(200, hub_mgr.exchange_meta(b.get("sessionMeta"), b.get("memoryJsonl")))
            if p == "/agy/api/sync/files/put":
                try:
                    return self._send_json(
                        200,
                        hub_mgr.put_workspace_file(b["path"], base64.b64decode(b["contentB64"]), mtime=b.get("mtime")),
                    )
                except PermissionError as e:
                    return self._send_json(403, {"error": str(e)})
            if p == "/agy/api/sync/files/delete":
                try:
                    return self._send_json(
                        200,
                        hub_mgr.delete_workspace_file(b["path"], expected_sha256=b.get("expectedSha256") or ""),
                    )
                except PermissionError as e:
                    return self._send_json(403, {"error": str(e)})
            return self._send_json(404, {"error": "unknown"})

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), HubHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, f"http://127.0.0.1:{port}/agy"


class PeerSyncIntegrationTests(unittest.TestCase):
    def test_full_bidirectional_chat_memory_uploads_and_workspace_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            tablet = _make_node(tmp, "tablet")
            vps = _make_node(tmp, "vps")
            token = "ag-sync-test-secret-token"
            srv, hub_url = _start_hub_http(vps["mgr"], token)
            try:
                # 1. Seed identical legacy message on both ends (no syncId) -> must NOT duplicate
                legacy_msg = {"role": "user", "text": "历史遗留消息", "ts": 1700000001}
                tablet["db"].append_message("sess-1", dict(legacy_msg))
                vps["db"].append_message("sess-1", dict(legacy_msg))

                # 2. Seed new unique messages on Tablet (with upload + think) and on VPS
                up_bytes = b"\x89PNG\r\n\x1a\nfake-image-payload"
                with open(os.path.join(tablet["up"], "shot_1.png"), "wb") as f:
                    f.write(up_bytes)
                tablet["db"].append_message("sess-1", {
                    "role": "assistant", "text": "平板新回复", "think": "平板深度思考内容",
                    "ts": 1700000010, "syncId": "tab_m1",
                    "files": [{"name": "shot_1.png", "url": "/uploads/shot_1.png", "mime": "image/png"}],
                })
                vps["db"].append_message("sess-1", {
                    "role": "user", "text": "VPS 端追问", "ts": 1700000020, "syncId": "vps_m1",
                })
                vps["db"].append_message("sess-2", {
                    "role": "user", "text": "VPS 新会话", "ts": 1700000030, "syncId": "vps_s2_m1",
                })

                # 3. Seed distinct memory.jsonl lines on both ends
                Path(tablet["mem"]).write_text('{"type":"entity","name":"TabletFact"}\n', encoding="utf-8")
                Path(vps["mem"]).write_text('{"type":"entity","name":"VpsFact"}\n', encoding="utf-8")

                # 4. Seed workspace files + excluded secret/runtime files
                Path(tablet["ws"], "notes.md").write_text("# Tablet Notes\nv1\n", encoding="utf-8")
                Path(tablet["ws"], ".env").write_text("SECRET=never-sync\n", encoding="utf-8")
                Path(tablet["ws"], "providers.json").write_text('{"key":"secret"}\n', encoding="utf-8")
                os.makedirs(os.path.join(tablet["ws"], "antigravity-web"), exist_ok=True)
                Path(tablet["ws"], "antigravity-web", "server.py").write_text("# excluded\n", encoding="utf-8")
                os.makedirs(os.path.join(vps["ws"], "docs"), exist_ok=True)
                Path(vps["ws"], "docs", "vps_plan.md").write_text("# VPS Plan\n", encoding="utf-8")

                # Configure tablet sync client (do not auto-start thread; drive deterministically)
                tablet["mgr"].cfg.update({
                    "enabled": False,
                    "peerUrl": hub_url,
                    "peerToken": token,
                    "syncChat": True,
                    "syncMemory": True,
                    "syncUploads": True,
                    "syncFiles": True,
                })

                # Cycle 1: full bidirectional sync
                r1 = tablet["mgr"].sync_once(include_files=True)
                self.assertTrue(r1["ok"], msg=r1)
                self.assertEqual(r1["msgsPushed"], 1)
                self.assertEqual(r1["msgsPulled"], 2)
                self.assertEqual(r1["uploadsSynced"], 1)
                self.assertEqual(r1["files"]["pushed"], 1)
                self.assertEqual(r1["files"]["pulled"], 1)

                # Verify ZERO duplication on legacy message and exact 3 messages in sess-1 on both ends
                t_msgs = tablet["db"].load_transcript("sess-1")["messages"]
                v_msgs = vps["db"].load_transcript("sess-1")["messages"]
                self.assertEqual(len(t_msgs), 3)
                self.assertEqual(len(v_msgs), 3)
                self.assertEqual([m["text"] for m in t_msgs], ["历史遗留消息", "平板新回复", "VPS 端追问"])
                self.assertEqual([m["text"] for m in v_msgs], ["历史遗留消息", "平板新回复", "VPS 端追问"])
                self.assertEqual(v_msgs[1]["think"], "平板深度思考内容")

                # Verify upload synced to VPS
                self.assertEqual(Path(vps["up"], "shot_1.png").read_bytes(), up_bytes)

                # Verify memory.jsonl union merged on both ends
                for mem_p in (tablet["mem"], vps["mem"]):
                    txt = Path(mem_p).read_text(encoding="utf-8")
                    self.assertIn("TabletFact", txt)
                    self.assertIn("VpsFact", txt)

                # Verify workspace files synced & secrets NEVER synced
                self.assertEqual(Path(vps["ws"], "notes.md").read_text(encoding="utf-8"), "# Tablet Notes\nv1\n")
                self.assertEqual(Path(tablet["ws"], "docs", "vps_plan.md").read_text(encoding="utf-8"), "# VPS Plan\n")
                self.assertFalse(Path(vps["ws"], ".env").exists())
                self.assertFalse(Path(vps["ws"], "providers.json").exists())
                self.assertFalse(Path(vps["ws"], "antigravity-web", "server.py").exists())

                # Cycle 2: idempotent no-op when nothing changed
                r2 = tablet["mgr"].sync_once(include_files=True)
                self.assertTrue(r2["ok"])
                self.assertEqual(r2["msgsPushed"], 0)
                self.assertEqual(r2["msgsPulled"], 0)
                self.assertEqual(r2["files"]["pushed"], 0)
                self.assertEqual(r2["files"]["pulled"], 0)

                # Cycle 3: conflict preservation (both sides modify notes.md differently)
                Path(tablet["ws"], "notes.md").write_text("# Tablet Edit\n", encoding="utf-8")
                os.utime(os.path.join(tablet["ws"], "notes.md"), (1700000100, 1700000100))
                Path(vps["ws"], "notes.md").write_text("# VPS Newer Edit\n", encoding="utf-8")
                os.utime(os.path.join(vps["ws"], "notes.md"), (1700000200, 1700000200))

                r3 = tablet["mgr"].sync_once(include_files=True)
                self.assertTrue(r3["ok"])
                self.assertEqual(r3["files"]["conflicts"], 1)
                self.assertEqual(Path(tablet["ws"], "notes.md").read_text(encoding="utf-8"), "# VPS Newer Edit\n")
                conflict_files = [p for p in os.listdir(tablet["ws"]) if ".sync-conflict-" in p]
                self.assertEqual(len(conflict_files), 1)
                self.assertEqual(Path(tablet["ws"], conflict_files[0]).read_text(encoding="utf-8"), "# Tablet Edit\n")

                # Cycle 4: delete propagation (delete docs/vps_plan.md on tablet -> deleted to trash on VPS)
                os.unlink(os.path.join(tablet["ws"], "docs", "vps_plan.md"))
                r4 = tablet["mgr"].sync_once(include_files=True)
                self.assertTrue(r4["ok"])
                self.assertEqual(r4["files"]["deleted"], 1)
                self.assertFalse(Path(vps["ws"], "docs", "vps_plan.md").exists())
                self.assertTrue(len(os.listdir(vps["mgr"].trash_dir)) >= 1)

                # Security check: path traversal and secret paths rejected
                with self.assertRaises(ValueError):
                    peer_sync.safe_rel_path("../etc/passwd")
                with self.assertRaises(PermissionError):
                    vps["mgr"].scanner.resolve_abs(".env")
                with self.assertRaises(PermissionError):
                    vps["mgr"].scanner.resolve_abs("antigravity-web/server.py")
            finally:
                srv.shutdown()
                srv.server_close()
                tablet["db"].close()
                vps["db"].close()


if __name__ == "__main__":
    unittest.main()
