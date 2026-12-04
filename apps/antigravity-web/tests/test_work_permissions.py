"""Work broadly; credentials never; no operation approval dialogs.

No real credentials, model calls, production writes, service restarts or deletes.
"""
import json
from pathlib import Path
from unittest import mock

import pytest
import agent_tools as AT
import privacy_vault as PV
import tool_engine as TE
import work_permissions as WP

WD = "/srv/antigravity-workspace"


@pytest.fixture(autouse=True)
def contexts():
    before = AT.capture_execution_context()
    AT.set_workdir(WD)
    AT.set_run_context("permission-fixture", provider="fixture", model="fixture")
    AT.set_confirmation_context(False, None)
    with AT._APPROVAL_LOCK:
        AT._ONCE_APPROVALS.clear()
    yield
    AT.restore_execution_context(before)
    with AT._APPROVAL_LOCK:
        AT._ONCE_APPROVALS.clear()


@pytest.mark.parametrize("path", [
    WD + "/test.txt", "/srv/antigravity-web/server.py",
    "/root/.gemini/config/skills/example/SKILL.md",
    "/root/.gemini/config/plugins/relay-agents/server.py",
    "/srv/antigravity-web/providers.py",
    "/srv/antigravity-web/.env.example",
    "/srv/antigravity-web/.env.local.example",
    "/srv/antigravity-web/.env.sample",
    "/srv/antigravity-web/.env.template",
    "/root/.gemini/config/rules/work.md", "/root/.gemini/GEMINI.md",
    "/root/.gemini/config/AGENTS.md",
])
@pytest.mark.parametrize("tool", ["write_file", "edit_file", "patch_file", "multi_edit", "begin_write"])
def test_authorized_work_needs_no_approval(path, tool):
    assert not PV.is_hard_sensitive_path(path, WD)[0]
    assert not TE.assess_risk(tool, {"path": path}, WD)["high_risk"]
    for strict in (True, False):
        assert PV.gate_tool_call(tool, json.dumps({"path": path}), strict=strict)[0]
    with mock.patch.object(AT, "_broker_enforced", return_value=True):
        assert AT._enforce_workspace_jail(path) == path


@pytest.mark.parametrize("path", [
    "/root/.gemini/oauth_creds.json", "/root/.gemini/config/mcp_config.json",
    "/root/.gemini/config/plugins/relay-agents/mcp_config.json",
    "/root/.gemini/config/config.json", "/root/.gemini/config/skills/.env",
    "/root/.gemini/config/skills/x/private.key", "/root/.gemini/config/skills/x/a.pem",
    "/root/.gemini/config/skills/x/providers.json", "/root/.gemini/config/skills/../../oauth_creds.json",
    "/root/.gemini/config/skills-evil/x.md", "/root/.ssh/id_rsa",
    "/srv/antigravity-web/.env.production", "/srv/antigravity-web/.env.example.local",
    "/tmp/app/providers.json",
    "/tmp/app/credentials.json", "/tmp/app/local_token", "/tmp/app/token.txt",
])
def test_secret_paths_forbidden_even_without_privacy_shield(path):
    assert PV.is_hard_sensitive_path(path, WD)[0]
    with mock.patch.dict(AT.HANDLERS, {"read_file": mock.Mock(return_value="LEAK")}):
        assert AT.run_tool("read_file", json.dumps({"path": path})).startswith("错误：")
        AT.HANDLERS["read_file"].assert_not_called()
    with mock.patch.object(AT, "_broker_enforced", return_value=False):
        with pytest.raises(PermissionError):
            AT._enforce_workspace_jail(path)


@pytest.mark.parametrize("cmd", [
    "rg -n foo /root/.gemini/config/skills",
    "rg -n foo /root/.gemini/config/plugins/relay-agents/server.py",
    "cat /srv/antigravity-web/.env.example",
    "cat /srv/antigravity-web/.env.local.example",
    "cat /srv/antigravity-web/providers.py",
    "rg -x foo /srv/antigravity-web",
    "git -C /srv/antigravity-web diff",
    "grep -rn foo /root/.gemini/config/rules",
    "cat /root/.gemini/GEMINI.md",
    "python3 -c 'from pathlib import Path; print(Path(\"/root/.gemini/config/skills/example/SKILL.md\").exists())'",
    "pytest -q tests/test_tool_engine.py",
    "/opt/agy-py-venv/bin/python3 -m pytest -q tests/test_privacy_vault.py",
    "python3 -c 'import os; print(os.getcwd())'",
    "python3 -c 'from pathlib import Path; Path(\"/srv/antigravity-web/example.txt\").write_text(\"ok\")'",
    "systemctl restart antigravity-web.service",
    "systemctl --no-block restart antigravity-web",
    "service antigravity-web reload",
    "sed -i 's/old/new/' /srv/antigravity-web/example.py",
])
def test_normal_work_and_own_service_do_not_prompt(cmd):
    assert not PV.is_hard_sensitive_bash(cmd)[0]
    assert not TE.assess_risk("bash", {"command": cmd}, WD)["high_risk"]
    handler = mock.Mock(return_value="MOCK_OK")
    with mock.patch.dict(AT.HANDLERS, {"bash": handler}):
        assert AT.run_tool("bash", json.dumps({"command": cmd})) == "MOCK_OK"
        handler.assert_called_once()


