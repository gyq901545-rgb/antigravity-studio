"""Tests for Standalone Relay Mode auto-detection and EN/ZH UI language toggle."""
import os
from pathlib import Path
import sys
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from routes.admin_quota import detect_standalone_relay


def test_detect_standalone_relay_env_override():
    with mock.patch.dict(os.environ, {"AGY_STANDALONE_RELAY": "1"}, clear=False):
        cli_ok, standalone = detect_standalone_relay(None)
        assert cli_ok is False
        assert standalone is True

    with mock.patch.dict(os.environ, {"AGY_STANDALONE_RELAY": "0"}, clear=False):
        cli_ok, standalone = detect_standalone_relay(None)
        assert cli_ok is True
        assert standalone is False


def test_detect_standalone_relay_auto_when_cli_missing():
    env = {k: v for k, v in os.environ.items() if k not in ("AGY_STANDALONE_RELAY", "AGY_BIN")}
    with mock.patch.dict(os.environ, env, clear=True):
        with mock.patch("routes.admin_quota.shutil.which", return_value=None):
            cli_ok, standalone = detect_standalone_relay({"AGY": "/nonexistent/path/agy"})
            assert cli_ok is False
            assert standalone is True


def test_i18n_module_and_header_toggle_wired():
    i18n_src = (ROOT / "frontend" / "src" / "core" / "i18n.js").read_text(encoding="utf-8")
    assert "initUiLangToggle" in i18n_src
    assert "applyStandaloneRelayMode" in i18n_src
    assert "agy_ui_lang" in i18n_src

    html_src = (ROOT / "index.html").read_text(encoding="utf-8")
    assert 'id="langTopBtn"' in html_src

    boot_src = (ROOT / "frontend" / "src" / "boot.js").read_text(encoding="utf-8")
    assert "initUiLangToggle()" in boot_src
    assert "applyStandaloneRelayMode(" in boot_src
