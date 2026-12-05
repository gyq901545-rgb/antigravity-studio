"""Default pytest sandbox: established BEFORE test-module imports.
Never use production state, Google credentials or the real official CLI.
Run from repo with python -m pytest; unittest users must set equivalent env explicitly.
"""
import atexit
import os
from pathlib import Path
import tempfile

if os.environ.get("PYTEST_XDIST_WORKER"):
    raise SystemExit(
        "Anti-OOM guard: parallel pytest (-n / pytest-xdist) is forbidden on this host "
        "(3.8G RAM / MemoryMax=1800M). Run pytest strictly serially."
    )

_ROOT = tempfile.TemporaryDirectory(prefix="agy-pytest-sandbox-")
atexit.register(_ROOT.cleanup)
base = Path(_ROOT.name)
for name in ("home", "state", "workspace", "config"):
    (base / name).mkdir()
# Override even inherited systemd/prod values; tests may create nested sandboxes.
os.environ.update(HOME=str(base / "home"), AGY_STATE_DIR=str(base / "state"),
                  STATE_DIRECTORY=str(base / "state"), AGY_WORKDIR=str(base / "workspace"),
                  XDG_CONFIG_HOME=str(base / "config"),
                  AGY_BIN=str(base / "disabled-official-cli"),
                  AGY_MEMORY_JSONL=str(base / "state" / "memory.jsonl"))
for key in tuple(os.environ):
    if key.lower() in ("http_proxy", "https_proxy", "all_proxy"):
        os.environ.pop(key, None)


import socket
import sys
import pytest

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from _frontend_helpers import (  # noqa: E402, F401
    inline_studio_bundle_for_file_uri,
    inject_edition_boot_hook,
    load_edition_combined_view,
    load_edition_html,
    load_edition_runtime_view,
    load_edition_script_bundle,
    load_studio_manifest,
    resolve_chrome_executable,
    studio_bundle_path,
    studio_bundle_text,
    studio_bundle_url,
    studio_entry_source,
)


def pytest_configure(config):
    num = getattr(config.option, "numprocesses", None)
    if num not in (None, 0, "0"):
        raise pytest.UsageError(
            "Anti-OOM guard: pytest -n / xdist is forbidden on this host (3.8G RAM / MemoryMax=1800M). "
            "Run pytest strictly serially."
        )


@pytest.fixture(autouse=True)
def isolated_test_network(monkeypatch):
    original = socket.socket.connect
    def connect(sock, address):
        if isinstance(address, tuple):
            host, port = address[:2]
            if host not in ("127.0.0.1", "::1", "localhost") or port in (4099, 10808, 10809, 10810, 8046, 18610):
                raise OSError("pytest sandbox blocks external/production connections")
        return original(sock, address)
    monkeypatch.setattr(socket.socket, "connect", connect)
