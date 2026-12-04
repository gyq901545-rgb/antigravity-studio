"""Dedicated single-writer SQLite WAL ledger + in-memory ActiveTurnBuffer.

Design invariants (Neon + AWS Quick + Carbon):
1. Single writer thread (`LedgerWriterThread`) with bounded queue backpressure,
   `PRAGMA mmap_size=0`, `PRAGMA wal_autocheckpoint=0`, and manual
   `wal_checkpoint(TRUNCATE)` only when `in_flight_turns == 0`.
2. Zero per-token SQLite writes: `msg.delta` stays in `ActiveTurnBuffer`;
   coarse milestones (`msg.part` at tool boundaries, `msg.final`, `turn.end`)
   go to SQLite. `flushing_parts` bridges the 5ms async commit gap cleanly.
3. Identity assigned at write time (`turn.start` pre-issues `assistant_message_id`),
   idempotent `client_msg_id` outbox, strict single-flight per session.
"""

from __future__ import annotations

import json
import os
import queue
import sqlite3
import threading
import time
from concurrent.futures import Future
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from ..config import WAL_CHECKPOINT_EVENT_THRESHOLD, WRITER_QUEUE_MAXSIZE
from .schema import EVENT_KINDS, SCHEMA_DDL, TERMINAL_TURN_STATUSES, Event, make_ulid


class SessionBusyError(RuntimeError):
    """Raised when attempting a second concurrent turn on the same session."""


@dataclass
class _WriteCmd:
    fn: Callable[[sqlite3.Connection], Any]
    future: Future[Any] | None = None
    on_done: Callable[[Any], None] | None = None
    count_events: int = 0


class ActiveTurnBuffer:
    """In-memory active-tail accumulator with `flushing_parts` race guard."""

    def __init__(self, session_id: str, turn_id: str, assistant_message_id: str) -> None:
        self.session_id = session_id
        self.turn_id = turn_id
        self.assistant_message_id = assistant_message_id
        self._lock = threading.Lock()
        self._part_idx = 0
        self._active_kind = "text"
        self._active_chunks: list[str] = []
        self._active_len = 0
        # Parts handed to LedgerWriterThread but not yet confirmed committed.
        self._flushing_parts: list[dict[str, Any]] = []
        self._committed_seq = 0

    def append_delta(self, text: str, kind: str = "text") -> tuple[int, int]:
        """Append streaming text delta. Returns `(part_idx, char_offset_after)`."""
        if not text:
            with self._lock:
                return self._part_idx, self._active_len
        with self._lock:
            if kind != self._active_kind and self._active_len > 0:
                # Kind switch (e.g. think -> text) stays ordered in memory until flushed
                self._flushing_parts.append({
                    "part_idx": self._part_idx,
                    "kind": self._active_kind,
                    "text": "".join(self._active_chunks),
                    "target_seq": None,
                })
                self._part_idx += 1
                self._active_chunks = []
                self._active_len = 0
            self._active_kind = kind
            self._active_chunks.append(text)
            self._active_len += len(text)
            return self._part_idx, self._active_len

    def pop_sealable_parts(self) -> list[dict[str, Any]]:
        """Seal current unqueued active text into `flushing_parts` for SQLite flush.

        Parts remain in `_flushing_parts` until `mark_committed(seq)` confirms
        SQLite commit, eliminating the 5ms flush-window drop race.
        """
        with self._lock:
            pending: list[dict[str, Any]] = []
            for p in self._flushing_parts:
                if p["target_seq"] is None:
                    pending.append(p)
            if self._active_len > 0:
                item = {
                    "part_idx": self._part_idx,
                    "kind": self._active_kind,
                    "text": "".join(self._active_chunks),
                    "target_seq": None,
                }
                self._flushing_parts.append(item)
                pending.append(item)
                self._part_idx += 1
                self._active_chunks = []
                self._active_len = 0
            return [dict(p) for p in pending]

    def attach_target_seq(self, part_idx: int, seq: int) -> None:
        with self._lock:
            for p in self._flushing_parts:
                if p["part_idx"] == part_idx:
                    p["target_seq"] = seq
                    break

    def mark_committed(self, committed_seq: int) -> None:
        with self._lock:
            if committed_seq > self._committed_seq:
                self._committed_seq = committed_seq
            self._flushing_parts = [
                p for p in self._flushing_parts
                if p["target_seq"] is None or p["target_seq"] > self._committed_seq
            ]

    def full_text(self) -> str:
        with self._lock:
            pieces = [p["text"] for p in self._flushing_parts if p["kind"] == "text"]
            if self._active_kind == "text" and self._active_len > 0:
                pieces.append("".join(self._active_chunks))
            return "".join(pieces)

    def build_catchup_snapshot(self, last_seen_seq: int) -> dict[str, Any]:
        """Exact catchup payload for reconnecting SSE clients (`part_idx`, `char_offset`)."""
        with self._lock:
            unseen_flushing = [
                {
                    "part_idx": p["part_idx"],
                    "kind": p["kind"],
                    "text": p["text"],
                    "target_seq": p["target_seq"],
                }
                for p in self._flushing_parts
                if p["target_seq"] is None or p["target_seq"] > last_seen_seq
            ]
            active_text = "".join(self._active_chunks)
            return {
                "session_id": self.session_id,
                "turn_id": self.turn_id,
                "message_id": self.assistant_message_id,
                "committed_seq": self._committed_seq,
                "flushing_parts": unseen_flushing,
                "active_part": {
                    "part_idx": self._part_idx,
                    "kind": self._active_kind,
                    "text": active_text,
                    "char_offset": len(active_text),
                },
            }


