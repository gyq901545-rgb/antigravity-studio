"""Phase 3b verification suite:
- 4 extracted routes/*.py + routes/__init__.py: zero reverse `import server`, zero import-time side effects,
  auto-discovered by `_WATCH_SRV_FILES`, thin server.py convergence
- `/api/runtime` exposes redacted read-only `colab` status without secret leaks
- Phase 5 Data Contract #1: expanded `DEFAULT_SETTINGS` whitelist, thread-safe read-merge-write lock,
  incremental patch vs Classic full-payload compatibility, concurrent multi-device merge
- Phase 5 Data Contract #2: `canonicalPath: "/uploads/..."` on single & chunked upload + `normalize_upload_path`
- Phase 5 Data Contract #3: per-tool receipts (`tool_call_id`, `duration_ms`, `exit_code`, full output ref +
  `/api/tool-output` endpoint, bounded `edit_file`/`write_file` unified diff with truncation flag)
- Phase 5 Data Contract #4: `/api/server/reload` unified admission gate + `scheduler.py` pause/inflight drain +
  `AppServices.close()` before exit + timeout/cancel recovery restoring chat admission & scheduler.
"""
import ast
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

EXPECTED_ROUTE_FILES = (
    "routes/__init__.py",
    "routes/pages_static.py",
    "routes/chat_stream.py",
    "routes/workbench.py",
    "routes/admin_quota.py",
)


def _make_fake_handler(path="/", *, body=None, raw_bytes=None, headers=None, prefix=""):
    hdrs = {k.lower(): v for k, v in (headers or {}).items()}
    if raw_bytes is None and body is not None:
        raw_bytes = json.dumps(body, ensure_ascii=False).encode("utf-8")
        hdrs.setdefault("content-type", "application/json")
    raw_bytes = raw_bytes or b""
    if "content-length" not in hdrs and raw_bytes:
        hdrs["content-length"] = str(len(raw_bytes))

    class _Headers:
        def get(self, k, default=None):
            return hdrs.get(k.lower(), default)

    resp_box = []
    h = SimpleNamespace(
        path=path,
        command="POST",
        headers=_Headers(),
        rfile=io.BytesIO(raw_bytes),
        wfile=io.BytesIO(),
        close_connection=False,
        _prefix=lambda: prefix,
        _auth=lambda **kw: True,
        _drain_body=lambda: None,
        _body=lambda: (json.loads(raw_bytes.decode("utf-8")) if raw_bytes else {}),
        _json=lambda code, obj: (resp_box.append((code, obj)) or (code, obj)),
        _send=lambda code, data, ctype="application/octet-stream", extra=None: (
            resp_box.append((code, data, ctype, extra)) or (code, data)
        ),
        _auth_cookie_header=lambda p="": ("Set-Cookie", "agy_auth=test; Path=/"),
        _responses=resp_box,
    )
    return h


# ---------------------------------------------------------------------------
# 1. Architecture: unidirectional imports, zero side effects, watch coverage
# ---------------------------------------------------------------------------

def test_routes_exist_and_zero_reverse_import_server():
    for rel in EXPECTED_ROUTE_FILES:
        fp = ROOT / rel
        assert fp.is_file(), f"Missing route module: {rel}"
        tree = ast.parse(fp.read_text(encoding="utf-8"), filename=str(fp))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name != "server" and not alias.name.startswith("server."), (
                        f"Reverse import server in {rel}:{node.lineno}"
                    )
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                assert mod != "server" and not mod.startswith("server."), (
                    f"Reverse from-import server in {rel}:{node.lineno}"
                )
            elif isinstance(node, ast.Call):
                fn = node.func
                fname = fn.id if isinstance(fn, ast.Name) else fn.attr if isinstance(fn, ast.Attribute) else ""
                if fname in ("__import__", "import_module") and node.args:
                    arg0 = node.args[0]
                    if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str):
                        assert arg0.value != "server" and not arg0.value.startswith("server."), (
                            f"Dynamic reverse import server in {rel}:{node.lineno}"
                        )