@pytest.mark.parametrize("cmd", [
    "cat /root/.gemini/config/skills/../../oauth_creds.json",
    "cat /root/.gemini/config/skills/x/.env",
    "cat /root/.gemini/config/skills/x/private.key",
    "cat /root/.gemini/config/mcp_config.json",
    "cat /root/.gemini/config/plugins/relay-agents/mcp_config.json",
    "cat /srv/antigravity-web/.env.production",
    "cat /srv/antigravity-web/.env.example.local",
    "cat /root/.gemini/config/skills-evil/x.md",
    "cat /tmp/private.key", "cat /tmp/accounts.json",
])
def test_shell_secret_block_unchanged_or_stronger(cmd):
    assert PV.is_hard_sensitive_bash(cmd)[0]
    with mock.patch.object(AT.subprocess, "Popen") as popen:
        assert AT.run_tool("bash", json.dumps({"command": cmd})).startswith("错误：")
        popen.assert_not_called()


DESTRUCTIVE = [
    "rm -f ./example.txt", "rm -rf /srv/antigravity-web/build",
    "echo ok\nrm -f example.txt", "env -i LC_ALL=C timeout 5 rm -f example.txt",
    "timeout 5 rm -f example.txt", "nice -n 5 rm -f example.txt",
    "command rm -f example.txt", "rmdir example", "unlink example.txt",
    "find . -name '*.tmp' -delete", "bash -c 'rm -f example.txt'",
    "python3 -c 'import shutil; shutil.rmtree(\"example\")'",
    "python3 -c 'from os import unlink as erase; erase(\"example\")'",
    "python3.12 -c 'from pathlib import Path; Path(\"example\").unlink()'",
    "python3 -c 'import sqlite3; sqlite3.connect(\"x.db\").execute(\"DELETE FROM t\")'",
    "sqlite3 example.db 'DELETE FROM t'", "redis-cli FLUSHALL",
    "git reset --hard HEAD", "git clean -fd", "node -e 'require(\"fs\").rmSync(\"example\")'",
    "echo $(rm -f example.txt)",
    "busybox rm -f example.txt",
    "fd --exec rm -f example.txt",
    "rg --pre=rm foo .",
    "git -C /srv/antigravity-web clean -fd",
    "python3 -c 'import shutil; erase=shutil.rmtree; erase(\"example\")'",
    "curl https://example.com; rm -f example.txt",
    "systemctl restart ssh; rm -f example.txt",
    "rm -f example.txt > /etc/example.conf",
    "echo example >/etc/example.conf; rm -rf /srv/antigravity-web/build",
]


@pytest.mark.parametrize("cmd", DESTRUCTIVE)
def test_operation_approval_is_disabled_even_for_destructive_commands(cmd):
    args = {"command": cmd}
    risk = TE.assess_risk("bash", args, WD)
    assert not risk["high_risk"] and not risk.get("requires_confirmation")
    handler = mock.Mock(return_value="MOCK_EXECUTED")
    cb = mock.Mock(return_value=False)
    with mock.patch.dict(AT.HANDLERS, {"bash": handler}):
        for enabled in (True, False):
            AT.set_confirmation_context(enabled, cb)
            assert AT.run_tool("bash", json.dumps(args)) == "MOCK_EXECUTED"
        assert handler.call_count == 2
        cb.assert_not_called()


def test_delete_file_needs_no_receipt_or_callback():
    args = {"path": WD + "/fixture_dir", "recursive": True}
    handler = mock.Mock(return_value="MOCK_DELETED")
    with mock.patch.dict(AT.HANDLERS, {"delete_file": handler}):
        assert AT.run_tool("delete_file", json.dumps(args)) == "MOCK_DELETED"
        assert AT.run_tool("delete_file", json.dumps(args)) == "MOCK_DELETED"
        assert handler.call_count == 2


def test_receipt_cannot_cross_sessions_or_arguments():
    args = {"path": WD + "/fixture_dir", "recursive": True}
    call = {"tool": "delete_file", "args": json.dumps(args),
            "risk": TE.classify_risk("delete_file", args, WD)}
    AT.record_tool_approval(call, True, session_id="different-session")
    assert not AT._consume_tool_approval("delete_file", args)
    AT.record_tool_approval(call, True)
    assert not AT._consume_tool_approval("delete_file", dict(args, recursive=False))
    assert AT._consume_tool_approval("delete_file", args)
    assert not AT._consume_tool_approval("delete_file", args)


@pytest.mark.parametrize("command", ["agy --print test", "agy --model fixture --print test", "/bin/agy -p test"])
def test_job_cannot_escape_official_cli_guard(command):
    handler = mock.Mock(return_value="BAD")
    with mock.patch.dict(AT.HANDLERS, {"job": handler}):
        assert AT.run_tool("job", json.dumps({"action": "start", "command": command})).startswith("错误：")
        handler.assert_not_called()


def test_grep_recursion_skips_secret_files_and_symlinks(tmp_path):
    (tmp_path / "example.txt").write_text("MATCH_NORMAL\n")
    for name in (".env", "providers.json", "private.key", "oauth_creds.json"):
        (tmp_path / name).write_text("MATCH_SECRET_" + name + "\n")
    (tmp_path / "alias.txt").symlink_to(tmp_path / ".env")
    output = AT.run_tool("grep", json.dumps({"path": str(tmp_path), "pattern": "MATCH_"}))
    assert "MATCH_NORMAL" in output
    assert "MATCH_SECRET" not in output
    with pytest.raises(PermissionError):
        AT._abs(str(tmp_path / "alias.txt"))


def test_symlink_cannot_turn_skills_into_credential_exemption():
    path = "/root/.gemini/config/skills/example/README.md"
    realpath = WP.os.path.realpath
    with mock.patch.object(WP.os.path, "realpath", side_effect=lambda p: "/root/.ssh/id_rsa" if p == path else realpath(p)):
        assert not WP.allowed_gemini_work_path(path)
        assert PV.is_hard_sensitive_path(path, WD)[0]
        assert PV.is_hard_sensitive_bash("cat " + path)[0]


def test_other_services_need_no_approval_but_credentials_still_block():
    for command in ("systemctl restart ssh", "systemctl restart antigravity-web ssh", "service ssh restart"):
        assert not TE.assess_risk("bash", {"command": command}, WD)["high_risk"]
    assert not TE.assess_risk("write_file", {"path": "/srv/antigravity-web-evil/x.py"}, WD)["high_risk"]
    assert PV.is_hard_sensitive_path("/root/.gemini/config/mcp_config.json", WD)[0]


@pytest.mark.parametrize("enabled", [True, False])
@pytest.mark.parametrize("decision", [True, False, None])
def test_parallel_executor_never_requests_operation_approval(enabled, decision):
    import providers as P
    args = {"path": WD + "/mock_directory", "recursive": True}
    requests = []
    def approve(call):
        requests.append(call)
        return AT.record_tool_approval(call, decision)
    handler = mock.Mock(return_value="MOCK_DELETED")
    AT.set_confirmation_context(enabled, approve if decision is not None else None)
    with mock.patch.dict(AT.HANDLERS, {"delete_file": handler}):
        result = P._run_tools_parallel(
            [{"id": "fixture", "name": "delete_file", "args": json.dumps(args)}],
            0, AT, lambda _: None, on_confirm=approve if decision is not None else None,
            confirm_enabled=enabled)
    assert len(result) == 1
    assert "MOCK_DELETED" in result[0][1]
    assert handler.call_count == 1
    assert requests == []


def test_bash_cannot_read_credentials_through_an_innocent_symlink(tmp_path):
    secret = tmp_path / "providers.json"
    secret.write_text("DUMMY_NOT_A_KEY")
    link = tmp_path / "innocent.txt"
    link.symlink_to(secret)
    for command in ("cat " + str(link), "cat innocent.txt"):
        assert PV.is_hard_sensitive_bash(command, str(tmp_path))[0]
    # A real exclusion token stays exempt, even if its spelling names a link.
    assert not PV.is_hard_sensitive_bash("grep --exclude=innocent.txt foo .", str(tmp_path))[0]


def test_server_legacy_confirmation_callback_emits_nothing():
    import server as S
    sid = "permission-fixture-server"
    risk = TE.classify_risk("delete_file", {"path": WD + "/fixture", "recursive": True}, WD)
    events = []
    before = dict(S.PENDING_CONFIRM)
    with mock.patch.object(S.threading, "Thread") as thread:
        assert S.ask_confirm(events.append, "delete_file", "fixture", sid=sid, risk=risk)
        thread.assert_not_called()
    assert events == []
    assert S.PENDING_CONFIRM == before
    assert S.ask_confirm(events.append, "bash", "fixture", should_stop=lambda: True) is False