class LedgerStore:
    """Single-source-of-truth SQLite WAL event ledger with dedicated writer thread."""

    def __init__(
        self,
        db_path: str | Path,
        *,
        queue_maxsize: int = WRITER_QUEUE_MAXSIZE,
        checkpoint_threshold: int = WAL_CHECKPOINT_EVENT_THRESHOLD,
    ) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._checkpoint_threshold = max(16, int(checkpoint_threshold))
        self._queue: queue.Queue[_WriteCmd | None] = queue.Queue(maxsize=queue_maxsize)
        self._closed = False
        self._buf_lock = threading.Lock()
        self._active_buffers: dict[str, ActiveTurnBuffer] = {}
        self._in_flight_count = 0
        self._events_since_checkpoint = 0
        self._last_checkpoint_ts = 0.0
        self._ready = threading.Event()
        self._init_error: BaseException | None = None
        self._part_observer: Callable[[str, dict[str, Any]], None] | None = None

        self._writer = threading.Thread(
            target=self._writer_loop,
            name="v2-ledger-writer",
            daemon=True,
        )
        self._writer.start()
        self._ready.wait(timeout=10.0)
        if self._init_error is not None:
            raise self._init_error

    def _open_conn(self, *, readonly: bool = False) -> sqlite3.Connection:
        if readonly:
            uri = f"file:{self.db_path}?mode=ro"
            conn = sqlite3.connect(uri, uri=True, timeout=5.0, check_same_thread=False)
        else:
            conn = sqlite3.connect(str(self.db_path), timeout=5.0, check_same_thread=True)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA mmap_size=0;")
        conn.execute("PRAGMA cache_size=-2000;")
        conn.execute("PRAGMA busy_timeout=5000;")
        if not readonly:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.execute("PRAGMA wal_autocheckpoint=0;")
            conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _writer_loop(self) -> None:
        conn: sqlite3.Connection | None = None
        try:
            conn = self._open_conn(readonly=False)
            conn.executescript(SCHEMA_DDL)
            conn.commit()
        except BaseException as exc:
            self._init_error = exc
            self._ready.set()
            return
        self._ready.set()

        while True:
            cmd = self._queue.get()
            if cmd is None:
                break
            try:
                res = cmd.fn(conn)
                conn.commit()
                if cmd.count_events:
                    self._events_since_checkpoint += cmd.count_events
                if cmd.future is not None and not cmd.future.done():
                    cmd.future.set_result(res)
                if cmd.on_done is not None:
                    try:
                        cmd.on_done(res)
                    except Exception:
                        pass
                self._maybe_checkpoint(conn)
            except BaseException as exc:
                try:
                    conn.rollback()
                except Exception:
                    pass
                if cmd.future is not None and not cmd.future.done():
                    cmd.future.set_exception(exc)
            finally:
                self._queue.task_done()

        try:
            if conn is not None:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
                conn.close()
        except Exception:
            pass

    def _maybe_checkpoint(self, conn: sqlite3.Connection) -> None:
        if self._events_since_checkpoint < self._checkpoint_threshold:
            return
        with self._buf_lock:
            busy = self._in_flight_count > 0
        if busy:
            return
        try:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
            self._events_since_checkpoint = 0
            self._last_checkpoint_ts = time.time()
        except Exception:
            pass

    def _submit(
        self,
        fn: Callable[[sqlite3.Connection], Any],
        *,
        wait: bool = True,
        on_done: Callable[[Any], None] | None = None,
        count_events: int = 0,
    ) -> Any:
        if self._closed:
            raise RuntimeError("LedgerStore is closed")
        fut: Future[Any] | None = Future() if wait else None
        self._queue.put(_WriteCmd(fn=fn, future=fut, on_done=on_done, count_events=count_events))
        if wait and fut is not None:
            return fut.result()
        return None

    def flush(self) -> None:
        """Block until all queued writes have been committed to SQLite."""
        self._submit(lambda _c: None, wait=True)

    def set_part_observer(self, cb: Callable[[str, dict[str, Any]], None] | None) -> None:
        """Register an optional observer notified whenever `msg.part` commits to SQLite."""
        self._part_observer = cb

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._queue.put(None)
        self._writer.join(timeout=5.0)

    # ── Session lifecycle ────────────────────────────────────────────────

    def ensure_session(
        self,
        session_id: str | None = None,
        *,
        title: str = "",
        runtime: str = "acp",
        model: str = "",
        context_owner: str = "upstream",
        upstream_ref: str = "",
        workspace_dir: str = "",
        meta: dict[str, Any] | None = None,
    ) -> str:
        sid = (session_id or "").strip() or make_ulid()
        now = time.time()
        meta_json = json.dumps(meta or {}, ensure_ascii=False)

        def _op(conn: sqlite3.Connection) -> str:
            row = conn.execute("SELECT id FROM sessions WHERE id = ?", (sid,)).fetchone()
            if row is None:
                conn.execute(
                    """INSERT INTO sessions
                       (id, title, runtime, model, context_owner, upstream_ref,
                        workspace_dir, head_seq, meta_json, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)""",
                    (sid, title, runtime, model, context_owner, upstream_ref,
                     workspace_dir, meta_json, now, now),
                )
            else:
                updates, params = [], []
                if title:
                    updates.append("title = ?")
                    params.append(title)
                if model:
                    updates.append("model = ?")
                    params.append(model)
                if upstream_ref:
                    updates.append("upstream_ref = ?")
                    params.append(upstream_ref)
                if workspace_dir:
                    updates.append("workspace_dir = ?")
                    params.append(workspace_dir)
                if updates:
                    updates.append("updated_at = ?")
                    params.append(now)
                    params.append(sid)
                    conn.execute(f"UPDATE sessions SET {', '.join(updates)} WHERE id = ?", params)
            return sid

        return str(self._submit(_op, wait=True))

    # ── Core internal event writer + projection updater ──────────────────

    def _insert_event_tx(
        self,
        conn: sqlite3.Connection,
        session_id: str,
        ev: Event,
    ) -> tuple[int, bool]:
        """Insert event + update `messages` & `messages_fts` inside writer transaction.

        Returns `(seq, inserted)` where `inserted=False` means `source_key` hit idempotency.
        """
        if ev.kind == "msg.delta":
            raise ValueError("msg.delta must never be persisted to SQLite; use ActiveTurnBuffer")

        if ev.source_key:
            existing = conn.execute(
                "SELECT seq FROM events WHERE session_id = ? AND source_key = ?",
                (session_id, ev.source_key),
            ).fetchone()
            if existing is not None:
                return int(existing["seq"]), False

        srow = conn.execute("SELECT head_seq FROM sessions WHERE id = ?", (session_id,)).fetchone()
        if srow is None:
            now = ev.ts
            conn.execute(
                """INSERT INTO sessions (id, head_seq, created_at, updated_at)
                   VALUES (?, 0, ?, ?)""",
                (session_id, now, now),
            )
            head_seq = 0
        else:
            head_seq = int(srow["head_seq"])

        seq = head_seq + 1
        ev_id = make_ulid()
        payload_json = json.dumps(ev.payload, ensure_ascii=False)
        conn.execute(
            """INSERT INTO events
               (session_id, seq, id, turn_id, message_id, kind, source, source_key, payload_json, ts)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (session_id, seq, ev_id, ev.turn_id, ev.message_id, ev.kind,
             ev.source, ev.source_key, payload_json, ev.ts),
        )
        conn.execute(
            "UPDATE sessions SET head_seq = ?, updated_at = ? WHERE id = ?",
            (seq, ev.ts, session_id),
        )
        self._apply_projection_tx(conn, session_id, seq, ev)
        return seq, True

    def _upsert_fts_tx(
        self,
        conn: sqlite3.Connection,
        session_id: str,
        message_id: str,
        role: str,
        text_plain: str,
    ) -> None:
        conn.execute(
            "DELETE FROM messages_fts WHERE session_id = ? AND message_id = ?",
            (session_id, message_id),
        )
        if text_plain.strip():
            conn.execute(
                "INSERT INTO messages_fts (session_id, message_id, role, text_plain) VALUES (?, ?, ?, ?)",
                (session_id, message_id, role, text_plain),
            )

    def _apply_projection_tx(
        self,
        conn: sqlite3.Connection,
        session_id: str,
        seq: int,
        ev: Event,
    ) -> None:
        p = ev.payload
        if ev.kind == "msg.user" and ev.message_id:
            text = str(p.get("text") or "")
            parts = [{"kind": "text", "text": text}]
            if p.get("attachments"):
                parts.append({"kind": "attachments", "items": p["attachments"]})
            conn.execute(
                """INSERT INTO messages
                   (session_id, message_id, turn_id, role, status, parts_json, text_plain,
                    model, source, seq_start, seq_end, created_at, updated_at)
                   VALUES (?, ?, ?, 'user', 'final', ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(session_id, message_id) DO UPDATE SET
                     parts_json = excluded.parts_json,
                     text_plain = excluded.text_plain,
                     seq_end = excluded.seq_end,
                     updated_at = excluded.updated_at""",
                (session_id, ev.message_id, ev.turn_id, json.dumps(parts, ensure_ascii=False),
                 text, str(p.get("model") or ""), ev.source, seq, seq, ev.ts, ev.ts),
            )
            self._upsert_fts_tx(conn, session_id, ev.message_id, "user", text)
            # Auto-populate empty session title from first user message
            if text.strip():
                conn.execute(
                    "UPDATE sessions SET title = ? WHERE id = ? AND title = ''",
                    (text.strip()[:80], session_id),
                )
            return

        if ev.kind == "turn.start" and ev.message_id:
            conn.execute(
                """INSERT OR IGNORE INTO messages
                   (session_id, message_id, turn_id, role, status, parts_json, text_plain,
                    model, source, seq_start, seq_end, created_at, updated_at)
                   VALUES (?, ?, ?, 'assistant', 'running', '[]', '', ?, ?, ?, ?, ?, ?)""",
                (session_id, ev.message_id, ev.turn_id, str(p.get("model") or ""),
                 ev.source, seq, seq, ev.ts, ev.ts),
            )
            return

        if ev.kind in ("msg.part", "tool.call", "tool.result", "msg.final", "error") and ev.message_id:
            row = conn.execute(
                "SELECT parts_json, text_plain, status, model, seq_start, created_at FROM messages WHERE session_id = ? AND message_id = ?",
                (session_id, ev.message_id),
            ).fetchone()
            if row is None:
                parts: list[dict[str, Any]] = []
                text_plain = ""
                status = "running"
                model = str(p.get("model") or "")
                seq_start = seq
                created_at = ev.ts
            else:
                parts = json.loads(row["parts_json"])
                text_plain = row["text_plain"]
                status = row["status"]
                model = row["model"] or str(p.get("model") or "")
                seq_start = int(row["seq_start"])
                created_at = float(row["created_at"])

            if ev.kind == "msg.part":
                part_idx = p.get("part_idx")
                part_kind = str(p.get("part_kind") or "text")
                text = str(p.get("text") or "")
                # Idempotent by part_idx if already present
                replaced = False
                if part_idx is not None:
                    for i, existing in enumerate(parts):
                        if existing.get("kind") == part_kind and existing.get("part_idx") == part_idx:
                            parts[i] = {"kind": part_kind, "part_idx": part_idx, "text": text, "seq": seq}
                            replaced = True
                            break
                if not replaced:
                    parts.append({"kind": part_kind, "part_idx": part_idx, "text": text, "seq": seq})
                text_plain = "".join(x.get("text", "") for x in parts if x.get("kind") == "text")
            elif ev.kind == "tool.call":
                parts.append({
                    "kind": "tool_call",
                    "call_id": p.get("call_id") or make_ulid(),
                    "name": p.get("name") or "",
                    "args": p.get("args") or {},
                    "seq": seq,
                })
            elif ev.kind == "tool.result":
                parts.append({
                    "kind": "tool_result",
                    "call_id": p.get("call_id") or "",
                    "name": p.get("name") or "",
                    "ok": bool(p.get("ok", True)),
                    "summary": str(p.get("summary") or ""),
                    "artifact_path": p.get("artifact_path"),
                    "seq": seq,
                })
            elif ev.kind == "error":
                parts.append({"kind": "error", "message": str(p.get("message") or ""), "seq": seq})
            elif ev.kind == "msg.final":
                status = str(p.get("status") or "final")
                if status not in TERMINAL_TURN_STATUSES:
                    status = "final"
                final_text = p.get("text")
                if isinstance(final_text, str) and final_text:
                    # Only append final text if parts don't already contain text parts
                    has_text_parts = any(x.get("kind") == "text" for x in parts)
                    if not has_text_parts:
                        parts.append({"kind": "text", "part_idx": 0, "text": final_text, "seq": seq})
                        text_plain = final_text
                    elif len(final_text) > len(text_plain):
                        text_plain = final_text

            conn.execute(
                """INSERT INTO messages
                   (session_id, message_id, turn_id, role, status, parts_json, text_plain,
                    model, source, seq_start, seq_end, created_at, updated_at)
                   VALUES (?, ?, ?, 'assistant', ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(session_id, message_id) DO UPDATE SET
                     status = excluded.status,
                     parts_json = excluded.parts_json,
                     text_plain = excluded.text_plain,
                     model = CASE WHEN excluded.model != '' THEN excluded.model ELSE messages.model END,
                     seq_end = excluded.seq_end,
                     updated_at = excluded.updated_at""",
                (session_id, ev.message_id, ev.turn_id, status,
                 json.dumps(parts, ensure_ascii=False), text_plain, model,
                 ev.source, seq_start, seq, created_at, ev.ts),
            )
            if ev.kind in ("msg.part", "msg.final"):
                self._upsert_fts_tx(conn, session_id, ev.message_id, "assistant", text_plain)
            return

        if ev.kind == "runtime.switch":
            rt = str(p.get("runtime") or "")
            mdl = str(p.get("model") or "")
            owner = str(p.get("context_owner") or "")
            uref = str(p.get("upstream_ref") or "")
            conn.execute(
                """UPDATE sessions
                   SET runtime = CASE WHEN ? != '' THEN ? ELSE runtime END,
                       model = CASE WHEN ? != '' THEN ? ELSE model END,
                       context_owner = CASE WHEN ? != '' THEN ? ELSE context_owner END,
                       upstream_ref = CASE WHEN ? != '' THEN ? ELSE upstream_ref END,
                       updated_at = ?
                   WHERE id = ?""",
                (rt, rt, mdl, mdl, owner, owner, uref, uref, ev.ts, session_id),
            )
            return

        if ev.kind == "approval.req":
            req_id = str(p.get("req_id") or make_ulid())
            conn.execute(
                """INSERT OR IGNORE INTO approvals
                   (req_id, session_id, turn_id, tool_name, risk_level, summary, status, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)""",
                (req_id, session_id, ev.turn_id, str(p.get("tool_name") or ""),
                 str(p.get("risk_level") or "high"), str(p.get("summary") or ""), ev.ts),
            )
            return

        if ev.kind == "approval.res":
            req_id = str(p.get("req_id") or "")
            st = str(p.get("status") or ("approved" if p.get("approved") else "denied"))
            if req_id:
                conn.execute(
                    "UPDATE approvals SET status = ?, resolved_at = ? WHERE req_id = ? AND status = 'pending'",
                    (st, ev.ts, req_id),
                )

    # ── Single-flight Turn API ───────────────────────────────────────────

    def begin_turn(
        self,
        session_id: str,
        *,
        user_text: str,
        client_msg_id: str | None = None,
        runtime: str = "acp",
        model: str = "",
        source: str = "web",
        attachments: list[dict[str, Any]] | None = None,
        jsonl_anchor: dict[str, Any] | None = None,
        workspace_dir: str = "",
    ) -> dict[str, Any]:
        """Atomically start a turn (idempotent on `client_msg_id`, single-flight per session)."""
        cmsg_id = (client_msg_id or "").strip() or make_ulid()
        now = time.time()

        def _op(conn: sqlite3.Connection) -> dict[str, Any]:
            # 1. Idempotency check on client_msg_id outbox
            existing = conn.execute(
                "SELECT turn_id, user_message_id, assistant_message_id, status FROM outbox WHERE session_id = ? AND client_msg_id = ?",
                (session_id, cmsg_id),
            ).fetchone()
            if existing is not None:
                return {
                    "deduplicated": True,
                    "session_id": session_id,
                    "client_msg_id": cmsg_id,
                    "turn_id": existing["turn_id"],
                    "user_message_id": existing["user_message_id"],
                    "assistant_message_id": existing["assistant_message_id"],
                    "status": existing["status"],
                }

            # 2. Ensure session & enforce single-flight
            srow = conn.execute(
                "SELECT in_flight_turn_id, head_seq FROM sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
            if srow is None:
                conn.execute(
                    """INSERT INTO sessions
                       (id, runtime, model, context_owner, workspace_dir, head_seq, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, 0, ?, ?)""",
                    (session_id, runtime, model,
                     "upstream" if runtime == "acp" else "ledger",
                     workspace_dir, now, now),
                )
            elif srow["in_flight_turn_id"]:
                raise SessionBusyError(
                    f"Session {session_id} already has in-flight turn {srow['in_flight_turn_id']}"
                )

            turn_id = make_ulid()
            user_msg_id = make_ulid()
            asst_msg_id = make_ulid()

            conn.execute(
                """INSERT INTO outbox
                   (session_id, client_msg_id, turn_id, user_message_id, assistant_message_id, status, created_at)
                   VALUES (?, ?, ?, ?, ?, 'acked', ?)""",
                (session_id, cmsg_id, turn_id, user_msg_id, asst_msg_id, now),
            )
            conn.execute(
                "UPDATE sessions SET in_flight_turn_id = ?, runtime = ?, model = ?, updated_at = ? WHERE id = ?",
                (turn_id, runtime, model, now, session_id),
            )

            seq_user, _ = self._insert_event_tx(
                conn,
                session_id,
                Event(
                    kind="msg.user",
                    turn_id=turn_id,
                    message_id=user_msg_id,
                    payload={
                        "text": user_text,
                        "client_msg_id": cmsg_id,
                        "model": model,
                        "attachments": attachments or [],
                    },
                    source_key=f"msg.user:{cmsg_id}",
                    source=source,
                    ts=now,
                ),
            )
            seq_start, _ = self._insert_event_tx(
                conn,
                session_id,
                Event(
                    kind="turn.start",
                    turn_id=turn_id,
                    message_id=asst_msg_id,
                    payload={
                        "client_msg_id": cmsg_id,
                        "runtime": runtime,
                        "model": model,
                        "jsonl_anchor": jsonl_anchor,
                        "workspace_dir": workspace_dir,
                    },
                    source_key=f"turn.start:{turn_id}",
                    source=source,
                    ts=now,
                ),
            )
            return {
                "deduplicated": False,
                "session_id": session_id,
                "client_msg_id": cmsg_id,
                "turn_id": turn_id,
                "user_message_id": user_msg_id,
                "assistant_message_id": asst_msg_id,
                "seq_start": seq_start,
                "seq_user": seq_user,
                "status": "running",
            }

        res = self._submit(_op, wait=True, count_events=2)
        if not res["deduplicated"]:
            with self._buf_lock:
                self._active_buffers[session_id] = ActiveTurnBuffer(
                    session_id, res["turn_id"], res["assistant_message_id"]
                )
                self._in_flight_count += 1
        return res

    def get_active_buffer(self, session_id: str) -> ActiveTurnBuffer | None:
        with self._buf_lock:
            return self._active_buffers.get(session_id)

    def append_delta(self, session_id: str, text: str, kind: str = "text") -> tuple[int, int] | None:
        buf = self.get_active_buffer(session_id)
        if buf is None:
            return None
        return buf.append_delta(text, kind=kind)

    def flush_active_parts(self, session_id: str, *, source: str = "web", wait: bool = False) -> list[int]:
        """Flush buffered text/think segments into `msg.part` at tool/turn boundaries."""
        buf = self.get_active_buffer(session_id)
        if buf is None:
            return []
        sealed = buf.pop_sealable_parts()
        if not sealed:
            return []

        def _op(conn: sqlite3.Connection) -> list[dict[str, Any]]:
            out: list[dict[str, Any]] = []
            for p in sealed:
                ev = Event(
                    kind="msg.part",
                    turn_id=buf.turn_id,
                    message_id=buf.assistant_message_id,
                    payload={
                        "part_idx": p["part_idx"],
                        "part_kind": p["kind"],
                        "text": p["text"],
                    },
                    source_key=f"msg.part:{buf.turn_id}:{p['kind']}:{p['part_idx']}",
                    source=source,
                )
                seq, inserted = self._insert_event_tx(conn, session_id, ev)
                buf.attach_target_seq(p["part_idx"], seq)
                out.append({
                    "part_idx": p["part_idx"],
                    "part_kind": p["kind"],
                    "text": p["text"],
                    "seq": seq,
                    "inserted": inserted,
                    "turn_id": buf.turn_id,
                    "message_id": buf.assistant_message_id,
                    "source": source,
                })
            return out

        def _on_done(rows: list[dict[str, Any]]) -> None:
            if not rows:
                return
            buf.mark_committed(max(r["seq"] for r in rows))
            obs = self._part_observer
            if obs is not None:
                for r in rows:
                    if not r.get("inserted", True):
                        continue
                    try:
                        obs(
                            session_id,
                            {
                                "type": "event",
                                "seq": r["seq"],
                                "kind": "msg.part",
                                "turn_id": r["turn_id"],
                                "message_id": r["message_id"],
                                "source": r["source"],
                                "payload": {
                                    "part_idx": r["part_idx"],
                                    "part_kind": r["part_kind"],
                                    "text": r["text"],
                                },
                            },
                        )
                    except Exception:
                        pass

        if wait:
            rows = self._submit(_op, wait=True, count_events=len(sealed))
            _on_done(rows)
            return [r["seq"] for r in rows]
        self._submit(_op, wait=False, on_done=_on_done, count_events=len(sealed))
        return []

    def append_event(self, session_id: str, ev: Event, *, wait: bool = True) -> tuple[int, bool]:
        """Persist a coarse-grained event (never `msg.delta`)."""
        if ev.kind == "msg.delta":
            raise ValueError("Use append_delta() for streaming deltas")
        res = self._submit(
            lambda conn: self._insert_event_tx(conn, session_id, ev),
            wait=wait,
            count_events=1,
        )
        return res if wait else (0, True)

    def append_events_batch(self, session_id: str, events: list[Event]) -> int:
        """Persist a batch of coarse events inside a single writer transaction. Returns inserted count."""
        if not events:
            return 0
        for ev in events:
            if ev.kind == "msg.delta":
                raise ValueError("Use append_delta() for streaming deltas")

        def _op(conn: sqlite3.Connection) -> int:
            inserted = 0
            for ev in events:
                _, ok = self._insert_event_tx(conn, session_id, ev)
                if ok:
                    inserted += 1
            return inserted

        return int(self._submit(_op, wait=True, count_events=len(events)))

    def end_turn(
        self,
        session_id: str,
        turn_id: str,
        *,
        status: str = "final",
        final_text: str | None = None,
        source: str = "web",
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if status not in TERMINAL_TURN_STATUSES:
            status = "failed"
        self.flush_active_parts(session_id, source=source, wait=True)
        buf = self.get_active_buffer(session_id)
        asst_msg_id = buf.assistant_message_id if (buf and buf.turn_id == turn_id) else None
        now = time.time()

        def _op(conn: sqlite3.Connection) -> dict[str, Any]:
            mid = asst_msg_id
            if not mid:
                row = conn.execute(
                    "SELECT message_id FROM messages WHERE session_id = ? AND turn_id = ? AND role = 'assistant' LIMIT 1",
                    (session_id, turn_id),
                ).fetchone()
                mid = row["message_id"] if row else make_ulid()

            seq_final, _ = self._insert_event_tx(
                conn,
                session_id,
                Event(
                    kind="msg.final",
                    turn_id=turn_id,
                    message_id=mid,
                    payload={"status": status, "text": final_text},
                    source_key=f"msg.final:{turn_id}",
                    source=source,
                    ts=now,
                ),
            )
            end_payload = {"status": status}
            if extra:
                end_payload.update(extra)
            seq_end, _ = self._insert_event_tx(
                conn,
                session_id,
                Event(
                    kind="turn.end",
                    turn_id=turn_id,
                    message_id=mid,
                    payload=end_payload,
                    source_key=f"turn.end:{turn_id}",
                    source=source,
                    ts=now,
                ),
            )
            conn.execute(
                "UPDATE sessions SET in_flight_turn_id = NULL, updated_at = ? WHERE id = ? AND in_flight_turn_id = ?",
                (now, session_id, turn_id),
            )
            conn.execute(
                "DELETE FROM workspace_locks WHERE session_id = ? AND turn_id = ?",
                (session_id, turn_id),
            )
            # Expire any unresolved approvals belonging to this terminated turn
            conn.execute(
                "UPDATE approvals SET status = 'expired', resolved_at = ? WHERE session_id = ? AND turn_id = ? AND status = 'pending'",
                (now, session_id, turn_id),
            )
            return {"seq_final": seq_final, "seq_end": seq_end, "status": status, "message_id": mid}

        res = self._submit(_op, wait=True, count_events=2)
        with self._buf_lock:
            cur = self._active_buffers.get(session_id)
            if cur is not None and cur.turn_id == turn_id:
                del self._active_buffers[session_id]
                self._in_flight_count = max(0, self._in_flight_count - 1)
        return res

    # ── Crash recovery & two-phase sync cursors ──────────────────────────

    def recover_on_startup(self) -> dict[str, int]:
        """Clean up dangling `in_flight` turns, workspace locks, and pending approvals."""
        now = time.time()

        def _op(conn: sqlite3.Connection) -> dict[str, int]:
            dangling = conn.execute(
                "SELECT id, in_flight_turn_id FROM sessions WHERE in_flight_turn_id IS NOT NULL"
            ).fetchall()
            recovered_turns = 0
            for row in dangling:
                sid = row["id"]
                tid = row["in_flight_turn_id"]
                mrow = conn.execute(
                    "SELECT message_id FROM messages WHERE session_id = ? AND turn_id = ? AND role = 'assistant' LIMIT 1",
                    (sid, tid),
                ).fetchone()
                mid = mrow["message_id"] if mrow else make_ulid()
                self._insert_event_tx(
                    conn,
                    sid,
                    Event(
                        kind="msg.final",
                        turn_id=tid,
                        message_id=mid,
                        payload={"status": "interrupted"},
                        source_key=f"msg.final:{tid}",
                        source="web",
                        ts=now,
                    ),
                )
                self._insert_event_tx(
                    conn,
                    sid,
                    Event(
                        kind="turn.end",
                        turn_id=tid,
                        message_id=mid,
                        payload={"status": "interrupted", "reason": "startup_recovery"},
                        source_key=f"turn.end:{tid}",
                        source="web",
                        ts=now,
                    ),
                )
                conn.execute(
                    "UPDATE sessions SET in_flight_turn_id = NULL, updated_at = ? WHERE id = ?",
                    (now, sid),
                )
                recovered_turns += 1

            cur = conn.execute(
                "UPDATE approvals SET status = 'expired', resolved_at = ? WHERE status = 'pending'",
                (now,),
            )
            expired_approvals = cur.rowcount or 0
            conn.execute("DELETE FROM workspace_locks")
            return {
                "recovered_turns": recovered_turns,
                "expired_approvals": expired_approvals,
            }

        res = self._submit(_op, wait=True)
        with self._buf_lock:
            self._active_buffers.clear()
            self._in_flight_count = 0
        return res

    def begin_sync_cursor(self, session_id: str, upstream_ref: str, pending_seq: int) -> dict[str, Any]:
        """Phase 1 of two-phase cursor advance: record `pending_seq` without moving `synced_seq`."""
        now = time.time()

        def _op(conn: sqlite3.Connection) -> dict[str, Any]:
            row = conn.execute(
                "SELECT synced_seq FROM sync_cursors WHERE session_id = ? AND upstream_ref = ?",
                (session_id, upstream_ref),
            ).fetchone()
            synced = int(row["synced_seq"]) if row else 0
            conn.execute(
                """INSERT INTO sync_cursors (session_id, upstream_ref, synced_seq, pending_seq, state, updated_at)
                   VALUES (?, ?, ?, ?, 'pending', ?)
                   ON CONFLICT(session_id, upstream_ref) DO UPDATE SET
                     pending_seq = excluded.pending_seq,
                     state = 'pending',
                     updated_at = excluded.updated_at""",
                (session_id, upstream_ref, synced, int(pending_seq), now),
            )
            return {"synced_seq": synced, "pending_seq": int(pending_seq), "state": "pending"}

        return self._submit(_op, wait=True)

    def commit_sync_cursor(self, session_id: str, upstream_ref: str) -> dict[str, Any]:
        """Phase 2: advance `synced_seq = pending_seq` only after `turn.end(final)`."""
        now = time.time()

        def _op(conn: sqlite3.Connection) -> dict[str, Any]:
            row = conn.execute(
                "SELECT synced_seq, pending_seq FROM sync_cursors WHERE session_id = ? AND upstream_ref = ?",
                (session_id, upstream_ref),
            ).fetchone()
            if row is None:
                return {"synced_seq": 0, "pending_seq": 0, "state": "idle"}
            new_synced = max(int(row["synced_seq"]), int(row["pending_seq"]))
            conn.execute(
                """UPDATE sync_cursors
                   SET synced_seq = ?, pending_seq = ?, state = 'idle', updated_at = ?
                   WHERE session_id = ? AND upstream_ref = ?""",
                (new_synced, new_synced, now, session_id, upstream_ref),
            )
            return {"synced_seq": new_synced, "pending_seq": new_synced, "state": "idle"}

        return self._submit(_op, wait=True)

    def get_sync_cursor(self, session_id: str, upstream_ref: str) -> dict[str, Any]:
        conn = self._open_conn(readonly=True)
        try:
            row = conn.execute(
                "SELECT synced_seq, pending_seq, state FROM sync_cursors WHERE session_id = ? AND upstream_ref = ?",
                (session_id, upstream_ref),
            ).fetchone()
            if row is None:
                return {"synced_seq": 0, "pending_seq": 0, "state": "idle"}
            return dict(row)
        finally:
            conn.close()

    # ── Read queries (WAL concurrent readers) ────────────────────────────

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        conn = self._open_conn(readonly=True)
        try:
            row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def list_sessions(self, limit: int = 100) -> list[dict[str, Any]]:
        conn = self._open_conn(readonly=True)
        try:
            rows = conn.execute(
                "SELECT * FROM sessions ORDER BY updated_at DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def get_events_after(self, session_id: str, after_seq: int = 0, limit: int = 500) -> list[dict[str, Any]]:
        conn = self._open_conn(readonly=True)
        try:
            rows = conn.execute(
                """SELECT session_id, seq, id, turn_id, message_id, kind, source, source_key, payload_json, ts
                   FROM events WHERE session_id = ? AND seq > ? ORDER BY seq ASC LIMIT ?""",
                (session_id, int(after_seq), int(limit)),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["payload"] = json.loads(d.pop("payload_json"))
                out.append(d)
            return out
        finally:
            conn.close()

    def get_messages(self, session_id: str) -> list[dict[str, Any]]:
        conn = self._open_conn(readonly=True)
        try:
            rows = conn.execute(
                """SELECT session_id, message_id, turn_id, role, status, parts_json, text_plain,
                          model, source, seq_start, seq_end, created_at, updated_at
                   FROM messages WHERE session_id = ? ORDER BY seq_start ASC""",
                (session_id,),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["parts"] = json.loads(d.pop("parts_json"))
                out.append(d)
            return out
        finally:
            conn.close()

    def search_messages(self, query: str, limit: int = 20) -> list[dict[str, Any]]:
        conn = self._open_conn(readonly=True)
        try:
            rows = conn.execute(
                """SELECT session_id, message_id, role, snippet(messages_fts, 3, '[', ']', '...', 16) AS snippet
                   FROM messages_fts WHERE messages_fts MATCH ? LIMIT ?""",
                (query, int(limit)),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def get_catchup(self, session_id: str, last_seen_seq: int = 0) -> dict[str, Any]:
        """Unified reconnect response: SQLite events > last_seen_seq + ActiveTurnBuffer snapshot."""
        events = self.get_events_after(session_id, after_seq=last_seen_seq)
        max_db_seq = events[-1]["seq"] if events else last_seen_seq
        buf = self.get_active_buffer(session_id)
        snapshot = buf.build_catchup_snapshot(max_db_seq) if buf is not None else None
        return {
            "session_id": session_id,
            "last_seen_seq": last_seen_seq,
            "events": events,
            "catchup_snapshot": snapshot,
        }
