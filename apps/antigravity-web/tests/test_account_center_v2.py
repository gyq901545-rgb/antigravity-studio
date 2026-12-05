"""Comprehensive tests for Account & Quota Center v2 (Phase 1-4)."""
import json
import os
import time
import pytest

from services import acp_slots
from services.slot_login_manager import SlotLoginManager, _SlotLoginSession
from services.slot_vault import (
    append_audit,
    decrypt_vault_encrypted,
    export_vault_encrypted,
    mask_email,
    parse_oauth_token_json,
    read_audit,
    write_slot_token_atomic,
)
import quota_dashboard as Q


def test_mask_email_and_audit_sanitization(tmp_path):
    assert mask_email("alice12345@example.com") == "al***45@example.com"
    assert mask_email("ab@x.com") == "a***@x.com"
    append_audit(
        str(tmp_path),
        "token_import",
        slot_id="slot-2",
        email="secretuser@gmail.com",
        status="ok",
        detail="导入成功",
        duration_ms=42,
        meta={"region": "direct", "refresh_token": "MUST_NOT_LEAK", "passphrase": "NOPE"},
    )
    append_audit(str(tmp_path), "login_error", slot_id="slot-3", status="error", detail="invalid_grant")
    entries = read_audit(str(tmp_path), limit=10)
    assert len(entries) == 2
    assert entries[0]["event"] == "login_error"
    assert entries[1]["maskedEmail"] == "se***er@gmail.com"
    assert "MUST_NOT_LEAK" not in json.dumps(entries)
    assert "NOPE" not in json.dumps(entries)
    only_err = read_audit(str(tmp_path), limit=10, only_errors=True)
    assert len(only_err) == 1 and only_err[0]["event"] == "login_error"


def test_oauth_token_json_parse_and_vault_aes256gcm_roundtrip(tmp_path):
    raw_tok = {
        "token": {"refresh_token": "1//0g_FAKE_REFRESH_TOKEN_1234567890", "access_token": "ya29.fake"},
        "auth_method": "oauth-personal",
        "id_token_email": "Tester@Example.COM",
    }
    norm, email = parse_oauth_token_json(json.dumps(raw_tok))
    assert email == "tester@example.com"
    assert norm["token"]["token_type"] == "Bearer"

    with pytest.raises(ValueError):
        parse_oauth_token_json('{"token": {"refresh_token": "short"}}')

    slot_dir = tmp_path / "slot2"
    write_slot_token_atomic(str(slot_dir), norm)
    assert os.stat(slot_dir / "antigravity-oauth-token").st_mode & 0o777 == 0o600

    slots_data = {
        "slots": [{
            "id": "slot-2",
            "name": "美国 B",
            "note": "测试号",
            "appDataDir": "slot2",
            "lockedCountry": "US",
            "region": "direct",
            "disabled": False,
        }]
    }
    vault = export_vault_encrypted(slots_data, lambda d: str(tmp_path / d), "strong-pass-123")
    assert vault["alg"] == "aes-256-gcm"
    assert "FAKE_REFRESH_TOKEN" not in json.dumps(vault)

    decoded = decrypt_vault_encrypted(vault, "strong-pass-123")
    assert decoded["count"] == 1
    assert decoded["slots"][0]["oauthToken"]["id_token_email"] == "tester@example.com"

    with pytest.raises(ValueError):
        decrypt_vault_encrypted(vault, "wrong-pass-999")

    tampered = dict(vault)
    tampered["ciphertext"] = "AAAA" + vault["ciphertext"][4:]
    with pytest.raises(ValueError):
        decrypt_vault_encrypted(tampered, "strong-pass-123")


