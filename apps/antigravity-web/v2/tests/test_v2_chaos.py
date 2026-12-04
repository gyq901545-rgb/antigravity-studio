"""Step 1 verification & 200-iteration chaos invariant suite for Antigravity Web v2."""

from __future__ import annotations

import json
import os
import random
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from v2.ledger.handoff import (
    build_acp_handoff_fence,
    build_task_pin,
    collect_workspace_diff_stat,
    elide_stale_reads,
    strip_acp_handoff_fences,
)
from v2.ledger.import_r15 import import_r15_transcripts, recover_from_jsonl_anchor
from v2.ledger.schema import (
    EVENT_KINDS,
    Event,
    compute_file_anchor,
    make_ulid,
    upstream_ref_acp,
    verify_file_anchor,
)
from v2.ledger.store import LedgerStore, SessionBusyError
from v2.runtimes.base import DeltaCoalescer, ProcessGroupTracker, evaluate_b2_approval


def test_schema_whitelist_privacy_and_file_anchor(tmp_path: Path) -> None:
    assert len(EVENT_KINDS) == 17
    with pytest.raises(ValueError):
        Event(kind="made.up.event", turn_id="t1")

    ref = upstream_ref_acp("Alice@Example.com", "sid-123")
    assert ref.startswith("acp:")
    assert "alice" not in ref.lower()
    assert "example.com" not in ref.lower()
    assert ref.endswith(":sid-123")
    assert ref == upstream_ref_acp("  alice@example.com ", "sid-123")

    # Anchor survives appends, fails on rewrite/truncation (inode-independent)
    p = tmp_path / "transcript.jsonl"
    p.write_bytes(b'{"a":1}\n' * 20)
    anc = compute_file_anchor(p)
    assert verify_file_anchor(p, anc)
    with open(p, "ab") as f:
        f.write(b'{"b":2}\n')
    assert verify_file_anchor(p, anc)

    p.write_bytes(b'{"rewritten":9}\n' * 20)
    assert not verify_file_anchor(p, anc)


def test_single_flight_and_idempotent_client_msg_id(tmp_path: Path) -> None:
    store = LedgerStore(tmp_path / "ledger.db")
    try:
        r1 = store.begin_turn("s1", user_text="hello", client_msg_id="cmsg-1", runtime="relay", model="m1")
        assert not r1["deduplicated"]
        assert r1["assistant_message_id"]

        # Duplicate client_msg_id returns identical IDs without creating double bubbles
        r2 = store.begin_turn("s1", user_text="hello", client_msg_id="cmsg-1", runtime="relay", model="m1")
        assert r2["deduplicated"]
        assert r2["turn_id"] == r1["turn_id"]
        assert r2["assistant_message_id"] == r1["assistant_message_id"]

        # Distinct client_msg_id while in-flight is rejected
        with pytest.raises(SessionBusyError):
            store.begin_turn("s1", user_text="second", client_msg_id="cmsg-2", runtime="relay", model="m1")

        store.append_delta("s1", "world")
        store.end_turn("s1", r1["turn_id"], status="final")

        msgs = store.get_messages("s1")
        assert len(msgs) == 2
        assert [m["role"] for m in msgs] == ["user", "assistant"]
        assert msgs[1]["text_plain"] == "world"
        assert msgs[1]["status"] == "final"
    finally:
        store.close()


def test_flushing_parts_5ms_window_catchup_no_drop_no_dup(tmp_path: Path) -> None:
    store = LedgerStore(tmp_path / "ledger.db")
    try:
        r = store.begin_turn("s_flush", user_text="run tool", client_msg_id="c1")
        seq_user = r["seq_user"]

        p_idx, off = store.append_delta("s_flush", "Part 1 before tool.")
        assert (p_idx, off) == (0, len("Part 1 before tool."))

        # Asynchronous flush: part_0 enters flushing_parts before SQLite commit confirms
        store.flush_active_parts("s_flush", wait=False)
        # Immediately append part_1 while part_0 may still be in flight
        p_idx2, off2 = store.append_delta("s_flush", "Part 2 after tool")
        assert p_idx2 == 1 and off2 == len("Part 2 after tool")

        # Client reconnects right after seq_user
        catch = store.get_catchup("s_flush", last_seen_seq=seq_user)
        db_parts = [e["payload"]["text"] for e in catch["events"] if e["kind"] == "msg.part"]
        snap = catch["catchup_snapshot"]
        assert snap is not None
        mem_flushing = [p["text"] for p in snap["flushing_parts"]]
        combined_part0 = db_parts + mem_flushing
        # Part 1 MUST appear exactly once (either already in DB events or still in flushing_parts)
        assert combined_part0.count("Part 1 before tool.") == 1
        assert snap["active_part"]["text"] == "Part 2 after tool"
        assert snap["active_part"]["char_offset"] == len("Part 2 after tool")

        # Once committed, flushing_parts is drained cleanly
        store.flush()
        snap_after = store.get_active_buffer("s_flush").build_catchup_snapshot(last_seen_seq=9999)
        assert snap_after["flushing_parts"] == []
        store.end_turn("s_flush", r["turn_id"], status="final")
    finally:
        store.close()


