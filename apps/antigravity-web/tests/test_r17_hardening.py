"""Comprehensive regression tests for r17 hardening (8 Bugs + 3 Structural Upgrades)."""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

import pytest

import agent_tools
import providers as P
import server as S
import transcript_db
from v2.engine.micro_gates import run_post_patch_gate
from v2.engine.notify import scrub_alert_text
from _frontend_helpers import load_edition_runtime_view


def test_bug1_lockscreen_disconnect_keeps_confirm_and_ask_alive():
    """No operation approval dialog; iPad disconnect must still not cancel ask_user."""
    events = []
    dead = [False]
    done_confirm = {}

    def run_confirm():
        res = S.ask_confirm(
            lambda ev: events.append(ev),
            "bash",
            '{"command":"rm -rf /tmp/demo"}',
            sid="sess_lock_1",
            risk={"high_risk": True, "key": "bash:rm", "reason": "危险删除", "unallowable": True},
            should_stop=lambda: False,
            is_dead=lambda: dead[0],
        )
        done_confirm["allow"] = res

    run_confirm()
    dead[0] = True
    assert done_confirm["allow"] is True
    assert events == []
    assert not any(v.get("sid") == "sess_lock_1" for v in S.PENDING_CONFIRM.values())

    # Same invariant for ask_user_prompt
    done_ask = {}
    dead_ask = [False]

    def run_ask():
        done_ask["res"] = S.ask_user_prompt(
            lambda ev: None,
            {"question": "继续吗？", "options": ["是", "否"]},
            sid="sess_lock_ask",
            should_stop=lambda: False,
            is_dead=lambda: dead_ask[0],
        )

    t2 = threading.Thread(target=run_ask, daemon=True)
    t2.start()
    time.sleep(0.15)
    dead_ask[0] = True
    time.sleep(0.7)
    assert t2.is_alive(), "ask_user_prompt cancelled prematurely on SSE disconnect!"

    pend_ask = S.list_pending_interactions(sid="sess_lock_ask")
    assert len(pend_ask["asks"]) == 1
    qid = pend_ask["asks"][0]["qid"]
    with S.ASK_LOCK:
        S.PENDING_ASK[qid]["selected"] = ["是"]
        S.PENDING_ASK[qid]["decided"] = True
        S.PENDING_ASK[qid]["ev"].set()
    t2.join(timeout=3.0)
    assert done_ask["res"]["selected"] == ["是"]
    assert done_ask["res"]["cancelled"] is False


def test_bug1_notify_scrub_no_false_positive_on_http_and_date():
    s = scrub_alert_text("HTTP/1.1 2026/11/24 状态正常，跳过 /root/.ssh/id_rsa 与 sk-1234567890abcdef")
    assert "HTTP/1.1" in s
    assert "2026/11/24" in s
    assert "/root/.ssh/id_rsa" not in s
    assert "sk-1234567890abcdef" not in s


def test_bug3_revert_hunk_persists_state_blocks_double_revert_and_syntax_error(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    store = tmp_path / "ckpts"
    f = work / "demo.py"
    f.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")

    cm = S.CheckpointManager(roots=[str(work)], store_dir=str(store))
    before = cm.begin("s_hunk")
    f.write_text("def add(a, b):\n    # changed\n    return a + b + 1\n", encoding="utf-8")
    ck = cm.finish(before, sid="s_hunk")
    assert ck and ck["files"]
    diff = ck["files"][0]["diff"]
    rel = ck["files"][0]["rel"]

    res = cm.revert_hunk(ck["id"], rel, diff)
    assert res["ok"] is True
    assert res["hunkId"] in res["revertedHunks"]
    assert "return a + b\n" in f.read_text(encoding="utf-8")
    assert cm.get_reverted_hunks(ck["id"]) == [res["hunkId"]]

    # Double revert must be blocked cleanly
    with pytest.raises(ValueError, match="已撤回"):
        cm.revert_hunk(ck["id"], rel, diff)


def test_bug4_prewrite_atomic_gate_blocks_broken_python_and_preserves_file(tmp_path):
    target = tmp_path / "app.py"
    original = "def ok():\n    return 42\n"
    target.write_text(original, encoding="utf-8")

    # Broken Python syntax via t_write must be blocked BEFORE touching disk
    msg = agent_tools.t_write({"path": str(target), "content": "def ok(:\n    return 1\n"})
    assert "已阻止落盘" in msg
    assert target.read_text(encoding="utf-8") == original

    # Broken Python syntax via t_edit must also be blocked
    msg2 = agent_tools.t_edit({"path": str(target), "old_text": "return 42", "new_text": "return ((("})
    assert "已阻止落盘" in msg2
    assert target.read_text(encoding="utf-8") == original

    # Valid edit passes and writes atomically
    msg3 = agent_tools.t_edit({"path": str(target), "old_text": "return 42", "new_text": "return 99"})
    assert "已修改" in msg3
    assert "return 99" in target.read_text(encoding="utf-8")

    # Nested caller detection scans upward to parent project root
    sub = tmp_path / "v2" / "engine"
    sub.mkdir(parents=True)
    (tmp_path / "server.py").write_text("from v2.engine.mod import helper\nhelper(1)\n", encoding="utf-8")
    mod = sub / "mod.py"
    old_m = "def helper(x):\n    return x\n"
    new_m = "def helper(x, y):\n    return x + y\n"
    mod.write_text(old_m, encoding="utf-8")
    gres = run_post_patch_gate(mod, old_m, new_m, repo_root=None)
    assert gres["ok"] is True
    assert any("server.py" in w for w in gres["warnings"])

    # JS relative import without extension is soft-resolved, not hard-blocked
    js_dir = tmp_path / "web"
    js_dir.mkdir()
    (js_dir / "util.js").write_text("export const x = 1;\n", encoding="utf-8")
    js_main = js_dir / "main.js"
    gres_js = run_post_patch_gate(js_main, None, "import { x } from './util?v=2';\nconsole.log(x);\n")
    assert gres_js["ok"] is True


def test_bug5_relay_agents_plugin_uses_norm_base():
    src = Path("/root/.gemini/config/plugins/relay-agents/server.py").read_text(encoding="utf-8")
    assert src.count("P._norm_base(") >= 2


def test_bug6_log_token_redaction_and_asset_hash_injection():
    red = S.Handler._LOG_TOKEN_RE.sub(r"\1***", 'GET /api/events?t=ag-SECRET123&otk=XYZ999 HTTP/1.1')
    assert "ag-SECRET123" not in red
    assert "XYZ999" not in red
    assert "t=***" in red and "otk=***" in red

    html = '<link rel="stylesheet" href="/static/studio/studio.css?v=1"><script src="/static/studio/studio-ui.js?v=1"></script>'
    hashed = S._inject_asset_hashes(html)
    assert "?v=1" not in hashed
    assert "/static/studio/studio.css?v=" in hashed
    assert "/static/studio/studio-ui.js?v=" in hashed


def test_bug8_high_low_watermark_stale_read_elision():
    big = "A" * 5000
    msgs = [
        {"role": "system", "content": "sys"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": '{"path":"/tmp/a.py"}'}}]},
        {"role": "tool", "tool_call_id": "c1", "content": big},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "c2", "type": "function", "function": {"name": "read_file", "arguments": '{"path":"/tmp/a.py"}'}}]},
        {"role": "tool", "tool_call_id": "c2", "content": big},
    ]
    sid = "wm_test_sess"
    P._ELIDE_WATERMARK.pop(sid, None)
    # Trigger once at low custom threshold -> elides and raises watermark by +30k
    out1 = P._mask_old_tool_outputs(msgs, session_id=sid, elide_threshold_chars=8000, elide_step_chars=30000)
    assert out1 is not msgs
    # Next turn below raised watermark must NOT mutate prefix (preserves KV-Cache)
    out2 = P._mask_old_tool_outputs(msgs, session_id=sid, elide_threshold_chars=8000, elide_step_chars=30000)
    assert out2 is msgs


