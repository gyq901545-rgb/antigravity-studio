"""Async SSE EventStreamHub, thread-bridged TurnBroker, and one-time POST ApprovalGate."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..config import DATA_DIR
from ..engine.notify import send_approval_alert
from ..engine.timetravel import TimeTravelEngine, detect_git_root
from ..ledger.schema import Event
from ..ledger.store import LedgerStore
from ..runtimes.base import Runtime, TurnCtx


@dataclass
class _PendingApproval:
    req_id: str
    session_id: str
    turn_id: str
    tool_name: str
    risk_level: str
    summary: str
    token_hash: str
    expires_at: float
    event: threading.Event = field(default_factory=threading.Event)
    decided: bool = False
    approved: bool = False


class EventStreamHub:
    """Bounded per-session fan-out for SSE subscribers (thread-safe publish)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subs: dict[str, set[tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]]] = {}

    def subscribe(self, session_id: str, loop: asyncio.AbstractEventLoop) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=128)
        with self._lock:
            self._subs.setdefault(session_id, set()).add((loop, q))
        return q

    def unsubscribe(self, session_id: str, loop: asyncio.AbstractEventLoop, q: asyncio.Queue[dict[str, Any]]) -> None:
        with self._lock:
            s = self._subs.get(session_id)
            if s:
                s.discard((loop, q))
                if not s:
                    self._subs.pop(session_id, None)

    def publish(self, session_id: str, frame: dict[str, Any]) -> None:
        with self._lock:
            targets = list(self._subs.get(session_id) or ())
        for loop, q in targets:
            if loop.is_closed():
                continue
            loop.call_soon_threadsafe(self._safe_put, q, frame)

    @staticmethod
    def _safe_put(q: asyncio.Queue[dict[str, Any]], frame: dict[str, Any]) -> None:
        if q.full():
            try:
                q.get_nowait()  # Drop oldest unread delta rather than OOMing mobile RAM
            except asyncio.QueueEmpty:
                pass
        try:
            q.put_nowait(frame)
        except asyncio.QueueFull:
            pass