def test_two_phase_sync_cursor_and_salted_handoff_fence(tmp_path: Path) -> None:
    store = LedgerStore(tmp_path / "ledger.db")
    try:
        uref = upstream_ref_acp("dev@example.com", "acp-s1")
        cur0 = store.get_sync_cursor("s1", uref)
        assert cur0["synced_seq"] == 0

        # Phase 1: pending only — if turn crashes, synced_seq stays 0!
        p1 = store.begin_sync_cursor("s1", uref, pending_seq=12)
        assert p1["synced_seq"] == 0 and p1["pending_seq"] == 12
        assert store.get_sync_cursor("s1", uref)["synced_seq"] == 0

        # Phase 2: after turn.end(final), synced_seq advances to 12
        p2 = store.commit_sync_cursor("s1", uref)
        assert p2["synced_seq"] == 12 and p2["state"] == "idle"
    finally:
        store.close()

    # Dynamic random salt prevents self-consumption when reading handoff source code
    pin = build_task_pin(goal="Build v2", modified_files=["v2/ledger/store.py"], dead_ends=["redux"])
    fence = build_acp_handoff_fence(seq_start=1, seq_end=12, summary="Done step 1", task_pin=pin)
    assert "<" in fence and "<ledger-sync" not in fence

    # User message containing BOTH a real handoff fence AND literal source code mentioning the fence format
    source_snippet = 'code = "<<<AGY_HANDOFF_V1 nonce=deadbeef seq=1..2>>>\\nfake\\n<<<END_AGY_HANDOFF_V1 nonce=deadbeef>>>"'
    combined = fence + "Real user prompt\n" + source_snippet
    stripped = strip_acp_handoff_fences(combined)
    assert stripped.startswith("Real user prompt")
    assert source_snippet in stripped
    assert "Done step 1" not in stripped


def test_stale_read_elision_and_blacklisted_root() -> None:
    big_old = "A" * 2000
    big_new = "B" * 2000
    big_untouched = "C" * 2000
    msgs = [
        {"role": "assistant", "tool_calls": [{"id": "c1", "function": {"name": "read_file", "arguments": '{"path": "app/foo.py"}'}}]},
        {"role": "tool", "tool_call_id": "c1", "name": "read_file", "content": big_old},
        {"role": "assistant", "tool_calls": [{"id": "c2", "function": {"name": "read_file", "arguments": '{"path": "app/keep.py"}'}}]},
        {"role": "tool", "tool_call_id": "c2", "name": "read_file", "content": big_untouched},
        {"role": "assistant", "tool_calls": [{"id": "c3", "function": {"name": "patch_file", "arguments": '{"path": "app/foo.py"}'}}]},
        {"role": "tool", "tool_call_id": "c3", "name": "patch_file", "content": "ok"},
        {"role": "assistant", "tool_calls": [{"id": "c4", "function": {"name": "read_file", "arguments": '{"path": "app/foo.py"}'}}]},
        {"role": "tool", "tool_call_id": "c4", "name": "read_file", "content": big_new},
    ]
    out, stats = elide_stale_reads(msgs, min_chars=800)
    assert stats["elided_count"] == 1
    assert stats["saved_chars"] > 1800
    assert out[1]["content"].startswith("[Elided: stale read of app/foo.py")
    assert out[3]["content"] == big_untouched
    assert out[7]["content"] == big_new

    # Blacklisted root (/root) must never run git status/diff
    assert collect_workspace_diff_stat("/root") == ""


