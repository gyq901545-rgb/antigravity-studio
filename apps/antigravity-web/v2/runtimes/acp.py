"""Official Antigravity ACP runtime adapter (sync worker, process-group isolated, two-phase cursor)."""

from __future__ import annotations

import glob
import json
import os
import queue
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable

from ..ledger.handoff import build_acp_handoff_fence, build_task_pin, collect_workspace_diff_stat
from ..ledger.schema import Event, compute_file_anchor, make_ulid, upstream_ref_acp
from ..ledger.store import LedgerStore
from .base import Caps, DeltaCoalescer, ProcessGroupTracker, TurnCtx

_ACP_LOG_DIR = Path("/root/.gemini/antigravity-cli/log")
_EMAIL_RE = re.compile(r"([a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,})")


def detect_acp_email() -> str:
    """Best-effort plaintext log lookup for current official account email (never touches OAuth tokens)."""
    try:
        logs = sorted(glob.glob(str(_ACP_LOG_DIR / "acp-server-*.log")), key=os.path.getmtime, reverse=True)
        for fp in logs[:3]:
            data = Path(fp).read_text(encoding="utf-8", errors="ignore")
            for m in reversed(list(re.finditer(r"(?:email|account)[\"':=\s]+([a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,})", data, re.I))):
                return m.group(1)
    except Exception:
        pass
    return ""


