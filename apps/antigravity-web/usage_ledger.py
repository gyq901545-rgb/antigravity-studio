"""Local official-generation ledger. No model/CLI/network calls, prompt bodies or keys.

Official transcript input_tokens excludes cache_read_tokens; output_tokens already
includes thinking. These counters are NOT quota weights or an invoice. Read-only
source scans are signature-cached; only whitelisted metadata is persisted locally.
Request metadata is recorded at the real RPC boundary; it never changes tokens.
"""
from collections import defaultdict
from datetime import datetime
import hashlib
import argparse
import heapq
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import threading
import time


_ROLES = ("main", "summary", "child", "recovery")
_END_STATUSES = frozenset(("completed", "failed", "error", "cancelled", "interrupted", "abandoned", "timeout"))
_REQUEST_FIELDS = ("request_id", "slot", "native_sid", "web_sid", "task_id",
                   "parent_request_id", "parent_task_id", "parent_native_sid", "role")
_DETAIL_LIMIT = 200
_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z", re.ASCII)
_UUID_RE = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\Z", re.ASCII)
_SLOT_RE = re.compile(r"slot-[1-9][0-9]{0,2}\Z", re.ASCII)
_OBSERVATION_FIELDS = ("session_id", "native_sid", "request_id", "role", "slot", "model",
                      "acp_pid", "acp_boot_id", "idle_seconds", "acp_restarted",
                      "model_or_slot_changed", "prefix_hash", "input_uncached", "cache_read", "output")


def _identifier(value, field, *, required=False):
    if value is None and not required:
        return None
    pattern = _UUID_RE if field in ("request_id", "parent_request_id") else _SLOT_RE if field == "slot" else _ID_RE
    if type(value) is not str or not pattern.fullmatch(value):
        raise ValueError("invalid " + field)
    return value


def _epoch(value, field):
    if type(value) not in (int, float) or not 0 <= value <= 253402300799 or not math.isfinite(value):
        raise ValueError("invalid " + field)
    return float(value)


def _number(value):
    return value if type(value) is int and value >= 0 else None


def _timestamp(value):
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError, OverflowError):
        return 0


def _aggregate(rows):
    out = {"rounds": len(rows)}
    for key in ("input_uncached", "cache_read", "output"):
        known = [r[key] for r in rows if r[key] is not None]
        out[key] = sum(known) if known or not rows else None
        out[key + "_unknown_rounds"] = len(rows) - len(known)
    cache_rows = [r for r in rows if r["input_uncached"] is not None and r["cache_read"] is not None]
    denom = sum(r["input_uncached"] + r["cache_read"] for r in cache_rows)
    out["cache_rate"] = round(100 * sum(r["cache_read"] for r in cache_rows) / denom, 1) if denom else None
    out["cache_rate_known_rounds"] = len(cache_rows)
    out["large_zero_cache_rounds"] = sum(r["cache_read"] == 0 and (r["input_uncached"] or 0) >= 100000 for r in rows)
    return out