def test_routes_zero_import_time_side_effects_in_fresh_subprocess(tmp_path):
    state_dir = tmp_path / "never_created"
    probe = r"""
import os, sqlite3, subprocess, sys, threading
sys.path.insert(0, os.environ["AGWEB_ROOT"])

def block(name):
    def _fn(*a, **k):
        raise AssertionError(f"Import-time side effect: {name}({a[:2]!r})")
    return _fn

subprocess.Popen = block("subprocess.Popen")
subprocess.run = block("subprocess.run")
os.makedirs = block("os.makedirs")
threading.Thread.start = block("threading.Thread.start")
sqlite3.connect = block("sqlite3.connect")

before_threads = threading.active_count()
import bootstrap
import routes
from routes import pages_static, chat_stream, workbench, admin_quota

assert threading.active_count() == before_threads
assert "server" not in sys.modules
assert not os.path.exists(os.environ["AGY_STATE_DIR"])
print("ROUTES_ZERO_SIDE_EFFECTS_OK")
"""
    env = dict(os.environ)
    env.update({
        "AGWEB_ROOT": str(ROOT),
        "AGY_STATE_DIR": str(state_dir),
        "STATE_DIRECTORY": str(state_dir),
        "AGY_WORKDIR": str(tmp_path),
    })
    res = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, env=env, timeout=30)
    assert res.returncode == 0, f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
    assert "ROUTES_ZERO_SIDE_EFFECTS_OK" in res.stdout


def test_watch_srv_files_covers_routes_and_server_is_thin():
    import server as S
    watched = set(S._WATCH_SRV_FILES)
    for rel in EXPECTED_ROUTE_FILES:
        assert rel in watched, f"{rel} not covered by _WATCH_SRV_FILES"
    srv_lines = len((ROOT / "server.py").read_text(encoding="utf-8").splitlines())
    assert srv_lines <= 1600, f"server.py should converge to thin shell <=1600 lines, got {srv_lines}"


# ---------------------------------------------------------------------------
# 2. /api/runtime includes strictly redacted read-only colab status
# ---------------------------------------------------------------------------

def test_api_runtime_exposes_redacted_colab_status(tmp_path):
    import bootstrap
    from routes import RouteContext, admin_quota

    colab_file = tmp_path / "colab_sessions.json"
    colab_file.write_text(json.dumps({
        "gpu-run": {
            "name": "gpu-run",
            "accelerator": "L4",
            "variant": "GPU",
            "machine_shape": "STANDARD",
            "running": True,
            "last_execution": "2026-12-04T10:20:00Z",
            "token": "ya29.TOP_SECRET_COLAB_TOKEN",
            "url": "https://colab-secret.googleusercontent.com/runtime",
            "endpoint": "https://internal-endpoint.local:9000",
            "email": "hidden@gmail.com",
        }
    }), encoding="utf-8")

    cfg = bootstrap.AppConfig(
        state_dir=str(tmp_path / "state"),
        workdir=str(tmp_path),
        start_acp=False,
        start_observers=False,
        colab_default_sessions_path=str(colab_file),
        colab_pool_root=str(tmp_path / "empty_pool"),
    )
    app = bootstrap.build_application(cfg, bind_globals=False)
    ctx = RouteContext(app)
    h = _make_fake_handler("/api/runtime")
    code, payload = admin_quota.handle_get(h, ctx, "/api/runtime")
    assert code == 200
    assert "runtime" in payload
    assert payload["workdir"] == str(tmp_path)
    assert "colab" in payload and isinstance(payload["colab"], dict)
    colab = payload["colab"]
    assert colab["activeCount"] == 1
    assert colab["localRecordedCount"] == 1
    assert colab["sessions"][0]["name"] == "gpu-run"
    assert colab["sessions"][0]["accelerator"] == "L4"
    assert colab["cloudCalibration"]["calibrated"] is False

    serialized = json.dumps(payload, ensure_ascii=False)
    for secret in ("ya29.", "TOP_SECRET_COLAB_TOKEN", "googleusercontent.com", "internal-endpoint", "hidden@gmail.com", '"token":', '"endpoint":'):
        assert secret not in serialized, f"Leaked secret {secret!r} via /api/runtime!"


# ---------------------------------------------------------------------------
# 3. Contract #1: Settings whitelist, concurrent merge, patch & Classic compat
# ---------------------------------------------------------------------------