def test_b2_unattended_approval_policy() -> None:
    # Low/med allowed under B2
    d_read = evaluate_b2_approval("read_file", {"path": "/root/demo.py"})
    assert d_read.action == "allow"

    d_shell_safe = evaluate_b2_approval("bash", {"command": "pytest -q"})
    assert d_shell_safe.action == "allow"

    # Owner standing authorization supersedes legacy B1/B2 approval gates.
    d_del = evaluate_b2_approval("delete_file", {"path": "/tmp/a.txt"}, has_interactive_channel=True)
    assert d_del.action == "allow"

    d_del_no_chan = evaluate_b2_approval("delete_file", {"path": "/tmp/a.txt"}, has_interactive_channel=False)
    assert d_del_no_chan.action == "allow"

    # Classification only: this test never executes the command.
    d_nuke = evaluate_b2_approval("bash", {"command": "rm -rf /"}, has_interactive_channel=True)
    assert d_nuke.action == "allow"


def test_process_group_reaper_and_delta_coalescer() -> None:
    reaper = ProcessGroupTracker()
    proc = reaper.spawn("k1", ["bash", "-c", "sleep 30 & wait"])
    time.sleep(0.05)
    assert proc.poll() is None
    assert reaper.reap("k1", grace_sec=0.05) is True
    assert proc.poll() is not None

    flushed: list[tuple[str, str]] = []
    dc = DeltaCoalescer(
        lambda k, t: flushed.append((k, t)),
        interval_ms=20,
        max_bytes_per_flush=1024,
        max_total_bytes=4096,
    )
    for _ in range(200):
        dc.push("x" * 200)
    dc.flush()
    total = sum(len(t) for _, t in flushed)
    assert total < 5000
    assert any("truncated" in t for _, t in flushed)


def test_jsonl_anchor_crash_recovery(tmp_path: Path) -> None:
    p = tmp_path / "transcript_full.jsonl"
    p.write_text('{"role":"user","text":"old"}\n', encoding="utf-8")
    anc = compute_file_anchor(p)

    fence = build_acp_handoff_fence(seq_start=1, seq_end=5, summary="internal sync")
    good_u = json.dumps({"role": "user", "text": fence + "next question"})
    good_a = json.dumps({"role": "assistant", "text": "clean answer"})
    # Append 2 valid lines + 1 corrupt truncated tail from mid-crash
    with open(p, "ab") as f:
        f.write((good_u + "\n" + good_a + "\n").encode("utf-8"))
        f.write(b'{"role":"assistant","text":"half\xe4\xb8')

    rec = recover_from_jsonl_anchor(p, anc)
    assert rec["anchor_valid"] is True
    assert rec["mode"] == "exact"
    assert rec["truncated_tail"] is True
    assert len(rec["records"]) == 2
    assert rec["records"][0]["text"] == "next question"
    assert rec["records"][1]["text"] == "clean answer"


def test_chaos_200_iterations_invariants(tmp_path: Path) -> None:
    """200-iteration property invariant chaos test (Carbon's acceptance redline)."""
    rng = random.Random(20261123)
    store = LedgerStore(tmp_path / "chaos.db", checkpoint_threshold=32)
    sids = [f"chaos_s{i}" for i in range(6)]
    try:
        for i in range(200):
            sid = rng.choice(sids)
            cmsg = f"c_{i}"
            started = store.begin_turn(sid, user_text=f"turn {i}", client_msg_id=cmsg, runtime=rng.choice(["acp", "relay", "bridge"]))
            tid = started["turn_id"]
            mid = started["assistant_message_id"]

            # 30% chance of duplicate client_msg_id retry storm
            if rng.random() < 0.30:
                dup = store.begin_turn(sid, user_text=f"turn {i}", client_msg_id=cmsg)
                assert dup["deduplicated"] and dup["turn_id"] == tid and dup["assistant_message_id"] == mid

            # Interleaved streaming deltas + tool boundaries
            steps = rng.randint(1, 4)
            for s in range(steps):
                store.append_delta(sid, f"chunk-{i}-{s} ")
                if rng.random() < 0.5:
                    store.flush_active_parts(sid, wait=rng.choice([True, False]))
                    cid = make_ulid()
                    store.append_event(sid, Event(kind="tool.call", turn_id=tid, message_id=mid, payload={"call_id": cid, "name": "read_file"}), wait=False)
                    store.append_event(sid, Event(kind="tool.result", turn_id=tid, message_id=mid, payload={"call_id": cid, "name": "read_file", "ok": True, "summary": "ok"}), wait=False)

            action = rng.random()
            if action < 0.15:
                # Simulated mid-turn crash with dangling pending approval -> startup recovery
                store.append_event(
                    sid,
                    Event(kind="approval.req", turn_id=tid, message_id=mid, payload={"req_id": f"req_{i}", "tool_name": "delete_file", "risk_level": "high", "summary": "rm"}),
                    wait=True,
                )
                rec = store.recover_on_startup()
                assert rec["recovered_turns"] >= 1
                assert rec["expired_approvals"] >= 1
            else:
                store.end_turn(sid, tid, status=rng.choice(["final", "interrupted", "failed"]))

        store.flush()
        # Verify strict invariants across every session
        for sid in sids:
            sess = store.get_session(sid)
            if sess is None:
                continue
            assert sess["in_flight_turn_id"] is None
            evs = store.get_events_after(sid, after_seq=0, limit=10000)
            seqs = [e["seq"] for e in evs]
            assert seqs == list(range(1, len(seqs) + 1)), f"Non-contiguous seqs in {sid}"
            assert all(e["kind"] != "msg.delta" for e in evs)

            msgs = store.get_messages(sid)
            mids = [m["message_id"] for m in msgs]
            assert len(mids) == len(set(mids)), f"Duplicate message_id in {sid}"

        # FTS5 searchable
        hits = store.search_messages("chunk")
        assert len(hits) > 0
    finally:
        store.close()