def test_quota_reset_inference_weekly_circuit_breaker_and_recommend(tmp_path):
    now = 1_800_000_000.0
    slots = [
        {"id": "slot-1", "name": "US-1", "email": "a@g.com", "maskedEmail": "a***@g.com",
         "active": True, "loggedIn": True, "lockedCountry": "US", "lockedCountryLabel": "🇺🇸 美国",
         "regionLabel": "US", "disabled": False, "health": "healthy", "lastUsedAt": now - 10,
         "_slot": {"appDataDir": "d1", "region": "direct", "lockedCountry": "US"}},
        {"id": "slot-2", "name": "US-2 (周耗尽)", "email": "b@g.com", "maskedEmail": "b***@g.com",
         "active": False, "loggedIn": True, "lockedCountry": "US", "lockedCountryLabel": "🇺🇸 美国",
         "regionLabel": "US", "disabled": False, "health": "healthy", "lastUsedAt": now - 200,
         "_slot": {"appDataDir": "d2", "region": "direct", "lockedCountry": "US"}},
        {"id": "slot-3", "name": "JP-1 (预计已重置)", "email": "c@g.com", "maskedEmail": "c***@g.com",
         "active": False, "loggedIn": True, "lockedCountry": "JP", "lockedCountryLabel": "🇯🇵 日本",
         "regionLabel": "JP", "disabled": False, "health": "healthy", "lastUsedAt": now - 500,
         "_slot": {"appDataDir": "d3", "region": "jp", "lockedCountry": "JP"}},
        {"id": "slot-4", "name": "US-3 (实测高余量)", "email": "d@g.com", "maskedEmail": "d***@g.com",
         "active": False, "loggedIn": True, "lockedCountry": "US", "lockedCountryLabel": "🇺🇸 美国",
         "regionLabel": "US", "disabled": False, "health": "healthy", "lastUsedAt": now - 100,
         "_slot": {"appDataDir": "d4", "region": "direct", "lockedCountry": "US"}},
        {"id": "slot-5", "name": "JP-2 (禁用)", "email": "e@g.com", "maskedEmail": "e***@g.com",
         "active": False, "loggedIn": True, "lockedCountry": "JP", "lockedCountryLabel": "🇯🇵 日本",
         "regionLabel": "JP", "disabled": True, "health": "healthy", "lastUsedAt": 0,
         "_slot": {"appDataDir": "d5", "region": "jp", "lockedCountry": "JP"}},
    ]
    dash = Q.QuotaDashboard(str(tmp_path), lambda: slots, lambda row: {"ok": True, "quotas": [], "fetchedAt": int(now)}, clock=lambda: now)
    # Seed records directly with matching identities
    for s, qs in [
        (slots[1], [
            {"group": "Gemini Models", "label": "5h", "window": "5h", "pct": 100.0, "resetAt": "2030-01-01T00:00:00Z"},
            {"group": "Gemini Models", "label": "weekly", "window": "weekly", "pct": 3.0, "resetAt": "2030-01-01T00:00:00Z"},
        ]),
        (slots[2], [
            {"group": "Gemini Models", "label": "5h", "window": "5h", "pct": 10.0, "resetAt": "2020-01-01T00:00:00Z"},
            {"group": "Gemini Models", "label": "weekly", "window": "weekly", "pct": 20.0, "resetAt": "2020-01-01T00:00:00Z"},
        ]),
        (slots[3], [
            {"group": "Gemini Models", "label": "5h", "window": "5h", "pct": 85.0, "resetAt": "2030-01-01T00:00:00Z"},
            {"group": "Gemini Models", "label": "weekly", "window": "weekly", "pct": 90.0, "resetAt": "2030-01-01T00:00:00Z"},
        ]),
    ]:
        dash.records[s["id"]] = {"identity": dash.identity(s), "fetchedAt": int(now) - 60, "quotas": qs, "error": ""}

    snap = dash.snapshot()
    jp1 = next(r for r in snap["slots"] if r["id"] == "slot-3")
    # Observed pct must NEVER be overwritten; estimatedPct is separate
    assert jp1["quotas"][0]["pct"] == 10.0
    assert jp1["quotas"][0]["estimatedReset"] is True
    assert jp1["quotas"][0]["estimatedPct"] == 100.0

    rec_all = dash.recommend_best_slot()
    # slot-2 weekly<=5% is circuit-broken; slot-5 is disabled; slot-4 (tier 3 observed) beats slot-3 (tier 2 estimated)
    assert rec_all["recommended"]["id"] == "slot-4"
    cand_ids = [c["id"] for c in rec_all["candidates"]]
    assert "slot-2" not in cand_ids
    assert "slot-5" not in cand_ids
    assert "slot-3" in cand_ids

    rec_jp = dash.recommend_best_slot(country_filter="JP")
    assert rec_jp["recommended"]["id"] == "slot-3"
    assert rec_jp["recommended"]["estimatedReset"] is True


