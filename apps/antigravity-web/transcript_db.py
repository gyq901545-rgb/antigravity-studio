"""SQLite WAL Transcript & Event Ledger for antigravity-web.

Surgically replaces full-file multi-MB JSON rewrites (`transcripts/*.json`) with:
- O(1) append-only message inserts in SQLite WAL (`cache_size=-2000`, `mmap_size=0`)
- FTS5 millisecond full-text search across all sessions
- Ordered per-session `turn_events` (seq-indexed) for iPad reconnect delta catch-up
- Idempotent one-time cold migration from legacy `transcripts/*.json` (keeps originals untouched)
"""

from __future__ import annotations

import glob
import json
import os
import sqlite3
import threading
import time
from typing import Any

from session_titles import safe_session_title


class TranscriptDB:
    def __init__(self, db_path: str, legacy_dir: str | None = None):
        self.db_path = db_path
        self.legacy_dir = legacy_dir
        self._lock = threading.RLock()
        os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
        self._conn = sqlite3.connect(db_path, check_same_thread=False, timeout=15.0)
        self._conn.row_factory = sqlite3.Row
        self._init_pragmas_and_schema()
        if legacy_dir and os.path.isdir(legacy_dir):
            self.migrate_legacy_dir(legacy_dir)

    def _init_pragmas_and_schema(self) -> None:
        with self._lock:
            c = self._conn
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA synchronous=NORMAL")
            c.execute("PRAGMA busy_timeout=5000")
            c.execute("PRAGMA cache_size=-2000")
            c.execute("PRAGMA mmap_size=0")
            c.execute("PRAGMA temp_store=MEMORY")
            c.executescript(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    sid TEXT PRIMARY KEY,
                    updated_at INTEGER NOT NULL DEFAULT 0,
                    title TEXT NOT NULL DEFAULT '',
                    relay INTEGER NOT NULL DEFAULT 0,
                    msg_count INTEGER NOT NULL DEFAULT 0,
                    alias_acp TEXT NOT NULL DEFAULT '',
                    hist_acp_json TEXT NOT NULL DEFAULT '[]',
                    usage_json TEXT NOT NULL DEFAULT '{}',
                    extras_json TEXT NOT NULL DEFAULT '{}'
                );
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    sid TEXT NOT NULL,
                    seq INTEGER NOT NULL,
                    role TEXT NOT NULL DEFAULT '',
                    ts INTEGER NOT NULL DEFAULT 0,
                    text_plain TEXT NOT NULL DEFAULT '',
                    payload_json TEXT NOT NULL,
                    UNIQUE(sid, seq)
                );
                CREATE INDEX IF NOT EXISTS idx_messages_sid_seq ON messages(sid, seq);
                CREATE TABLE IF NOT EXISTS turn_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    sid TEXT NOT NULL,
                    seq INTEGER NOT NULL,
                    kind TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    ts REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_turn_events_sid_seq ON turn_events(sid, seq);
                CREATE TABLE IF NOT EXISTS kv_meta (
                    k TEXT PRIMARY KEY,
                    v TEXT NOT NULL
                );
                """
            )
            try:
                c.execute(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts
                    USING fts5(sid UNINDEXED, seq UNINDEXED, text_plain, tokenize='unicode61')
                    """
                )
                self._has_fts = True
            except Exception:
                self._has_fts = False
            c.commit()

    @staticmethod
    def _safe_sid(sid: str) -> str:
        return "".join(ch for ch in (sid or "x") if ch.isalnum() or ch in "-_")[:80]

    @staticmethod
    def _extract_session_fields(d: dict[str, Any]) -> tuple[str, int, str, list[str], dict[str, Any], dict[str, Any]]:
        msgs = d.get("messages") or []
        title = ""
        relay = 0
        for m in msgs:
            if not isinstance(m, dict):
                continue
            if m.get("relay"):
                relay = 1
            if not title and m.get("role") == "user":
                t = str(m.get("text") or "").strip().splitlines()
                if t:
                    title = safe_session_title(t[0].strip(), 60)
        alias_acp = str(d.get("acpSessionId") or "")
        hist_acp = []
        for x in list(d.get("acpSessionHistory") or []) + list(d.get("acpRewoundNativeSids") or []):
            sx = str(x or "")
            if sx and sx not in hist_acp:
                hist_acp.append(sx)
        usage = d.get("usage") if isinstance(d.get("usage"), dict) else {}
        extras = {k: v for k, v in d.items() if k not in ("messages", "usage")}
        return title, relay, alias_acp, hist_acp, usage, extras

    def migrate_legacy_dir(self, legacy_dir: str) -> int:
        """Idempotently import any legacy transcripts/*.json not yet present in SQLite WAL."""
        migrated = 0
        with self._lock:
            existing = {
                row[0] for row in self._conn.execute("SELECT sid FROM sessions").fetchall()
            }
        for fp in sorted(glob.glob(os.path.join(legacy_dir, "*.json"))):
            sid = os.path.basename(fp)[:-5]
            if not sid or sid in existing:
                continue
            try:
                with open(fp, encoding="utf-8") as f:
                    d = json.load(f)
                if not isinstance(d, dict):
                    continue
                mtime = int(os.path.getmtime(fp))
                self.save_transcript(sid, d, updated_at=mtime)
                migrated += 1
            except Exception:
                continue
        return migrated

    def load_transcript(self, sid: str) -> dict[str, Any]:
        safe = self._safe_sid(sid)
        with self._lock:
            row = self._conn.execute(
                "SELECT usage_json, extras_json FROM sessions WHERE sid = ?",
                (safe,),
            ).fetchone()
            if not row:
                return {"messages": [], "usage": {}}
            try:
                usage = json.loads(row["usage_json"] or "{}")
            except Exception:
                usage = {}
            try:
                extras = json.loads(row["extras_json"] or "{}")
            except Exception:
                extras = {}
            msg_rows = self._conn.execute(
                "SELECT payload_json FROM messages WHERE sid = ? ORDER BY seq ASC",
                (safe,),
            ).fetchall()
        msgs = []
        for mr in msg_rows:
            try:
                msgs.append(json.loads(mr["payload_json"]))
            except Exception:
                continue
        out = dict(extras) if isinstance(extras, dict) else {}
        out["messages"] = msgs
        out["usage"] = usage if isinstance(usage, dict) else {}
        return out

    def load_session_meta(self, sid: str) -> dict[str, Any] | None:
        """O(1) session metadata & usage lookup without scanning/parsing messages."""
        safe = self._safe_sid(sid)
        with self._lock:
            row = self._conn.execute(
                "SELECT usage_json, extras_json FROM sessions WHERE sid = ?",
                (safe,),
            ).fetchone()
        if not row:
            return None
        try:
            usage = json.loads(row["usage_json"] or "{}")
        except Exception:
            usage = {}
        try:
            extras = json.loads(row["extras_json"] or "{}")
        except Exception:
            extras = {}
        out = dict(extras) if isinstance(extras, dict) else {}
        out["usage"] = usage if isinstance(usage, dict) else {}
        return out

    def update_session_extras(self, sid: str, patch: dict[str, Any]) -> None:
        """O(1) update of sessions.extras_json fields without touching messages table."""
        if not sid or not isinstance(patch, dict) or not patch:
            return
        safe = self._safe_sid(sid)
        now = int(time.time())
        with self._lock:
            row = self._conn.execute(
                "SELECT extras_json FROM sessions WHERE sid = ?",
                (safe,),
            ).fetchone()
            if row:
                try:
                    extras = json.loads(row["extras_json"] or "{}")
                    if not isinstance(extras, dict):
                        extras = {}
                except Exception:
                    extras = {}
                extras.update(patch)
                self._conn.execute(
                    "UPDATE sessions SET extras_json = ? WHERE sid = ?",
                    (json.dumps(extras, ensure_ascii=False), safe),
                )
            else:
                self._conn.execute(
                    """
                    INSERT INTO sessions (sid, updated_at, title, relay, msg_count, usage_json, extras_json)
                    VALUES (?, ?, '', 0, 0, '{}', ?)
                    """,
                    (safe, now, json.dumps(patch, ensure_ascii=False)),
                )
            self._conn.commit()

    def append_message(self, sid: str, entry: dict[str, Any], usage_delta: dict[str, Any] | None = None) -> int:
        """O(1) append-only message insert — avoids rewriting multi-MB JSON files."""
        safe = self._safe_sid(sid)
        now = int(entry.get("ts") or time.time())
        text_plain = str(entry.get("text") or "")
        payload_json = json.dumps(entry, ensure_ascii=False)
        with self._lock:
            row = self._conn.execute(
                "SELECT title, relay, msg_count, usage_json FROM sessions WHERE sid = ?",
                (safe,),
            ).fetchone()
            if row:
                title = row["title"] or ""
                relay = int(row["relay"] or 0)
                try:
                    usage = json.loads(row["usage_json"] or "{}")
                except Exception:
                    usage = {}
                max_row = self._conn.execute(
                    "SELECT COALESCE(MAX(seq), -1) FROM messages WHERE sid = ?",
                    (safe,),
                ).fetchone()
                next_seq = int(max_row[0]) + 1
                msg_count = int(row["msg_count"] or 0) + 1
            else:
                title = ""
                relay = 0
                usage = {}
                next_seq = 0
                msg_count = 1

            if entry.get("relay"):
                relay = 1
            if not title and entry.get("role") == "user":
                lines = text_plain.strip().splitlines()
                if lines:
                    title = safe_session_title(lines[0].strip(), 60)
            if usage_delta:
                for k in ("in", "out", "think", "cacheRead", "cacheWrite", "total"):
                    if usage_delta.get(k):
                        usage[k] = int(usage.get(k, 0)) + int(usage_delta[k])
                if usage_delta.get("cacheReported") or usage_delta.get("cacheRead") or usage_delta.get("cacheWrite"):
                    usage["cacheReported"] = True
                usage["turns"] = int(usage.get("turns", 0)) + 1

            self._conn.execute(
                """
                INSERT INTO sessions (sid, updated_at, title, relay, msg_count, usage_json)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(sid) DO UPDATE SET
                    updated_at = excluded.updated_at,
                    title = CASE WHEN sessions.title = '' THEN excluded.title ELSE sessions.title END,
                    relay = MAX(sessions.relay, excluded.relay),
                    msg_count = excluded.msg_count,
                    usage_json = excluded.usage_json
                """,
                (safe, now, title, relay, msg_count, json.dumps(usage, ensure_ascii=False)),
            )
            self._conn.execute(
                """
                INSERT OR REPLACE INTO messages (sid, seq, role, ts, text_plain, payload_json)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (safe, next_seq, str(entry.get("role") or ""), now, text_plain, payload_json),
            )
            if self._has_fts and text_plain:
                self._conn.execute(
                    "INSERT INTO messages_fts (sid, seq, text_plain) VALUES (?, ?, ?)",
                    (safe, next_seq, text_plain[:16000]),
                )
            self._conn.commit()
            return next_seq

    def save_transcript(self, sid: str, d: dict[str, Any], updated_at: int | None = None) -> None:
        """Persist full transcript dict (used on edit/truncate/compact/metadata updates)."""
        safe = self._safe_sid(sid)
        msgs = list(d.get("messages") or [])
        now = int(updated_at or time.time())
        if msgs and isinstance(msgs[-1], dict) and msgs[-1].get("ts"):
            now = max(now, int(msgs[-1]["ts"]))
        title, relay, alias_acp, hist_acp, usage, extras = self._extract_session_fields(d)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO sessions
                    (sid, updated_at, title, relay, msg_count, alias_acp, hist_acp_json, usage_json, extras_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(sid) DO UPDATE SET
                    updated_at = excluded.updated_at,
                    title = excluded.title,
                    relay = excluded.relay,
                    msg_count = excluded.msg_count,
                    alias_acp = excluded.alias_acp,
                    hist_acp_json = excluded.hist_acp_json,
                    usage_json = excluded.usage_json,
                    extras_json = excluded.extras_json
                """,
                (
                    safe,
                    now,
                    title,
                    relay,
                    len(msgs),
                    alias_acp,
                    json.dumps(hist_acp, ensure_ascii=False),
                    json.dumps(usage, ensure_ascii=False),
                    json.dumps(extras, ensure_ascii=False),
                ),
            )
            # Check if only metadata changed (same message count & last message identical) to avoid rewriting all rows
            existing_count = self._conn.execute(
                "SELECT COUNT(*) FROM messages WHERE sid = ?", (safe,)
            ).fetchone()[0]
            need_rewrite_msgs = (existing_count != len(msgs))
            if not need_rewrite_msgs and msgs:
                last_row = self._conn.execute(
                    "SELECT payload_json FROM messages WHERE sid = ? ORDER BY seq DESC LIMIT 1",
                    (safe,),
                ).fetchone()
                if not last_row or last_row[0] != json.dumps(msgs[-1], ensure_ascii=False):
                    need_rewrite_msgs = True
            if need_rewrite_msgs:
                self._conn.execute("DELETE FROM messages WHERE sid = ?", (safe,))
                if self._has_fts:
                    self._conn.execute("DELETE FROM messages_fts WHERE sid = ?", (safe,))
                rows = []
                fts_rows = []
                for idx, m in enumerate(msgs):
                    if not isinstance(m, dict):
                        continue
                    tp = str(m.get("text") or "")
                    pj = json.dumps(m, ensure_ascii=False)
                    rows.append((safe, idx, str(m.get("role") or ""), int(m.get("ts") or 0), tp, pj))
                    if self._has_fts and tp:
                        fts_rows.append((safe, idx, tp[:16000]))
                if rows:
                    self._conn.executemany(
                        "INSERT INTO messages (sid, seq, role, ts, text_plain, payload_json) VALUES (?, ?, ?, ?, ?, ?)",
                        rows,
                    )
                if fts_rows:
                    self._conn.executemany(
                        "INSERT INTO messages_fts (sid, seq, text_plain) VALUES (?, ?, ?)",
                        fts_rows,
                    )
            self._conn.commit()

    def list_session_index(self) -> list[tuple[str, dict[str, Any]]]:
        """Millisecond indexed scan replacing glob + json.load over transcripts/*.json."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT sid, updated_at, title, relay, msg_count, alias_acp, hist_acp_json, extras_json FROM sessions"
            ).fetchall()
        out = []
        for r in rows:
            try:
                hist = json.loads(r["hist_acp_json"] or "[]")
            except Exception:
                hist = []
            try:
                extras = json.loads(r["extras_json"] or "{}")
            except Exception:
                extras = {}
            if not isinstance(extras, dict):
                extras = {}
            ts = int(r["updated_at"] or 0)
            iso_ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts)) if ts > 0 else ""
            out.append((
                r["sid"],
                {
                    "has_msgs": int(r["msg_count"] or 0) > 0,
                    "title": safe_session_title(r["title"], 60),
                    "relay": bool(r["relay"]),
                    "iso_ts": iso_ts,
                    "alias_acp": r["alias_acp"] or "",
                    "hist_acp": hist if isinstance(hist, list) else [],
                    "cwd": extras.get("cwd") or "",
                    "worktree": extras.get("worktree") if isinstance(extras.get("worktree"), dict) else None,
                },
            ))
        return out

    def search_messages(self, query: str, limit: int = 30) -> list[dict[str, Any]]:
        q = str(query or "").strip()
        if not q:
            return []
        hits: list[dict[str, Any]] = []
        with self._lock:
            if self._has_fts:
                # Escape FTS5 special operators by phrase quoting
                safe_q = '"' + q.replace('"', '""') + '"'
                try:
                    rows = self._conn.execute(
                        """
                        SELECT m.sid, m.role, m.ts, m.text_plain
                        FROM messages_fts f
                        JOIN messages m ON m.sid = f.sid AND m.seq = f.seq
                        WHERE messages_fts MATCH ?
                        ORDER BY m.ts DESC
                        LIMIT ?
                        """,
                        (safe_q, limit),
                    ).fetchall()
                    for r in rows:
                        txt = r["text_plain"] or ""
                        idx = txt.lower().find(q.lower())
                        s = max(0, idx - 35) if idx >= 0 else 0
                        snip = txt[s:s + 130].replace("\n", " ")
                        hits.append({"sid": r["sid"], "role": r["role"], "ts": r["ts"], "snippet": snip})
                    if hits:
                        return hits
                except Exception:
                    pass
            like_q = f"%{q}%"
            rows = self._conn.execute(
                """
                SELECT sid, role, ts, text_plain
                FROM messages
                WHERE text_plain LIKE ? COLLATE NOCASE
                ORDER BY ts DESC
                LIMIT ?
                """,
                (like_q, limit),
            ).fetchall()
            for r in rows:
                txt = r["text_plain"] or ""
                idx = txt.lower().find(q.lower())
                s = max(0, idx - 35) if idx >= 0 else 0
                snip = txt[s:s + 130].replace("\n", " ")
                hits.append({"sid": r["sid"], "role": r["role"], "ts": r["ts"], "snippet": snip})
        return hits

    def append_turn_event(self, sid: str, kind: str, payload: dict[str, Any]) -> int:
        """Append a seq-numbered stream event for reconnect catch-up."""
        safe = self._safe_sid(sid)
        with self._lock:
            row = self._conn.execute(
                "SELECT COALESCE(MAX(seq), 0) FROM turn_events WHERE sid = ?",
                (safe,),
            ).fetchone()
            nxt = int(row[0]) + 1
            self._conn.execute(
                "INSERT INTO turn_events (sid, seq, kind, payload_json, ts) VALUES (?, ?, ?, ?, ?)",
                (safe, nxt, str(kind), json.dumps(payload, ensure_ascii=False), time.time()),
            )
            if nxt % 200 == 0:
                self._conn.execute(
                    "DELETE FROM turn_events WHERE sid = ? AND seq <= ?",
                    (safe, nxt - 800),
                )
            self._conn.commit()
            return nxt

    def get_turn_events(self, sid: str, after_seq: int = 0, limit: int = 200) -> list[dict[str, Any]]:
        safe = self._safe_sid(sid)
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT seq, kind, payload_json, ts
                FROM turn_events
                WHERE sid = ? AND seq > ?
                ORDER BY seq ASC
                LIMIT ?
                """,
                (safe, int(after_seq or 0), max(1, min(int(limit or 200), 500))),
            ).fetchall()
        out = []
        for r in rows:
            try:
                p = json.loads(r["payload_json"])
            except Exception:
                p = {}
            out.append({"seq": r["seq"], "kind": r["kind"], "payload": p, "ts": r["ts"]})
        return out

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass
