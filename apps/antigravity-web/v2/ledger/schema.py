"""Closed event whitelist, ULID generator, file anchors, and SQLite WAL+FTS5 DDL."""

from __future__ import annotations

import hashlib
import os
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any

# Closed 17-event whitelist agreed by Neon + AWS Quick + Carbon.
# Note: `msg.delta` is memory-only (never persisted to SQLite events table).
EVENT_KINDS: frozenset[str] = frozenset({
    "turn.start",
    "turn.end",
    "msg.user",
    "msg.delta",
    "msg.part",
    "msg.final",
    "tool.call",
    "tool.result",
    "approval.req",
    "approval.res",
    "steer",
    "runtime.switch",
    "sync.inject",
    "compaction",
    "checkpoint",
    "usage",
    "error",
})

TERMINAL_TURN_STATUSES: frozenset[str] = frozenset({
    "final",
    "interrupted",
    "recovered",
    "failed",
})

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_ULID_LOCK = threading.Lock()
_LAST_MS = 0
_LAST_RAND = 0


def _encode_base32(val: int, length: int) -> str:
    chars = []
    for _ in range(length):
        chars.append(_CROCKFORD[val & 31])
        val >>= 5
    return "".join(reversed(chars))


def make_ulid() -> str:
    """Monotonic 26-char Crockford Base32 ULID (thread-safe)."""
    global _LAST_MS, _LAST_RAND
    with _ULID_LOCK:
        ms = int(time.time() * 1000)
        if ms <= _LAST_MS:
            ms = _LAST_MS
            _LAST_RAND = (_LAST_RAND + 1) & ((1 << 80) - 1)
        else:
            _LAST_MS = ms
            _LAST_RAND = secrets.randbits(80)
        return _encode_base32(ms, 10) + _encode_base32(_LAST_RAND, 16)


def upstream_ref_acp(email: str, acp_sid: str) -> str:
    """Privacy-safe upstream session identifier (never stores plaintext email)."""
    norm = (email or "").strip().lower()
    ehash = hashlib.sha1(norm.encode("utf-8")).hexdigest()[:10] if norm else "anon000000"
    sid = (acp_sid or "").strip() or "none"
    return f"acp:{ehash}:{sid}"


def compute_file_anchor(path: str | os.PathLike[str]) -> dict[str, Any]:
    """Content-based byte-offset anchor resistant to Android/proot inode drift."""
    p = os.fspath(path)
    if not os.path.exists(p):
        return {
            "path": p,
            "byte_offset": 0,
            "head_64b_sha256": "",
            "offset_prev_64b_sha256": "",
        }
    with open(p, "rb") as f:
        f.seek(0, os.SEEK_END)
        size = f.tell()
        f.seek(0)
        head = f.read(min(64, size))
        prev_start = max(0, size - 64)
        f.seek(prev_start)
        prev = f.read(size - prev_start)
    return {
        "path": p,
        "byte_offset": size,
        "head_64b_sha256": hashlib.sha256(head).hexdigest() if head else "",
        "offset_prev_64b_sha256": hashlib.sha256(prev).hexdigest() if prev else "",
    }


def verify_file_anchor(path: str | os.PathLike[str], anchor: dict[str, Any]) -> bool:
    """Verify that a file has not been rewritten/truncated before `byte_offset`."""
    p = os.fspath(path)
    offset = int(anchor.get("byte_offset", 0))
    if offset == 0:
        return True
    if not os.path.exists(p):
        return False
    try:
        with open(p, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            if size < offset:
                return False
            f.seek(0)
            head = f.read(min(64, offset))
            prev_start = max(0, offset - 64)
            f.seek(prev_start)
            prev = f.read(offset - prev_start)
    except OSError:
        return False
    h_head = hashlib.sha256(head).hexdigest() if head else ""
    h_prev = hashlib.sha256(prev).hexdigest() if prev else ""
    return (
        h_head == (anchor.get("head_64b_sha256") or "")
        and h_prev == (anchor.get("offset_prev_64b_sha256") or "")
    )


@dataclass(frozen=True)
class Event:
    kind: str
    turn_id: str
    message_id: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)
    source_key: str | None = None
    source: str = "web"
    ts: float = field(default_factory=time.time)

    def __post_init__(self) -> None:
        if self.kind not in EVENT_KINDS:
            raise ValueError(f"Unknown event kind: {self.kind!r}")


SCHEMA_DDL = """
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL DEFAULT '',
    runtime TEXT NOT NULL DEFAULT 'acp',
    model TEXT NOT NULL DEFAULT '',
    context_owner TEXT NOT NULL DEFAULT 'upstream',
    upstream_ref TEXT NOT NULL DEFAULT '',
    workspace_dir TEXT NOT NULL DEFAULT '',
    parent_session_id TEXT,
    fork_seq INTEGER,
    head_seq INTEGER NOT NULL DEFAULT 0,
    in_flight_turn_id TEXT,
    jsonl_watermark INTEGER NOT NULL DEFAULT 0,
    meta_json TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    session_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    id TEXT NOT NULL,
    turn_id TEXT NOT NULL,
    message_id TEXT,
    kind TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'web',
    source_key TEXT,
    payload_json TEXT NOT NULL DEFAULT '{}',
    ts REAL NOT NULL,
    PRIMARY KEY (session_id, seq)
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_events_source_key
    ON events(session_id, source_key)
    WHERE source_key IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_events_turn
    ON events(session_id, turn_id, seq);

CREATE TABLE IF NOT EXISTS messages (
    session_id TEXT NOT NULL,
    message_id TEXT NOT NULL,
    turn_id TEXT NOT NULL,
    role TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'running',
    parts_json TEXT NOT NULL DEFAULT '[]',
    text_plain TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'web',
    seq_start INTEGER NOT NULL DEFAULT 0,
    seq_end INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY (session_id, message_id)
);

CREATE INDEX IF NOT EXISTS idx_messages_order
    ON messages(session_id, seq_start);

CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
    session_id UNINDEXED,
    message_id UNINDEXED,
    role UNINDEXED,
    text_plain
);

CREATE TABLE IF NOT EXISTS sync_cursors (
    session_id TEXT NOT NULL,
    upstream_ref TEXT NOT NULL,
    synced_seq INTEGER NOT NULL DEFAULT 0,
    pending_seq INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL DEFAULT 'idle',
    updated_at REAL NOT NULL,
    PRIMARY KEY (session_id, upstream_ref)
);

CREATE TABLE IF NOT EXISTS outbox (
    session_id TEXT NOT NULL,
    client_msg_id TEXT NOT NULL,
    turn_id TEXT NOT NULL,
    user_message_id TEXT NOT NULL,
    assistant_message_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at REAL NOT NULL,
    PRIMARY KEY (session_id, client_msg_id)
);

CREATE TABLE IF NOT EXISTS approvals (
    req_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    turn_id TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    risk_level TEXT NOT NULL,
    summary TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at REAL NOT NULL,
    resolved_at REAL
);

CREATE INDEX IF NOT EXISTS idx_approvals_session
    ON approvals(session_id, status);

CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'queued',
    lease_owner TEXT,
    lease_until REAL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    result_json TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS workspace_locks (
    workspace_dir TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    turn_id TEXT NOT NULL,
    acquired_at REAL NOT NULL
);
"""
