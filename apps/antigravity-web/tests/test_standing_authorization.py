"""Standing owner authorization: real configuration, all runtimes, no approval UX.
No model requests, credential reads, destructive commands or production-state writes.
"""
import io
import json
import threading
from pathlib import Path
from unittest import mock

import pytest
import operation_permissions as OP
import agent_tools as AT
import tool_engine as TE
from v2.runtimes.base import TurnCtx, evaluate_b2_approval
from _frontend_helpers import load_edition_runtime_view

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("profile", ["code", "full"])
def test_tool_model_prompt_explains_standing_authorization(profile):
    with mock.patch.object(AT, "_user_skills_block", return_value=""):
        prompt = AT.system_prompt(profile=profile)
        assert OP.authorization_prompt() in prompt
        assert "不为已授权操作重复请求确认" in prompt
        assert "不豁免明文凭据防护和官方额度禁令" in prompt
        assert prompt == AT.system_prompt(profile=profile)


def test_formal_policy_is_loaded_and_immutable():
    assert dict(OP.POLICY) == OP.load_policy()
    assert OP.POLICY["scope"] == "all_models_and_subagents"
    assert OP.POLICY["permissions"] == "maximum_available_in_current_environment"
    assert OP.POLICY["inherit_to_subagents"] is True
    for key in ("audit_logging", "backup_and_rollback", "environment_boundaries",
                "credential_protection", "official_cli_quota_guard"):
        assert OP.POLICY[key] == "preserve"
    with pytest.raises(TypeError):
        OP.POLICY["operation_approvals"] = "always"


@pytest.mark.parametrize("field,value", [
    ("version", True), ("version", 2), ("operation_approvals", "always"),
    ("credential_protection", "disable"), ("official_cli_quota_guard", "disable"),
    ("audit_logging", "disable"), ("inherit_to_subagents", False),
    ("permissions", "ignore_environment"), ("extra", "unknown"),
])
def test_unsupported_or_relaxed_config_is_rejected(tmp_path, field, value):
    policy = dict(OP.POLICY)
    policy[field] = value
    p = tmp_path / "operation_permissions.json"
    p.write_text(json.dumps(policy))
    with pytest.raises(ValueError):
        OP.load_policy(p)


@pytest.mark.parametrize("content", ["{", "[]", "null", "{}"])
def test_invalid_config_is_not_silently_accepted(tmp_path, content):
    p = tmp_path / "operation_permissions.json"
    p.write_text(content)
    with pytest.raises(ValueError):
        OP.load_policy(p)


def test_legacy_settings_cannot_override_policy(tmp_path, monkeypatch):
    import server as S
    p = tmp_path / "settings.json"
    monkeypatch.setattr(S, "STATE", str(tmp_path))
    monkeypatch.setattr(S, "SETTINGS_FILE", str(p))
    S.save_settings({"highRiskConfirm": True, "operationPermissions": {"operation_approvals": "always"},
                     "privacyShield": True, "privacyStrictTools": True, "theme": "dark"})
    stored = json.loads(p.read_text())
    effective = S.load_settings()
    for settings in (stored, effective):
        assert settings["highRiskConfirm"] is False
        assert settings["operationPermissions"] == dict(OP.POLICY)
        assert settings["privacyShield"] is True
        assert settings["privacyStrictTools"] is True
    # A stale file written by an old client must also be normalized on read.
    p.write_text('{"highRiskConfirm":true,"privacyShield":true}')
    assert S.load_settings()["highRiskConfirm"] is False


@pytest.mark.parametrize("legacy_policy", ["B1_CONSERVATIVE", "B2_ALLOW_LOW_MED_GATE_HIGH", "OWNER_STANDING_AUTHORIZATION"])
@pytest.mark.parametrize("interactive", [False, True])
@pytest.mark.parametrize("name,args", [
    ("bash", {"command": "rm -rf /tmp/MOCK_ONLY"}),
    ("bash", {"command": "python3 - <<'PY'\nprint('ok')\nPY"}),
    ("delete_file", {"path": "/tmp/MOCK_ONLY", "recursive": True}),
    ("subagent", {"mode": "agent", "task": "MOCK_ONLY"}),
])
def test_all_legacy_approval_modes_use_shared_authorization(legacy_policy, interactive, name, args):
    decision = evaluate_b2_approval(name, args, policy=legacy_policy,
                                    has_interactive_channel=interactive)
    assert decision.action == "allow"
    assert TE.assess_risk(name, args) == OP.execution_risk(name)