def test_settings_phase5_whitelist_and_concurrent_patch_merge(tmp_path):
    import bootstrap
    from routes import DEFAULT_SETTINGS, RouteContext, admin_quota

    state_dir = tmp_path / "state"
    state_dir.mkdir()
    cfg = bootstrap.AppConfig(
        state_dir=str(state_dir),
        workdir=str(tmp_path),
        start_acp=False,
        start_observers=False,
    )
    app = bootstrap.build_application(cfg, bind_globals=False)
    ctx = RouteContext(app)

    # 1. Save full Phase 5 settings payload; verify none are dropped by whitelist, junk keys are stripped,
    #    and upload URLs with proxy prefix are canonicalized.
    phase5_payload = {
        "uiEdition": "studio",
        "themeMode": "system",
        "dayTheme": "warm-paper",
        "nightTheme": "catppuccin-mocha",
        "activeTheme": "tokyo-night",
        "accentColor": "oklch(0.68 0.16 250)",
        "customThemes": [{"id": "my-palette", "name": "My Palette", "accent": "#ff8800"}],
        "aiName": "Kuro",
        "aiAvatar": "/agweb/uploads/abc12345_kuro.png?t=secret",
        "aiAvatarShape": "rounded",
        "modelAvatars": {"gpt-5": "/agweb/uploads/def67890_gpt.png"},
        "wallpaper": "/agweb/agweb/uploads/wall1111_bg.webp",
        "wallpaperOpacity": 0.22,
        "wallpaperBlur": 12,
        "mascotImage": "/proxy/uploads/m2222_chibi.png",
        "mascotEnabled": True,
        "customTags": [{"id": "math", "name": "数学", "color": "#4c9aff"}],
        "projectGroups": [{"id": "agweb", "name": "antigravity-web", "color": "#a855f7"}],
        "sessionTags": {"s1": ["math"]},
        "fontSize": 17,
        "codeFontSize": 14,
        "wideMode": True,
        "readMode": "wide",
        "readWidth": 1200,
        "highRiskConfirm": True,  # must still be forced False by operation_permissions
        "unknownJunkKey": "should-be-dropped",
    }
    h1 = _make_fake_handler("/api/settings", body={"patch": phase5_payload}, prefix="/agweb")
    code1, res1 = admin_quota.handle_post(h1, ctx, "/api/settings")
    assert code1 == 200 and res1["ok"] is True

    # Reload via GET /api/settings
    h_get = _make_fake_handler("/api/settings")
    code_g, res_g = admin_quota.handle_get(h_get, ctx, "/api/settings")
    assert code_g == 200
    saved = res_g["settings"]
    assert saved["uiEdition"] == "studio"
    assert saved["themeMode"] == "system"
    assert saved["dayTheme"] == "warm-paper"
    assert saved["nightTheme"] == "catppuccin-mocha"
    assert saved["activeTheme"] == "tokyo-night"
    assert saved["accentColor"] == "oklch(0.68 0.16 250)"
    assert saved["customThemes"][0]["id"] == "my-palette"
    assert saved["aiName"] == "Kuro"
    assert saved["aiAvatar"] == "/uploads/abc12345_kuro.png"
    assert saved["modelAvatars"]["gpt-5"] == "/uploads/def67890_gpt.png"
    assert saved["wallpaper"] == "/uploads/wall1111_bg.webp"
    assert saved["mascotImage"] == "/uploads/m2222_chibi.png"
    assert saved["mascotEnabled"] is True
    assert saved["customTags"][0]["id"] == "math"
    assert saved["projectGroups"][0]["id"] == "agweb"
    assert saved["sessionTags"] == {"s1": ["math"]}
    assert saved["wideMode"] is True
    assert saved["readMode"] == "wide"
    assert saved["fontSize"] == 17
    assert saved["highRiskConfirm"] is False
    assert "unknownJunkKey" not in saved
    assert set(saved.keys()) >= set(DEFAULT_SETTINGS.keys())

    # 2. Concurrent multi-device incremental patches (PC + iPad) must NOT clobber each other
    barrier = threading.Barrier(2)
    errors = []

    def device_pc():
        try:
            barrier.wait(timeout=3)
            for i in range(10):
                h = _make_fake_handler("/api/settings", body={
                    "patch": {"fontSize": 18, "sessionTags": {f"pc-{i}": ["agweb"]}}
                })
                admin_quota.handle_post(h, ctx, "/api/settings")
        except Exception as e:
            errors.append(e)

    def device_ipad():
        try:
            barrier.wait(timeout=3)
            for i in range(10):
                h = _make_fake_handler("/api/settings", body={
                    "patch": {"readMode": "focus", "sessionTags": {f"ipad-{i}": ["math"]}}
                })
                admin_quota.handle_post(h, ctx, "/api/settings")
        except Exception as e:
            errors.append(e)

    t1 = threading.Thread(target=device_pc)
    t2 = threading.Thread(target=device_ipad)
    t1.start(); t2.start()
    t1.join(5); t2.join(5)
    assert not errors
    final_s = ctx.load_settings()
    assert final_s["fontSize"] == 18
    assert final_s["readMode"] == "focus"
    for i in range(10):
        assert final_s["sessionTags"][f"pc-{i}"] == ["agweb"]
        assert final_s["sessionTags"][f"ipad-{i}"] == ["math"]
    assert final_s["sessionTags"]["s1"] == ["math"]

    # Deleting a session tag entry via None in patch
    h_del = _make_fake_handler("/api/settings", body={"patch": {"sessionTags": {"s1": None}}})
    admin_quota.handle_post(h_del, ctx, "/api/settings")
    assert "s1" not in ctx.load_settings()["sessionTags"]

    # 3. Legacy Classic full-object {"settings": {...}} submission remains 100% compatible
    h_classic = _make_fake_handler("/api/settings", body={
        "settings": {"theme": "nord", "accent": "#88c0d0", "fontSize": 16, "userName": "ClassicUser"}
    })
    code_c, res_c = admin_quota.handle_post(h_classic, ctx, "/api/settings")
    assert code_c == 200
    assert res_c["settings"]["theme"] == "nord"
    assert res_c["settings"]["userName"] == "ClassicUser"
    # Existing Phase 5 fields not touched by Classic are preserved
    assert res_c["settings"]["aiAvatar"] == "/uploads/abc12345_kuro.png"


