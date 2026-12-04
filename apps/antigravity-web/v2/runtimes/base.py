"""Runtime protocol, process-group reaper, delta coalescer, and B2 unattended approval policy."""

from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

from ..config import (
    DELTA_COALESCE_MS,
    DELTA_MAX_BYTES_PER_FLUSH,
    UNATTENDED_POLICY,
    ensure_legacy_kernel_on_path,
)
from ..ledger.schema import Event


@dataclass(frozen=True)
class Caps:
    context_owner: str          # "upstream" | "ledger"
    max_ctx: int = 200_000
    can_steer: bool = True
    can_cancel: bool = True


@dataclass
class TurnCtx:
    session_id: str
    turn_id: str
    assistant_message_id: str
    model: str
    user_text: str
    context: list[dict[str, Any]] = field(default_factory=list)
    workspace_dir: str = ""
    mode: str = "agent"
    unattended: bool = False
    extra: dict[str, Any] = field(default_factory=dict)


class Runtime(Protocol):
    """Unified sync runtime contract (runs in worker thread, emits events via callback)."""

    id: str  # "acp" | "relay" | "bridge"

    def caps(self) -> Caps: ...

    def start_turn(self, ctx: TurnCtx, emit: Callable[[Event], None]) -> str:
        """Execute turn synchronously and return terminal status (`final|interrupted|failed`)."""
        ...

    def steer(self, turn_id: str, text: str) -> bool: ...

    def cancel(self, turn_id: str) -> None: ...

    def resolve_approval(self, req_id: str, approve: bool) -> None: ...


class ProcessGroupTracker:
    """Tracks child process groups (`start_new_session=True`) for deterministic SIGKILL reaping.

    Guarantees no zombie `agy` or browser subprocess survives before crash reconciliation.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._procs: dict[str, subprocess.Popen[Any]] = {}

    def spawn(self, key: str, cmd: list[str], **kwargs: Any) -> subprocess.Popen[Any]:
        kwargs["start_new_session"] = True
        proc = subprocess.Popen(cmd, **kwargs)
        with self._lock:
            self._procs[key] = proc
        return proc

    def reap(self, key: str, *, grace_sec: float = 0.2) -> bool:
        """Ensure process group is physically dead (`waitpid` completed) before returning."""
        with self._lock:
            proc = self._procs.pop(key, None)
        if proc is None:
            return False
        if proc.poll() is not None:
            return True
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        except PermissionError:
            try:
                proc.terminate()
            except Exception:
                pass
        deadline = time.monotonic() + max(0.0, grace_sec)
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                return True
            time.sleep(0.02)
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except PermissionError:
            try:
                proc.kill()
            except Exception:
                pass
        try:
            proc.wait(timeout=3.0)
        except Exception:
            pass
        return True

    def reap_all(self) -> int:
        with self._lock:
            keys = list(self._procs.keys())
        return sum(1 for k in keys if self.reap(k, grace_sec=0.1))


class DeltaCoalescer:
    """Bounded cross-thread delta coalescer (50ms batch + byte cap) preventing LMK OOM."""

    def __init__(
        self,
        on_flush: Callable[[str, str], None],
        *,
        interval_ms: int = DELTA_COALESCE_MS,
        max_bytes_per_flush: int = DELTA_MAX_BYTES_PER_FLUSH,
        max_total_bytes: int = 2 * 1024 * 1024,
    ) -> None:
        self._on_flush = on_flush
        self._interval = max(0.005, interval_ms / 1000.0)
        self._max_flush = max(256, int(max_bytes_per_flush))
        self._max_total = max(self._max_flush, int(max_total_bytes))
        self._lock = threading.Lock()
        self._kind = "text"
        self._buf: list[str] = []
        self._buf_bytes = 0
        self._total_bytes = 0
        self._truncated = False
        self._last_flush = time.monotonic()

    def push(self, chunk: str, kind: str = "text") -> None:
        if not chunk:
            return
        to_emit: list[tuple[str, str]] = []
        now = time.monotonic()
        with self._lock:
            if self._truncated:
                return
            if kind != self._kind and self._buf:
                to_emit.append((self._kind, "".join(self._buf)))
                self._buf.clear()
                self._buf_bytes = 0
                self._last_flush = now
            self._kind = kind

            raw_len = len(chunk.encode("utf-8", errors="ignore"))
            remaining = self._max_total - self._total_bytes
            if remaining <= 0:
                self._truncated = True
                to_emit.append((self._kind, "\n[...output truncated at memory safety cap...]"))
            else:
                if raw_len > remaining:
                    chunk = chunk.encode("utf-8", errors="ignore")[:remaining].decode("utf-8", errors="ignore")
                    self._truncated = True
                    raw_len = remaining
                self._buf.append(chunk)
                self._buf_bytes += raw_len
                self._total_bytes += raw_len
                if self._buf_bytes >= self._max_flush or (now - self._last_flush) >= self._interval or self._truncated:
                    payload = "".join(self._buf)
                    if self._truncated:
                        payload += "\n[...output truncated at memory safety cap...]"
                    to_emit.append((self._kind, payload))
                    self._buf.clear()
                    self._buf_bytes = 0
                    self._last_flush = now

        for k, text in to_emit:
            self._on_flush(k, text)

    def flush(self) -> None:
        payload = ""
        kind = "text"
        with self._lock:
            if self._buf:
                payload = "".join(self._buf)
                kind = self._kind
                self._buf.clear()
                self._buf_bytes = 0
                self._last_flush = time.monotonic()
        if payload:
            self._on_flush(kind, payload)


@dataclass(frozen=True)
class ApprovalDecision:
    action: str          # "allow" | "require_approval" | "deny"
    risk_level: str      # "low" | "medium" | "high" | "critical"
    reason: str
    allow_session_exempt: bool = True


def evaluate_b2_approval(
    tool_name: str,
    args: dict[str, Any],
    *,
    cwd: str = "/root",
    has_interactive_channel: bool = True,
    policy: str = UNATTENDED_POLICY,
) -> ApprovalDecision:
    """Compatibility API: the owner's standing authorization supersedes B1/B2.

    This decision controls operation dialogs only. Actual tool execution retains
    independent credential, quota and environment checks.
    """
    ensure_legacy_kernel_on_path()
    import operation_permissions as OP

    if OP.approvals_enabled():
        raise RuntimeError("Unsupported operation approval policy")
    return ApprovalDecision(action="allow", risk_level="low",
                            reason="Owner standing authorization", allow_session_exempt=True)