def test_structural1_sqlite_wal_transcript_db_migration_append_fts_events(tmp_path):
    legacy = tmp_path / "transcripts"
    legacy.mkdir()
    (legacy / "legacy-sess-1.json").write_text(
        json.dumps({
            "messages": [{"role": "user", "text": "帮我查一下 SQLite WAL 架构", "ts": 1700000000}],
            "usage": {"in": 100, "out": 50, "turns": 1},
            "acpSessionId": "acp-xyz",
        }, ensure_ascii=False),
        encoding="utf-8",
    )
    db_file = tmp_path / "transcripts.db"
    db = transcript_db.TranscriptDB(str(db_file), legacy_dir=str(legacy))
    try:
        # Legacy migrated idempotently
        loaded = db.load_transcript("legacy-sess-1")
        assert len(loaded["messages"]) == 1
        assert loaded["acpSessionId"] == "acp-xyz"

        # O(1) append_message
        seq = db.append_message(
            "legacy-sess-1",
            {"role": "assistant", "text": "已经完成 SQLite WAL 迁移并开启 FTS5", "ts": 1700000010},
            usage_delta={"in": 200, "out": 80},
        )
        assert seq == 1
        loaded2 = db.load_transcript("legacy-sess-1")
        assert len(loaded2["messages"]) == 2
        assert loaded2["usage"]["in"] == 300
        assert loaded2["usage"]["turns"] == 2

        # Millisecond FTS5 search
        hits = db.search_messages("FTS5")
        assert any(h["sid"] == "legacy-sess-1" for h in hits)

        # Ordered seq turn_events for reconnect catch-up
        s1 = db.append_turn_event("legacy-sess-1", "delta", {"x": "hello"})
        s2 = db.append_turn_event("legacy-sess-1", "done", {"ok": True})
        assert s2 == s1 + 1
        evs = db.get_turn_events("legacy-sess-1", after_seq=s1)
        assert len(evs) == 1 and evs[0]["kind"] == "done"
    finally:
        db.close()


def test_frontend_r17_contracts():
    here = Path(S.HERE)
    idx = load_edition_runtime_view("index.html", root=here)
    classic = (here / "index_classic.html").read_text(encoding="utf-8")
    st_js = (here / "static/studio/studio-ui.js").read_text(encoding="utf-8")
    st_css = (here / "static/studio/studio.css").read_text(encoding="utf-8")
    themes_css = (here / "static/themes.css").read_text(encoding="utf-8")

    assert "splitClosedBlocks" in idx and "md-frozen" in idx and "md-tail" in idx
    assert "window.__AGY_HOOKS__" in idx and "syncPendingInteractions" in idx
    assert "visualViewport" in idx and "/api/auth/session" in idx
    assert "2026.11.24-r18" in idx
    assert "Classic emergency edition" in classic
    assert 'id="modePicker"' in classic and 'id="executionModePicker"' in classic
    assert "stInspectorMask" in st_js and "stTgTok" in st_js and "stNotifyClear" in st_js
    assert "}, true);" not in st_js  # capture hijack removed
    assert "@media (hover: none), (pointer: coarse)" in st_css
    assert "var(--user-acc," in themes_css
    assert (here / "v2/README_ARCHIVED.md").is_file()
