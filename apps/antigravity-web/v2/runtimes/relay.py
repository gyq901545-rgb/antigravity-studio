"""Relay & pure-text Bridge runtime wrapping the 18k-line sync kernel without async coloring."""

from __future__ import annotations

import threading
import time
from typing import Any, Callable

from ..config import ensure_legacy_kernel_on_path
from ..ledger.handoff import build_task_pin, collect_workspace_diff_stat, elide_stale_reads
from ..ledger.schema import Event, make_ulid
from ..ledger.store import LedgerStore
from .base import Caps, DeltaCoalescer, TurnCtx


class RelayRuntime:
    """Wraps legacy relay protocols using the owner's shared standing authorization."""

    id = "relay"

    def __init__(
        self,
        store: LedgerStore,
        *,
        approval_callback: Callable[[str, str, str, str, str, str], bool] | None = None,
    ) -> None:
        self.store = store
        # Kept in the signature for compatibility; never register approval callbacks.
        self._approval_cb = None
        self._lock = threading.Lock()
        self._stop_flags: dict[str, threading.Event] = {}
        self._steers: dict[str, list[str]] = {}

    def caps(self) -> Caps:
        return Caps(context_owner="ledger", max_ctx=200_000, can_steer=True, can_cancel=True)

    def list_providers(self) -> list[dict[str, Any]]:
        ensure_legacy_kernel_on_path()
        import providers as P
        return P.public_view(P.load_providers())

    def _compile_messages(self, ctx: TurnCtx, provider: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, int]]:
        """Compile clean OpenAI-style messages from ledger projection + Stale-Read Elision."""
        rows = self.store.get_messages(ctx.session_id)
        msgs: list[dict[str, Any]] = []

        # Inject TASK_PIN + real workspace disk diff into system prompt on relay/bridge
        diff_stat = collect_workspace_diff_stat(ctx.workspace_dir)
        pin = build_task_pin(goal=ctx.user_text[:200])
        sys_extra = [pin]
        if diff_stat:
            sys_extra.append("[WORKSPACE_DISK_STATE]\n" + diff_stat)
        msgs.append({"role": "system", "content": "\n\n".join(sys_extra)})

        for m in rows:
            # Exclude current in-flight empty assistant placeholder
            if m["message_id"] == ctx.assistant_message_id:
                continue
            role = m["role"]
            text = (m.get("text_plain") or "").strip()
            if not text:
                continue
            if role in ("user", "assistant"):
                msgs.append({"role": role, "content": text})

        # Ensure latest user turn is present at tail
        if not msgs or msgs[-1].get("role") != "user" or msgs[-1].get("content") != ctx.user_text:
            msgs.append({"role": "user", "content": ctx.user_text})

        elided, stats = elide_stale_reads(msgs)
        return elided, stats

    def start_turn(self, ctx: TurnCtx, emit: Callable[[Event], None]) -> str:
        ensure_legacy_kernel_on_path()
        import agent_tools as AT
        import providers as P
        import privacy_vault as PV

        provider_id = str(ctx.extra.get("provider_id") or "")
        provider = P.get_provider(provider_id)
        if not provider:
            emit(Event(kind="error", turn_id=ctx.turn_id, message_id=ctx.assistant_message_id, payload={"message": f"Unknown provider: {provider_id}"}, source="relay"))
            return "failed"

        source = "bridge" if provider.get("toolMode") == "xml" else "relay"
        stop_ev = threading.Event()
        with self._lock:
            self._stop_flags[ctx.turn_id] = stop_ev
            self._steers[ctx.turn_id] = []

        def _drain_steer() -> list[str]:
            with self._lock:
                q = self._steers.get(ctx.turn_id)
                if not q:
                    return []
                out = list(q)
                q.clear()
                return out

        AT.set_steer_drainer(_drain_steer)

        coalescer = DeltaCoalescer(
            lambda k, text: emit(Event(kind="msg.delta", turn_id=ctx.turn_id, message_id=ctx.assistant_message_id, payload={"delta": text, "part_kind": k}, source=source))
        )

        def _on_text(t: str) -> None:
            if t:
                coalescer.push(t, kind="text")

        def _on_think(th: str) -> None:
            if th:
                coalescer.push(th, kind="think")

        def _on_tool(ev: dict[str, Any]) -> None:
            coalescer.flush()
            self.store.flush_active_parts(ctx.session_id, source=source, wait=False)
            phase = ev.get("phase") or ("result" if "result" in ev or "output" in ev else "call")
            cid = str(ev.get("call_id") or ev.get("id") or make_ulid())
            name = str(ev.get("name") or ev.get("tool") or "tool")
            if phase in ("call", "start"):
                emit(Event(kind="tool.call", turn_id=ctx.turn_id, message_id=ctx.assistant_message_id, payload={"call_id": cid, "name": name, "args": ev.get("args") or {}}, source=source))
            else:
                out_str = str(ev.get("result") or ev.get("output") or ev.get("summary") or "")
                emit(Event(kind="tool.result", turn_id=ctx.turn_id, message_id=ctx.assistant_message_id, payload={"call_id": cid, "name": name, "ok": not bool(ev.get("error")), "summary": out_str[:400]}, source=source))

        # Approval callbacks are obsolete under the owner's standing policy.
        # Tool call/result events above remain unchanged for operation auditing.
        import operation_permissions as OP

        messages, elide_stats = self._compile_messages(ctx, provider)
        if elide_stats.get("elided_count", 0) > 0:
            emit(Event(kind="compaction", turn_id=ctx.turn_id, message_id=ctx.assistant_message_id, payload=elide_stats, source=source))

        vault = None
        if provider.get("maskSecrets"):
            try:
                vault = PV.PrivacyVault(ctx.session_id)
            except Exception:
                vault = None

        kind = (provider.get("kind") or "openai").lower()
        api_mode = (provider.get("api") or "chat").lower()
        effort = ctx.extra.get("effort") or None
        no_tools = ctx.mode == "chat"
        plan_mode = ctx.mode == "plan"

        try:
            kwargs = dict(
                on_confirm=None,
                effort=effort,
                should_stop=stop_ev.is_set,
                no_tools=no_tools,
                plan_mode=plan_mode,
                session_id=ctx.session_id,
                confirm_enabled=OP.approvals_enabled(),
                privacy_vault=vault,
                privacy_strict_tools=(provider.get("trust") == "untrusted"),
            )
            if kind == "anthropic" or api_mode == "anthropic":
                usage = P.agent_run_anthropic(provider, ctx.model, messages, _on_text, _on_think, _on_tool, **kwargs)
            elif api_mode == "responses":
                usage = P.agent_run_responses(provider, ctx.model, messages, _on_text, _on_think, _on_tool, **kwargs)
            else:
                usage = P.agent_run(provider, ctx.model, messages, _on_text, _on_think, _on_tool, **kwargs)
            coalescer.flush()
            if isinstance(usage, dict):
                emit(Event(kind="usage", turn_id=ctx.turn_id, message_id=ctx.assistant_message_id, payload=usage, source=source))
            return "interrupted" if stop_ev.is_set() else "final"
        except Exception as exc:
            coalescer.flush()
            if stop_ev.is_set() or exc.__class__.__name__ == "StopRequested":
                return "interrupted"
            emit(Event(kind="error", turn_id=ctx.turn_id, message_id=ctx.assistant_message_id, payload={"message": str(exc)[:500]}, source=source))
            return "failed"
        finally:
            AT.set_steer_drainer(None)
            with self._lock:
                self._stop_flags.pop(ctx.turn_id, None)
                self._steers.pop(ctx.turn_id, None)

    def steer(self, turn_id: str, text: str) -> bool:
        with self._lock:
            q = self._steers.get(turn_id)
            if q is None:
                return False
            q.append(text)
            return True

    def cancel(self, turn_id: str) -> None:
        with self._lock:
            ev = self._stop_flags.get(turn_id)
            if ev is not None:
                ev.set()

    def resolve_approval(self, req_id: str, approve: bool) -> None:
        return None