# ---------------------------------------------------------------------------
# 4. Contract #2: Upload canonicalPath & double-prefix prevention
# ---------------------------------------------------------------------------

def test_upload_canonical_path_single_and_chunked_and_normalizer(tmp_path):
    import bootstrap
    from routes import RouteContext, normalize_upload_path, pages_static

    assert normalize_upload_path("/uploads/a_b.png") == "/uploads/a_b.png"
    assert normalize_upload_path("/agweb/uploads/a_b.png", prefix="/agweb") == "/uploads/a_b.png"
    assert normalize_upload_path("/agweb/agweb/uploads/a_b.png?t=ag-123", prefix="/agweb") == "/uploads/a_b.png"
    assert normalize_upload_path("https://vps.example/agweb/uploads/a_b.png?t=1") == "/uploads/a_b.png"
    assert normalize_upload_path("/uploads/../etc/passwd") == ""
    assert normalize_upload_path("data:image/png;base64,AAAA") == "data:image/png;base64,AAAA"
    assert normalize_upload_path("") == ""

    cfg = bootstrap.AppConfig(
        state_dir=str(tmp_path / "state"),
        workdir=str(tmp_path),
        start_acp=False,
        start_observers=False,
    )
    app = bootstrap.build_application(cfg, bind_globals=False)
    ctx = RouteContext(app)

    # Single-shot upload behind reverse proxy prefix /agweb
    h_single = _make_fake_handler(
        "/api/upload",
        raw_bytes=b"PNGDATA123",
        headers={"x-filename": "avatar.png", "content-type": "application/octet-stream"},
        prefix="/agweb",
    )
    code, res = pages_static.handle_upload(h_single, ctx)
    assert code == 200
    assert res["canonicalPath"].startswith("/uploads/")
    assert not res["canonicalPath"].startswith("/agweb/")
    assert res["url"] == "/agweb" + res["canonicalPath"]
    assert os.path.isfile(res["path"])

    # Chunked upload behind reverse proxy prefix /agweb
    uid = "chunktest1234"
    h_c0 = _make_fake_handler(
        "/api/upload",
        raw_bytes=b"HELLO_",
        headers={
            "x-filename": "big.bin",
            "x-upload-id": uid,
            "x-chunk-index": "0",
            "x-chunk-total": "2",
            "x-chunk-offset": "0",
        },
        prefix="/agweb",
    )
    c0, r0 = pages_static.handle_upload(h_c0, ctx)
    assert c0 == 200 and r0["ok"] is True

    h_c1 = _make_fake_handler(
        "/api/upload",
        raw_bytes=b"WORLD",
        headers={
            "x-filename": "big.bin",
            "x-upload-id": uid,
            "x-chunk-index": "1",
            "x-chunk-total": "2",
            "x-chunk-offset": "6",
        },
        prefix="/agweb",
    )
    c1, r1 = pages_static.handle_upload(h_c1, ctx)
    assert c1 == 200
    assert r1["canonicalPath"].startswith("/uploads/")
    assert r1["url"] == "/agweb" + r1["canonicalPath"]
    assert r1["size"] == 11


