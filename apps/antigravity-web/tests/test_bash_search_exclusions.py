"""Search exclusions must never turn into a credential or model-CLI bypass.

All shell execution is mocked, including negative cases: no real credentials,
external network or official CLI are used by this suite.
"""
import json
from unittest import mock

import pytest

import agent_tools as AT
import privacy_vault as PV


HINT = "如需避开敏感文件搜索目录，可使用内置 grep/glob/list_dir 或只查明确白名单路径。"

ALLOWED = [
    "rg -g '!providers.json' foo /srv/antigravity-web",
    "grep -rn --exclude=providers.json foo /srv/antigravity-web",
    "find /srv/antigravity-web ! -name providers.json",
    "rg --glob='!providers.json' foo /srv/antigravity-web",
    "rg --glob '!providers.json' foo /srv/antigravity-web",
    "rg --exclude providers.json foo /srv/antigravity-web",
    "rg --exclude=providers.json foo /srv/antigravity-web",
    "rg -E providers.json foo /srv/antigravity-web",
    "fd -g '!providers.json' foo /srv/antigravity-web",
    "fd --glob='!providers.json' foo /srv/antigravity-web",
    "fd -E providers.json foo /srv/antigravity-web",
    "fd --exclude=providers.json foo /srv/antigravity-web",
    "fd --exclude providers.json foo /srv/antigravity-web",
    "grep -rn --exclude providers.json foo /srv/antigravity-web",
    "grep --exclude-dir=.ssh foo /srv/antigravity-web",
    "grep --exclude-dir .gemini foo /srv/antigravity-web",
    "find /srv/antigravity-web -not -iname providers.json",
    "find /srv/antigravity-web ! -path '*/providers.json'",
    "find /srv/antigravity-web -not -ipath '*/providers.json'",
    "find /srv/antigravity-web -type f ! -name providers.json -print",
    "env LC_ALL=C timeout 5s rg -g '!providers.json' foo /srv/antigravity-web",
    "timeout -- 0.5 /usr/bin/grep -rn --exclude=providers.json foo /srv/antigravity-web",
    "env -i -- LC_ALL=C /usr/bin/rg -g '!providers.json' foo /srv/antigravity-web",
    "LC_ALL='C' rg --exclude=providers.json foo /srv/antigravity-web",
    "env 'LC_ALL=C' rg --exclude=providers.json foo /srv/antigravity-web",
    "timeout 5 env 'LC_ALL=C' rg --exclude=providers.json foo /srv/antigravity-web",
    "rg -g '!providers.json' foo /srv/antigravity-web > /tmp/search.out",
    "rg -g '!providers.json' foo /srv/antigravity-web | head -n 1",
    "rg -g '!providers.json' 'foo;bar|baz&&x' /srv/antigravity-web",
    "rg -g '!providers.json' foo /srv/antigravity-web; echo done",
    "rg -g '!providers.json' foo /srv/antigravity-web && echo done",
    "rg -g '!providers.json' foo /srv/antigravity-web || echo done",
    "rg -g '!providers.json' foo /srv/antigravity-web\necho done",
    "rg --glob='!providers.json' --exclude=.env foo /srv/antigravity-web",
    "rg -n foo /srv/antigravity-web",
    "printf '%s' hello",
    "python -m pytest tests/test_privacy_vault.py",
]

BLOCKED = [
    "cat providers.json",
    "rg -g '!providers.json' foo /root/.antigravity-web/providers.json",
    r"find /root/.antigravity-web ! -name providers.json -exec cat providers.json \;",
    "echo $(cat providers.json) --exclude=providers.json",
    "head providers.json",
    "python providers.json",
    "cat --exclude=providers.json",
    "echo --exclude=providers.json",
    "ls --exclude=providers.json",
    "python -c 'pass' '|' rg --exclude=providers.json foo .",
    "python -c 'pass' '\n' rg --exclude=providers.json foo .",
    "rg -g providers.json foo /srv/antigravity-web",
    "rg --glob=providers.json foo /srv/antigravity-web",
    "rg -g='!providers.json' foo /srv/antigravity-web",
    "fd -E=providers.json foo /srv/antigravity-web",
    "'NOT_AN_ASSIGNMENT=value' rg --exclude=providers.json foo .",
    r"NOT_AN_ASSIGNMENT\=value rg --exclude=providers.json foo .",
    "timeout 5 NOT_AN_ASSIGNMENT=value rg --exclude=providers.json foo .",
    "rg foo providers.json",
    "grep -- providers.json /srv/antigravity-web",
    "grep -- --exclude=providers.json /srv/antigravity-web",
    "rg -- -g '!providers.json' foo /srv/antigravity-web",
    "grep -e --exclude=providers.json foo /srv/antigravity-web",
    "rg -e --glob='!providers.json' foo /srv/antigravity-web",
    "rg -f --exclude=providers.json foo /srv/antigravity-web",
    "grep -f --exclude=providers.json foo /srv/antigravity-web",
    "rg --regexp=providers.json foo /srv/antigravity-web",
    "grep --exclude=providers.json providers.json /srv/antigravity-web",
    "find /srv/antigravity-web -name providers.json",
    "find providers.json ! -name harmless",
    "find /srv/antigravity-web ! ! -name providers.json",
    "find /srv/antigravity-web -name '!' -name providers.json",
    "find /srv/antigravity-web -printf '! -name providers.json'",
    "rg --exclude=providers.json foo /root/.ssh/id_rsa",
    "grep --exclude=providers.json foo /root/.gemini/config.json",
    "find /root/.ssh ! -name providers.json",
    "cat /etc/shadow --exclude=providers.json",
    "rg -g '!providers.json' foo . > providers.json",
    "rg -g '!providers.json' foo . 2>providers.json",
    "rg -g '!providers.json' foo . <providers.json",
    "rg -g > providers.json foo .",
    "rg -g > /tmp/search.out providers.json foo .",
    "grep --exclude > /tmp/search.out providers.json foo .",
    "rg -g '!providers.json' foo .; cat providers.json",
    "rg -g '!providers.json' foo . | head providers.json",
    "rg -g '!providers.json' foo . && python providers.json",
    "rg -g '!providers.json' foo . || cat providers.json",
    "rg -g '!providers.json' foo .\ncat providers.json",
    "rg -g '!providers.json' foo . # harmless\ncat providers.json",
    "rg -g '!providers.json' foo . # harmless",
    "rg -g '!providers.json' 'unterminated",
    "rg -g '!providers.json' foo . \\",
    "echo `cat providers.json` --exclude=providers.json",
    "rg --exclude=providers.json $(echo foo) /srv/antigravity-web",
    "rg --exclude=providers.json foo . & cat providers.json",
    "rg --exclude=providers.json foo . <<EOF\nproviders.json\nEOF",
    "cat pro'viders.json'",
    r"cat provi\ders.json",
    "cat providers.json; echo pytest",
    "pytest --version; cat providers.json",
    "rg --unknown --exclude=providers.json foo .",
    "/tmp/rg --exclude=providers.json foo .",
    "env -S 'rg --exclude=providers.json foo .'",
    "timeout --unknown 5 rg --exclude=providers.json foo .",
    "rg\r --exclude=providers.json foo .",
    "fd --exclude=providers.json -x cat providers.json",
    "fd --exclude=providers.json --exec=cat providers.json",
    "rg --exclude=providers.json --pre=cat foo .",
    r"find . ! -name providers.json -execdir cat harmless \;",
    r"find . ! -name providers.json -ok cat harmless \;",
]