def _attribute(rows, requests, links):
    """Attach metadata at report time, independent of transcript export order.

    Only a unique CLOSED [start,end) window can win. An open window cannot win,
    but blocks overlapping claims until the next strictly later same-slot/sid
    request starts. No inferred end time is persisted or reported as an RPC end.
    """
    parents = defaultdict(set)
    for edge in links:
        if edge["parent"] != edge["child"]:
            parents[(edge["slot"], edge["child"])].add(edge["parent"])
    grouped_rows, grouped_requests = defaultdict(list), defaultdict(list)
    for row in rows:
        grouped_rows[(row["slot"], row["cid"])].append(row)
    for request in requests:
        grouped_requests[(request["slot"], request["native_sid"])].append(request)
    for key, items in grouped_rows.items():
        windows = sorted(grouped_requests[key], key=lambda r: (r["started_at"], r["request_id"]))
        active, expiry, cursor = {}, [], 0
        for row in items:  # generations are already ordered by timestamp
            ts = row["ts"]
            while cursor < len(windows) and windows[cursor]["started_at"] <= ts:
                request = windows[cursor]
                rid = request["request_id"]
                active[rid] = request
                finish = request["ended_at"] if request["ended_at"] is not None else request["next_started_at"]
                if finish is not None:
                    heapq.heappush(expiry, (finish, rid))
                cursor += 1
            while expiry and expiry[0][0] <= ts:
                active.pop(heapq.heappop(expiry)[1], None)
            row.update({field: None for field in _REQUEST_FIELDS if field != "slot"})
            row["native_sid"] = row["cid"]
            if len(active) == 1 and next(iter(active.values()))["ended_at"] is not None:
                request = next(iter(active.values()))
                row.update({field: request[field] for field in _REQUEST_FIELDS})
                row["source"] = "request_window"
                row["attribution_status"] = "matched"
                continue
            row["attribution_status"] = "ambiguous" if len(active) > 1 else "open" if active else "unmatched"
            row["source"] = {"ambiguous": "ambiguous_request_window", "open": "open_request_window",
                             "unmatched": "unmatched"}[row["attribution_status"]]
            known_parents = parents.get(key, set())
            if len(known_parents) == 1:
                row["role"] = "child"
                row["parent_native_sid"] = next(iter(known_parents))
                row["source"] = "child_link"
            elif len(known_parents) > 1:
                row["source"] = "ambiguous_child_link"
    return {key: next(iter(values)) for key, values in parents.items() if len(values) == 1}


