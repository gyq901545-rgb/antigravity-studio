"""Offline request-attribution regressions; never invoke a CLI, model or network."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import inspect
import json
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import time
import uuid

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from usage_ledger import OfficialUsageLedger


def rid(n):
    return str(uuid.UUID(int=n))


@pytest.fixture(autouse=True)
def forbid_external_calls(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("request ledger must not invoke subprocesses or network")
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(subprocess, "run", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)


class Sandbox:
    def __init__(self, root):
        self.root = root
        self.now = int(time.time())
        self.state = root / "state"
        self.gemini = root / "gemini"
        self.ledger = OfficialUsageLedger(self.state, self.gemini, scan_interval=0)

    def restart(self):
        self.ledger = OfficialUsageLedger(self.state, self.gemini, scan_interval=0)
        return self.ledger

    def record(self, step=1, at=-50, **fields):
        row = dict(type="PLANNER_RESPONSE", step_index=step,
                   created_at=datetime.fromtimestamp(self.now + at, timezone.utc).isoformat(),
                   model="original-selected-model", input_tokens=100,
                   cache_read_tokens=900, output_tokens=50,
                   content="PRIVATE_PROMPT_AND_RESPONSE_DO_NOT_PERSIST")
        row.update(fields)
        return row

    def log(self, cid="native", records=None, slot=1):
        app = "antigravity-cli" if slot == 1 else "antigravity-cli-slot" + str(slot)
        path = self.gemini / app / "brain" / cid / ".system_generated/logs/transcript.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(json.dumps(r) for r in records or []) + "\n")
        return path

    def begin(self, n=1, cid="native", slot="slot-1", at=-60, **metadata):
        return self.ledger.begin_request(rid(n), cid, slot, started_at=self.now + at, **metadata)

    def end(self, n=1, at=-40, **metadata):
        return self.ledger.end_request(rid(n), ended_at=self.now + at, **metadata)

    def report(self, **kwargs):
        kwargs.setdefault("now", self.now)
        return self.ledger.report(**kwargs)

    def sql(self, query, args=()):
        with sqlite3.connect(self.ledger.db_path) as db:
            db.row_factory = sqlite3.Row
            return [dict(r) for r in db.execute(query, args)]


@pytest.fixture
def box(tmp_path):
    return Sandbox(tmp_path)


def edge(child):
    return {"type": "GENERIC", "content": "Created the following subagent: " + json.dumps({"conversationId": child})}


def generations_by_step(report):
    return {r["step"]: r for r in report["generations"]}


def test_old_schema_migration_is_additive_idempotent_and_retains_tokens(box):
    box.state.mkdir()
    with sqlite3.connect(box.ledger.db_path) as db:
        db.executescript("""
            CREATE TABLE generations (
                key TEXT PRIMARY KEY,slot TEXT NOT NULL,cid TEXT NOT NULL,
                step TEXT NOT NULL,ts REAL NOT NULL,model TEXT NOT NULL,
                input_uncached INTEGER,cache_read INTEGER,output INTEGER,tools INTEGER NOT NULL);
            CREATE TABLE links (slot TEXT NOT NULL,parent TEXT NOT NULL,child TEXT NOT NULL,
                PRIMARY KEY(slot,parent,child));
            CREATE TABLE quota_snapshots (slot TEXT NOT NULL,ts INTEGER NOT NULL,groups_json TEXT NOT NULL,
                PRIMARY KEY(slot,ts));
        """)
        db.execute("INSERT INTO generations VALUES (?,?,?,?,?,?,?,?,?,?)",
                   ("old-key", "slot-1", "native", "1", box.now - 50, "old-model", 123, None, 45, 2))
        db.execute("INSERT INTO links VALUES ('slot-1','native','old-child')")
        db.execute("INSERT INTO quota_snapshots VALUES (?,?,?)", ("slot-1", box.now - 10, "[]"))
        columns = [r[1] for r in db.execute("PRAGMA table_info(generations)")]
    before = box.report()
    assert before["total"]["input_uncached"] == 123
    assert before["total"]["cache_read"] is None
    assert before["generations"][0]["role"] is None
    assert before["by_role"]["main"]["rounds"] == 0
    assert before["quota_snapshots"][0]["quotas"] == []
    assert box.begin(role="recovery") and box.end()
    after = box.report()
    assert after["total"] == before["total"]
    assert after["generations"][0]["request_id"] == rid(1)
    assert [r["name"] for r in box.sql("PRAGMA table_info(generations)")] == columns
    assert {r["name"] for r in box.sql("PRAGMA table_info(requests)")} == {
        "request_id", "slot", "native_sid", "web_sid", "task_id", "parent_request_id",
        "parent_task_id", "parent_native_sid", "role", "started_at", "ended_at", "status"}
    box.restart()
    assert not box.begin(role="recovery")
    assert box.report()["total"] == before["total"]
    assert len(box.sql("SELECT * FROM generations")) == 1
    assert len(box.sql("SELECT * FROM links")) == 1
    assert box.ledger.db_path.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("role", [None, "main", "summary", "child", "recovery"])
def test_recorded_metadata_round_trips_without_guessing_role(box, role):
    metadata = dict(role=role, web_sid="web-id", task_id="task-1", parent_request_id=rid(2),
                    parent_task_id="parent-task", parent_native_sid="parent-native")
    box.begin(**metadata)
    box.end(status="failed")
    box.log(records=[box.record()])
    report = box.report()
    generation = report["generations"][0]
    assert {k: generation[k] for k in metadata} == metadata
    assert generation["request_id"] == rid(1)
    assert generation["native_sid"] == "native"
    assert generation["source"] == "request_window"
    assert generation["attribution_status"] == "matched"
    assert report["by_role"][role or "unknown"]["output"] == 50
    assert report["attribution"]["request_coverage_pct"] == 100
    request = report["request_attribution"][0]
    assert request["status"] == "failed" and request["rounds"] == 1
    assert request["output"] == 50 and request["source"] == "recorded_request"


def test_begin_end_idempotency_and_identity_conflicts(box):
    assert box.begin(role="main", task_id="task-1")
    assert not box.ledger.begin_request(rid(1), "native", "slot-1")
    assert not box.begin(role="main", task_id="task-1")
    for metadata in (dict(role="summary"), dict(task_id="changed"), dict(web_sid="new-web")):
        with pytest.raises(ValueError, match="conflicting"):
            box.begin(**metadata)
    with pytest.raises(ValueError, match="conflicting"):
        box.begin(at=-59)
    with pytest.raises(ValueError, match="conflicting"):
        box.begin(cid="different")
    with pytest.raises(ValueError, match="conflicting"):
        box.begin(slot="slot-3")
    assert box.end(status="failed")
    assert not box.end(at=-1, status="completed")
    request = box.sql("SELECT * FROM requests")[0]
    assert request["status"] == "failed" and request["ended_at"] == box.now - 40
    assert not box.ledger.end_request(rid(999))
    assert len(box.sql("SELECT * FROM requests")) == 1


@pytest.mark.parametrize("field,value", [
    ("request_id", "invented-request"), ("request_id", 1),
    ("native_sid", "has spaces"), ("native_sid", "../private"), ("native_sid", "汉字"),
    ("native_sid", "n" * 129), ("native_sid", {"prompt": "SECRET"}), ("native_sid", True),
    ("slot", "slot-0"), ("slot", "slot-1000"), ("slot", "slot-1\n"),
    ("role", "MAIN"), ("role", "prompt text"), ("role", []),
    ("web_sid", "w" * 129), ("web_sid", "web/id"), ("task_id", "task\nbody"),
    ("parent_request_id", "not-a-uuid"), ("parent_native_sid", ""), ("parent_task_id", 9),
    ("started_at", float("nan")), ("started_at", float("inf")), ("started_at", -1),
    ("started_at", True), ("started_at", "123"), ("started_at", 10 ** 1000),
])
def test_invalid_metadata_is_rejected_before_creating_database(box, field, value):
    metadata = dict(request_id=rid(1), native_sid="native", slot="slot-1", started_at=box.now - 60)
    metadata[field] = value
    with pytest.raises(ValueError):
        box.ledger.begin_request(**metadata)
    assert not box.ledger.db_path.exists()


def test_self_parent_and_arbitrary_payloads_are_rejected(box):
    with pytest.raises(ValueError):
        box.begin(parent_request_id=rid(1))
    for field in ("prompt", "payload", "content", "metadata"):
        with pytest.raises(TypeError):
            box.ledger.begin_request(rid(1), "native", "slot-1", **{field: "PRIVATE_BODY"})
        with pytest.raises(TypeError):
            box.ledger.end_request(rid(1), **{field: "PRIVATE_BODY"})
    for method in (box.ledger.begin_request, box.ledger.end_request):
        assert all(p.kind != inspect.Parameter.VAR_KEYWORD for p in inspect.signature(method).parameters.values())
    assert not box.ledger.db_path.exists()


@pytest.mark.parametrize("metadata", [dict(status="running"), dict(status="PRIVATE ERROR TEXT"),
    dict(status={}), dict(ended_at=float("inf")), dict(ended_at=float("nan")),
    dict(ended_at=-1), dict(ended_at=True), dict(ended_at="123"), dict(ended_at=10 ** 1000)])
def test_end_rejects_invalid_metadata_without_closing_request(box, metadata):
    box.begin()
    with pytest.raises(ValueError):
        box.ledger.end_request(rid(1), **metadata)
    assert box.sql("SELECT ended_at FROM requests")[0]["ended_at"] is None


def test_end_before_start_rejected_and_zero_duration_valid(box):
    box.begin(at=-50)
    with pytest.raises(ValueError, match="precedes"):
        box.end(at=-51)
    assert box.end(at=-50)
    box.log(records=[box.record()])
    report = box.report()
    assert report["generations"][0]["request_id"] is None
    assert report["request_attribution"][0]["rounds"] == 0


def test_delayed_export_and_restart_preserve_request_association(box):
    box.begin(role="summary", parent_task_id="parent-task")
    box.end()
    assert box.report()["total"]["rounds"] == 0
    box.restart()
    box.log(records=[box.record()])
    report = box.report()
    assert report["generations"][0]["request_id"] == rid(1)
    assert report["generations"][0]["role"] == "summary"
    assert report["generations"][0]["parent_task_id"] == "parent-task"
    assert report["total"]["rounds"] == 1


def test_request_recorded_after_export_and_closed_after_scan_needs_no_rescan(box):
    box.log(records=[box.record()])
    unknown = box.report()
    assert unknown["generations"][0]["request_id"] is None
    box.begin(role="main")
    opened = box.report()
    assert opened["scan"]["changed_files"] == 0
    assert opened["generations"][0]["request_id"] is None
    box.end()
    closed = box.report()
    assert closed["scan"]["changed_files"] == 0
    assert closed["generations"][0]["request_id"] == rid(1)
    assert unknown["total"] == closed["total"]


def test_repeated_scan_duplicate_append_and_rewrite_never_double_counts(box):
    box.begin(at=-100, role="main")
    box.end(at=-10)
    row = box.record()
    path = box.log(records=[row, row])
    first = box.report()
    assert first["total"]["rounds"] == 1
    path.write_text(path.read_text() + json.dumps(box.record(2, at=-30)) + "\n")
    second = box.report()
    assert second["total"]["rounds"] == 2
    assert second["request_attribution"][0]["rounds"] == 2
    for _ in range(3):
        box.ledger.refresh(force=True, now=box.now)
        assert box.report()["total"] == second["total"]
    path.write_text(json.dumps(row) + "\n")
    assert box.report()["total"] == second["total"]


@pytest.mark.parametrize("fields,expected", [
    ({"thought_tokens": 400, "thinking_tokens": 400}, {"input_uncached": 100, "cache_read": 900, "output": 50}),
    ({"input_tokens": None, "cache_read_tokens": None, "output_tokens": None},
     {"input_uncached": None, "cache_read": None, "output": None}),
    ({"input_tokens": True, "cache_read_tokens": -1, "output_tokens": "50"},
     {"input_uncached": None, "cache_read": None, "output": None}),
])
def test_attribution_does_not_change_null_or_thinking_token_semantics(box, fields, expected):
    box.log(records=[box.record(**fields)])
    before = box.report()
    box.begin(role="recovery")
    box.end()
    after = box.report()
    assert after["total"] == before["total"]
    assert {k: after["total"][k] for k in expected} == expected
    assert {k: after["generations"][0][k] for k in expected} == expected
    assert {k: after["request_attribution"][0][k] for k in expected} == expected
    for key, value in expected.items():
        assert after["total"][key + "_unknown_rounds"] == int(value is None)


def test_same_sid_multiple_requests_use_half_open_windows(box):
    box.begin(1, at=-100, role="main")
    box.end(1, at=-50)
    box.begin(2, at=-50, role="summary")
    box.end(2, at=-20)
    box.log(records=[box.record(i, at=t) for i, t in enumerate((-101, -100, -50, -20), 1)])
    report = box.report()
    rows = generations_by_step(report)
    assert [rows[str(i)]["request_id"] for i in range(1, 5)] == [None, rid(1), rid(2), None]
    assert [rows[str(i)]["role"] for i in range(1, 5)] == [None, "main", "summary", None]
    assert report["attribution"]["request_coverage_pct"] == 50
    assert report["by_role"]["unknown"]["rounds"] == 2


def test_same_sid_slot_isolation_and_unrelated_sid(box):
    box.begin(1, role="main")
    box.end(1)
    box.begin(2, slot="slot-3", role="summary")
    box.end(2)
    box.log(records=[box.record()])
    box.log(records=[box.record()], slot=3)
    box.log("unrelated", [box.record()])
    rows = {(r["slot"], r["native_sid"]): r for r in box.report()["generations"]}
    assert rows[("slot-1", "native")]["request_id"] == rid(1)
    assert rows[("slot-3", "native")]["request_id"] == rid(2)
    assert rows[("slot-1", "unrelated")]["request_id"] is None


def test_overlapping_closed_windows_stay_null_until_unique(box):
    box.begin(1, at=-100, role="main", task_id="task-main")
    box.end(1, at=-30)
    box.begin(2, at=-80, role="summary", parent_task_id="task-main")
    box.end(2, at=-20)
    box.log(records=[box.record(1, at=-90), box.record(2, at=-70), box.record(3, at=-25)])
    report = box.report()
    rows = generations_by_step(report)
    assert [rows[str(i)]["request_id"] for i in range(1, 4)] == [rid(1), None, rid(2)]
    assert rows["2"]["role"] is None and rows["2"]["parent_task_id"] is None
    assert rows["2"]["source"] == "ambiguous_request_window"
    assert report["attribution"]["ambiguous_request_rounds"] == 1


def test_unclosed_request_never_claims_past_or_future_even_after_restart(box):
    box.begin(at=-100, role="main")
    box.log(records=[box.record(1, at=-50), box.record(2, at=100)])
    first = box.report()
    assert first["total"]["rounds"] == 1
    assert first["generations"][0]["request_id"] is None
    box.restart()
    future = box.report(now=box.now + 200)
    assert future["total"]["rounds"] == 2
    assert all(r["request_id"] is None and r["role"] is None for r in future["generations"])
    assert all(r["source"] == "open_request_window" for r in future["generations"])
    assert future["request_attribution"][0]["ended_at"] is None
    assert not future["request_attribution"][0]["attribution_eligible"]


def test_unclosed_window_is_bounded_by_next_same_slot_sid_request(box):
    box.begin(1, at=-100, role="main")
    box.restart()
    box.begin(2, at=-60, role="recovery")
    box.end(2, at=-20)
    box.log(records=[box.record(1, at=-80), box.record(2, at=-50), box.record(3, at=-10)])
    rows = generations_by_step(box.report())
    assert rows["1"]["request_id"] is None and rows["1"]["source"] == "open_request_window"
    assert rows["2"]["request_id"] == rid(2)
    assert rows["3"]["request_id"] is None and rows["3"]["source"] == "unmatched"
    assert box.sql("SELECT ended_at FROM requests WHERE request_id=?", (rid(1),))[0]["ended_at"] is None


def test_open_window_blocks_overlapping_closed_window_but_not_new_boundary(box):
    box.begin(1, at=-100, role="main")
    box.end(1, at=-20)
    box.begin(2, at=-70, role="summary")
    box.begin(3, at=-50, role="recovery")
    box.end(3, at=-10)
    box.log(records=[box.record(i, at=t) for i, t in enumerate((-80, -60, -40, -15), 1)])
    rows = generations_by_step(box.report())
    assert [rows[str(i)]["request_id"] for i in range(1, 5)] == [rid(1), None, None, rid(3)]
    assert rows["2"]["attribution_status"] == "ambiguous"
    assert rows["3"]["attribution_status"] == "ambiguous"


def test_equal_start_closed_and_open_requests_remain_ambiguous(box):
    box.begin(1, at=-60, role="main")
    box.end(1, at=-40)
    box.begin(2, at=-60, role="summary")
    box.log(records=[box.record()])
    row = box.report()["generations"][0]
    assert row["request_id"] is None and row["role"] is None
    assert row["source"] == "ambiguous_request_window"


def test_child_link_only_sets_child_and_parent_native_not_rpc_or_task(box):
    box.begin(cid="parent", role="main", task_id="parent-task", web_sid="parent-web")
    box.end()
    box.log("parent", [box.record(), edge("child")])
    box.log("child", [box.record()])
    report = box.report()
    child = next(r for r in report["generations"] if r["native_sid"] == "child")
    assert child["role"] == "child" and child["parent_native_sid"] == "parent"
    assert child["source"] == "child_link"
    for key in ("request_id", "parent_request_id", "task_id", "parent_task_id", "web_sid"):
        assert child[key] is None
    assert report["attribution"]["child_link_rounds"] == 1
    assert report["attribution"]["request_coverage_pct"] == 50
    assert report["attribution"]["role_coverage_pct"] == 100
    assert len(box.sql("SELECT * FROM requests")) == 1
    assert report["by_role"]["child"]["rounds"] == 1


def test_child_link_with_no_child_export_does_not_fabricate_request_or_generation(box):
    box.log("parent", [edge("child")])
    report = box.report()
    assert report["generations"] == [] and report["request_attribution"] == []
    assert report["total"]["rounds"] == 0
    assert box.sql("SELECT * FROM requests") == []


def test_unlinked_child_named_session_and_self_links_do_not_imply_child(box):
    box.log("child", [box.record(), edge("child")])
    row = box.report()["generations"][0]
    assert row["role"] is None and row["parent_native_sid"] is None
    assert row["request_id"] is None and row["source"] == "unmatched"


def test_multiple_parent_links_are_ambiguous_and_do_not_cross_slots(box):
    box.log("parent-a", [edge("child")])
    box.log("parent-b", [edge("child")])
    box.log("child", [box.record()])
    box.log("slot3-parent", [edge("child")], slot=3)
    box.log("child", [box.record()], slot=3)
    report = box.report()
    rows = {r["slot"]: r for r in report["generations"]}
    assert rows["slot-1"]["role"] is None
    assert rows["slot-1"]["parent_native_sid"] is None
    assert rows["slot-1"]["source"] == "ambiguous_child_link"
    assert rows["slot-3"]["role"] == "child"
    assert rows["slot-3"]["parent_native_sid"] == "slot3-parent"
    session = next(r for r in report["sessions"] if r["slot"] == "slot-1")
    assert session["parent_cid"] is None


@pytest.mark.parametrize("role", [None, "main", "summary", "child", "recovery"])
def test_explicit_unique_request_metadata_wins_over_child_link_without_inference(box, role):
    box.log("parent", [edge("native")])
    box.log(records=[box.record()])
    box.begin(role=role, parent_native_sid="recorded-parent", parent_task_id="recorded-task")
    box.end()
    row = box.report()["generations"][0]
    assert row["role"] == role
    assert row["request_id"] == rid(1)
    assert row["parent_native_sid"] == "recorded-parent"
    assert row["parent_task_id"] == "recorded-task"
    assert row["source"] == "request_window"


def test_ambiguous_requests_may_only_fall_back_to_child_link(box):
    box.log("parent", [edge("native")])
    box.log(records=[box.record()])
    for n in (1, 2):
        box.begin(n, role="main", task_id="task-" + str(n))
        box.end(n)
    report = box.report()
    row = report["generations"][0]
    assert row["role"] == "child" and row["source"] == "child_link"
    assert row["attribution_status"] == "ambiguous"
    assert row["request_id"] is None and row["parent_request_id"] is None
    assert row["task_id"] is None and row["parent_task_id"] is None
    assert report["attribution"]["ambiguous_request_rounds"] == 1
    assert all(r["rounds"] == 0 for r in report["request_attribution"])


def test_root_scope_filters_requests_and_transitive_links_by_slot(box):
    box.log("parent", [box.record(), edge("child")])
    box.log("child", [box.record(), edge("grandchild")])
    box.log("grandchild", [box.record(), edge("parent")])
    box.log("child", [box.record()], slot=3)
    box.begin(1, cid="parent", role="main")
    box.end(1)
    box.begin(2, cid="child", slot="slot-3", role="main")
    box.end(2)
    report = box.report(root_cids=["parent"])
    assert report["scope"] == "session_tree" and report["total"]["rounds"] == 3
    assert set(report["by_slot"]) == {"slot-1"}
    assert {r["request_id"] for r in report["request_attribution"]} == {rid(1)}
    assert all(r["slot"] == "slot-1" for r in report["generations"])
    empty = box.report(root_cids=[])
    assert empty["total"]["rounds"] == 0
    assert empty["generations"] == [] and empty["request_attribution"] == []


def test_root_scope_includes_recorded_requests_with_no_export_yet(box):
    box.begin(cid="waiting", role="summary")
    report = box.report(root_cids=["waiting"])
    assert report["total"]["rounds"] == 0
    assert len(report["request_attribution"]) == 1
    assert report["request_attribution"][0]["native_sid"] == "waiting"


def test_details_are_bounded_but_aggregates_and_coverage_are_not(box):
    records = []
    for n in range(1, 206):
        at = -1000 + n * 3
        box.begin(n, at=at, role="main")
        box.end(n, at=at + 2)
        records.append(box.record(n, at=at + 1))
    box.log(records=records)
    report = box.report()
    assert report["total"]["rounds"] == 205
    assert report["total"]["output"] == 205 * 50
    assert report["by_role"]["main"]["rounds"] == 205
    assert len(report["generations"]) == len(report["request_attribution"]) == 200
    assert report["generations"][0]["step"] == "205"
    assert report["request_attribution"][0]["request_id"] == rid(205)
    assert report["attribution"]["generation_details_truncated"] == 5
    assert report["attribution"]["request_details_truncated"] == 5
    assert report["attribution"]["request_matched_rounds"] == 205
    assert report["attribution"]["request_count"] == 205
    assert report["attribution"]["request_coverage_pct"] == 100


def test_request_api_and_scanner_never_persist_bodies_tools_or_unknown_fields(box):
    box.begin(role="summary", task_id="task-1", parent_task_id="parent-task")
    box.end()
    row = box.record(tool_calls=[{"name": "bash", "args": {"command": "PRIVATE_TOOL_ARGUMENTS"}}],
                     prompt="PRIVATE_UNKNOWN_PROMPT_FIELD", extra={"key": "PRIVATE_NESTED_PAYLOAD"})
    box.log(records=[row])
    report = box.report()
    raw = box.ledger.db_path.read_bytes()
    serialized = json.dumps(report).encode()
    for marker in (b"PRIVATE_PROMPT_AND_RESPONSE_DO_NOT_PERSIST", b"PRIVATE_TOOL_ARGUMENTS",
                   b"PRIVATE_UNKNOWN_PROMPT_FIELD", b"PRIVATE_NESTED_PAYLOAD"):
        assert marker not in raw and marker not in serialized
    assert report["generations"][0]["tools"] == 1
    assert box.ledger.db_path.stat().st_mode & 0o777 == 0o600


def test_empty_report_preserves_old_fields_and_has_explicit_unknown_coverage(box):
    report = box.report()
    assert {"source", "hours", "scope", "window", "scan", "total", "sessions", "by_slot",
            "by_model", "alerts", "quota_snapshots", "caveats"} <= set(report)
    assert set(report["by_role"]) == {"main", "summary", "child", "recovery", "unknown"}
    assert all(r["rounds"] == 0 for r in report["by_role"].values())
    assert report["attribution"]["request_coverage_pct"] is None
    assert report["attribution"]["role_coverage_pct"] is None
    assert report["request_attribution"] == report["generations"] == []


def test_multiple_instances_race_idempotently_without_duplicate_requests(box):
    ledgers = [box.ledger, OfficialUsageLedger(box.state, box.gemini, scan_interval=0)]
    def begin(n):
        return ledgers[n % 2].begin_request(rid(1), "native", "slot-1", role="main", started_at=box.now - 60)
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sum(pool.map(begin, range(8))) == 1
    def end(n):
        return ledgers[n % 2].end_request(rid(1), ended_at=box.now - 40)
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sum(pool.map(end, range(8))) == 1
    box.log(records=[box.record()])
    assert box.report()["total"]["rounds"] == 1
    assert len(box.sql("SELECT * FROM requests")) == 1