# ---------------------------------------------------------------------------
# 5. Contract #3: Per-tool receipts (tool_call_id, duration_ms, exit_code,
#    full output ref + /api/tool-output, bounded edit_file/write_file diff)
# ---------------------------------------------------------------------------

def test_tool_receipts_exit_code_full_output_ref_and_bounded_diff(tmp_path, monkeypatch):
    import agent_tools as AT
    import bootstrap
    from relay import messages as RMSG, tools_runtime as RTR
    from routes import RouteContext, workbench

    monkeypatch.setattr(AT, "STATE_DIR", str(tmp_path / "state"))
    AT.set_workdir(str(tmp_path))
    try:
        events = []
        receipts = {}

        # 1) bash with non-zero exit code & > 300-char output
        tcs = [
            {"id": "tc_bash_ok", "name": "bash", "args": json.dumps({"command": "python3 -c 'print(\"X\" * 1200)'"})},
            {"id": "tc_bash_fail", "name": "bash", "args": json.dumps({"command": "echo boom; exit 7"})},
            {"id": "tc_write", "name": "write_file", "args": json.dumps({"path": "demo.py", "content": "a = 1\nb = 2\n"})},
            {"id": "tc_edit", "name": "edit_file", "args": json.dumps({"path": "demo.py", "old_text": "b = 2", "new_text": "b = 42\nc = 3"})},
        ]
        results = RTR._run_tools_parallel(
            tcs, 1, AT, events.append, None,
            confirm_enabled=False, receipts_out=receipts,
        )
        assert len(results) == 4

        # Check tc_bash_ok receipt
        r_ok = receipts["tc_bash_ok"]
        assert r_ok["tool_call_id"] == "tc_bash_ok"
        assert isinstance(r_ok["duration_ms"], int) and r_ok["duration_ms"] >= 0
        assert r_ok["exit_code"] == 0
        assert len(r_ok["result"]) <= 300  # backwards-compatible summary
        assert len(r_ok["output"]) > 1000  # breaks 200/300-char truncation!
        assert r_ok["output_ref"] and r_ok["output_url"].startswith("/api/tool-output?id=")

        # Fetch full output via /api/tool-output endpoint
        cfg = bootstrap.AppConfig(state_dir=str(tmp_path / "state"), workdir=str(tmp_path), start_acp=False, start_observers=False)
        app = bootstrap.build_application(cfg, bind_globals=False)
        ctx = RouteContext(app)
        h_out = _make_fake_handler(f"/api/tool-output?id={r_ok['output_ref']}")
        oc, op = workbench.handle_get(h_out, ctx, "/api/tool-output")
        assert oc == 200 and op["ok"] is True
        assert "X" * 1200 in op["content"]

        # Check tc_bash_fail receipt
        r_fail = receipts["tc_bash_fail"]
        assert r_fail["tool_call_id"] == "tc_bash_fail"
        assert r_fail["exit_code"] == 7
        assert isinstance(r_fail["duration_ms"], int) and r_fail["duration_ms"] >= 0

        # Check write_file diff receipt
        r_write = receipts["tc_write"]
        assert r_write["tool_call_id"] == "tc_write"
        assert r_write["exit_code"] == 0
        assert isinstance(r_write.get("diff"), dict)
        assert r_write["diff"]["created"] is True
        assert r_write["diff"]["added"] == 2
        assert r_write["diff"]["truncated"] is False
        assert "+a = 1" in r_write["diff"]["diff"]

        # Check edit_file diff receipt
        r_edit = receipts["tc_edit"]
        assert r_edit["tool_call_id"] == "tc_edit"
        assert r_edit["exit_code"] == 0
        assert isinstance(r_edit.get("diff"), dict)
        assert r_edit["diff"]["created"] is False
        assert r_edit["diff"]["removed"] == 1
        assert r_edit["diff"]["added"] == 2
        assert "-b = 2" in r_edit["diff"]["diff"]
        assert "+b = 42" in r_edit["diff"]["diff"]

        # Check trace item enrichment
        tr = RMSG._make_trace_item("edit_file", tcs[3]["args"], results[3][1], receipt=r_edit)
        assert tr["tool_call_id"] == "tc_edit"
        assert tr["duration_ms"] == r_edit["duration_ms"]
        assert tr["exit_code"] == 0
        assert tr["diff"]["added"] == 2

        # Check bounded diff truncation on huge write
        huge_content = "\n".join(f"line_{i:04d} = {'z' * 80}" for i in range(400)) + "\n"
        huge_receipts = {}
        RTR._run_tools_parallel(
            [{"id": "tc_huge", "name": "write_file", "args": json.dumps({"path": "huge.txt", "content": huge_content})}],
            2, AT, events.append, None, confirm_enabled=False, receipts_out=huge_receipts,
        )
        h_diff = huge_receipts["tc_huge"]["diff"]
        assert h_diff["truncated"] is True
        assert h_diff["shownBytes"] <= AT.DIFF_MAX_BYTES
        assert h_diff["totalBytes"] > AT.DIFF_MAX_BYTES
    finally:
        AT.set_workdir(None)


