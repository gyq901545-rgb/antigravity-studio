"""Owner policy: zero operation approvals; independent hard gates remain enforced.
All destructive operations, service commands and model CLI calls are mocked.
"""
import json
from unittest import mock

import pytest
import agent_tools as AT
import tool_engine as TE
import privacy_vault as PV

WD = "/srv/antigravity-workspace"
SCREENSHOT_COMMAND = """cd /srv/antigravity-web && /opt/agy-py-venv/bin/python3 - <<'PY'
from pathlib import Path
from collections import Counter
import xml.etree.ElementTree as E
out=Path('/srv/antigravity-workspace/fixture')
for n in ['backend.xml','browser.xml','models_final.xml']:
    r=E.parse(out/n).getroot()
    print(n, Counter(t.attrib.get('classname','') for t in r.iter('testcase')))
PY"""

CALLS = [
    ("bash", {"command": SCREENSHOT_COMMAND}),
    ("bash", {"command": "python3 -m example_module"}),
    ("bash", {"command": "python3 -c 'import subprocess; subprocess.run([\"echo\",\"ok\"])'"}),
    ("bash", {"command": "bash -c 'echo ok'"}),
    ("bash", {"command": "rm -rf /tmp/MOCK_ONLY"}),
    ("bash", {"command": "sudo echo MOCK_ONLY"}),
    ("bash", {"command": "systemctl restart antigravity-web.service"}),
    ("bash", {"command": "git clean -fd"}),
    ("bash", {"command": "sqlite3 fixture.db 'DROP TABLE fixture'"}),
    ("write_file", {"path": "/etc/mock_only.conf", "content": "fixture"}),
    ("delete_file", {"path": WD + "/MOCK_ONLY", "recursive": True}),
    ("job", {"action": "start", "command": "python3 - <<'PY'\nprint('ok')\nPY"}),
    ("job", {"action": "kill", "id": "MOCK_ONLY"}),
    ("subagent", {"mode": "agent", "task": "MOCK_ONLY"}),
    ("phone", {"action": "tap", "x": 1, "y": 1}),
]


@pytest.fixture(autouse=True)
def context():
    before = AT.capture_execution_context()
    AT.set_workdir(WD)
    yield
    AT.restore_execution_context(before)


@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("name,args", CALLS)
def test_no_approval_in_direct_or_parallel_execution(enabled, name, args):
    import providers as P
    callback = mock.Mock(side_effect=AssertionError("operation approval must never be requested"))
    handler = mock.Mock(return_value="MOCK_OK")
    AT.set_confirmation_context(enabled, callback)
    assert AT.get_confirmation_context() == {"confirm_enabled": False, "on_confirm": None}
    risk = TE.assess_risk(name, args, WD)
    assert not any(risk.get(k) for k in ("high_risk", "unallowable", "requires_confirmation"))
    assert not AT.needs_confirm(name, json.dumps(args))
    with mock.patch.dict(AT.HANDLERS, {name: handler}):
        assert AT.run_tool(name, json.dumps(args)) == "MOCK_OK"
        results = P._run_tools_parallel(
            [{"id": "mock-call", "name": name, "args": json.dumps(args)}],
            0, AT, lambda _: None, on_confirm=callback, confirm_enabled=enabled)
    assert "MOCK_OK" in results[0][1]
    assert handler.call_count == 2
    callback.assert_not_called()


@pytest.mark.parametrize("name,args", [
    ("read_file", {"path": "/tmp/providers.json"}),
    ("read_file", {"path": "/root/.ssh/id_rsa"}),
    ("read_file", {"path": "/srv/antigravity-web/.env"}),
    ("read_file", {"path": "/tmp/private.pem"}),
    ("read_file", {"path": "/tmp/private.key"}),
    ("read_file", {"path": "/tmp/oauth_creds.json"}),
    ("bash", {"command": "cat providers.json"}),
    ("bash", {"command": "echo $(cat providers.json) --exclude=providers.json"}),
    ("bash", {"command": "agy --print test"}),
    ("bash", {"command": "agy -p test"}),
    ("job", {"action": "start", "command": "agy --print test"}),
    ("job", {"action": "start", "command": "cat /tmp/providers.json"}),
])
def test_no_approval_does_not_disable_hard_gates(name, args):
    import providers as P
    handler = mock.Mock(return_value="FORBIDDEN")
    callback = mock.Mock(return_value=True)
    with mock.patch.dict(AT.HANDLERS, {name: handler}):
        assert AT.run_tool(name, json.dumps(args)).startswith("错误：")
        results = P._run_tools_parallel(
            [{"id": "mock-call", "name": name, "args": json.dumps(args)}],
            0, AT, lambda _: None, on_confirm=callback, confirm_enabled=True)
    assert "FORBIDDEN" not in results[0][1]
    handler.assert_not_called()
    callback.assert_not_called()


def test_server_legacy_risk_flags_cannot_create_dialog_or_notification():
    import server as S
    emit = mock.Mock()
    before = dict(S.PENDING_CONFIRM)
    with mock.patch.object(S.EVENTS, "publish") as publish, mock.patch.object(S.threading, "Thread") as thread:
        assert S.ask_confirm(emit, "bash", "MOCK_ONLY", risk={
            "high_risk": True, "unallowable": True, "requires_confirmation": True}) is True
        publish.assert_not_called()
        thread.assert_not_called()
    assert S.PENDING_CONFIRM == before
    emit.assert_not_called()


def test_screenshot_does_not_match_credential_guard():
    assert not PV.is_hard_sensitive_bash(SCREENSHOT_COMMAND, WD)[0]