def test_quota_single_slot_timeout_keeps_previous_snapshot(tmp_path):
    slot = {
        "id": "slot-1", "name": "Slow", "email": "a@g.com", "active": True, "loggedIn": True,
        "regionLabel": "US", "lockedCountryLabel": "🇺🇸 美国",
        "_slot": {"appDataDir": "d1", "region": "direct", "lockedCountry": "US"},
    }

    def slow_query(_row):
        time.sleep(0.35)
        return {"ok": True, "quotas": [{"group": "Gemini", "label": "5h", "window": "5h", "pct": 50.0, "resetAt": ""}], "fetchedAt": 200}

    dash = Q.QuotaDashboard(str(tmp_path), lambda: [slot], slow_query)
    dash.query_timeout_sec = 0.08
    dash.records["slot-1"] = {
        "identity": dash.identity(slot),
        "fetchedAt": 100,
        "quotas": [{"group": "Gemini", "label": "5h", "window": "5h", "pct": 77.0, "resetAt": ""}],
        "error": "",
    }
    dash.refresh("slot-1", manual=True)
    if dash.worker:
        dash.worker.join(timeout=2.0)
    snap = dash.snapshot()
    r = snap["slots"][0]
    assert r["quotas"][0]["pct"] == 77.0
    assert "超时" in r["error"]


def test_slot_login_manager_pkce_anti_clobber_and_run_id_check(monkeypatch, tmp_path):
    fake_slots_data = {
        "activeSlot": "slot-1",
        "lastSwitchTs": 0.0,
        "cooldownSec": 60,
        "slots": [
            {"id": "slot-1", "name": "S1", "appDataDir": "d1", "lockedCountry": "US", "region": "direct"},
            {"id": "slot-2", "name": "S2", "appDataDir": "d2", "lockedCountry": "US", "region": "direct"},
        ],
    }
    monkeypatch.setattr(acp_slots, "load_agy_slots", lambda: fake_slots_data)
    monkeypatch.setattr(acp_slots, "get_active_agy_slot", lambda: fake_slots_data["slots"][0])
    monkeypatch.setattr(acp_slots, "get_agy_slots_public", lambda: {"activeSlot": "slot-1", "slots": fake_slots_data["slots"]})
    monkeypatch.setattr(acp_slots, "_evaluate_slot_country_health", lambda s: None)
    monkeypatch.setattr(acp_slots, "_slot_has_token", lambda d: False)

    spawned = []

    def fake_spawn(self, logout_first=False):
        spawned.append((self.slot_id, self.run_id, logout_first))
        self.active = True
        self.done = False
        self.auth_url = f"https://accounts.google.com/o/oauth2/v2/auth?state=rid_{self.run_id}"
        self.started_at = time.time()

    monkeypatch.setattr(_SlotLoginSession, "spawn", fake_spawn)

    mgr = SlotLoginManager(acp_getter=lambda: None, state_getter=lambda: str(tmp_path))
    st1 = mgr.start(slot_id="slot-2")
    assert st1["slotId"] == "slot-2"
    assert st1["isBackgroundSlot"] is True
    assert st1["runId"] == 1
    assert len(spawned) == 1

    # Second call without force MUST reuse existing PKCE session, not kill/respawn!
    st2 = mgr.start(slot_id="slot-2")
    assert st2["reused"] is True
    assert st2["runId"] == 1
    assert len(spawned) == 1

    # Wrong runId MUST be rejected
    with pytest.raises(RuntimeError, match="批次号不匹配"):
        mgr.submit_callback("4/0A_FAKE_CODE", expected_run_id=999, slot_id="slot-2")

    # Explicit force=True replaces cleanly
    st3 = mgr.start(slot_id="slot-2", force=True)
    assert st3["runId"] == 2
    assert len(spawned) == 2
    mgr.cancel_all()
