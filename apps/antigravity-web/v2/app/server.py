"""Antigravity Web v2 Starlette ASGI server (async shell over sync 18k-line kernel)."""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
import os
import secrets
import subprocess
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from .. import __version__
from ..config import DATA_DIR, LEDGER_DB_PATH, LEGACY_ROOT, NETWORK_MODE, UNATTENDED_POLICY, V2_ROOT
from ..engine.micro_gates import run_post_patch_gate
from ..engine.notify import load_notify_config, public_notify_view, save_notify_config, send_alert
from ..engine.timetravel import TimeTravelEngine
from ..ledger.import_r15 import import_r15_transcripts
from ..ledger.store import LedgerStore, SessionBusyError
from ..runtimes.acp import AcpRuntime
from ..runtimes.base import Runtime
from ..runtimes.relay import RelayRuntime
from .hub import EventStreamHub, TurnBroker

_AUTH_COOKIE = "agweb_v2_tok"


def load_auth_token(data_dir: Path = DATA_DIR) -> str:
    env_tok = (os.environ.get("AGWEB_TOKEN") or "").strip()
    if env_tok:
        return env_tok
    tf = data_dir / "token.txt"
    if tf.exists():
        tok = tf.read_text(encoding="utf-8").strip()
        if tok:
            return tok
    data_dir.mkdir(parents=True, exist_ok=True)
    tok = secrets.token_urlsafe(20)
    tf.write_text(tok, encoding="utf-8")
    os.chmod(tf, 0o600)
    return tok


def _current_rss_mb() -> float:
    try:
        for line in Path("/proc/self/status").read_text(encoding="utf-8").splitlines():
            if line.startswith("VmRSS:"):
                return round(int(line.split()[1]) / 1024.0, 1)
    except Exception:
        pass
    return 0.0