# ---------------------------------------------------------------------------
# 6. Contract #4: /api/server/reload admission gate + scheduler pause/drain
#    + AppServices.close() + timeout & cancel recovery
# ---------------------------------------------------------------------------

def test_scheduler_pause_and_inflight_tracking(tmp_path, monkeypatch):
    import scheduler as SC

    monkeypatch.setattr(SC, "STATE", str(tmp_path / "tasks.json"))
    SC.TASKS.clear()
    SC.resume_dispatch()
    try:
        tid, err = SC.add("demo", "bash", "echo hi", "20s")
        assert err == ""
        d = SC._load()
        d[tid]["next"] = 0
        SC._save(d)

        # When paused, _loop must NOT dispatch due tasks
        SC.pause_dispatch()
        assert SC.is_paused() is True
        ran = []

        class StopLoop(Exception):
            pass

        monkeypatch.setattr(SC, "_run", lambda t: ran.append(t["id"]) or "ok")
        monkeypatch.setattr(SC.time, "sleep", lambda _s: (_ for _ in ()).throw(StopLoop()))
        with pytest.raises(StopLoop):
            SC._loop()
        assert ran == []

        # When resumed, _loop dispatches and increments/decrements inflight_count around _run
        SC.resume_dispatch()
        assert SC.is_paused() is False
        seen_inflight = []

        def fake_run(t):
            seen_inflight.append(SC.inflight_count())
            return "done"

        monkeypatch.setattr(SC, "_run", fake_run)
        with pytest.raises(StopLoop):
            SC._loop()
        assert seen_inflight == [1]
        assert SC.inflight_count() == 0
    finally:
        SC.resume_dispatch()