MODEL_BLOCKED = [
    "agy --print test",
    "agy -p test",
    "agy prompt test",
    "/usr/local/bin/agy --print test",
    "env LC_ALL=C agy --print test",
    "timeout 5 agy --print test",
    "rg --exclude=providers.json foo .; agy --print test",
    "rg --exclude=providers.json foo . | agy -p test",
    "rg --exclude=providers.json foo . && agy --print test",
    "rg --exclude=providers.json foo . || agy --print test",
    "rg --exclude=providers.json foo .\nagy --print test",
    "agy --print test; echo pytest",
    "pytest --version; agy --print test",
    "'agy' '--print' test",
    r"a\gy --print test",
]


@pytest.mark.parametrize("command", ALLOWED)
def test_legal_exclusion_passes_both_guards(command):
    assert PV.is_hard_sensitive_bash(command) == (False, "")
    allowed, args, reason, tier = PV.gate_tool_call(
        "bash", json.dumps({"command": command}), strict=True)
    assert allowed, reason
    assert json.loads(args)["command"] == command
    assert tier == "T2"
    with mock.patch.object(AT, "_broker_enforced", return_value=True), \
         mock.patch.object(AT, "_run_bash_via_broker", return_value="MOCK_OK") as broker, \
         mock.patch.object(AT.subprocess, "Popen") as popen:
        assert AT.t_bash({"command": command}) == "MOCK_OK"
        broker.assert_called_once()
        popen.assert_not_called()


@pytest.mark.parametrize("command", BLOCKED)
def test_credential_attack_blocked_by_both_guards(command):
    blocked, reason = PV.is_hard_sensitive_bash(command)
    assert blocked, command
    assert reason.endswith(HINT)
    for tool in ("bash", "job"):
        allowed, _args, reason, _tier = PV.gate_tool_call(
            tool, json.dumps({"command": command}), strict=True)
        assert not allowed, command
        assert reason.endswith(HINT)
    with mock.patch.object(AT, "_run_bash_via_broker") as broker, \
         mock.patch.object(AT.subprocess, "Popen") as popen:
        result = AT.t_bash({"command": command})
        assert result.startswith("错误："), command
        assert result.endswith(HINT)
        broker.assert_not_called()
        popen.assert_not_called()


@pytest.mark.parametrize("command", MODEL_BLOCKED)
def test_official_cli_always_blocked_without_executing(command):
    with mock.patch.object(AT, "_run_bash_via_broker") as broker, \
         mock.patch.object(AT.subprocess, "Popen") as popen:
        result = AT.t_bash({"command": command})
        assert result.startswith("错误："), command
        assert result.endswith(HINT)
        broker.assert_not_called()
        popen.assert_not_called()


@pytest.mark.parametrize("command", [
    "rg -g '!providers.json' 'bad",
    "echo $(cat providers.json)",
    "echo `cat providers.json`",
    r"find . ! -name providers.json -exec echo harmless \;",
    "rg --exclude=providers.json foo . # comment",
])
def test_unsupported_syntax_returns_original_strict_match(command):
    expected = next(p.search(command) for p in PV._HARD_SENSITIVE_BASH_PATTERNS if p.search(command))
    actual = PV.bash_guard_match(command, PV._HARD_SENSITIVE_BASH_PATTERNS)
    assert actual is not None
    assert actual.string == command
    assert actual.group() == expected.group()