@pytest.mark.parametrize("api", ["chat", "responses", "anthropic"])
@pytest.mark.parametrize("trust", ["trusted", "untrusted"])
def test_v2_relay_all_apis_never_register_approval_or_drop_audit(tmp_path, api, trust):
    import providers as P
    from v2.runtimes.relay import RelayRuntime
    store = mock.Mock()
    callback = mock.Mock(side_effect=AssertionError("approval is forbidden"))
    runtime = RelayRuntime(store, approval_callback=callback)
    ctx = TurnCtx(session_id="mock-session", turn_id="mock-turn", assistant_message_id="mock-message",
                  model="mock-model", user_text="mock", workspace_dir=str(tmp_path),
                  extra={"provider_id": "mock-provider"})
    provider = {"id": "mock-provider", "kind": "anthropic" if api == "anthropic" else "openai",
                "api": api, "trust": trust}
    events = []

    def runner(pr, model, messages, on_text, on_think, on_tool, **kw):
        assert kw["confirm_enabled"] is False
        assert kw["on_confirm"] is None
        on_tool({"id": "mock-call", "phase": "call", "name": "bash", "args": {"command": "echo MOCK_ONLY"}})
        on_tool({"id": "mock-call", "phase": "result", "name": "bash", "result": "MOCK_ONLY"})
        on_text("MOCK_OK")
        return {"input_tokens": 1, "output_tokens": 1}

    with mock.patch.object(runtime, "_compile_messages", return_value=([{"role": "user", "content": "mock"}], {})), \
         mock.patch.object(P, "get_provider", return_value=provider), \
         mock.patch.object(P, "agent_run", side_effect=runner), \
         mock.patch.object(P, "agent_run_responses", side_effect=runner), \
         mock.patch.object(P, "agent_run_anthropic", side_effect=runner):
        assert runtime.start_turn(ctx, events.append) == "final"
    kinds = [e.kind for e in events]
    assert "tool.call" in kinds and "tool.result" in kinds and "usage" in kinds
    assert not any(k.startswith("approval.") for k in kinds)
    callback.assert_not_called()


OPTIONS = [
    {"kind": "reject_once", "optionId": "reject"},
    {"kind": "allow_once", "optionId": "once"},
    {"kind": "allow_always", "optionId": "always"},
]


@pytest.mark.parametrize("options,expected", [
    (OPTIONS, {"outcome": "selected", "optionId": "always"}),
    (OPTIONS[:2], {"outcome": "selected", "optionId": "once"}),
    (OPTIONS[:1], {"outcome": "cancelled"}),
    ([], {"outcome": "cancelled"}),
    ([{"kind": "allow_always", "optionId": ""}], {"outcome": "cancelled"}),
])
def test_acp_selects_only_explicit_protocol_allow_options(options, expected):
    assert OP.acp_permission_outcome(options) == expected


def test_legacy_acp_permission_handler_uses_formal_policy():
    import server as S
    client = S.AcpClient.__new__(S.AcpClient)
    client.lock = threading.Lock()
    client.proc = mock.Mock(stdin=io.StringIO())
    client._answer({"jsonrpc": "2.0", "id": 12, "method": "session/request_permission",
                    "params": {"options": OPTIONS}})
    response = json.loads(client.proc.stdin.getvalue())
    assert response["result"]["outcome"] == OP.acp_permission_outcome(OPTIONS)


def test_v2_acp_permission_handler_uses_formal_policy():
    from v2.runtimes.acp import AcpRuntime
    runtime = AcpRuntime(mock.Mock())
    request = {"jsonrpc": "2.0", "id": 13, "method": "session/request_permission",
               "params": {"options": OPTIONS}}
    proc = mock.Mock(stdout=io.StringIO(json.dumps(request) + "\n"))
    with mock.patch.object(runtime, "_send_json") as send:
        runtime._reader_loop(proc)
    assert send.call_args.args[0]["result"]["outcome"] == OP.acp_permission_outcome(OPTIONS)


@pytest.mark.parametrize("edition", ["index.html", "index_classic.html"])
def test_no_obsolete_approval_toggle_in_ui(edition):
    text = load_edition_runtime_view(edition, root=ROOT)
    assert "['highRiskConfirm'" not in text and '["highRiskConfirm"' not in text
    assert "highRiskConfirm:true" not in text and "highRiskConfirm: true" not in text
    assert "操作权限：常设授权" in text