def test_reload_drain_closes_admission_pauses_scheduler_drains_and_recovers(tmp_path, monkeypatch):
    import bootstrap
    from routes import RouteContext, admin_quota, chat_stream
    import scheduler as SC

    # Make reload fast & safe without touching systemd/start.sh or exiting pytest
    monkeypatch.setenv("INVOCATION_ID", "test-systemd-unit")

    def _build_env():
        cfg = bootstrap.AppConfig(
            state_dir=str(tmp_path / "state"),
            workdir=str(tmp_path),
            start_acp=False,
            start_observers=False,
        )
        app = bootstrap.build_application(cfg, bind_globals=False)
        closed_ev = threading.Event()
        exit_codes = []
        active_chats = []
        orig_close = app.close

        def tracked_close():
            res = orig_close()
            closed_ev.set()
            return res

        app.close = tracked_close
        isolated_overrides = {
            "rtctl": SimpleNamespace(list_running=lambda: list(active_chats)),
            "_LIVE_LOCK": threading.Lock(),
            "_LIVE_RUNS": {},
            "compress_mod": SimpleNamespace(_COMP_LOCK=threading.Lock(), _BG_INFLIGHT=set()),
        }
        ctx = RouteContext(app, overrides=isolated_overrides, exit_fn=lambda code: exit_codes.append(code))
        return app, ctx, closed_ev, exit_codes, active_chats

    # Case A: Timeout recovery — inflight scheduled task blocks past short timeout -> restores admission & scheduler
    SC.resume_dispatch()
    monkeypatch.setattr(SC, "_INFLIGHT", 1)
    try:
        app, ctx, closed_ev, exit_codes, _active_chats = _build_env()
        h_rel = _make_fake_handler("/api/server/reload", body={"timeout": 0.12})
        code, payload = admin_quota.handle_post(h_rel, ctx, "/api/server/reload")
        assert code == 202
        assert payload["queued"] is True
        assert payload["activeCount"] >= 1
        assert app.is_accepting_chats() is False
        assert SC.is_paused() is True

        # New chat prompts MUST be rejected with 503 while draining
        h_p = _make_fake_handler("/api/prompt", body={"session": "s1", "text": "hello"})
        pc, pp = chat_stream.handle_prompt(h_p, ctx)
        assert pc == 503 and pp["reloading"] is True

        h_rp = _make_fake_handler("/api/relay/prompt", body={"session": "s1", "provider": "p1", "text": "hello"})
        rpc, rpp = chat_stream.handle_relay_prompt(h_rp, ctx)
        assert rpc == 503 and rpp["reloading"] is True

        # Wait past timeout: drain must abort cleanly and restore admission + scheduler!
        deadline = time.monotonic() + 2.0
        while not app.is_accepting_chats() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert app.is_accepting_chats() is True
        assert SC.is_paused() is False
        assert not closed_ev.is_set()
        assert exit_codes == []
    finally:
        monkeypatch.setattr(SC, "_INFLIGHT", 0)
        SC.resume_dispatch()

    # Case B: Explicit cancel restores admission & scheduler immediately
    monkeypatch.setattr(SC, "_INFLIGHT", 1)
    try:
        app, ctx, closed_ev, exit_codes, _active_chats = _build_env()
        h_rel = _make_fake_handler("/api/server/reload", body={"timeout": 30.0})
        code, _ = admin_quota.handle_post(h_rel, ctx, "/api/server/reload")
        assert code == 202
        assert app.is_accepting_chats() is False
        assert SC.is_paused() is True

        h_can = _make_fake_handler("/api/server/reload", body={"cancel": True})
        cc, cp = admin_quota.handle_post(h_can, ctx, "/api/server/reload")
        assert cc == 200 and cp["cancelled"] is True
        assert cp["acceptingChats"] is True
        assert cp["schedulerPaused"] is False
        assert app.is_accepting_chats() is True
        assert SC.is_paused() is False
        time.sleep(0.1)
        assert exit_codes == []
    finally:
        monkeypatch.setattr(SC, "_INFLIGHT", 0)
        SC.resume_dispatch()

    # Case C: Successful drain (both inflight chat & scheduled task finish) calls AppServices.close() then exit_process(0)
    monkeypatch.setattr(SC, "_INFLIGHT", 1)
    try:
        app, ctx, closed_ev, exit_codes, active_chats = _build_env()
        active_chats.append({"id": "run-1", "sid": "s1"})
        h_rel = _make_fake_handler("/api/server/reload", body={"timeout": 2.0})
        code, payload = admin_quota.handle_post(h_rel, ctx, "/api/server/reload")
        assert code == 202 and payload["activeCount"] == 2
        assert SC.is_paused() is True
        # Finish the inflight chat first — still waiting on scheduled task
        active_chats.clear()
        time.sleep(0.08)
        assert not closed_ev.is_set()
        # Now finish the inflight scheduled task -> drains cleanly
        monkeypatch.setattr(SC, "_INFLIGHT", 0)
        assert closed_ev.wait(timeout=2.0), "AppServices.close() was not invoked after drain completed"
        deadline = time.monotonic() + 1.0
        while not exit_codes and time.monotonic() < deadline:
            time.sleep(0.01)
        assert exit_codes == [0]
    finally:
        monkeypatch.setattr(SC, "_INFLIGHT", 0)
        SC.resume_dispatch()
