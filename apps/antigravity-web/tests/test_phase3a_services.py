"""Phase 3a (Step 3.1) verification suite:
- Zero reverse `import server` across bootstrap.py and services/*.py (AST scan)
- Zero import-time side effects in fresh subprocess (no threads, subprocesses, mkdirs, or DB opens)
- AppServices explicit & idempotent start() / close() lifecycle
- _WATCH_SRV_FILES auto-coverage of bootstrap.py and services/*.py
- Interaction service req_id & generation isolation
- services/colab_status.py strict redaction whitelist, partial JSON resilience,
  multi-account colab-pool aggregation, first_seen_at tracking, honest empty/missing labeling,
  and concurrent thread safety.
"""
import ast
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

EXPECTED_SERVICE_FILES = (
    "services/__init__.py",
    "services/event_hub.py",
    "services/observers.py",
    "services/acp_slots.py",
    "services/acp_client.py",
    "services/transcript_repo.py",
    "services/session_service.py",
    "services/interaction_service.py",
    "services/workbench_service.py",
    "services/colab_status.py",
)


def _iter_modular_files():
    yield ROOT / "bootstrap.py"
    for rel in EXPECTED_SERVICE_FILES:
        yield ROOT / rel


def test_expected_modular_files_exist_and_zero_reverse_import_server():
    """AST scan: bootstrap.py and every services/*.py must exist and NEVER import server."""
    for path in _iter_modular_files():
        assert path.is_file(), f"Missing required Phase 3a module: {path}"
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name != "server" and not alias.name.startswith("server."), (
                        f"Reverse import of server found in {path}:{node.lineno}"
                    )
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                assert mod != "server" and not mod.startswith("server."), (
                    f"Reverse from-import of server found in {path}:{node.lineno}"
                )
            elif isinstance(node, ast.Call):
                fn = node.func
                fname = (
                    fn.id if isinstance(fn, ast.Name)
                    else fn.attr if isinstance(fn, ast.Attribute)
                    else ""
                )
                if fname in ("__import__", "import_module") and node.args:
                    arg0 = node.args[0]
                    if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str):
                        assert arg0.value != "server" and not arg0.value.startswith("server."), (
                            f"Dynamic reverse import of server in {path}:{node.lineno}"
                        )