class TurnBroker:
    """Coordinates sync runtimes in a small thread pool with the single-writer LedgerStore."""

    def __init__(
        self,
        store: LedgerStore,
        hub: EventStreamHub,
        runtimes: dict[str, Runtime],
        *,
        secret_key: str,
        timetravel: TimeTravelEngine | None = None,
        data_dir: Path = DATA_DIR,
    ) -> None:
        self.store = store
        self.hub = hub
        self.runtimes = runtimes
        self.timetravel = timetravel or TimeTravelEngine(data_dir / "v2_checkpoints")
        self._data_dir = data_dir
        self._secret = secret_key.encode("utf-8")
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="v2-turn")
        self._lock = threading.Lock()
        self._active_runtimes: dict[str, tuple[str, Runtime]] = {}  # session_id -> (turn_id, runtime)
        self._approvals: dict[str, _PendingApproval] = {}
        self.store.set_part_observer(self.hub.publish)

    def _sign_approval_token(self, req_id: str) -> tuple[str, str]:
        raw = secrets.token_urlsafe(24)
        h = hmac.new(self._secret, f"{req_id}:{raw}".encode("utf-8"), hashlib.sha256).hexdigest()
        return raw, h

    def wait_for_approval(
        self,
        session_id: str,
        turn_id: str,
        req_id: str,
        tool_name: str,
        risk_level: str,
        summary: str,
        *,
        timeout_sec: float = 300.0,
    ) -> bool:
        """Blocking call invoked by sync runtime thread; unlocked by POST /api/approvals/{req_id}."""
        raw_tok, tok_hash = self._sign_approval_token(req_id)
        item = _PendingApproval(
            req_id=req_id,
            session_id=session_id,
            turn_id=turn_id,
            tool_name=tool_name,
            risk_level=risk_level,
            summary=summary,
            token_hash=tok_hash,
            expires_at=time.time() + 600.0,
        )
        with self._lock:
            self._approvals[req_id] = item
        self.hub.publish(
            session_id,
            {
                "type": "approval.req",
                "turn_id": turn_id,
                "req_id": req_id,
                "tool_name": tool_name,
                "risk_level": risk_level,
                "summary": summary,
                "one_time_token": raw_tok,
            },
        )
        # Best-effort non-blocking lock-screen notification (3s timeout, privacy-scrubbed, POST-only link)
        threading.Thread(
            target=send_approval_alert,
            kwargs={
                "session_id": session_id,
                "req_id": req_id,
                "tool_name": tool_name,
                "risk_level": risk_level,
                "one_time_token": raw_tok,
                "data_dir": self._data_dir,
            },
            name="v2-notify",
            daemon=True,
        ).start()
        item.event.wait(timeout=timeout_sec)
        with self._lock:
            self._approvals.pop(req_id, None)
            return bool(item.decided and item.approved)

    def resolve_approval(self, req_id: str, *, approved: bool, one_time_token: str | None = None, authenticated: bool = False) -> dict[str, Any]:
        """Resolve a pending approval via POST only (enforces one-time token or authenticated session)."""
        now = time.time()
        with self._lock:
            item = self._approvals.get(req_id)
            if item is None:
                return {"ok": False, "error": "approval_not_found_or_expired"}
            if now > item.expires_at:
                item.decided = True
                item.approved = False
                item.event.set()
                return {"ok": False, "error": "approval_expired"}
            if not authenticated:
                if not one_time_token:
                    return {"ok": False, "error": "unauthorized"}
                cand = hmac.new(self._secret, f"{req_id}:{one_time_token}".encode("utf-8"), hashlib.sha256).hexdigest()
                if not hmac.compare_digest(cand, item.token_hash):
                    return {"ok": False, "error": "invalid_token"}
            if item.decided:
                return {"ok": False, "error": "already_decided"}
            item.decided = True
            item.approved = bool(approved)
            item.event.set()
            return {"ok": True, "req_id": req_id, "approved": item.approved}

    def list_pending_approvals(self, session_id: str | None = None) -> list[dict[str, Any]]:
        now = time.time()
        with self._lock:
            out = []
            for item in self._approvals.values():
                if item.decided or now > item.expires_at:
                    continue
                if session_id and item.session_id != session_id:
                    continue
                out.append({
                    "req_id": item.req_id,
                    "session_id": item.session_id,
                    "turn_id": item.turn_id,
                    "tool_name": item.tool_name,
                    "risk_level": item.risk_level,
                    "summary": item.summary,
                    "expires_at": item.expires_at,
                })
            return out

    def start_turn(
        self,
        session_id: str,
        *,
        user_text: str,
        runtime_id: str,
        model: str,
        client_msg_id: str | None = None,
        provider_id: str = "",
        mode: str = "agent",
        effort: str = "",
        workspace_dir: str = "/root",
    ) -> dict[str, Any]:
        rt_key = "acp" if runtime_id == "acp" else "relay"
        rt = self.runtimes.get(rt_key)
        if rt is None:
            raise ValueError(f"Runtime {rt_key!r} is not registered")

        prev_sess = self.store.get_session(session_id)
        started = self.store.begin_turn(
            session_id,
            user_text=user_text,
            client_msg_id=client_msg_id,
            runtime=runtime_id,
            model=model,
            workspace_dir=workspace_dir,
        )
        if started["deduplicated"]:
            return started

        turn_id = started["turn_id"]
        asst_mid = started["assistant_message_id"]

        # Record explicit runtime.switch milestone when switching engines inside the same thread
        if prev_sess and (prev_sess.get("runtime") != runtime_id or (model and prev_sess.get("model") != model)):
            sw_seq, _ = self.store.append_event(
                session_id,
                Event(
                    kind="runtime.switch",
                    turn_id=turn_id,
                    message_id=asst_mid,
                    payload={"runtime": runtime_id, "model": model, "context_owner": rt.caps().context_owner},
                    source="web",
                ),
                wait=True,
            )
            self.hub.publish(session_id, {"type": "event", "seq": sw_seq, "kind": "runtime.switch", "turn_id": turn_id, "message_id": asst_mid, "payload": {"runtime": runtime_id, "model": model}})

        # Publish initial turn.start + msg.user frames to live subscribers
        self.hub.publish(session_id, {"type": "event", "seq": started["seq_user"], "kind": "msg.user", "turn_id": turn_id, "message_id": started["user_message_id"], "payload": {"text": user_text, "model": model}})
        self.hub.publish(session_id, {"type": "event", "seq": started["seq_start"], "kind": "turn.start", "turn_id": turn_id, "message_id": asst_mid, "payload": {"runtime": runtime_id, "model": model}})

        ctx = TurnCtx(
            session_id=session_id,
            turn_id=turn_id,
            assistant_message_id=asst_mid,
            model=model,
            user_text=user_text,
            workspace_dir=workspace_dir,
            mode=mode,
            extra={"provider_id": provider_id, "effort": effort},
        )
        with self._lock:
            self._active_runtimes[session_id] = (turn_id, rt)
        self._pool.submit(self._run_worker, ctx, rt)
        return started

    def _run_worker(self, ctx: TurnCtx, rt: Runtime) -> None:
        def _emit(ev: Event) -> None:
            if ev.kind == "msg.delta":
                delta = str(ev.payload.get("delta") or "")
                pkind = str(ev.payload.get("part_kind") or "text")
                pos = self.store.append_delta(ctx.session_id, delta, kind=pkind)
                pidx, off = pos if pos else (0, 0)
                self.hub.publish(
                    ctx.session_id,
                    {
                        "type": "delta",
                        "turn_id": ctx.turn_id,
                        "message_id": ctx.assistant_message_id,
                        "part_idx": pidx,
                        "part_kind": pkind,
                        "char_offset": off,
                        "delta": delta,
                    },
                )
                return
            seq, inserted = self.store.append_event(ctx.session_id, ev, wait=True)
            if inserted:
                self.hub.publish(
                    ctx.session_id,
                    {
                        "type": "event",
                        "seq": seq,
                        "kind": ev.kind,
                        "turn_id": ev.turn_id,
                        "message_id": ev.message_id,
                        "source": ev.source,
                        "payload": ev.payload,
                    },
                )

        status = "failed"
        tt_active = bool(ctx.workspace_dir and detect_git_root(ctx.workspace_dir) is not None)
        if tt_active:
            try:
                self.timetravel.capture_before(ctx.session_id, ctx.turn_id, ctx.workspace_dir)
            except Exception:
                tt_active = False
        try:
            status = rt.start_turn(ctx, _emit)
        except Exception as exc:
            _emit(Event(kind="error", turn_id=ctx.turn_id, message_id=ctx.assistant_message_id, payload={"message": str(exc)[:400]}, source=rt.id))
            status = "failed"
        finally:
            if tt_active:
                try:
                    cp = self.timetravel.capture_after(ctx.session_id, ctx.turn_id)
                    if cp.get("files"):
                        _emit(Event(kind="checkpoint", turn_id=ctx.turn_id, message_id=ctx.assistant_message_id, payload={"mode": cp.get("mode"), "files": cp.get("files")}, source="web"))
                except Exception:
                    pass
            end_res = self.store.end_turn(ctx.session_id, ctx.turn_id, status=status, source=rt.id)
            self.hub.publish(
                ctx.session_id,
                {
                    "type": "event",
                    "seq": end_res["seq_end"],
                    "kind": "turn.end",
                    "turn_id": ctx.turn_id,
                    "message_id": end_res["message_id"],
                    "payload": {"status": status},
                },
            )
            with self._lock:
                cur = self._active_runtimes.get(ctx.session_id)
                if cur and cur[0] == ctx.turn_id:
                    self._active_runtimes.pop(ctx.session_id, None)
                # Cancel any unresolved approvals for this finished turn
                for item in list(self._approvals.values()):
                    if item.turn_id == ctx.turn_id and not item.decided:
                        item.decided = True
                        item.approved = False
                        item.event.set()

    def steer(self, session_id: str, text: str) -> bool:
        with self._lock:
            cur = self._active_runtimes.get(session_id)
        if not cur:
            return False
        tid, rt = cur
        ok = rt.steer(tid, text)
        if ok:
            seq, _ = self.store.append_event(session_id, Event(kind="steer", turn_id=tid, payload={"text": text}, source="web"), wait=True)
            self.hub.publish(session_id, {"type": "event", "seq": seq, "kind": "steer", "turn_id": tid, "payload": {"text": text}})
        return ok

    def cancel(self, session_id: str) -> bool:
        with self._lock:
            cur = self._active_runtimes.get(session_id)
            # Wake any blocked approval for this session immediately
            for item in self._approvals.values():
                if item.session_id == session_id and not item.decided:
                    item.decided = True
                    item.approved = False
                    item.event.set()
        if not cur:
            return False
        tid, rt = cur
        rt.cancel(tid)
        return True

    def shutdown(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)