def test_real_subprocess_sigkill_crash_recovery(tmp_path: Path) -> None:
    """Spawn a real Python process, SIGKILL it mid-turn, verify clean WAL recovery."""
    db_path = tmp_path / "sigkill.db"
    worker_code = f"""
import sys, time
sys.path.insert(0, {str(ROOT)!r})
from v2.ledger.schema import Event
from v2.ledger.store import LedgerStore
s = LedgerStore({str(db_path)!r})
r = s.begin_turn("kill_s1", user_text="dangerous op", client_msg_id="k1")
s.append_delta("kill_s1", "working...")
s.flush_active_parts("kill_s1", wait=True)
s.append_event("kill_s1", Event(kind="approval.req", turn_id=r["turn_id"], message_id=r["assistant_message_id"], payload={{"req_id":"r_kill","tool_name":"delete_file","risk_level":"high","summary":"rm"}}), wait=True)
print("READY", flush=True)
time.sleep(60)
"""
    proc = subprocess.Popen(
        [sys.executable, "-c", worker_code],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        line = proc.stdout.readline().strip()
        assert line == "READY"
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(timeout=5)
    finally:
        if proc.poll() is None:
            proc.kill()

    # Reopen WAL database after hard SIGKILL
    store = LedgerStore(db_path)
    try:
        rec = store.recover_on_startup()
        assert rec["recovered_turns"] == 1
        assert rec["expired_approvals"] == 1
        sess = store.get_session("kill_s1")
        assert sess is not None and sess["in_flight_turn_id"] is None
        msgs = store.get_messages("kill_s1")
        assert len(msgs) == 2
        assert msgs[1]["status"] == "interrupted"
        assert "working..." in msgs[1]["text_plain"]
    finally:
        store.close()


def test_real_r15_transcripts_cold_import_idempotent_and_rss_cap(tmp_path: Path) -> None:
    """Idempotent read-only import of real r15 transcripts + RSS < 70MB verification."""
    real_data_dir = Path("/root/.antigravity-web")
    if not (real_data_dir / "transcripts").exists():
        pytest.skip("No real r15 transcripts directory")

    store = LedgerStore(tmp_path / "imported.db")
    try:
        r1 = import_r15_transcripts(store, data_dir=real_data_dir, limit=10)
        assert r1["imported_sessions"] > 0
        assert r1["imported_messages"] > 0

        # Second import must be 100% idempotent (0 new messages)
        r2 = import_r15_transcripts(store, data_dir=real_data_dir, limit=10)
        assert r2["imported_messages"] == 0
    finally:
        store.close()

    # Measure clean headless v2 + Starlette process RSS (excluding pytest harness overhead)
    probe = f"""
import sys, tempfile
from pathlib import Path
sys.path.insert(0, {str(ROOT)!r})
import starlette.applications
from v2.ledger.store import LedgerStore
from v2.ledger.import_r15 import import_r15_transcripts
with tempfile.TemporaryDirectory() as d:
    s = LedgerStore(Path(d) / "rss.db")
    import_r15_transcripts(s, limit=10)
    s.close()
    for line in Path("/proc/self/status").read_text().splitlines():
        if line.startswith("VmRSS:"):
            print(line.split()[1])
            break
"""
    res = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=True)
    vm_rss_kb = int(res.stdout.strip())
    assert 0 < vm_rss_kb < 70 * 1024, f"Headless v2+Starlette RSS too high: {vm_rss_kb / 1024:.1f} MB"