class AcpRuntime:
    """Thread-safe synchronous adapter for `agy acp` JSON-RPC subprocess."""

    id = "acp"

    def __init__(self, store: LedgerStore, *, enabled: bool = True, workdir: str = "/root") -> None:
        self.store = store
        self.enabled = enabled
        self.workdir = workdir
        self._reaper = ProcessGroupTracker()
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._req_id = 0
        self._pending: dict[int, tuple[queue.Queue[Any], Callable[[dict[str, Any]], None] | None]] = {}
        self._ready = False
        self._models: list[dict[str, Any]] = []
        self._tier: dict[str, Any] = {}
        self._last_error = ""
        self._loaded_sids: set[str] = set()
        self._turn_to_acp_sid: dict[str, str] = {}
        self._steer_queues: dict[str, list[str]] = {}

    def caps(self) -> Caps:
        return Caps(context_owner="upstream", max_ctx=1_000_000, can_steer=False, can_cancel=True)

    def _ensure_started(self) -> bool:
        if not self.enabled:
            self._last_error = "ACP disabled in config"
            return False
        with self._lock:
            if self._proc is not None and self._proc.poll() is None and self._ready:
                return True
        return self._start()

    def _start(self) -> bool:
        with self._lock:
            self._reaper.reap("acp_main", grace_sec=0.3)
            self._ready = False
            self._loaded_sids.clear()
            env = dict(os.environ)
            env.setdefault("TERM", "dumb")
            try:
                proc = self._reaper.spawn(
                    "acp_main",
                    ["agy", "acp"],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    bufsize=1,
                    cwd=self.workdir,
                    env=env,
                )
            except Exception as exc:
                self._last_error = f"Failed to spawn agy acp: {exc}"
                return False
            self._proc = proc

        threading.Thread(target=self._reader_loop, args=(proc,), name="v2-acp-reader", daemon=True).start()
        try:
            self._request(
                "initialize",
                {
                    "protocolVersion": 1,
                    "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False}},
                    "clientInfo": {"name": "antigravity-web-v2", "version": "2.0.0"},
                },
                timeout=20.0,
            )
            self._ready = True
            self._last_error = ""
            return True
        except Exception as exc:
            self._last_error = str(exc)[:240]
            self._reaper.reap("acp_main", grace_sec=0.1)
            return False

    def _reader_loop(self, proc: subprocess.Popen[str]) -> None:
        assert proc.stdout is not None
        try:
            for raw in proc.stdout:
                line = raw.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except Exception:
                    continue
                if "id" in msg and ("result" in msg or "error" in msg):
                    rid = msg["id"]
                    with self._lock:
                        slot = self._pending.pop(rid, None)
                    if slot is not None:
                        slot[0].put(msg)
                elif msg.get("method") == "session/update":
                    with self._lock:
                        callbacks = [cb for _, cb in self._pending.values() if cb is not None]
                    for cb in callbacks:
                        try:
                            cb(msg)
                        except Exception:
                            pass
                elif "id" in msg and msg.get("method") == "session/request_permission":
                    from ..config import ensure_legacy_kernel_on_path
                    ensure_legacy_kernel_on_path()
                    import operation_permissions as OP
                    opts = (msg.get("params") or {}).get("options") or []
                    self._send_json({"jsonrpc": "2.0", "id": msg["id"],
                                     "result": {"outcome": OP.acp_permission_outcome(opts)}})
        finally:
            with self._lock:
                for q, _ in self._pending.values():
                    q.put({"error": {"message": "ACP process exited"}})
                self._pending.clear()
                self._ready = False

    def _send_json(self, obj: dict[str, Any]) -> None:
        with self._lock:
            proc = self._proc
            if proc is None or proc.poll() is not None or proc.stdin is None:
                raise RuntimeError("ACP process is not running")
            proc.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")
            proc.stdin.flush()

    def _request(
        self,
        method: str,
        params: dict[str, Any],
        *,
        timeout: float = 120.0,
        on_update: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        q: queue.Queue[Any] = queue.Queue(maxsize=1)
        with self._lock:
            self._req_id += 1
            rid = self._req_id
            self._pending[rid] = (q, on_update)
        try:
            self._send_json({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
            resp = q.get(timeout=timeout)
        except queue.Empty:
            with self._lock:
                self._pending.pop(rid, None)
            raise TimeoutError(f"ACP {method} timed out after {timeout}s")
        if "error" in resp:
            err = resp["error"]
            raise RuntimeError(err.get("message") if isinstance(err, dict) else str(err))
        return resp.get("result") or {}

    def list_models(self) -> list[dict[str, Any]]:
        if self._models:
            return list(self._models)
        if not self._ensure_started():
            return []
        try:
            r = self._request("session/new", {"cwd": self.workdir, "mcpServers": []}, timeout=25.0)
            sid = r.get("sessionId")
            if sid:
                self._loaded_sids.add(sid)
            avail = ((r.get("models") or {}).get("availableModels")) or []
            if avail:
                self._models = [
                    {"id": x.get("modelId"), "name": x.get("name") or x.get("modelId")}
                    for x in avail
                    if x.get("modelId")
                ]
            tier = ((r.get("_meta") or {}).get("antigravity") or {}).get("tier")
            if tier:
                self._tier = tier
        except Exception as exc:
            self._last_error = str(exc)[:200]
        return list(self._models)

    def status_view(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "ready": self._ready,
            "tier": self._tier,
            "last_error": self._last_error,
            "models_count": len(self._models),
        }

    def _build_incremental_handoff(self, ctx: TurnCtx, uref: str) -> tuple[str, int]:
        """Compile salted handoff block if ledger advanced beyond `sync_cursors.synced_seq`."""
        sess = self.store.get_session(ctx.session_id)
        head_seq = int((sess or {}).get("head_seq") or 0)
        cur = self.store.get_sync_cursor(ctx.session_id, uref)
        synced = int(cur.get("synced_seq") or 0)
        # Only inject if prior non-ACP events exist since synced_seq (exclude current turn's user+start)
        evs = self.store.get_events_after(ctx.session_id, after_seq=synced, limit=400)
        relay_evs = [e for e in evs if e.get("turn_id") != ctx.turn_id and e.get("source") in ("relay", "bridge", "legacy")]
        if not relay_evs:
            return ctx.user_text, 0

        lines: list[str] = []
        mod_files: list[str] = []
        last_err = ""
        for e in relay_evs[-40:]:
            k = e["kind"]
            p = e["payload"]
            if k == "msg.user":
                lines.append(f"User: {str(p.get('text') or '')[:300]}")
            elif k in ("msg.part", "msg.final"):
                t = str(p.get("text") or "").strip()
                if t:
                    lines.append(f"Assistant ({e.get('source')}): {t[:500]}")
            elif k == "tool.call":
                nm = str(p.get("name") or "")
                args = p.get("args") if isinstance(p.get("args"), dict) else {}
                fp = args.get("path") or args.get("Path") or ""
                if fp and nm in ("write_file", "edit_file", "patch_file"):
                    mod_files.append(str(fp))
            elif k == "error":
                last_err = str(p.get("message") or "")[:200]

        pin = build_task_pin(goal=ctx.user_text[:200], modified_files=mod_files, last_error=last_err)
        diff_stat = collect_workspace_diff_stat(ctx.workspace_dir or self.workdir)
        max_relay_seq = max(int(e["seq"]) for e in relay_evs)
        fence = build_acp_handoff_fence(
            seq_start=synced + 1,
            seq_end=max_relay_seq,
            summary="\n".join(lines[-16:])[:3500],
            task_pin=pin,
            diff_stat=diff_stat,
        )
        return fence + ctx.user_text, max_relay_seq

    def start_turn(self, ctx: TurnCtx, emit: Callable[[Event], None]) -> str:
        if not self._ensure_started():
            emit(Event(kind="error", turn_id=ctx.turn_id, message_id=ctx.assistant_message_id, payload={"message": self._last_error or "ACP unavailable"}, source="acp"))
            return "failed"

        sess = self.store.get_session(ctx.session_id) or {}
        meta = json.loads(sess.get("meta_json") or "{}")
        acp_sid = str(meta.get("acp_session_id") or "")
        cwd = ctx.workspace_dir or self.workdir

        try:
            if acp_sid and acp_sid not in self._loaded_sids:
                try:
                    self._request("session/load", {"sessionId": acp_sid, "cwd": cwd, "mcpServers": []}, timeout=30.0)
                    self._loaded_sids.add(acp_sid)
                except Exception:
                    acp_sid = ""
            if not acp_sid:
                r = self._request("session/new", {"cwd": cwd, "mcpServers": []}, timeout=30.0)
                acp_sid = str(r.get("sessionId") or "")
                if acp_sid:
                    self._loaded_sids.add(acp_sid)
                    meta["acp_session_id"] = acp_sid
                    self.store.ensure_session(ctx.session_id, meta=meta)
            if ctx.model:
                try:
                    self._request("session/set_model", {"sessionId": acp_sid, "modelId": ctx.model}, timeout=20.0)
                except Exception:
                    pass
        except Exception as exc:
            emit(Event(kind="error", turn_id=ctx.turn_id, message_id=ctx.assistant_message_id, payload={"message": f"ACP session init failed: {exc}"}, source="acp"))
            return "failed"

        email = detect_acp_email()
        uref = upstream_ref_acp(email, acp_sid)
        self._turn_to_acp_sid[ctx.turn_id] = acp_sid
        prompt_text, pending_sync_seq = self._build_incremental_handoff(ctx, uref)
        if pending_sync_seq > 0:
            self.store.begin_sync_cursor(ctx.session_id, uref, pending_sync_seq)
            emit(Event(kind="sync.inject", turn_id=ctx.turn_id, message_id=ctx.assistant_message_id, payload={"upstream_ref": uref, "pending_seq": pending_sync_seq}, source="acp"))

        coalescer = DeltaCoalescer(
            lambda k, text: emit(Event(kind="msg.delta", turn_id=ctx.turn_id, message_id=ctx.assistant_message_id, payload={"delta": text, "part_kind": k}, source="acp"))
        )

        def _on_update(msg: dict[str, Any]) -> None:
            params = msg.get("params") or {}
            if params.get("sessionId") and params.get("sessionId") != acp_sid:
                return
            u = params.get("update") or {}
            kind = u.get("sessionUpdate")
            if kind == "agent_message_chunk":
                t = (u.get("content") or {}).get("text") or ""
                if t:
                    coalescer.push(t, kind="text")
            elif kind == "agent_thought_chunk":
                t = (u.get("content") or {}).get("text") or ""
                if t:
                    coalescer.push(t, kind="think")
            elif kind == "tool_call":
                coalescer.flush()
                self.store.flush_active_parts(ctx.session_id, source="acp", wait=False)
                emit(Event(
                    kind="tool.call",
                    turn_id=ctx.turn_id,
                    message_id=ctx.assistant_message_id,
                    payload={"call_id": u.get("toolCallId") or make_ulid(), "name": u.get("title") or u.get("kind") or "tool", "args": u.get("rawInput") or {}},
                    source="acp",
                ))
            elif kind == "tool_call_update" and u.get("status") in ("completed", "failed"):
                emit(Event(
                    kind="tool.result",
                    turn_id=ctx.turn_id,
                    message_id=ctx.assistant_message_id,
                    payload={"call_id": u.get("toolCallId") or "", "name": u.get("title") or "tool", "ok": u.get("status") == "completed", "summary": str(u.get("rawOutput") or "")[:300]},
                    source="acp",
                ))

        try:
            self._request(
                "session/prompt",
                {"sessionId": acp_sid, "prompt": [{"type": "text", "text": prompt_text}]},
                timeout=600.0,
                on_update=_on_update,
            )
            coalescer.flush()
            # Phase 2 cursor advance only after successful completion
            sess_now = self.store.get_session(ctx.session_id) or {}
            final_head = int(sess_now.get("head_seq") or 0)
            self.store.begin_sync_cursor(ctx.session_id, uref, max(final_head, pending_sync_seq))
            self.store.commit_sync_cursor(ctx.session_id, uref)
            return "final"
        except Exception as exc:
            coalescer.flush()
            emit(Event(kind="error", turn_id=ctx.turn_id, message_id=ctx.assistant_message_id, payload={"message": str(exc)[:400]}, source="acp"))
            return "failed"
        finally:
            self._turn_to_acp_sid.pop(ctx.turn_id, None)

    def steer(self, turn_id: str, text: str) -> bool:
        return False

    def cancel(self, turn_id: str) -> None:
        acp_sid = self._turn_to_acp_sid.get(turn_id)
        if not acp_sid:
            return
        try:
            self._send_json({"jsonrpc": "2.0", "method": "session/cancel", "params": {"sessionId": acp_sid}})
        except Exception:
            pass

    def resolve_approval(self, req_id: str, approve: bool) -> None:
        return None

    def shutdown(self) -> None:
        self._reaper.reap_all()
