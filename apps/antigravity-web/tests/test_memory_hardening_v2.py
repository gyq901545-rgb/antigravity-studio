"""Regression tests for Phase-2 memory & sync hardening (F1-F6 + deep review)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import agent_tools  # noqa: E402
import peer_sync  # noqa: E402


class TestMemoryHardeningV2(unittest.TestCase):
    def test_end_to_end_tombstone_mcp_interop_and_isolation(self):
        with tempfile.TemporaryDirectory() as td:
            mem_jsonl = os.path.join(td, "memory.jsonl")
            mem_json = os.path.join(td, "memory.json")
            old_env = os.environ.get("AGY_MEMORY_JSONL")
            old_mem_file = agent_tools.MEM_FILE
            os.environ["AGY_MEMORY_JSONL"] = mem_jsonl
            agent_tools.MEM_FILE = mem_json
            try:
                # 1. Explicit AGY_MEMORY_JSONL must never fall back to host memory.jsonl when newly created
                r1 = agent_tools.t_memory({"action": "save", "key": "DeadKey", "value": "old secret", "shared": True})
                self.assertIn("已记住", r1)
                self.assertTrue(os.path.isfile(mem_jsonl))
                r2 = agent_tools.t_memory({"action": "save", "key": "LiveKey", "value": "obs_from_web", "shared": True})
                self.assertIn("已记住", r2)
                rf = agent_tools.t_memory({"action": "forget", "key": "DeadKey"})
                self.assertNotIn("失败", rf)

                # 2. Real @modelcontextprotocol/server-memory stdio interop preserves tombstone & entity_meta
                mcp_bin = shutil.which("mcp-server-memory") or "/usr/bin/mcp-server-memory"
                if os.path.isfile(mcp_bin):
                    proc = subprocess.Popen(
                        [mcp_bin],
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        env={**os.environ, "MEMORY_FILE_PATH": mem_jsonl},
                        text=True,
                    )
                    try:
                        assert proc.stdin is not None and proc.stdout is not None
                        proc.stdin.write(json.dumps({
                            "jsonrpc": "2.0", "id": 1, "method": "initialize",
                            "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "t", "version": "1.0"}},
                        }) + "\n")
                        proc.stdin.flush()
                        self.assertIn('"result"', proc.stdout.readline())
                        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
                        proc.stdin.write(json.dumps({
                            "jsonrpc": "2.0", "id": 2, "method": "tools/call",
                            "params": {"name": "add_observations", "arguments": {"observations": [{"entityName": "LiveKey", "contents": ["obs_from_mcp"]}]}},
                        }) + "\n")
                        proc.stdin.flush()
                        self.assertIn('"result"', proc.stdout.readline())
                        proc.stdin.close()
                        proc.wait(timeout=5)
                    finally:
                        if proc.poll() is None:
                            proc.kill()
                            proc.wait()

                    disk = Path(mem_jsonl).read_text(encoding="utf-8")
                    self.assertIn('"type":"tombstone"', disk.replace(" ", ""))
                    self.assertIn('"type":"entity_meta"', disk.replace(" ", ""))
                    self.assertIn("obs_from_mcp", disk)
                    self.assertIn("obs_from_web", disk)

                self.assertIn("没有", agent_tools.t_memory({"action": "recall", "key": "DeadKey"}))

                # 3. Order-independence: tombstone preceding stale entity line must NOT resurrect
                with open(mem_jsonl, "a", encoding="utf-8") as af:
                    af.write(json.dumps({"type": "tombstone", "name": "Ghost", "deleted_at": 100}) + "\n")
                    af.write(json.dumps({"type": "entity", "name": "Ghost", "entityType": "Note", "observations": ["resurrected!"]}) + "\n")
                self.assertNotIn("resurrected!", agent_tools._mem_block())

                # 4. Write failure honesty on read-only file (even when running as root)
                os.chmod(mem_jsonl, 0o400)
                try:
                    fail_res = agent_tools.t_memory({"action": "forget", "key": "LiveKey"})
                    self.assertIn("失败", fail_res)
                finally:
                    os.chmod(mem_jsonl, 0o600)

                # 5. Head + tail preservation keeps trailing safety conditions intact
                long_val = "允许自动调用云端算力完成常规转写与解析，" + ("中间普通背景说明文字" * 130) + "但单次预估超过5CU或涉及敏感凭据时严禁自动执行必须人工确认。"
                agent_tools.t_memory({"action": "save", "key": "SafetyRule", "value": long_val})
                blk = agent_tools._mem_block()
                self.assertIn("允许自动调用云端算力", blk)
                self.assertIn("严禁自动执行必须人工确认", blk)
                self.assertIn("中间省略", blk)
            finally:
                if old_env is None:
                    os.environ.pop("AGY_MEMORY_JSONL", None)
                else:
                    os.environ["AGY_MEMORY_JSONL"] = old_env
                agent_tools.MEM_FILE = old_mem_file

    def test_commutative_observation_union_and_sync_memory_gate(self):
        doc_a = json.dumps({"type": "entity", "name": "Prefs", "entityType": "UserProfile", "observations": ["common", "only_A"]}) + "\n"
        doc_b = json.dumps({"type": "entity", "name": "Prefs", "entityType": "UserProfile", "observations": ["common", "only_B"]}) + "\n"
        ab, _ = peer_sync.merge_jsonl_lines(doc_a, doc_b)
        ba, _ = peer_sync.merge_jsonl_lines(doc_b, doc_a)
        self.assertEqual(ab, ba)
        self.assertIn("only_A", ab)
        self.assertIn("only_B", ab)

        with tempfile.TemporaryDirectory() as td:
            st_dir = os.path.join(td, "state")
            ws_dir = os.path.join(td, "ws")
            os.makedirs(st_dir, exist_ok=True)
            os.makedirs(ws_dir, exist_ok=True)
            peer_mem = os.path.join(st_dir, "mem.jsonl")
            Path(peer_mem).write_text("", encoding="utf-8")
            Path(st_dir, "sync_config.json").write_text(
                json.dumps({"enabled": True, "syncMemory": False}), encoding="utf-8"
            )
            mgr = peer_sync.PeerSyncManager(
                state_dir=st_dir,
                workspace_root=ws_dir,
                upload_dir=ws_dir,
                meta_file=os.path.join(st_dir, "meta.json"),
                memory_jsonl_path=peer_mem,
                get_trans_db=lambda: type("D", (), {"list_session_index": lambda self: []})(),
                trans_load_fn=lambda sid: {},
                trans_save_fn=lambda sid, d: None,
            )
            self.assertEqual(mgr.build_manifest()["memoryHash"], "disabled")
            ex = mgr.exchange_meta(
                {}, json.dumps({"type": "entity", "name": "Injected", "entityType": "X", "observations": ["bad"]}) + "\n"
            )
            self.assertTrue(ex["memorySyncDisabled"])
            self.assertEqual(ex["memoryJsonl"], "")
            self.assertEqual(Path(peer_mem).read_text(encoding="utf-8"), "")


if __name__ == "__main__":
    unittest.main()