class OfficialUsageLedger:
    def __init__(self, state_dir, gemini_dir=None, scan_interval=20):
        self.state_dir = Path(state_dir)
        self.gemini_dir = Path(gemini_dir or Path.home() / ".gemini")
        self.db_path = self.state_dir / "official_usage.db"
        self.scan_interval = scan_interval
        self._lock = threading.RLock()
        self._last_scan = 0.0
        self._seen = {}
        self._scan_info = {}

    def _connect(self):
        self.state_dir.mkdir(parents=True, exist_ok=True)
        # Create with restricted mode BEFORE sqlite opens it (not chmod after leak).
        fd = os.open(str(self.db_path), os.O_CREAT | os.O_RDWR, 0o600)
        os.close(fd)
        os.chmod(self.db_path, 0o600)
        db = sqlite3.connect(str(self.db_path), timeout=5)
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE IF NOT EXISTS generations (
                key TEXT PRIMARY KEY, slot TEXT NOT NULL, cid TEXT NOT NULL,
                step TEXT NOT NULL, ts REAL NOT NULL, model TEXT NOT NULL,
                input_uncached INTEGER, cache_read INTEGER, output INTEGER,
                tools INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS generations_time ON generations(ts);
            CREATE TABLE IF NOT EXISTS links (
                slot TEXT NOT NULL, parent TEXT NOT NULL, child TEXT NOT NULL,
                PRIMARY KEY(slot, parent, child)
            );
            CREATE TABLE IF NOT EXISTS requests (
                request_id TEXT PRIMARY KEY, slot TEXT NOT NULL, native_sid TEXT NOT NULL,
                web_sid TEXT, task_id TEXT, parent_request_id TEXT,
                parent_task_id TEXT, parent_native_sid TEXT,
                role TEXT CHECK(role IS NULL OR role IN ('main','summary','child','recovery')),
                started_at REAL NOT NULL, ended_at REAL, status TEXT NOT NULL,
                CHECK(ended_at IS NULL OR ended_at >= started_at)
            );
            CREATE INDEX IF NOT EXISTS requests_session_time
                ON requests(slot,native_sid,started_at,ended_at);
            CREATE INDEX IF NOT EXISTS requests_time ON requests(started_at);
            CREATE TABLE IF NOT EXISTS quota_snapshots (
                slot TEXT NOT NULL, ts INTEGER NOT NULL, groups_json TEXT NOT NULL,
                PRIMARY KEY(slot, ts)
            );
            CREATE TABLE IF NOT EXISTS request_observations (
                request_id TEXT PRIMARY KEY, session_id TEXT, native_sid TEXT, role TEXT, slot TEXT,
                model TEXT, acp_pid INTEGER, acp_boot_id TEXT, idle_seconds REAL,
                acp_restarted INTEGER, model_or_slot_changed INTEGER, prefix_hash TEXT,
                agents_hash TEXT, skills_hash TEXT, prefix_changed INTEGER,
                input_uncached INTEGER, cache_read INTEGER, output INTEGER, observed_at REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS observations_time ON request_observations(observed_at);
        """)
        observation_columns = {row[1] for row in db.execute("PRAGMA table_info(request_observations)")}
        for name in ("agents_hash", "skills_hash", "prefix_changed"):
            if name not in observation_columns:
                db.execute("ALTER TABLE request_observations ADD COLUMN %s TEXT" % name)
        return db

    def begin_request(self, request_id, native_sid, slot, *, role=None, web_sid=None,
                      task_id=None, parent_request_id=None, parent_task_id=None,
                      parent_native_sid=None, started_at=None):
        """Record an actual RPC UUID and IDs only; return True iff newly inserted.

        Identity/metadata are immutable. Retries may omit optional metadata, but
        may not replace an existing value. Omitted started_at preserves its first
        value on retries. No request, task or parent ID is ever synthesized here.
        """
        values = dict(request_id=request_id, native_sid=native_sid, slot=slot,
                      web_sid=web_sid, task_id=task_id, parent_request_id=parent_request_id,
                      parent_task_id=parent_task_id, parent_native_sid=parent_native_sid)
        for field, value in values.items():
            _identifier(value, field, required=field in ("request_id", "native_sid", "slot"))
        if role is not None and (type(role) is not str or role not in _ROLES):
            raise ValueError("invalid role")
        if request_id == parent_request_id:
            raise ValueError("request cannot parent itself")
        values["role"] = role
        start = _epoch(time.time() if started_at is None else started_at, "started_at")
        with self._lock:
            db = self._connect()
            try:
                cursor = db.execute("""INSERT OR IGNORE INTO requests
                    (request_id,slot,native_sid,web_sid,task_id,parent_request_id,
                     parent_task_id,parent_native_sid,role,started_at,status)
                    VALUES (?,?,?,?,?,?,?,?,?,?,'running')""",
                    tuple(values[field] for field in _REQUEST_FIELDS) + (start,))
                inserted = cursor.rowcount == 1
                if not inserted:
                    old = db.execute("SELECT * FROM requests WHERE request_id=?", (request_id,)).fetchone()
                    if any(value is not None and old[field] != value for field, value in values.items()):
                        raise ValueError("conflicting request metadata")
                    if started_at is not None and old["started_at"] != start:
                        raise ValueError("conflicting started_at")
                db.commit()
                return inserted
            finally:
                db.close()

    def record_observation(self, request_id, *, session_id=None, native_sid=None, role=None, slot=None,
                          model=None, acp_pid=None, acp_boot_id=None, idle_seconds=None,
                          acp_restarted=None, model_or_slot_changed=None, prefix_hash=None,
                          agents_hash=None, skills_hash=None, prefix_changed=None,
                          input_uncached=None, cache_read=None, output=None, observed_at=None):
        """Persist bounded request metadata and token counters, never prompt bodies or credentials."""
        _identifier(request_id, "request_id", required=True)
        for name, value in (("session_id", session_id), ("native_sid", native_sid), ("slot", slot)):
            if value is not None:
                _identifier(value, name, required=True)
        if role is not None and role not in _ROLES:
            raise ValueError("invalid role")
        if model is not None and (type(model) is not str or not re.fullmatch(r"[A-Za-z0-9._:/+-]{1,160}", model)):
            raise ValueError("invalid model")
        if acp_pid is not None and (type(acp_pid) is not int or acp_pid < 1):
            raise ValueError("invalid acp_pid")
        if acp_boot_id is not None and (type(acp_boot_id) is not str or not re.fullmatch(r"[A-Fa-f0-9-]{1,64}", acp_boot_id)):
            raise ValueError("invalid acp_boot_id")
        if idle_seconds is not None and (type(idle_seconds) not in (int, float) or not math.isfinite(idle_seconds) or idle_seconds < 0):
            raise ValueError("invalid idle_seconds")
        for name, value in (("acp_restarted", acp_restarted), ("model_or_slot_changed", model_or_slot_changed)):
            if value is not None and type(value) is not bool:
                raise ValueError("invalid " + name)
        for name, value in (("prefix_hash", prefix_hash), ("agents_hash", agents_hash), ("skills_hash", skills_hash)):
            if value is not None and (type(value) is not str or not re.fullmatch(r"[a-f0-9]{64}", value)):
                raise ValueError("invalid " + name)
        counters = []
        for value in (input_uncached, cache_read, output):
            if value is not None and (type(value) is not int or value < 0):
                raise ValueError("invalid token counter")
            counters.append(value)
        at = _epoch(time.time() if observed_at is None else observed_at, "observed_at")
        with self._lock:
            db = self._connect()
            try:
                db.execute("""INSERT INTO request_observations
                    (request_id,session_id,native_sid,role,slot,model,acp_pid,acp_boot_id,idle_seconds,
                     acp_restarted,model_or_slot_changed,prefix_hash,input_uncached,cache_read,output,observed_at,
                     agents_hash,skills_hash,prefix_changed)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(request_id) DO UPDATE SET session_id=excluded.session_id,
                    native_sid=excluded.native_sid,role=excluded.role,slot=excluded.slot,model=excluded.model,
                    acp_pid=excluded.acp_pid,acp_boot_id=excluded.acp_boot_id,idle_seconds=excluded.idle_seconds,
                    acp_restarted=excluded.acp_restarted,model_or_slot_changed=excluded.model_or_slot_changed,
                    prefix_hash=excluded.prefix_hash,input_uncached=excluded.input_uncached,
                    cache_read=excluded.cache_read,output=excluded.output,observed_at=excluded.observed_at,
                    agents_hash=excluded.agents_hash,skills_hash=excluded.skills_hash,
                    prefix_changed=excluded.prefix_changed""",
                    (request_id, session_id, native_sid, role, slot, model, acp_pid, acp_boot_id,
                     idle_seconds, None if acp_restarted is None else int(acp_restarted),
                     None if model_or_slot_changed is None else int(model_or_slot_changed), prefix_hash,
                     *counters, at, agents_hash, skills_hash,
                     None if prefix_changed is None else int(prefix_changed)))
                db.commit()
            finally:
                db.close()

    def latest_native_observation(self, native_sid):
        """Return latest metadata needed to continue a native-session baseline."""
        _identifier(native_sid, "native_sid", required=True)
        with self._lock:
            db = self._connect()
            try:
                row = db.execute("""SELECT observed_at,model,slot,acp_pid,acp_boot_id,
                    agents_hash,skills_hash FROM request_observations
                    WHERE native_sid=? ORDER BY observed_at DESC LIMIT 1""", (native_sid,)).fetchone()
                return dict(row) if row else None
            finally:
                db.close()

    def latest_observation(self, session_id):
        """Return only the latest bounded observation for a web session."""
        _identifier(session_id, "session_id", required=True)
        with self._lock:
            db = self._connect()
            try:
                row = db.execute("""SELECT observed_at,agents_hash,skills_hash,prefix_hash,
                    prefix_changed,idle_seconds,input_uncached,cache_read,output
                    FROM request_observations WHERE session_id=? AND role IN ('main','recovery')
                    ORDER BY observed_at DESC LIMIT 1""", (session_id,)).fetchone()
                return dict(row) if row else None
            finally:
                db.close()

    def observation_report(self, *, short_seconds=300, medium_seconds=3600):
        """Read-only restart × prefix-change × idle-band cache comparison."""
        if not (0 < short_seconds < medium_seconds):
            raise ValueError("invalid idle thresholds")
        with self._lock:
            db = self._connect()
            try:
                rows = [dict(r) for r in db.execute("SELECT * FROM request_observations ORDER BY observed_at")]
            finally:
                db.close()
        groups = {}
        for row in rows:
            restart = row["acp_restarted"]
            prefix = row["prefix_changed"]
            idle = row["idle_seconds"]
            band = None if idle is None else "short" if idle < short_seconds else "medium" if idle < medium_seconds else "long"
            key = (restart, prefix, band)
            acc = groups.setdefault(key, {"requests": 0, "input_uncached": 0, "cache_read": 0, "output": 0,
                                          "known_counter_rounds": 0})
            acc["requests"] += 1
            if row["input_uncached"] is not None and row["cache_read"] is not None:
                acc["input_uncached"] += row["input_uncached"]
                acc["cache_read"] += row["cache_read"]
                acc["known_counter_rounds"] += 1
            if row["output"] is not None:
                acc["output"] += row["output"]
        result = []
        for (restart, prefix, band), acc in sorted(groups.items(), key=lambda x: tuple(str(v) for v in x[0])):
            denom = acc["input_uncached"] + acc["cache_read"]
            result.append({"restarted": restart, "prefix_changed": prefix, "idle_band": band,
                           **acc, "cache_hit_pct": round(acc["cache_read"] / denom * 100, 2) if denom else None})
        return {"requests": len(rows), "thresholds": {"short_seconds": short_seconds,
                "medium_seconds": medium_seconds}, "groups": result}

    def end_request(self, request_id, *, status="completed", ended_at=None):
        """Close a known request once; unknown/already-closed IDs return False.

        The first terminal status/time wins, so retries cannot widen a window.
        Open requests are never attributed, including after a process restart.
        """
        _identifier(request_id, "request_id", required=True)
        if type(status) is not str or status not in _END_STATUSES:
            raise ValueError("invalid status")
        end = _epoch(time.time() if ended_at is None else ended_at, "ended_at")
        with self._lock:
            db = self._connect()
            try:
                old = db.execute("SELECT started_at,ended_at FROM requests WHERE request_id=?", (request_id,)).fetchone()
                if old is None or old["ended_at"] is not None:
                    return False
                if end < old["started_at"]:
                    raise ValueError("ended_at precedes started_at")
                cursor = db.execute("""UPDATE requests SET ended_at=?,status=?
                    WHERE request_id=? AND ended_at IS NULL""", (end, status, request_id))
                db.commit()
                return cursor.rowcount == 1
            finally:
                db.close()

    def refresh(self, force=False, now=None):
        now = time.time() if now is None else now
        with self._lock:
            if not force and self._last_scan and time.monotonic() - self._last_scan < self.scan_interval:
                return dict(self._scan_info)
            counts = {"scanned_files": 0, "changed_files": 0, "invalid_lines": 0, "unreadable_files": 0}
            pending_seen = {}
            db = self._connect()
            try:
                for app in sorted(self.gemini_dir.glob("antigravity-cli*")):
                    if not re.fullmatch(r"antigravity-cli(?:-slot-?\d+)?", app.name):
                        continue
                    slot = "slot-1" if app.name == "antigravity-cli" else "slot-" + re.search(r"\d+$", app.name).group()
                    for path in app.glob("brain/*/.system_generated/logs/transcript.jsonl"):
                        try:
                            stat = path.stat()
                            # Initial scan bounded to 30 days, query UI to 24h. Existing ledger survives rotation.
                            if stat.st_mtime < now - 30 * 86400:
                                continue
                            counts["scanned_files"] += 1
                            sig = (stat.st_ino, stat.st_mtime_ns, stat.st_size)
                            if self._seen.get(str(path)) == sig:
                                continue
                            counts["changed_files"] += 1
                            cid = path.parents[2].name
                            with path.open(encoding="utf-8", errors="replace") as stream:
                                for line in stream:
                                    if not line.strip():
                                        continue
                                    try:
                                        data = json.loads(line)
                                    except (ValueError, TypeError):
                                        counts["invalid_lines"] += 1
                                        continue
                                    if not isinstance(data, dict):
                                        continue
                                    if data.get("type") == "GENERIC":
                                        text = data.get("content")
                                        if isinstance(text, str) and "Created the following subagent" in text:
                                            for child in re.findall(r'"conversationId"\s*:\s*"([a-zA-Z0-9_-]{1,128})"', text):
                                                db.execute("INSERT OR IGNORE INTO links VALUES (?,?,?)", (slot, cid, child))
                                    if data.get("type") != "PLANNER_RESPONSE":
                                        continue
                                    ts = _timestamp(data.get("created_at"))
                                    if ts <= 0:
                                        continue
                                    step = str(data.get("step_index", "unknown"))[:64]
                                    identity = json.dumps([slot, cid, step, data.get("created_at")], separators=(",", ":"))
                                    key = hashlib.sha256(identity.encode()).hexdigest()
                                    db.execute("""INSERT INTO generations VALUES (?,?,?,?,?,?,?,?,?,?)
                                        ON CONFLICT(key) DO UPDATE SET
                                        input_uncached=COALESCE(excluded.input_uncached,generations.input_uncached),
                                        cache_read=COALESCE(excluded.cache_read,generations.cache_read),
                                        output=COALESCE(excluded.output,generations.output),
                                        model=excluded.model,tools=excluded.tools""", (
                                        key, slot, cid, step, ts, str(data.get("model") or "unknown")[:160],
                                        _number(data.get("input_tokens")), _number(data.get("cache_read_tokens")),
                                        _number(data.get("output_tokens")), len(data["tool_calls"]) if isinstance(data.get("tool_calls"), list) else 0,
                                    ))
                            # Do not mark a moving source fully scanned; next poll will reread it.
                            after = path.stat()
                            if sig == (after.st_ino, after.st_mtime_ns, after.st_size):
                                pending_seen[str(path)] = sig
                        except OSError:
                            counts["unreadable_files"] += 1
                db.commit()
                self._seen.update(pending_seen)
            finally:
                db.close()
            self._last_scan = time.monotonic()
            self._scan_info = {**counts, "sampled_at": int(now)}
            return dict(self._scan_info)

    def record_quota(self, slot, payload):
        if not payload.get("ok"):
            return
        groups = []
        for q in payload.get("quotas") or []:
            pct = q.get("pct")
            if type(pct) is not int or not 0 <= pct <= 100:
                continue
            groups.append({"group": str(q.get("group") or "")[:80],
                           "label": str(q.get("label") or "")[:100], "pct": pct,
                           "resetAt": str(q.get("resetAt") or "")[:80]})
        if not groups:
            return
        with self._lock:
            db = self._connect()
            try:
                db.execute("INSERT OR IGNORE INTO quota_snapshots VALUES (?,?,?)", (
                    str(slot), int(payload.get("fetchedAt") or time.time()), json.dumps(groups, ensure_ascii=False)))
                db.commit()
            finally:
                db.close()

    def report(self, hours=6, root_cids=None, now=None):
        now = time.time() if now is None else now
        hours = max(1, min(24, int(hours)))
        scan = self.refresh(now=now)
        with self._lock:
            db = self._connect()
            try:
                rows = [dict(r) for r in db.execute(
                    "SELECT * FROM generations WHERE ts>=? AND ts<=? ORDER BY ts,slot,cid,step", (now - hours * 3600, now))]
                links = [dict(r) for r in db.execute("SELECT * FROM links")]
                requests = [dict(r) for r in db.execute("""SELECT r.*,
                    CASE WHEN r.ended_at IS NULL THEN (
                        SELECT MIN(n.started_at) FROM requests n
                        WHERE n.slot=r.slot AND n.native_sid=r.native_sid
                          AND n.started_at>r.started_at
                    ) END AS next_started_at
                    FROM requests r WHERE r.started_at<=?
                      AND (r.ended_at IS NULL OR r.ended_at>?)""", (now, now - hours * 3600))]
                requests = [r for r in requests if r["ended_at"] is not None or
                            r["next_started_at"] is None or r["next_started_at"] > now - hours * 3600]
                snapshots = [{"slot": r["slot"], "ts": r["ts"], "quotas": json.loads(r["groups_json"])} for r in db.execute(
                    "SELECT * FROM quota_snapshots WHERE ts>=? AND ts<=? ORDER BY ts DESC LIMIT 100", (now - hours * 3600, now))]
            finally:
                db.close()
        # Seed by native ids only; descendant edges MUST remain in the same account slot.
        all_keys = {(r["slot"], r["cid"]) for r in rows}
        all_keys.update((e["slot"], e["parent"]) for e in links)
        all_keys.update((r["slot"], r["native_sid"]) for r in requests)
        if root_cids is not None:
            seeds = set(root_cids)
            selected = {k for k in all_keys if k[1] in seeds}
            edges = defaultdict(set)
            for e in links:
                edges[(e["slot"], e["parent"])].add((e["slot"], e["child"]))
            pending = list(selected)
            while pending:
                for child in edges[pending.pop()]:
                    if child not in selected:
                        selected.add(child)
                        pending.append(child)
            rows = [r for r in rows if (r["slot"], r["cid"]) in selected]
            requests = [r for r in requests if (r["slot"], r["native_sid"]) in selected]
        parent_map = _attribute(rows, requests, links)
        by_session, by_slot, by_model = defaultdict(list), defaultdict(list), defaultdict(list)
        by_role = {role: [] for role in (*_ROLES, "unknown")}
        by_request = defaultdict(list)
        alerts, previous = [], {}
        for r in rows:
            by_session[(r["slot"], r["cid"])].append(r)
            by_slot[r["slot"]].append(r)
            by_model[r["model"]].append(r)
            by_role[r["role"] or "unknown"].append(r)
            if r["request_id"] is not None:
                by_request[r["request_id"]].append(r)
            prev = previous.get((r["slot"], r["cid"]))
            if r["cache_read"] == 0 and (r["input_uncached"] or 0) >= 100000:
                alerts.append({"slot": r["slot"], "cid": r["cid"], "ts": r["ts"],
                               "model": r["model"], "input_uncached": r["input_uncached"],
                               "previous_gap_seconds": round(r["ts"] - prev["ts"], 1) if prev else None,
                               "same_model_as_previous": r["model"] == prev["model"] if prev else None,
                               "previous_cache_read": prev["cache_read"] if prev else None,
                               "cause": "unknown; zero cache is not proof of a cache defect"})
            previous[(r["slot"], r["cid"])] = r
        sessions = []
        for (slot, cid), items in by_session.items():
            sessions.append({"slot": slot, "cid": cid, "parent_cid": parent_map.get((slot, cid)),
                             "models": sorted({x["model"] for x in items}),
                             "first_at": items[0]["ts"], "last_at": items[-1]["ts"], **_aggregate(items)})
        sessions.sort(key=lambda r: (r["input_uncached"] or 0) + (r["output"] or 0), reverse=True)
        matched = sum(r["request_id"] is not None for r in rows)
        known_roles = sum(r["role"] is not None for r in rows)
        attribution = {
            "total_rounds": len(rows), "request_matched_rounds": matched,
            "request_unmatched_rounds": len(rows) - matched,
            "role_known_rounds": known_roles, "role_unknown_rounds": len(rows) - known_roles,
            "request_coverage_pct": round(100 * matched / len(rows), 1) if rows else None,
            "role_coverage_pct": round(100 * known_roles / len(rows), 1) if rows else None,
            "ambiguous_request_rounds": sum(r["attribution_status"] == "ambiguous" for r in rows),
            "open_request_rounds": sum(r["attribution_status"] == "open" for r in rows),
            "child_link_rounds": sum(r["source"] == "child_link" for r in rows),
            "generation_details_limit": _DETAIL_LIMIT,
            "generation_details_truncated": max(0, len(rows) - _DETAIL_LIMIT),
            "request_count": len(requests), "request_details_limit": _DETAIL_LIMIT,
            "request_details_truncated": max(0, len(requests) - _DETAIL_LIMIT),
        }
        request_details = []
        for request in sorted(requests, key=lambda r: (r["started_at"], r["request_id"]), reverse=True)[:_DETAIL_LIMIT]:
            detail = {field: request[field] for field in (*_REQUEST_FIELDS, "started_at", "ended_at", "status")}
            detail.update(source="recorded_request", attribution_eligible=request["ended_at"] is not None,
                          **_aggregate(by_request[request["request_id"]]))
            request_details.append(detail)
        return {"source": "official_transcript_only", "hours": hours,
                "scope": "session_tree" if root_cids is not None else "all_official",
                "window": {"start": int(now - hours * 3600), "end": int(now)},
                "scan": scan, "total": _aggregate(rows), "sessions": sessions,
                "by_slot": {k: _aggregate(v) for k, v in by_slot.items()},
                "by_model": {k: _aggregate(v) for k, v in by_model.items()},
                "by_role": {k: _aggregate(v) for k, v in by_role.items()},
                "attribution": attribution, "request_attribution": request_details,
                "generations": list(reversed(rows[-_DETAIL_LIMIT:])),
                "alerts": list(reversed(alerts))[:30], "quota_snapshots": snapshots,
                "caveats": ["本地官方生成记录不是额度账单；中转用量不混入。",
                            "输出含思考，不再次叠加思考token；未上报不记为零。",
                            "日志可能延迟导出；这里只统计已落盘轮次，不代表完整实时消耗。",
                            "范围为所选时间窗，不等于本轮任务；历史换底和已识别子任务纳入同会话范围。",
                            "额度快照按账号整体采样，不能精确归因到单任务；零缓存原因未知。",
                            "角色仅来自真实请求元数据或唯一已识别子任务链接，不推断历史main。",
                            "仅同槽同原生会话的唯一起止半开窗口归因；重叠或未闭合请求不分配request_id。",
                            "未闭合窗口仅在下个同槽同会话请求前作冲突保护，重启后也不会自动归因。",
                            "覆盖率按已落盘轮次计算；明细仅含最近200条，聚合不截断；子任务链接不证明父请求或父任务。"]}


_INSTANCES = {}
_INSTANCE_LOCK = threading.Lock()


def _observation_cli():
    parser = argparse.ArgumentParser(description="只读 ACP 缓存因果观测汇总")
    parser.add_argument("--state", default=os.environ.get("AGWEB_STATE_DIR", str(Path.home() / ".antigravity-web")))
    parser.add_argument("--short", type=float, default=300)
    parser.add_argument("--medium", type=float, default=3600)
    args = parser.parse_args()
    report = OfficialUsageLedger(args.state).observation_report(short_seconds=args.short,
                                                                medium_seconds=args.medium)
    print("requests=%d thresholds=short<%ss medium<%ss" % (
        report["requests"], args.short, args.medium))
    print("restart\tprefix_changed\tidle_band\tn\tknown\tcache_hit_pct\tuncached\tcache_read\toutput")
    for row in report["groups"]:
        print("%s\t%s\t%s\t%d\t%d\t%s\t%d\t%d\t%d" % (
            row["restarted"], row["prefix_changed"], row["idle_band"], row["requests"],
            row["known_counter_rounds"], row["cache_hit_pct"], row["input_uncached"],
            row["cache_read"], row["output"]))


if __name__ == "__main__":
    _observation_cli()


def get_ledger(state_dir):
    key = os.path.realpath(state_dir)
    with _INSTANCE_LOCK:
        if key not in _INSTANCES:
            _INSTANCES[key] = OfficialUsageLedger(key)
        return _INSTANCES[key]