def test_zero_import_time_side_effects_in_fresh_subprocess(tmp_path):
    """Importing bootstrap and all 9 services/* must spawn 0 processes, 0 threads, 0 mkdirs, 0 DB opens."""
    state_dir = tmp_path / "never_created_state"
    home_dir = tmp_path / "home"
    home_dir.mkdir()
    probe = r"""
import os, sqlite3, subprocess, sys, threading

sys.path.insert(0, os.environ["AGWEB_ROOT"])

events = []
orig_popen = subprocess.Popen
orig_run = subprocess.run
orig_makedirs = os.makedirs
orig_thread_start = threading.Thread.start
orig_sqlite_connect = sqlite3.connect

def guard(name):
    def _blocked(*args, **kwargs):
        events.append((name, repr(args[:2])))
        raise AssertionError(f"Unexpected import-time side effect: {name}({args[:2]!r})")
    return _blocked

subprocess.Popen = guard("subprocess.Popen")
subprocess.run = guard("subprocess.run")
os.makedirs = guard("os.makedirs")
threading.Thread.start = guard("threading.Thread.start")
sqlite3.connect = guard("sqlite3.connect")

before_threads = threading.active_count()

import bootstrap
from services import (
    acp_client,
    acp_slots,
    colab_status,
    event_hub,
    interaction_service,
    observers,
    session_service,
    transcript_repo,
    workbench_service,
)

# Constructing AppServices via build_application must ALSO be side-effect free.
app = bootstrap.build_application(
    bootstrap.AppConfig(
        state_dir=os.environ["AGY_STATE_DIR"],
        workdir=os.environ["AGY_WORKDIR"],
        start_acp=False,
        start_observers=False,
    ),
    bind_globals=False,
)

after_threads = threading.active_count()
assert after_threads == before_threads, f"Threads grew from {before_threads} to {after_threads}"
assert "server" not in sys.modules, "server module was unexpectedly imported!"
assert not os.path.exists(os.environ["AGY_STATE_DIR"]), "state_dir was created during import/build!"
assert not events, f"Side effects recorded: {events}"
assert not app.started
print("ZERO_SIDE_EFFECTS_OK")
"""
    env = dict(os.environ)
    env.update({
        "AGWEB_ROOT": str(ROOT),
        "HOME": str(home_dir),
        "AGY_STATE_DIR": str(state_dir),
        "STATE_DIRECTORY": str(state_dir),
        "AGY_WORKDIR": str(tmp_path),
        "AGY_BIN": str(tmp_path / "disabled-agy"),
    })
    res = subprocess.run(
        [sys.executable, "-c", probe],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    assert res.returncode == 0, f"Subprocess failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
    assert "ZERO_SIDE_EFFECTS_OK" in res.stdout


def test_app_services_explicit_idempotent_lifecycle(tmp_path):
    """AppServices build -> close-before-start -> start (idempotent) -> close (idempotent)."""
    import bootstrap

    state_dir = tmp_path / "app_state"
    cfg = bootstrap.AppConfig(
        state_dir=str(state_dir),
        workdir=str(tmp_path),
        agy_bin=str(tmp_path / "no-agy"),
        start_acp=False,
        start_observers=True,
        poll_interval=0.05,
        colab_default_sessions_path=str(tmp_path / "missing-colab.json"),
        colab_pool_root=str(tmp_path / "missing-pool"),
    )
    app = bootstrap.build_application(cfg, bind_globals=False)
    assert not app.started
    assert not app.observers.is_running()
    assert not state_dir.exists()

    # close() before start() must be safe & idempotent
    app.close()
    app.close()
    assert app.closed
    assert not app.started

    # start() creates state dirs and starts observers; second start() is idempotent
    app.start()
    assert app.started
    assert not app.closed
    assert state_dir.is_dir()
    assert app.observers.is_running()
    first_thread = app.observers._thread
    app.start()
    assert app.observers._thread is first_thread

    # EventBus pub/sub works while running
    q = app.events.subscribe("sess-1")
    app.events.publish({"ping": 1}, sid="sess-1")
    assert q.get(timeout=1.0) == {"ping": 1}
    app.events.unsubscribe(q)

    # close() stops observers cleanly and is idempotent
    app.close()
    assert not app.started
    assert app.closed
    assert not app.observers.is_running()
    app.close()
    assert not app.observers.is_running()


def test_watch_srv_files_covers_bootstrap_and_all_services():
    import server as SRV

    watched = set(SRV._WATCH_SRV_FILES)
    assert "bootstrap.py" in watched
    for rel in EXPECTED_SERVICE_FILES:
        assert rel in watched, f"{rel} missing from server._WATCH_SRV_FILES"


def test_interaction_service_req_id_and_generation_isolation():
    from services import interaction_service as IS

    sid = "sess-iso-gen-test"
    ev_old = threading.Event()
    ev_new = threading.Event()
    with IS.ASK_LOCK:
        IS.PENDING_ASK["q_gen1"] = {
            "ev": ev_old, "sid": sid, "req_id": "r1", "generation": 1,
            "decided": False, "cancelled": False,
        }
        IS.PENDING_ASK["q_gen2"] = {
            "ev": ev_new, "sid": sid, "req_id": "r2", "generation": 2,
            "decided": False, "cancelled": False,
        }
    try:
        IS.cancel_pending_asks(sid, req_id="r1", generation=1)
        assert ev_old.is_set()
        assert IS.PENDING_ASK["q_gen1"]["cancelled"] is True
        assert not ev_new.is_set()
        assert IS.PENDING_ASK["q_gen2"]["cancelled"] is False
    finally:
        with IS.ASK_LOCK:
            IS.PENDING_ASK.pop("q_gen1", None)
            IS.PENDING_ASK.pop("q_gen2", None)


def test_colab_status_strict_redaction_whitelist(tmp_path):
    """Secret fields (token, url, endpoint, cookies, email, etc.) must NEVER leak."""
    from services.colab_status import ColabStatusTracker, SESSION_PUBLIC_FIELDS

    default_file = tmp_path / "default_sessions.json"
    mock_data = {
        "train-job": {
            "name": "train-job",
            "accelerator": "A100",
            "variant": "GPU",
            "machine_shape": "HIGHMEM",
            "running": True,
            "token_expires_at": "2026-12-05T00:00:00Z",
            "last_execution": "2026-12-04T09:50:00Z",
            # Secret fields that MUST be stripped:
            "token": "ya29.SUPER_SECRET_ACCESS_TOKEN_12345",
            "proxy_token": "proxy-secret-xyz-999",
            "url": "https://colab-secret-runtime.googleusercontent.com/api?auth=xyz",
            "endpoint": "https://m-s-secret-endpoint.internal:8080",
            "runtime_proxy_info": {"token": "nested-secret", "url": "https://nested.invalid"},
            "headers": {"Authorization": "Bearer TOP_SECRET_BEARER"},
            "cookies": "SID=secret_cookie_val",
            "email": "private-user@gmail.com",
        },
        "sneaky-job": {
            "name": "sneaky-job",
            "accelerator": "https://evil-url-stuffed-in-field.example/leak",
            "variant": "Bearer ya29.STUFFED_TOKEN",
            "machine_shape": "STANDARD",
            "running": False,
            "token_expires_at": "ya29.NOT_A_TIMESTAMP_TOKEN",
            "last_execution": "https://endpoint-leak.example",
            "token": "sk-secret-key",
            "endpoint": "wss://ws-secret.example/kernel",
        },
    }
    default_file.write_text(json.dumps(mock_data), encoding="utf-8")

    tracker = ColabStatusTracker(
        default_sessions_path=str(default_file),
        pool_root=str(tmp_path / "no_pool"),
        clock=lambda: 1700000000.0,
    )
    snap = tracker.snapshot()
    raw_out = json.dumps(snap, ensure_ascii=False)

    assert snap["activeCount"] == 1
    assert snap["localRecordedCount"] == 2
    assert snap["parseErrors"] == 0
    assert snap["lastExecutionAt"] == "2026-12-04T09:50:00Z"

    # Strict whitelist key check on every returned session
    allowed = set(SESSION_PUBLIC_FIELDS)
    for item in snap["sessions"]:
        assert set(item.keys()) == allowed

    by_name = {s["name"]: s for s in snap["sessions"]}
    assert by_name["train-job"]["accelerator"] == "A100"
    assert by_name["train-job"]["variant"] == "GPU"
    assert by_name["train-job"]["machine_shape"] == "HIGHMEM"
    assert by_name["train-job"]["running"] is True
    assert by_name["train-job"]["token_expires_at"] == "2026-12-05T00:00:00Z"
    assert by_name["train-job"]["last_execution"] == "2026-12-04T09:50:00Z"
    assert by_name["train-job"]["first_seen_at"] == 1700000000.0
    assert by_name["sneaky-job"]["accelerator"] == ""
    assert by_name["sneaky-job"]["variant"] == ""
    assert by_name["sneaky-job"]["token_expires_at"] is None
    assert by_name["sneaky-job"]["last_execution"] is None

    # Zero secret substrings anywhere in serialized output
    for forbidden in (
        "ya29.",
        "SUPER_SECRET",
        "proxy-secret",
        "googleusercontent.com",
        "m-s-secret-endpoint",
        "nested-secret",
        "TOP_SECRET_BEARER",
        "secret_cookie_val",
        "private-user@gmail.com",
        "sk-secret-key",
        "ws-secret.example",
        "evil-url-stuffed",
        "endpoint-leak",
        "default_sessions.json",
    ):
        assert forbidden not in raw_out, f"Leaked forbidden string {forbidden!r} in colab status!"
    for forbidden_key in ('"token":', '"url":', '"endpoint":', '"proxy_token":', '"cookies":', '"email":'):
        assert forbidden_key not in raw_out, f"Leaked forbidden key {forbidden_key} in colab status!"


def test_colab_status_corrupt_partial_json_and_first_seen_stability(tmp_path):
    """Truncated/corrupt JSON never crashes and preserves first_seen_at across transient parse errors."""
    from services.colab_status import ColabStatusTracker

    sess_file = tmp_path / "sessions.json"
    now_box = [1000.0]
    tracker = ColabStatusTracker(
        default_sessions_path=str(sess_file),
        pool_root=str(tmp_path / "no_pool"),
        clock=lambda: now_box[0],
    )

    # First clean read records first_seen_at = 1000.0
    sess_file.write_text(json.dumps({
        "gpu-a": {"accelerator": "T4", "variant": "GPU", "running": True, "last_execution": 999}
    }), encoding="utf-8")
    snap1 = tracker.snapshot()
    assert snap1["sessions"][0]["first_seen_at"] == 1000.0

    # Subsequent clean read at t=1045 preserves first_seen_at = 1000.0
    now_box[0] = 1045.0
    snap2 = tracker.snapshot()
    assert snap2["sessions"][0]["first_seen_at"] == 1000.0

    # Transient half-written JSON at t=1060 must not crash and must not evict first_seen_at
    now_box[0] = 1060.0
    sess_file.write_text('{"gpu-a": {"accelerator": "T4", "runni', encoding="utf-8")
    snap3 = tracker.snapshot()
    assert snap3["parseErrors"] == 1
    assert snap3["sessions"] == []

    # Recovery at t=1070 keeps original first_seen_at = 1000.0
    now_box[0] = 1070.0
    sess_file.write_text(json.dumps({
        "gpu-a": {"accelerator": "T4", "variant": "GPU", "running": True, "last_execution": 1068}
    }), encoding="utf-8")
    snap4 = tracker.snapshot()
    assert snap4["parseErrors"] == 0
    assert snap4["sessions"][0]["first_seen_at"] == 1000.0

    # Clean empty file evicts disappeared session; reappearance gets fresh first_seen_at
    now_box[0] = 1200.0
    sess_file.write_text("{}", encoding="utf-8")
    assert tracker.snapshot()["sessions"] == []

    now_box[0] = 1300.0
    sess_file.write_text(json.dumps({
        "gpu-a": {"accelerator": "T4", "variant": "GPU", "running": True}
    }), encoding="utf-8")
    snap5 = tracker.snapshot()
    assert snap5["sessions"][0]["first_seen_at"] == 1300.0


def test_colab_status_multi_account_pool_aggregation_and_dedup(tmp_path):
    """Aggregates default + colab-pool accounts without double-counting main or leaking emails/paths."""
    from services.colab_status import ColabStatusTracker

    default_file = tmp_path / "default" / "sessions.json"
    default_file.parent.mkdir(parents=True)
    default_file.write_text(json.dumps({
        "main-job": {
            "accelerator": "L4", "variant": "GPU", "machine_shape": "STANDARD",
            "running": True, "last_execution": "2026-12-04T09:10:00Z",
            "token": "ya29.MAIN_SECRET",
        }
    }), encoding="utf-8")

    pool_root = tmp_path / "colab-pool"
    acct2_dir = pool_root / "pro2"
    acct3_dir = pool_root / "extra3"
    acct2_dir.mkdir(parents=True)
    acct3_dir.mkdir(parents=True)
    (pool_root / "accounts.json").write_text(json.dumps({
        "main": {"home": None, "email": "main-secret@gmail.com"},
        "pro2": {"home": str(acct2_dir), "email": "pro2-secret@gmail.com"},
    }), encoding="utf-8")
    (acct2_dir / "sessions.json").write_text(json.dumps({
        "sessions": [
            {
                "name": "eval-a100", "accelerator": "A100", "variant": "GPU",
                "machine_shape": "HIGHMEM", "running": True,
                "last_execution": "2026-12-04T09:30:00Z",
                "endpoint": "https://pro2-secret.internal",
            }
        ]
    }), encoding="utf-8")
    # Unregistered pool subdir with sessions.json is also safely discovered
    (acct3_dir / "sessions.json").write_text(json.dumps({
        "idle-t4": {"accelerator": "T4", "variant": "GPU", "running": False}
    }), encoding="utf-8")

    tracker = ColabStatusTracker(
        default_sessions_path=str(default_file),
        pool_root=str(pool_root),
        clock=lambda: 2000.0,
    )
    snap = tracker.snapshot()
    raw_out = json.dumps(snap, ensure_ascii=False)

    assert snap["localRecordedCount"] == 3
    assert snap["activeCount"] == 2
    assert snap["localFilesFound"] == 3
    assert snap["parseErrors"] == 0
    assert snap["lastExecutionAt"] == "2026-12-04T09:30:00Z"

    names_accts = {(s["name"], s["account"], s["source"]) for s in snap["sessions"]}
    assert ("main-job", "main", "default") in names_accts
    assert ("eval-a100", "pro2", "colab-pool") in names_accts
    assert ("idle-t4", "extra3", "colab-pool") in names_accts
    # No emails, tokens, endpoints, or local directory paths leaked
    for secret in ("main-secret@gmail.com", "pro2-secret@gmail.com", "ya29.MAIN_SECRET", "pro2-secret.internal", str(tmp_path)):
        assert secret not in raw_out


def test_colab_status_missing_files_honest_calibration_notice(tmp_path):
    """Missing local files must honestly state local missing != no cloud GPU."""
    from services.colab_status import ColabStatusTracker

    tracker = ColabStatusTracker(
        default_sessions_path=str(tmp_path / "does-not-exist.json"),
        pool_root=str(tmp_path / "no-pool-dir"),
        clock=lambda: 3000.0,
    )
    snap = tracker.snapshot()
    assert snap["sessions"] == []
    assert snap["activeCount"] == 0
    assert snap["localRecordedCount"] == 0
    assert snap["localFilesFound"] == 0
    assert snap["parseErrors"] == 0
    cal = snap["cloudCalibration"]
    assert cal["calibrated"] is False
    assert cal["status"] == "local_only_uncalibrated"
    assert cal["localFilesMissing"] is True
    assert "本地文件缺失不等于云端无" in cal["note"]


def test_colab_status_concurrent_thread_safety(tmp_path):
    """Concurrent readers + atomic/partial writers must never raise or leak secrets."""
    from services.colab_status import ColabStatusTracker, SESSION_PUBLIC_FIELDS

    sess_file = tmp_path / "sessions.json"
    sess_file.write_text(json.dumps({
        "worker-1": {"accelerator": "T4", "running": True, "token": "ya29.CONCURRENT_SECRET"}
    }), encoding="utf-8")
    tracker = ColabStatusTracker(
        default_sessions_path=str(sess_file),
        pool_root=str(tmp_path / "no-pool"),
    )

    errors = []
    stop_flag = threading.Event()
    allowed = set(SESSION_PUBLIC_FIELDS)

    def writer():
        payloads = [
            json.dumps({"worker-1": {"accelerator": "T4", "running": True, "token": "ya29.CONCURRENT_SECRET"}}),
            '{"worker-1": {"accelerator": "T4", "run',  # truncated write
            json.dumps({
                "worker-1": {"accelerator": "T4", "running": True, "url": "https://secret.example"},
                "worker-2": {"accelerator": "L4", "running": False, "endpoint": "https://ep.example"},
            }),
        ]
        i = 0
        while not stop_flag.is_set():
            try:
                tmp_f = sess_file.with_suffix(".tmp")
                tmp_f.write_text(payloads[i % len(payloads)], encoding="utf-8")
                os.replace(tmp_f, sess_file)
            except Exception as exc:
                errors.append(exc)
            i += 1
            time.sleep(0.002)

    def reader():
        for _ in range(25):
            try:
                snap = tracker.snapshot()
                raw = json.dumps(snap, ensure_ascii=False)
                assert "ya29." not in raw
                assert "secret.example" not in raw
                assert "ep.example" not in raw
                for s in snap["sessions"]:
                    assert set(s.keys()) == allowed
            except Exception as exc:
                errors.append(exc)

    w_th = threading.Thread(target=writer, daemon=True)
    w_th.start()
    readers = [threading.Thread(target=reader) for _ in range(8)]
    for th in readers:
        th.start()
    for th in readers:
        th.join(timeout=15)
    stop_flag.set()
    w_th.join(timeout=5)
    assert not errors, f"Concurrency errors: {errors}"