def create_app(
    *,
    db_path: str | Path | None = None,
    data_dir: str | Path | None = None,
    enable_acp: bool | None = None,
    custom_runtimes: dict[str, Runtime] | None = None,
) -> Starlette:
    ddir = Path(data_dir) if data_dir else DATA_DIR
    token = load_auth_token(ddir)
    store = LedgerStore(db_path or (ddir / "ledger_v2.db") if data_dir else LEDGER_DB_PATH)
    recovery_info = store.recover_on_startup()
    hub = EventStreamHub()

    acp_on = (os.environ.get("AGWEB_V2_DISABLE_ACP", "0") != "1") if enable_acp is None else enable_acp
    broker_ref: list[TurnBroker] = []

    def _approval_bridge(sid: str, tid: str, req_id: str, tname: str, rlevel: str, summary: str) -> bool:
        return broker_ref[0].wait_for_approval(sid, tid, req_id, tname, rlevel, summary)

    if custom_runtimes is not None:
        runtimes = dict(custom_runtimes)
        acp_rt = runtimes.get("acp")
        relay_rt = runtimes.get("relay")
    else:
        acp_rt = AcpRuntime(store, enabled=acp_on)
        relay_rt = RelayRuntime(store, approval_callback=_approval_bridge)
        runtimes = {"acp": acp_rt, "relay": relay_rt}

    timetravel = TimeTravelEngine(ddir / "v2_checkpoints")
    broker = TurnBroker(store, hub, runtimes, secret_key=token, timetravel=timetravel, data_dir=ddir)
    broker_ref.append(broker)

    def _is_authenticated(request: Request) -> bool:
        auth = request.headers.get("authorization") or ""
        if auth.lower().startswith("bearer "):
            if hmac.compare_digest(auth[7:].strip(), token):
                return True
        qtok = (request.query_params.get("t") or "").strip()
        if qtok and hmac.compare_digest(qtok, token):
            return True
        ctok = (request.cookies.get(_AUTH_COOKIE) or "").strip()
        if ctok and hmac.compare_digest(ctok, token):
            return True
        return False

    class SecurityMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request: Request, call_next: Any) -> Response:
            path = request.url.path
            # Static UI shell (/, /web/*, /static/*, /manifest.json) is safe to serve so the
            # browser can auto-read saved r15 `localStorage.atok` or show a clean login card.
            # Every `/api/*` data/action endpoint remains strictly authenticated (401).
            is_public = (
                path in ("/", "/healthz", "/manifest.json")
                or path.startswith("/web/")
                or path.startswith("/static/")
                or path.startswith("/api/approvals/")
            )
            authed = _is_authenticated(request)
            if not is_public and not authed:
                return JSONResponse({"error": "unauthorized"}, status_code=401)
            resp = await call_next(request)
            resp.headers["X-Content-Type-Options"] = "nosniff"
            if path == "/" or path.startswith("/web/"):
                resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
            qtok = (request.query_params.get("t") or "").strip()
            if authed and qtok and hmac.compare_digest(qtok, token):
                resp.set_cookie(_AUTH_COOKIE, token, httponly=True, samesite="lax", max_age=86400 * 30)
            return resp

    # ── Route handlers ───────────────────────────────────────────────────

    async def healthz(_request: Request) -> JSONResponse:
        return JSONResponse({
            "ok": True,
            "version": __version__,
            "rss_mb": _current_rss_mb(),
            "network_mode": NETWORK_MODE,
            "unattended_policy": UNATTENDED_POLICY,
            "recovery": recovery_info,
        })

    async def index_page(_request: Request) -> Response:
        idx = V2_ROOT / "web" / "index.html"
        if idx.exists():
            return FileResponse(idx, media_type="text/html; charset=utf-8")
        return HTMLResponse("<h1>Antigravity Web v2</h1><p>Frontend not installed yet.</p>")

    async def manifest_json(_request: Request) -> JSONResponse:
        return JSONResponse({
            "name": "Antigravity v2",
            "short_name": "AGY v2",
            "start_url": "/",
            "display": "standalone",
            "background_color": "#0b0e14",
            "theme_color": "#0b0e14",
            "icons": [
                {"src": "/static/icon-192.png", "sizes": "192x192", "type": "image/png"},
                {"src": "/static/icon-512.png", "sizes": "512x512", "type": "image/png"},
            ],
        })

    async def bootstrap(_request: Request) -> JSONResponse:
        official_models = await asyncio.to_thread(acp_rt.list_models) if hasattr(acp_rt, "list_models") else []
        providers = await asyncio.to_thread(relay_rt.list_providers) if hasattr(relay_rt, "list_providers") else []
        sessions = await asyncio.to_thread(store.list_sessions, 80)
        return JSONResponse({
            "version": __version__,
            "rss_mb": _current_rss_mb(),
            "policies": {"network": NETWORK_MODE, "unattended": UNATTENDED_POLICY},
            "notify": public_notify_view(load_notify_config(ddir)),
            "acp": acp_rt.status_view() if hasattr(acp_rt, "status_view") else {"enabled": False},
            "official_models": official_models,
            "providers": providers,
            "sessions": sessions,
            "pending_approvals": broker.list_pending_approvals(),
        })

    async def list_sessions(_request: Request) -> JSONResponse:
        return JSONResponse({"sessions": await asyncio.to_thread(store.list_sessions, 100)})

    async def create_session(request: Request) -> JSONResponse:
        body = await request.json() if await request.body() else {}
        sid = await asyncio.to_thread(
            store.ensure_session,
            body.get("id"),
            title=str(body.get("title") or ""),
            runtime=str(body.get("runtime") or "acp"),
            model=str(body.get("model") or ""),
            workspace_dir=str(body.get("workspace_dir") or "/root"),
        )
        return JSONResponse({"session": await asyncio.to_thread(store.get_session, sid)})

    async def get_messages(request: Request) -> JSONResponse:
        sid = request.path_params["sid"]
        sess = await asyncio.to_thread(store.get_session, sid)
        msgs = await asyncio.to_thread(store.get_messages, sid)
        catch = await asyncio.to_thread(store.get_catchup, sid, int((sess or {}).get("head_seq") or 0))
        return JSONResponse({
            "session": sess,
            "messages": msgs,
            "catchup_snapshot": catch["catchup_snapshot"],
            "pending_approvals": broker.list_pending_approvals(sid),
        })

    async def stream_events(request: Request) -> StreamingResponse:
        sid = request.path_params["sid"]
        raw_last = request.headers.get("last-event-id") or request.query_params.get("last_seq") or "0"
        try:
            last_seq = max(0, int(raw_last))
        except ValueError:
            last_seq = 0

        loop = asyncio.get_running_loop()
        q = hub.subscribe(sid, loop)

        async def _gen():
            try:
                # Step 1: Deterministic catchup from SQLite (> last_seq) + in-memory ActiveTurnBuffer
                catch = await asyncio.to_thread(store.get_catchup, sid, last_seq)
                for ev in catch["events"]:
                    frame = {
                        "type": "event",
                        "seq": ev["seq"],
                        "kind": ev["kind"],
                        "turn_id": ev["turn_id"],
                        "message_id": ev["message_id"],
                        "source": ev["source"],
                        "payload": ev["payload"],
                    }
                    yield f"id: {ev['seq']}\ndata: {json.dumps(frame, ensure_ascii=False)}\n\n"
                if catch["catchup_snapshot"] is not None:
                    snap_frame = {"type": "catchup_snapshot", "snapshot": catch["catchup_snapshot"]}
                    yield f"data: {json.dumps(snap_frame, ensure_ascii=False)}\n\n"

                # Step 2: Live stream + 10s heartbeat for iPad Safari / Cloudflare 100s timeout
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        frame = await asyncio.wait_for(q.get(), timeout=10.0)
                    except asyncio.TimeoutError:
                        yield ": ping\n\n"
                        continue
                    seq = frame.get("seq")
                    prefix = f"id: {seq}\n" if seq else ""
                    yield f"{prefix}data: {json.dumps(frame, ensure_ascii=False)}\n\n"
            finally:
                hub.unsubscribe(sid, loop, q)

        return StreamingResponse(
            _gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    async def start_turn(request: Request) -> JSONResponse:
        sid = request.path_params["sid"]
        body = await request.json()
        text = str(body.get("text") or "").strip()
        if not text:
            return JSONResponse({"error": "empty_text"}, status_code=400)
        try:
            res = await asyncio.to_thread(
                broker.start_turn,
                sid,
                user_text=text,
                runtime_id=str(body.get("runtime") or "acp"),
                model=str(body.get("model") or ""),
                client_msg_id=body.get("client_msg_id"),
                provider_id=str(body.get("provider_id") or ""),
                mode=str(body.get("mode") or "agent"),
                effort=str(body.get("effort") or ""),
                workspace_dir=str(body.get("workspace_dir") or "/root"),
            )
            return JSONResponse(res)
        except SessionBusyError as exc:
            return JSONResponse({"error": "session_busy", "detail": str(exc)}, status_code=409)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    async def steer_turn(request: Request) -> JSONResponse:
        sid = request.path_params["sid"]
        body = await request.json()
        text = str(body.get("text") or "").strip()
        if not text:
            return JSONResponse({"error": "empty_text"}, status_code=400)
        ok = await asyncio.to_thread(broker.steer, sid, text)
        return JSONResponse({"ok": ok})

    async def cancel_turn(request: Request) -> JSONResponse:
        sid = request.path_params["sid"]
        ok = await asyncio.to_thread(broker.cancel, sid)
        return JSONResponse({"ok": ok})

    async def respond_approval(request: Request) -> JSONResponse:
        # Strict POST-only approval gate (immune to iOS notification link GET prefetch!)
        req_id = request.path_params["req_id"]
        body = await request.json()
        approved = bool(body.get("approved", False))
        one_time_token = body.get("token")
        authed = _is_authenticated(request)
        res = broker.resolve_approval(req_id, approved=approved, one_time_token=one_time_token, authenticated=authed)
        return JSONResponse(res, status_code=200 if res.get("ok") else 400)

    async def search_fts(request: Request) -> JSONResponse:
        q = (request.query_params.get("q") or "").strip()
        if not q:
            return JSONResponse({"hits": []})
        try:
            hits = await asyncio.to_thread(store.search_messages, q, 25)
        except Exception as exc:
            return JSONResponse({"hits": [], "error": str(exc)})
        return JSONResponse({"hits": hits})

    async def context_inspector(request: Request) -> JSONResponse:
        sid = request.path_params["sid"]
        sess = await asyncio.to_thread(store.get_session, sid)
        msgs = await asyncio.to_thread(store.get_messages, sid)
        total_chars = sum(len(m.get("text_plain") or "") for m in msgs)
        by_role = {"user": 0, "assistant": 0}
        tool_calls = 0
        for m in msgs:
            by_role[m["role"]] = by_role.get(m["role"], 0) + len(m.get("text_plain") or "")
            for p in m.get("parts") or []:
                if p.get("kind") == "tool_call":
                    tool_calls += 1
        return JSONResponse({
            "session": sess,
            "message_count": len(msgs),
            "tool_call_count": tool_calls,
            "total_chars": total_chars,
            "est_tokens": total_chars // 3,
            "by_role_chars": by_role,
        })

    async def trigger_r15_import(request: Request) -> JSONResponse:
        body = await request.json() if await request.body() else {}
        limit = body.get("limit")
        res = await asyncio.to_thread(import_r15_transcripts, store, data_dir=ddir, limit=limit)
        return JSONResponse(res)

    async def list_checkpoints(request: Request) -> JSONResponse:
        sid = request.path_params["sid"]
        items = await asyncio.to_thread(timetravel.list_session_checkpoints, sid)
        return JSONResponse({"checkpoints": items})

    async def revert_hunk_api(request: Request) -> JSONResponse:
        body = await request.json()
        ws = str(body.get("workspace_dir") or "")
        patch_text = str(body.get("patch_text") or "")
        res = await asyncio.to_thread(timetravel.revert_hunk, ws, patch_text)
        return JSONResponse(res, status_code=200 if res.get("ok") else 400)

    async def revert_turn_api(request: Request) -> JSONResponse:
        sid = request.path_params["sid"]
        body = await request.json()
        turn_id = str(body.get("turn_id") or "")
        if not turn_id:
            return JSONResponse({"ok": False, "error": "missing_turn_id"}, status_code=400)
        res = await asyncio.to_thread(timetravel.revert_turn, sid, turn_id)
        return JSONResponse(res, status_code=200 if res.get("ok") else 400)

    async def run_gate_api(request: Request) -> JSONResponse:
        body = await request.json()
        path = str(body.get("path") or "")
        if not path or not Path(path).exists():
            return JSONResponse({"ok": False, "error": "file_not_found"}, status_code=400)
        after_src = Path(path).read_text(encoding="utf-8", errors="ignore")
        res = await asyncio.to_thread(
            run_post_patch_gate,
            path,
            body.get("before_src"),
            after_src,
            repo_root=body.get("repo_root"),
        )
        return JSONResponse(res)

    async def get_notify_cfg(_request: Request) -> JSONResponse:
        return JSONResponse(public_notify_view(load_notify_config(ddir)))

    async def post_notify_cfg(request: Request) -> JSONResponse:
        body = await request.json()
        res = await asyncio.to_thread(save_notify_config, body, ddir)
        return JSONResponse(res)

    async def post_notify_test(_request: Request) -> JSONResponse:
        res = await asyncio.to_thread(
            send_alert,
            title="Antigravity v2 测试推送",
            body="通道已连通（A1 隐私脱敏校验通过）",
            data_dir=ddir,
        )
        return JSONResponse(res)

    async def switch_to_r15(_request: Request) -> JSONResponse:
        """One-click web escape hatch: schedule 1s delayed rollback to untouched r15."""
        script = str(V2_ROOT / "switch_mode.sh")
        subprocess.Popen(
            ["bash", "-c", f"sleep 1 && bash '{script}' r15 >/root/.antigravity-web/switch_r15.log 2>&1"],
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return JSONResponse({"ok": True, "message": "Switching back to r15 in 1s..."})

    @contextlib.asynccontextmanager
    async def lifespan(_app: Starlette):
        try:
            yield
        finally:
            broker.shutdown()
            if hasattr(acp_rt, "shutdown"):
                acp_rt.shutdown()
            store.close()

    routes: list[Any] = [
        Route("/", index_page, methods=["GET"]),
        Route("/healthz", healthz, methods=["GET"]),
        Route("/manifest.json", manifest_json, methods=["GET"]),
        Route("/api/bootstrap", bootstrap, methods=["GET"]),
        Route("/api/sessions", list_sessions, methods=["GET"]),
        Route("/api/sessions", create_session, methods=["POST"]),
        Route("/api/sessions/{sid}/messages", get_messages, methods=["GET"]),
        Route("/api/sessions/{sid}/events", stream_events, methods=["GET"]),
        Route("/api/sessions/{sid}/turns", start_turn, methods=["POST"]),
        Route("/api/sessions/{sid}/steer", steer_turn, methods=["POST"]),
        Route("/api/sessions/{sid}/cancel", cancel_turn, methods=["POST"]),
        Route("/api/approvals/{req_id}", respond_approval, methods=["POST"]),
        Route("/api/search", search_fts, methods=["GET"]),
        Route("/api/context/{sid}", context_inspector, methods=["GET"]),
        Route("/api/import/r15", trigger_r15_import, methods=["POST"]),
        Route("/api/sessions/{sid}/checkpoints", list_checkpoints, methods=["GET"]),
        Route("/api/sessions/{sid}/revert/hunk", revert_hunk_api, methods=["POST"]),
        Route("/api/sessions/{sid}/revert/turn", revert_turn_api, methods=["POST"]),
        Route("/api/gate/check", run_gate_api, methods=["POST"]),
        Route("/api/notify/config", get_notify_cfg, methods=["GET"]),
        Route("/api/notify/config", post_notify_cfg, methods=["POST"]),
        Route("/api/notify/test", post_notify_test, methods=["POST"]),
        Route("/api/system/switch-r15", switch_to_r15, methods=["POST"]),
    ]

    web_dir = V2_ROOT / "web"
    web_dir.mkdir(parents=True, exist_ok=True)
    routes.append(Mount("/web", app=StaticFiles(directory=str(web_dir)), name="web"))

    legacy_static = LEGACY_ROOT / "static"
    if legacy_static.exists():
        routes.append(Mount("/static", app=StaticFiles(directory=str(legacy_static)), name="static"))

    app = Starlette(routes=routes, lifespan=lifespan)
    app.add_middleware(SecurityMiddleware)
    app.state.store = store
    app.state.broker = broker
    app.state.hub = hub
    app.state.timetravel = timetravel
    return app


def main() -> None:
    import uvicorn

    host = os.environ.get("AGWEB_V2_HOST", "0.0.0.0")
    port = int(os.environ.get("AGWEB_V2_PORT", "4099"))
    app = create_app()
    uvicorn.run(app, host=host, port=port, log_level="info", access_log=False)


if __name__ == "__main__":
    main()
