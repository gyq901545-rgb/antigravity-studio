"""Request-level cache observations: local fixtures only, no model/CLI/network."""
import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from usage_ledger import OfficialUsageLedger


def test_request_observation_preserves_nulls_and_groups_independent_axes(tmp_path):
    ledger = OfficialUsageLedger(tmp_path / "state", tmp_path / "gemini")
    rid1 = "00000000-0000-0000-0000-000000000001"
    rid2 = "00000000-0000-0000-0000-000000000002"
    ledger.record_observation(rid1, session_id="web-1", native_sid="native-1", role="main",
        slot="slot-1", model="model-high", acp_pid=42, acp_boot_id="1234abcd",
        idle_seconds=120, acp_restarted=False, model_or_slot_changed=False,
        prefix_hash="a" * 64, agents_hash="b" * 64, skills_hash="c" * 64,
        prefix_changed=True, input_uncached=300, cache_read=700, output=50, observed_at=1000)
    ledger.record_observation(rid2, session_id="web-1", native_sid="native-1", role="main",
        slot="slot-1", model="model-high", acp_pid=42, acp_boot_id="1234abcd",
        idle_seconds=4000, acp_restarted=False, model_or_slot_changed=False,
        prefix_hash="a" * 64, agents_hash="b" * 64, skills_hash="c" * 64,
        prefix_changed=False, observed_at=2000)
    report = ledger.observation_report()
    assert report["requests"] == 2
    assert {(r["restarted"], r["prefix_changed"], r["idle_band"]) for r in report["groups"]} == {
        (0, 1, "short"), (0, 0, "long")}
    first = next(r for r in report["groups"] if r["prefix_changed"] == 1)
    assert first["cache_hit_pct"] == 70.0 and first["output"] == 50
    rows = ledger._connect()
    try:
        stored = rows.execute("SELECT * FROM request_observations ORDER BY observed_at").fetchall()
        assert stored[1]["input_uncached"] is None and stored[1]["cache_read"] is None
        assert stored[1]["output"] is None
        assert stored[0]["prefix_changed"] == 1
    finally:
        rows.close()


def test_observation_rejects_prompt_bodies_and_bad_fingerprints(tmp_path):
    ledger = OfficialUsageLedger(tmp_path / "state", tmp_path / "gemini")
    with pytest.raises(ValueError):
        ledger.record_observation("00000000-0000-0000-0000-000000000001", prefix_hash="prompt text")
    with pytest.raises(TypeError):
        ledger.record_observation("00000000-0000-0000-0000-000000000001", prompt="private body")
    assert not ledger.db_path.exists()


def test_latest_observation_returns_only_safe_fields_for_session(tmp_path):
    ledger = OfficialUsageLedger(tmp_path / "state", tmp_path / "gemini")
    rid = "00000000-0000-0000-0000-000000000003"
    ledger.record_observation(rid, session_id="web-safe", native_sid="native-safe", role="main",
        slot="slot-1", model="model-high", acp_pid=77, acp_boot_id="99aa",
        agents_hash="a" * 64, skills_hash="b" * 64, prefix_hash="c" * 64,
        input_uncached=11, cache_read=22, output=33, observed_at=1234)
    latest = ledger.latest_observation("web-safe")
    assert latest["observed_at"] == 1234
    assert latest["agents_hash"] == "a" * 64 and latest["skills_hash"] == "b" * 64
    assert "native_sid" not in latest and "request_id" not in latest
    baseline = ledger.latest_native_observation("native-safe")
    assert baseline == {"observed_at": 1234, "model": "model-high", "slot": "slot-1",
                        "acp_pid": 77, "acp_boot_id": "99aa",
                        "agents_hash": "a" * 64, "skills_hash": "b" * 64}


def test_latest_observation_rejects_bad_session_id(tmp_path):
    ledger = OfficialUsageLedger(tmp_path / "state", tmp_path / "gemini")
    with pytest.raises(ValueError):
        ledger.latest_observation("../secret")


def test_observation_report_thresholds_are_validated(tmp_path):
    ledger = OfficialUsageLedger(tmp_path / "state", tmp_path / "gemini")
    with pytest.raises(ValueError):
        ledger.observation_report(short_seconds=3600, medium_seconds=300)
