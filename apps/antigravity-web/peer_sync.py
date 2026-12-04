"""Unified real-time bidirectional sync engine (Tablet <-> 24h VPS) for antigravity-web.

Layers:
1. Chat sessions, thinking traces, tool traces & session metadata (manifest + syncId set-union merge)
2. Referenced chat uploads (/uploads/*, atomic, size-capped)
3. Shared memory (/root/.gemini/memory/memory.jsonl line-level set union)
4. Bidirectional workspace file sync (3-way baseline with SHA-256 mtime cache, conflict-preserving copy,
   hard-blocked secret/runtime exclusions, zero-traversal safety)

Transport: authenticated HTTPS over existing /agy/api/sync/* endpoints (zero extra firewall ports).
"""

from __future__ import annotations

import base64
import fnmatch
import hashlib
import json
import os
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any, Callable


DEFAULT_EXCLUDE_DIRS = [
    "antigravity-web",
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".cache",
    "dist",
    "build",
    ".sync_trash",
    "dsha-workflow-delivery",
    "gemini-agent-v3",
    "raksmart-node-20261118",
    "starship-ai",
    "audits",
    "gemini-api-sdk-review-deps",
    "tglogin",
    "dsha-tools-upgrade-20261115",
    "pelican-link",
]

# Always blocked regardless of user config (secrets, DB locks, runtime binaries, backups)
HARD_BLOCK_FILE_GLOBS = (
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "*.jks",
    "*.p12",
    "*.pfx",
    "id_rsa*",
    "id_ed25519*",
    "token.txt",
    "providers.json",
    "sync_config.json",
    "sync_file_state.json",
    "*.db",
    "*.db-wal",
    "*.db-shm",
    "*.lock",
    "*.log",
    "*.apk",
    "*.tmp",
    "*.bak",
    "*.bak-*",
    "VPS-Antigravity-Web登录.txt",
    "*_deploy",
    "*_deploy.pub",
)

HARD_BLOCK_DIRS = frozenset({
    "antigravity-web",
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".sync_trash",
})

DEFAULT_MAX_FILE_BYTES = 10 * 1024 * 1024  # 10 MB per workspace file
DEFAULT_MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MB per chat upload


def _atomic_write_json(path: str, data: Any, mode: int = 0o600) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.tmp.{os.getpid()}.{threading.get_ident()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    try:
        os.chmod(tmp, mode)
    except OSError:
        pass
    os.replace(tmp, path)


def _atomic_write_bytes(path: str, raw: bytes, mtime: float | None = None) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.sync.tmp.{os.getpid()}.{threading.get_ident()}"
    with open(tmp, "wb") as f:
        f.write(raw)
    if mtime is not None and mtime > 0:
        try:
            os.utime(tmp, (mtime, mtime))
        except OSError:
            pass
    os.replace(tmp, path)


def ensure_msg_sync_id(entry: dict[str, Any]) -> str:
    """Return stable syncId for a message; deterministic legacy hash prevents duplicating pre-synced history."""
    sid = entry.get("syncId")
    if isinstance(sid, str) and sid.strip():
        return sid.strip()
    role = str(entry.get("role") or "")
    ts = int(entry.get("ts") or 0)
    text = str(entry.get("text") or "")
    think = str(entry.get("think") or "")
    raw = f"{role}|{ts}|{text[:512]}|{len(text)}|{len(think)}"
    h = hashlib.sha256(raw.encode("utf-8", errors="ignore")).hexdigest()[:16]
    return "legacy_" + h


def compute_messages_digest(msgs: list[dict[str, Any]]) -> str:
    if not msgs:
        return "empty"
    ids = [ensure_msg_sync_id(m) for m in msgs if isinstance(m, dict)]
    joined = "\n".join(sorted(ids))
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:16]


def merge_messages(
    local_msgs: list[dict[str, Any]],
    remote_msgs: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], int, list[dict[str, Any]]]:
    """Deduplicating union merge preserving chronological & local relative order."""
    by_id: dict[str, dict[str, Any]] = {}
    order_meta: dict[str, tuple[int, int, int]] = {}  # syncId -> (ts, source_rank, orig_idx)

    for idx, m in enumerate(local_msgs or []):
        if not isinstance(m, dict):
            continue
        mc = dict(m)
        mid = ensure_msg_sync_id(mc)
        mc.setdefault("syncId", mid)
        by_id[mid] = mc
        order_meta[mid] = (int(mc.get("ts") or 0), 0, idx)

    added: list[dict[str, Any]] = []
    for idx, m in enumerate(remote_msgs or []):
        if not isinstance(m, dict):
            continue
        mc = dict(m)
        mid = ensure_msg_sync_id(mc)
        mc.setdefault("syncId", mid)
        if mid in by_id:
            # Enrich if remote copy carries think/tools missing locally
            cur = by_id[mid]
            if not cur.get("think") and mc.get("think"):
                cur["think"] = mc["think"]
            if not cur.get("tools") and mc.get("tools"):
                cur["tools"] = mc["tools"]
            continue
        by_id[mid] = mc
        order_meta[mid] = (int(mc.get("ts") or 0), 1, idx)
        added.append(mc)

    if not added:
        return list(local_msgs or []), 0, []

    sorted_ids = sorted(by_id.keys(), key=lambda k: order_meta[k])
    merged = [by_id[k] for k in sorted_ids]
    return merged, len(added), added


def extract_upload_names(msgs: list[dict[str, Any]]) -> list[str]:
    names: list[str] = []
    seen: set[str] = set()
    for m in msgs or []:
        if not isinstance(m, dict):
            continue
        for f in (m.get("files") or []):
            if not isinstance(f, dict):
                continue
            u = str(f.get("url") or "")
            if "/uploads/" not in u:
                continue
            nm = u.split("/uploads/", 1)[1].split("?", 1)[0].strip()
            if not nm or "/" in nm or "\\" in nm or ".." in nm or "\x00" in nm:
                continue
            if nm not in seen:
                seen.add(nm)
                names.append(nm)
    return names


def merge_session_meta(local_meta: dict[str, Any], remote_meta: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    out = dict(local_meta) if isinstance(local_meta, dict) else {}
    changed = False
    for sid, rval in (remote_meta or {}).items():
        if not isinstance(rval, dict):
            continue
        lval = out.get(sid)
        if not isinstance(lval, dict):
            out[sid] = dict(rval)
            changed = True
            continue
        l_ts = int(lval.get("_ts") or lval.get("updatedAt") or 0)
        r_ts = int(rval.get("_ts") or rval.get("updatedAt") or 0)
        merged = dict(lval)
        if r_ts > l_ts:
            merged.update(rval)
        else:
            for k, v in rval.items():
                if k not in merged and v not in (None, "", False):
                    merged[k] = v
        if merged != lval:
            out[sid] = merged
            changed = True
    return out, changed


def merge_jsonl_lines(local_text: str, remote_text: str) -> tuple[str, bool]:
    """Commutative, MCP-compatible JSONL merge:
    - Live entities keep standard 4-field MCP schema {type, name, entityType, observations}
      so @modelcontextprotocol/server-memory never strips metadata.
    - Same-name live entities merge via deterministic observation union (A->B == B->A, zero lost prefs).
    - Deletions use standalone {type: "tombstone", name, deleted_at} lines preserved in MCP's unreadable section.
    - Explicit re-creations use standalone {type: "entity_meta", name, updated_at} (updated_at > deleted_at).
    """
    import json as _json

    local_norm: list[str] = [ln.strip() for ln in (local_text or "").splitlines() if ln.strip()]
    remote_norm: list[str] = [ln.strip() for ln in (remote_text or "").splitlines() if ln.strip()]

    tomb_ts: dict[str, int] = {}
    meta_ts: dict[str, int] = {}
    ent_types: dict[str, list[str]] = {}
    ent_obs_local: dict[str, list[str]] = {}
    ent_obs_remote: dict[str, list[str]] = {}
    ent_order: list[str] = []
    relations: dict[tuple[str, str, str], str] = {}
    rel_order: list[tuple[str, str, str]] = []
    raw_other: list[str] = []
    seen_other: set[str] = set()

    def _ingest(lines: list[str], is_remote: bool) -> None:
        for s in lines:
            try:
                o = _json.loads(s)
            except Exception:
                if s not in seen_other:
                    seen_other.add(s)
                    raw_other.append(s)
                continue
            if not isinstance(o, dict):
                if s not in seen_other:
                    seen_other.add(s)
                    raw_other.append(s)
                continue
            tp = o.get("type")
            nm = (o.get("name") or "").strip() if isinstance(o.get("name"), str) else ""
            if tp == "tombstone" and nm:
                ts = int(float(o.get("deleted_at") or o.get("updated_at") or 1))
                if ts > tomb_ts.get(nm, 0):
                    tomb_ts[nm] = ts
            elif tp == "entity_meta" and nm:
                ts = int(float(o.get("updated_at") or 0))
                if ts > meta_ts.get(nm, 0):
                    meta_ts[nm] = ts
            elif tp == "entity" and nm:
                if o.get("_deleted") or o.get("deleted"):
                    ts = int(float(o.get("deleted_at") or o.get("updated_at") or 1))
                    if ts > tomb_ts.get(nm, 0):
                        tomb_ts[nm] = ts
                    continue
                inl_ts = int(float(o.get("updated_at") or o.get("_ts") or 0))
                if inl_ts > meta_ts.get(nm, 0):
                    meta_ts[nm] = inl_ts
                if nm not in ent_obs_local and nm not in ent_obs_remote:
                    ent_order.append(nm)
                et = str(o.get("entityType") or "").strip()
                if et:
                    ent_types.setdefault(nm, [])
                    if et not in ent_types[nm]:
                        ent_types[nm].append(et)
                bucket = ent_obs_remote.setdefault(nm, []) if is_remote else ent_obs_local.setdefault(nm, [])
                for obs in (o.get("observations") or []):
                    so = str(obs)
                    if so and so not in bucket:
                        bucket.append(so)
            elif tp == "relation":
                rk = (str(o.get("from") or ""), str(o.get("to") or ""), str(o.get("relationType") or ""))
                if rk not in relations:
                    rel_order.append(rk)
                    relations[rk] = _json.dumps(
                        {"type": "relation", "from": rk[0], "to": rk[1], "relationType": rk[2]},
                        ensure_ascii=False,
                    )
            else:
                if s not in seen_other:
                    seen_other.add(s)
                    raw_other.append(s)

    _ingest(local_norm, is_remote=False)
    _ingest(remote_norm, is_remote=True)

    # Sort entity names canonically when reconciling distinct peer orders so A->B == B->A,
    # while keeping deterministic observation union: shared observations first in sorted/stable order,
    # followed by sorted symmetric differences so both directions produce identical JSONL.
    out_lines: list[str] = []
    for nm in sorted(set(ent_order)):
        if nm in tomb_ts and meta_ts.get(nm, 0) <= tomb_ts[nm]:
            continue
        loc_o = ent_obs_local.get(nm, [])
        rem_o = ent_obs_remote.get(nm, [])
        if loc_o == rem_o or not rem_o:
            merged_obs = list(loc_o)
        elif not loc_o:
            merged_obs = list(rem_o)
        else:
            # Both peers have distinct observations for the same entity: deterministic union (A->B == B->A)
            merged_obs = sorted(set(loc_o) | set(rem_o))
        ets = sorted(ent_types.get(nm) or ["Concept"])
        ent_rec = {
            "type": "entity",
            "name": nm,
            "entityType": ets[0],
            "observations": merged_obs,
        }
        out_lines.append(_json.dumps(ent_rec, ensure_ascii=False))

    for rk in sorted(rel_order):
        out_lines.append(relations[rk])

    for nm in sorted(meta_ts.keys()):
        if meta_ts[nm] > 0 and meta_ts[nm] > tomb_ts.get(nm, 0):
            out_lines.append(_json.dumps({"type": "entity_meta", "name": nm, "updated_at": meta_ts[nm]}, ensure_ascii=False))

    for nm in sorted(tomb_ts.keys()):
        if tomb_ts[nm] >= meta_ts.get(nm, 0):
            out_lines.append(_json.dumps({"type": "tombstone", "name": nm, "deleted_at": tomb_ts[nm]}, ensure_ascii=False))

    for raw in raw_other:
        out_lines.append(raw)

    out_text = ("\n".join(out_lines) + ("\n" if out_lines else ""))
    local_canon = ("\n".join(local_norm) + ("\n" if local_norm else ""))
    return out_text, (out_text != local_canon)


def safe_rel_path(rel: str) -> str:
    """Validate and normalize a relative POSIX path inside sync workspace root; raise ValueError if unsafe."""
    if not isinstance(rel, str):
        raise ValueError("invalid path")
    s = rel.strip().replace("\\", "/")
    if not s or s.startswith("/") or "\x00" in s:
        raise ValueError("unsafe path")
    parts = [p for p in s.split("/") if p and p != "."]
    if not parts or any(p == ".." for p in parts):
        raise ValueError("path traversal rejected")
    return "/".join(parts)


def is_excluded_rel(rel: str, exclude_dirs: set[str] | None = None) -> bool:
    try:
        norm = safe_rel_path(rel)
    except ValueError:
        return True
    parts = norm.split("/")
    excl = HARD_BLOCK_DIRS | (exclude_dirs or set())
    for seg in parts[:-1]:
        if seg in excl or seg.startswith("."):
            return True
    fn = parts[-1]
    if fn.startswith("."):
        return True
    if ".sync.tmp." in fn:
        return True
    for pat in HARD_BLOCK_FILE_GLOBS:
        if fnmatch.fnmatch(fn, pat) or fnmatch.fnmatch(fn.lower(), pat.lower()):
            return True
    return False


def _file_sha256(fp: str) -> str:
    h = hashlib.sha256()
    with open(fp, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


class WorkspaceScanner:
    """Fast mtime+size cached scanner for safe bidirectional workspace sync."""

    def __init__(self, root: str, exclude_dirs: list[str] | None = None, max_bytes: int = DEFAULT_MAX_FILE_BYTES):
        self.root = os.path.realpath(root) if root else ""
        self.exclude_dirs = set(DEFAULT_EXCLUDE_DIRS)
        if exclude_dirs is not None:
            self.exclude_dirs = HARD_BLOCK_DIRS | set(exclude_dirs)
        self.max_bytes = max(1024, int(max_bytes or DEFAULT_MAX_FILE_BYTES))
        self._lock = threading.Lock()
        self._hash_cache: dict[str, tuple[int, int, str]] = {}  # rel -> (mtime_ns, size, sha256)
        self._last_scan_at = 0.0
        self._last_result: tuple[dict[str, dict[str, Any]], str, int] = ({}, "empty", 0)

    def resolve_abs(self, rel: str) -> str:
        norm = safe_rel_path(rel)
        if is_excluded_rel(norm, self.exclude_dirs):
            raise PermissionError("path excluded by sync policy: " + norm)
        if not self.root:
            raise ValueError("workspace root not configured")
        joined = os.path.join(self.root, norm)
        # N-5 修复：禁止直接访问软链接，并对 realpath 后的相对路径二次复核黑名单，杜绝软链指向 .env 绕过
        if os.path.islink(joined):
            raise PermissionError("refusing symlink in sync path: " + norm)
        fp = os.path.realpath(joined)
        if not (fp == self.root or fp.startswith(self.root + os.sep)):
            raise PermissionError("path escapes workspace root")
        real_rel = os.path.relpath(fp, self.root).replace(os.sep, "/")
        if is_excluded_rel(real_rel, self.exclude_dirs):
            raise PermissionError("resolved path excluded by sync policy: " + real_rel)
        return fp

    def scan(self, ttl_sec: float = 1.0) -> tuple[dict[str, dict[str, Any]], str, int]:
        """Return (files_map, tree_digest, skipped_oversize_count)."""
        if not self.root or not os.path.isdir(self.root):
            return {}, "empty", 0
        now = time.monotonic()
        with self._lock:
            if ttl_sec > 0 and (now - self._last_scan_at) < ttl_sec:
                m, dig, sk = self._last_result
                return dict(m), dig, sk

        files: dict[str, dict[str, Any]] = {}
        skipped_big = 0
        new_cache: dict[str, tuple[int, int, str]] = {}
        with self._lock:
            old_cache = dict(self._hash_cache)

        excl = HARD_BLOCK_DIRS | self.exclude_dirs
        for dp, dns, fns in os.walk(self.root, followlinks=False):
            dns[:] = sorted(d for d in dns if d not in excl and not d.startswith("."))
            for fn in sorted(fns):
                fp = os.path.join(dp, fn)
                if os.path.islink(fp):
                    continue
                rel = os.path.relpath(fp, self.root).replace(os.sep, "/")
                if is_excluded_rel(rel, self.exclude_dirs):
                    continue
                try:
                    st = os.lstat(fp)
                except OSError:
                    continue
                if st.st_size > self.max_bytes:
                    skipped_big += 1
                    continue
                cached = old_cache.get(rel)
                if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
                    digest = cached[2]
                else:
                    try:
                        digest = _file_sha256(fp)
                    except OSError:
                        continue
                new_cache[rel] = (st.st_mtime_ns, st.st_size, digest)
                files[rel] = {
                    "sha256": digest,
                    "size": st.st_size,
                    "mtime": round(st.st_mtime, 3),
                }

        h = hashlib.sha256()
        for rel in sorted(files.keys()):
            h.update(f"{rel}:{files[rel]['sha256']}\n".encode("utf-8"))
        tree_digest = h.hexdigest()[:16] if files else "empty"

        with self._lock:
            self._hash_cache = new_cache
            self._last_scan_at = time.monotonic()
            self._last_result = (files, tree_digest, skipped_big)
        return dict(files), tree_digest, skipped_big


class PeerSyncManager:
    """Runs both Sync Server helpers and optional background Client sync loop against Hub (VPS)."""

    def __init__(
        self,
        state_dir: str,
        workspace_root: str,
        upload_dir: str,
        meta_file: str,
        memory_jsonl_path: str,
        get_trans_db: Callable[[], Any],
        trans_load_fn: Callable[[str], dict[str, Any]],
        trans_save_fn: Callable[[str, dict[str, Any]], None],
        on_session_updated: Callable[[str], None] | None = None,
        on_meta_updated: Callable[[], None] | None = None,
    ):
        self.state_dir = state_dir
        self.default_workspace = workspace_root
        self.upload_dir = upload_dir
        self.meta_file = meta_file
        self.memory_jsonl_path = memory_jsonl_path
        self.get_trans_db = get_trans_db
        self.trans_load_fn = trans_load_fn
        self.trans_save_fn = trans_save_fn
        self.on_session_updated = on_session_updated
        self.on_meta_updated = on_meta_updated

        self.config_path = os.path.join(state_dir, "sync_config.json")
        self.file_state_path = os.path.join(state_dir, "sync_file_state.json")
        self.node_id_path = os.path.join(state_dir, "sync_node_id")
        self.trash_dir = os.path.join(state_dir, "sync_trash")

        self._lock = threading.RLock()
        self._sync_lock = threading.Lock()
        self._wake_ev = threading.Event()
        self._stop_ev = threading.Event()
        self._thread: threading.Thread | None = None
        self._tick_count = 0

        self.node_id = self._load_or_create_node_id()
        self.cfg = self.load_config()
        self.scanner = self._build_scanner()

        self.stats: dict[str, Any] = {
            "state": "idle",
            "lastSyncAt": 0.0,
            "lastError": "",
            "lastDurationMs": 0,
            "peerNodeId": "",
            "sessionsSynced": 0,
            "msgsPushed": 0,
            "msgsPulled": 0,
            "uploadsSynced": 0,
            "filesPushed": 0,
            "filesPulled": 0,
            "filesDeleted": 0,
            "conflicts": 0,
            "workspaceFiles": 0,
            "skippedOversize": 0,
            "cycles": 0,
        }

    def _load_or_create_node_id(self) -> str:
        try:
            if os.path.isfile(self.node_id_path):
                v = open(self.node_id_path, encoding="utf-8").read().strip()
                if v:
                    return v
        except OSError:
            pass
        nid = "node-" + uuid.uuid4().hex[:10]
        try:
            os.makedirs(self.state_dir, exist_ok=True)
            with open(self.node_id_path, "w", encoding="utf-8") as f:
                f.write(nid)
            os.chmod(self.node_id_path, 0o600)
        except OSError:
            pass
        return nid

    def default_config(self) -> dict[str, Any]:
        return {
            "enabled": False,
            "peerUrl": "",
            "peerToken": "",
            "intervalSec": 3,
            "syncChat": True,
            "syncMemory": True,
            "syncUploads": True,
            "syncFiles": True,
            "workspaceRoot": self.default_workspace,
            "maxFileBytes": DEFAULT_MAX_FILE_BYTES,
            "propagateDeletes": True,
            "excludeDirs": list(DEFAULT_EXCLUDE_DIRS),
            "insecureTls": False,
        }

    def load_config(self) -> dict[str, Any]:
        cfg = self.default_config()
        try:
            if os.path.isfile(self.config_path):
                with open(self.config_path, encoding="utf-8") as f:
                    raw = json.load(f)
                if isinstance(raw, dict):
                    cfg.update({k: v for k, v in raw.items() if k in cfg})
        except Exception:
            pass
        cfg["intervalSec"] = max(2, min(int(cfg.get("intervalSec") or 3), 120))
        cfg["maxFileBytes"] = max(65536, min(int(cfg.get("maxFileBytes") or DEFAULT_MAX_FILE_BYTES), 50 * 1024 * 1024))
        cfg["peerUrl"] = str(cfg.get("peerUrl") or "").strip().rstrip("/")
        cfg["peerToken"] = str(cfg.get("peerToken") or "").strip()
        if not cfg.get("workspaceRoot"):
            cfg["workspaceRoot"] = self.default_workspace
        return cfg

    def _build_scanner(self) -> WorkspaceScanner:
        return WorkspaceScanner(
            root=self.cfg.get("workspaceRoot") or self.default_workspace,
            exclude_dirs=self.cfg.get("excludeDirs") if isinstance(self.cfg.get("excludeDirs"), list) else DEFAULT_EXCLUDE_DIRS,
            max_bytes=int(self.cfg.get("maxFileBytes") or DEFAULT_MAX_FILE_BYTES),
        )

    def save_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        broker_enforced = bool(
            (os.environ.get("TOOL_BROKER_SOCK") or "").strip()
            or (os.environ.get("TOOL_BROKER_REQUIRED") or "").strip().lower() in ("1", "true", "yes")
        )
        with self._lock:
            cur = dict(self.cfg)
            prev_url = str(cur.get("peerUrl") or "").strip().rstrip("/")
            explicit_tok = bool(patch and isinstance(patch, dict) and str(patch.get("peerToken") or "").strip())
            for k, v in (patch or {}).items():
                if k not in cur:
                    continue
                if k == "peerToken" and (v is None or str(v).strip() == ""):
                    # Keep existing token unless explicitly replaced
                    continue
                if k == "workspaceRoot" and broker_enforced:
                    req_root = os.path.realpath(str(v or "").strip() or self.default_workspace)
                    def_root = os.path.realpath(self.default_workspace)
                    if req_root != def_root and not req_root.startswith(def_root + os.sep):
                        raise PermissionError("生产沙箱模式下禁止将同步目录越出默认工作区")
                    v = req_root
                cur[k] = v
            cur["peerUrl"] = str(cur.get("peerUrl") or "").strip().rstrip("/")
            if cur["peerUrl"]:
                pu = urllib.parse.urlparse(cur["peerUrl"])
                if pu.scheme.lower() not in ("http", "https"):
                    raise ValueError("peerUrl 仅支持 http:// 或 https://")
                if (pu.hostname or "").strip().lower() in ("169.254.169.254", "metadata.google.internal"):
                    raise ValueError("peerUrl 禁止指向云元数据地址")
                # N-5 修复：若修改了远端主机或协议（如 https 降级 http）且未显式提供新 Token，清空旧 peerToken 防凭据外带
                if prev_url and not explicit_tok:
                    pp = urllib.parse.urlparse(prev_url)
                    if (pu.scheme.lower(), pu.netloc.lower()) != (pp.scheme.lower(), pp.netloc.lower()):
                        cur["peerToken"] = ""
            cur["intervalSec"] = max(2, min(int(cur.get("intervalSec") or 3), 120))
            cur["maxFileBytes"] = max(65536, min(int(cur.get("maxFileBytes") or DEFAULT_MAX_FILE_BYTES), 50 * 1024 * 1024))
            self.cfg = cur
            self.scanner = self._build_scanner()
            _atomic_write_json(self.config_path, cur, mode=0o600)
        if self.cfg.get("enabled") and self.cfg.get("peerUrl"):
            self.start()
            self.notify_local_change()
        return self.public_status()

    def public_status(self) -> dict[str, Any]:
        with self._lock:
            c = dict(self.cfg)
            st = dict(self.stats)
        has_tok = bool(c.pop("peerToken", ""))
        c["hasToken"] = has_tok
        return {
            "ok": True,
            "nodeId": self.node_id,
            "config": c,
            "stats": st,
        }

    # ---------- Server-side Hub Handlers ----------

    def _load_meta_dict(self) -> dict[str, Any]:
        try:
            if os.path.isfile(self.meta_file):
                with open(self.meta_file, encoding="utf-8") as f:
                    d = json.load(f)
                return d if isinstance(d, dict) else {}
        except Exception:
            pass
        return {}

    def _save_meta_dict(self, d: dict[str, Any]) -> None:
        _atomic_write_json(self.meta_file, d, mode=0o600)

    def _resolve_mem_target(self) -> str:
        return os.path.realpath(self.memory_jsonl_path) if self.memory_jsonl_path else ""

    def _with_mem_lock(self, fn):
        import socket as _sock
        real_p = self._resolve_mem_target()
        if not real_p:
            return fn("")
        os.makedirs(os.path.dirname(real_p) or ".", exist_ok=True)
        lock_p = real_p + ".lock"
        token = json.dumps({"pid": os.getpid(), "hostname": _sock.gethostname(), "token": os.urandom(16).hex()})
        deadline = time.monotonic() + 15.0
        while True:
            try:
                fd = os.open(lock_p, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                try:
                    os.write(fd, token.encode("utf-8"))
                finally:
                    os.close(fd)
                break
            except FileExistsError:
                try:
                    st = os.stat(lock_p)
                    stale = (time.time() - st.st_mtime) > 30.0
                    if not stale:
                        with open(lock_p, encoding="utf-8") as lf:
                            owner = json.loads(lf.read())
                        if owner.get("hostname") == _sock.gethostname() and isinstance(owner.get("pid"), int):
                            try:
                                os.kill(owner["pid"], 0)
                            except ProcessLookupError:
                                stale = True
                    if stale:
                        os.unlink(lock_p)
                        continue
                except OSError:
                    continue
                except Exception:
                    pass
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"Timed out waiting for memory lock {lock_p}")
                time.sleep(0.015)
        try:
            return fn(real_p)
        finally:
            try:
                with open(lock_p, encoding="utf-8") as lf:
                    if lf.read() == token:
                        os.unlink(lock_p)
            except OSError:
                pass

    def _read_memory_jsonl(self) -> str:
        try:
            real_p = self._resolve_mem_target()
            if real_p and os.path.isfile(real_p):
                with open(real_p, encoding="utf-8", errors="replace") as f:
                    return f.read()
        except Exception:
            pass
        return ""

    def _write_memory_jsonl(self, text: str) -> None:
        if not self.memory_jsonl_path:
            return

        def _do_write(real_p: str) -> None:
            mode = 0o600
            if os.path.exists(real_p):
                st_f = os.stat(real_p)
                if not os.access(real_p, os.W_OK) or (st_f.st_mode & 0o222) == 0:
                    raise PermissionError(f"Memory file not writable: {real_p}")
                mode = st_f.st_mode & 0o777
            tmp = f"{real_p}.{os.urandom(8).hex()}.tmp"
            try:
                fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, mode)
                try:
                    os.write(fd, text.encode("utf-8"))
                finally:
                    os.close(fd)
                os.chmod(tmp, mode)
                os.replace(tmp, real_p)
            except Exception:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise

        self._with_mem_lock(_do_write)

    def build_manifest(self) -> dict[str, Any]:
        db = self.get_trans_db()
        sessions: dict[str, dict[str, Any]] = {}
        try:
            idx_list = db.list_session_index()
        except Exception:
            idx_list = []
        for sid, _info in idx_list:
            try:
                td = self.trans_load_fn(sid)
                msgs = td.get("messages") or []
                if not msgs:
                    continue
                last_ts = max((int(m.get("ts") or 0) for m in msgs if isinstance(m, dict)), default=0)
                sessions[sid] = {
                    "count": len(msgs),
                    "updatedAt": last_ts,
                    "digest": compute_messages_digest(msgs),
                }
            except Exception:
                continue

        meta_raw = json.dumps(self._load_meta_dict(), sort_keys=True, ensure_ascii=False)
        meta_hash = hashlib.sha256(meta_raw.encode("utf-8")).hexdigest()[:16]
        if self.cfg.get("syncMemory", True):
            mem_raw = self._read_memory_jsonl()
            mem_hash = hashlib.sha256(mem_raw.encode("utf-8")).hexdigest()[:16] if mem_raw else "empty"
        else:
            mem_hash = "disabled"

        f_map, f_digest, skipped = self.scanner.scan(ttl_sec=0.0)
        try:
            up_names = sorted(
                nm for nm in os.listdir(self.upload_dir)
                if not nm.startswith(".") and os.path.isfile(os.path.join(self.upload_dir, nm))
            ) if os.path.isdir(self.upload_dir) else []
        except OSError:
            up_names = []
        return {
            "ok": True,
            "nodeId": self.node_id,
            "serverTime": int(time.time()),
            "sessions": sessions,
            "metaHash": meta_hash,
            "memoryHash": mem_hash,
            "uploads": up_names,
            "files": {
                "root": self.scanner.root,
                "count": len(f_map),
                "treeDigest": f_digest,
                "skippedOversize": skipped,
            },
        }

    def get_session_ids(self, sid: str) -> dict[str, Any]:
        td = self.trans_load_fn(sid)
        msgs = td.get("messages") or []
        ids = [ensure_msg_sync_id(m) for m in msgs if isinstance(m, dict)]
        return {
            "ok": True,
            "sid": sid,
            "syncIds": ids,
            "count": len(ids),
            "digest": compute_messages_digest(msgs),
        }

    def exchange_session(self, sid: str, push_msgs: list[dict[str, Any]], want_ids: list[str]) -> dict[str, Any]:
        td = self.trans_load_fn(sid)
        local_msgs = list(td.get("messages") or [])
        added_cnt = 0
        if push_msgs:
            merged, added_cnt, _added = merge_messages(local_msgs, push_msgs)
            if added_cnt > 0:
                td["messages"] = merged
                # Mark official ACP needing history sync so next official turn knows remote messages
                td["acpNeedsHistorySync"] = True
                self.trans_save_fn(sid, td)
                local_msgs = merged
                if callable(self.on_session_updated):
                    try:
                        self.on_session_updated(sid)
                    except Exception:
                        pass
        want_set = set(str(x) for x in (want_ids or []) if x)
        pulled = []
        if want_set:
            for m in local_msgs:
                if not isinstance(m, dict):
                    continue
                mid = ensure_msg_sync_id(m)
                if mid in want_set:
                    mc = dict(m)
                    mc.setdefault("syncId", mid)
                    pulled.append(mc)
        return {
            "ok": True,
            "sid": sid,
            "added": added_cnt,
            "pulled": pulled,
            "count": len(local_msgs),
            "digest": compute_messages_digest(local_msgs),
        }

    def exchange_meta(self, remote_meta: dict[str, Any] | None, remote_memory_jsonl: str | None) -> dict[str, Any]:
        local_meta = self._load_meta_dict()
        if isinstance(remote_meta, dict) and remote_meta:
            merged_meta, m_changed = merge_session_meta(local_meta, remote_meta)
            if m_changed:
                self._save_meta_dict(merged_meta)
                local_meta = merged_meta
                if callable(self.on_meta_updated):
                    try:
                        self.on_meta_updated()
                    except Exception:
                        pass

        if not self.cfg.get("syncMemory", True):
            return {
                "ok": True,
                "sessionMeta": local_meta,
                "memoryJsonl": "",
                "memorySyncDisabled": True,
            }

        def _sync_mem(real_p: str) -> str:
            cur_mem = ""
            if real_p and os.path.isfile(real_p):
                with open(real_p, encoding="utf-8", errors="replace") as f:
                    cur_mem = f.read()
            if isinstance(remote_memory_jsonl, str) and remote_memory_jsonl.strip():
                merged_mem, mem_changed = merge_jsonl_lines(cur_mem, remote_memory_jsonl)
                if mem_changed:
                    if os.path.exists(real_p):
                        st_f = os.stat(real_p)
                        if not os.access(real_p, os.W_OK) or (st_f.st_mode & 0o222) == 0:
                            raise PermissionError(f"Memory file not writable: {real_p}")
                        mode = st_f.st_mode & 0o777
                    else:
                        mode = 0o600
                    tmp = f"{real_p}.{os.urandom(8).hex()}.tmp"
                    try:
                        fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, mode)
                        try:
                            os.write(fd, merged_mem.encode("utf-8"))
                        finally:
                            os.close(fd)
                        os.chmod(tmp, mode)
                        os.replace(tmp, real_p)
                    except Exception:
                        try:
                            os.unlink(tmp)
                        except OSError:
                            pass
                        raise
                    cur_mem = merged_mem
            return cur_mem

        local_mem = self._with_mem_lock(_sync_mem) if self.memory_jsonl_path else ""

        return {
            "ok": True,
            "sessionMeta": local_meta,
            "memoryJsonl": local_mem,
        }

    def get_upload_bytes(self, name: str) -> bytes | None:
        safe = os.path.basename(str(name or "").strip())
        if not safe or safe != name or ".." in safe or "\x00" in safe:
            raise ValueError("invalid upload name")
        fp = os.path.realpath(os.path.join(self.upload_dir, safe))
        root = os.path.realpath(self.upload_dir)
        if not fp.startswith(root + os.sep):
            raise PermissionError("upload path escape")
        if not os.path.isfile(fp):
            return None
        if os.path.getsize(fp) > DEFAULT_MAX_UPLOAD_BYTES:
            raise ValueError("upload exceeds size limit")
        with open(fp, "rb") as f:
            return f.read()

    def put_upload_bytes(self, name: str, raw: bytes) -> dict[str, Any]:
        safe = os.path.basename(str(name or "").strip())
        if not safe or safe != name or ".." in safe or "\x00" in safe:
            raise ValueError("invalid upload name")
        if len(raw) > DEFAULT_MAX_UPLOAD_BYTES:
            raise ValueError("upload exceeds size limit")
        os.makedirs(self.upload_dir, exist_ok=True)
        fp = os.path.realpath(os.path.join(self.upload_dir, safe))
        root = os.path.realpath(self.upload_dir)
        if not fp.startswith(root + os.sep):
            raise PermissionError("upload path escape")
        if not os.path.isfile(fp) or os.path.getsize(fp) != len(raw):
            _atomic_write_bytes(fp, raw)
        return {"ok": True, "name": safe, "size": len(raw)}

    def get_files_manifest(self) -> dict[str, Any]:
        files, digest, skipped = self.scanner.scan(ttl_sec=0.0)
        return {
            "ok": True,
            "nodeId": self.node_id,
            "root": self.scanner.root,
            "treeDigest": digest,
            "skippedOversize": skipped,
            "files": files,
        }

    def get_workspace_file(self, rel: str) -> tuple[bytes, dict[str, Any]]:
        fp = self.scanner.resolve_abs(rel)
        if not os.path.isfile(fp) or os.path.islink(fp):
            raise FileNotFoundError("file not found")
        st = os.lstat(fp)
        if st.st_size > self.scanner.max_bytes:
            raise ValueError("file exceeds max sync size")
        with open(fp, "rb") as f:
            raw = f.read()
        meta = {
            "path": safe_rel_path(rel),
            "size": len(raw),
            "mtime": round(st.st_mtime, 3),
            "sha256": hashlib.sha256(raw).hexdigest(),
        }
        return raw, meta

    def put_workspace_file(self, rel: str, raw: bytes, mtime: float | None = None) -> dict[str, Any]:
        if len(raw) > self.scanner.max_bytes:
            raise ValueError("file exceeds max sync size")
        fp = self.scanner.resolve_abs(rel)
        if os.path.islink(fp):
            raise PermissionError("refusing to overwrite symlink")
        _atomic_write_bytes(fp, raw, mtime=mtime)
        return {
            "ok": True,
            "path": safe_rel_path(rel),
            "size": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
        }

    def delete_workspace_file(self, rel: str, expected_sha256: str = "") -> dict[str, Any]:
        fp = self.scanner.resolve_abs(rel)
        if not os.path.isfile(fp) or os.path.islink(fp):
            return {"ok": True, "deleted": False}
        if expected_sha256:
            cur_sha = _file_sha256(fp)
            if cur_sha != expected_sha256:
                return {"ok": False, "conflict": True, "reason": "file changed on remote"}
        os.makedirs(self.trash_dir, exist_ok=True)
        safe_nm = re.sub(r"[^A-Za-z0-9_.-]", "_", safe_rel_path(rel))[-100:]
        trash_dst = os.path.join(self.trash_dir, f"{int(time.time())}_{safe_nm}")
        try:
            os.replace(fp, trash_dst)
        except OSError:
            os.unlink(fp)
        return {"ok": True, "deleted": True}

    # ---------- Client-side HTTP helpers ----------

    def _http_req(
        self,
        method: str,
        subpath: str,
        json_body: Any = None,
        raw_body: bytes | None = None,
        extra_headers: dict[str, str] | None = None,
        timeout: float = 20.0,
    ) -> tuple[int, bytes, dict[str, str]]:
        base = self.cfg.get("peerUrl") or ""
        tok = self.cfg.get("peerToken") or ""
        if not base or not tok:
            raise RuntimeError("未配置远端 VPS 地址或 Token")
        url = base + subpath
        headers = {
            "x-local-token": tok,
            "accept": "application/json",
            "user-agent": "antigravity-web-sync/1.0",
        }
        data = None
        if json_body is not None:
            data = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
            headers["content-type"] = "application/json"
        elif raw_body is not None:
            data = raw_body
            headers["content-type"] = "application/octet-stream"
        if extra_headers:
            headers.update(extra_headers)
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        ctx = None
        if url.lower().startswith("https://"):
            ctx = ssl._create_unverified_context() if self.cfg.get("insecureTls") else ssl.create_default_context()
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                return resp.status, resp.read(), {k.lower(): v for k, v in resp.headers.items()}
        except urllib.error.HTTPError as e:
            err_body = e.read() if hasattr(e, "read") else b""
            raise RuntimeError(f"HTTP {e.code}: {err_body.decode('utf-8', 'ignore')[:180]}")

    def _http_json(self, method: str, subpath: str, body: Any = None, timeout: float = 20.0) -> dict[str, Any]:
        _st, raw, _h = self._http_req(method, subpath, json_body=body, timeout=timeout)
        return json.loads(raw.decode("utf-8"))

    # ---------- Client-side Sync Cycles ----------

    def _load_file_baseline(self) -> dict[str, dict[str, Any]]:
        try:
            if os.path.isfile(self.file_state_path):
                with open(self.file_state_path, encoding="utf-8") as f:
                    d = json.load(f)
                if isinstance(d, dict):
                    return d
        except Exception:
            pass
        return {}

    def _save_file_baseline(self, baseline: dict[str, dict[str, Any]]) -> None:
        _atomic_write_json(self.file_state_path, baseline, mode=0o600)

    def _sync_uploads_for_messages(
        self, msgs: list[dict[str, Any]], direction: str, remote_uploads: set[str] | None = None
    ) -> int:
        if not self.cfg.get("syncUploads", True):
            return 0
        count = 0
        for nm in extract_upload_names(msgs):
            fp = os.path.join(self.upload_dir, nm)
            if direction == "pull":
                if os.path.isfile(fp):
                    continue
                try:
                    _st, raw, _h = self._http_req(
                        "GET", "/api/sync/upload?name=" + urllib.parse.quote(nm), timeout=30.0
                    )
                    if raw:
                        self.put_upload_bytes(nm, raw)
                        count += 1
                except Exception:
                    continue
            elif direction == "push":
                if remote_uploads is not None and nm in remote_uploads:
                    continue
                if not os.path.isfile(fp):
                    continue
                try:
                    raw = self.get_upload_bytes(nm)
                    if raw is not None:
                        self._http_json(
                            "POST",
                            "/api/sync/upload",
                            {"name": nm, "contentB64": base64.b64encode(raw).decode("ascii")},
                            timeout=30.0,
                        )
                        if remote_uploads is not None:
                            remote_uploads.add(nm)
                        count += 1
                except Exception:
                    continue
        return count

    def _sync_workspace_files(self, remote_tree_digest: str = "") -> dict[str, int]:
        res = {"pushed": 0, "pulled": 0, "deleted": 0, "conflicts": 0, "total": 0, "skipped": 0}
        if not self.cfg.get("syncFiles", True):
            return res
        local_map, local_digest, skipped = self.scanner.scan(ttl_sec=0.0)
        res["total"] = len(local_map)
        res["skipped"] = skipped
        if remote_tree_digest and local_digest == remote_tree_digest:
            # Fast-path: trees match identically, just ensure baseline is up to date
            baseline = self._load_file_baseline()
            if len(baseline) != len(local_map):
                self._save_file_baseline(local_map)
            return res

        rm = self._http_json("GET", "/api/sync/files/manifest", timeout=25.0)
        remote_map = rm.get("files") if isinstance(rm.get("files"), dict) else {}
        baseline = self._load_file_baseline()
        propagate_del = bool(self.cfg.get("propagateDeletes", True))

        all_paths = sorted(set(local_map.keys()) | set(remote_map.keys()) | set(baseline.keys()))
        ops_done = 0
        max_ops = 120
        baseline_dirty = False

        for rel in all_paths:
            if ops_done >= max_ops:
                break
            if is_excluded_rel(rel, self.scanner.exclude_dirs):
                if rel in baseline:
                    baseline.pop(rel, None)
                    baseline_dirty = True
                continue
            loc = local_map.get(rel)
            rem = remote_map.get(rel)
            base = baseline.get(rel)

            # Both exist and identical
            if loc and rem and loc["sha256"] == rem["sha256"]:
                if not base or base.get("sha256") != loc["sha256"]:
                    baseline[rel] = dict(loc)
                    baseline_dirty = True
                continue

            # Both gone
            if not loc and not rem:
                if rel in baseline:
                    baseline.pop(rel, None)
                    baseline_dirty = True
                continue

            # Only local exists
            if loc and not rem:
                if base and base.get("sha256") == loc["sha256"] and propagate_del:
                    # Remote deleted an unchanged synced file -> move local to trash
                    try:
                        self.delete_workspace_file(rel, expected_sha256=loc["sha256"])
                        baseline.pop(rel, None)
                        baseline_dirty = True
                        res["deleted"] += 1
                        ops_done += 1
                    except Exception:
                        pass
                else:
                    # New local file or locally edited after remote delete -> push to remote
                    try:
                        raw, meta = self.get_workspace_file(rel)
                        self._http_json(
                            "POST",
                            "/api/sync/files/put",
                            {
                                "path": rel,
                                "mtime": meta["mtime"],
                                "sha256": meta["sha256"],
                                "contentB64": base64.b64encode(raw).decode("ascii"),
                            },
                            timeout=30.0,
                        )
                        baseline[rel] = dict(loc)
                        baseline_dirty = True
                        res["pushed"] += 1
                        ops_done += 1
                    except Exception:
                        pass
                continue

            # Only remote exists
            if rem and not loc:
                if base and base.get("sha256") == rem["sha256"] and propagate_del:
                    # Local deleted an unchanged synced file -> delete on remote
                    try:
                        dres = self._http_json(
                            "POST",
                            "/api/sync/files/delete",
                            {"path": rel, "expectedSha256": rem["sha256"]},
                            timeout=15.0,
                        )
                        if dres.get("ok"):
                            baseline.pop(rel, None)
                            baseline_dirty = True
                            res["deleted"] += 1
                            ops_done += 1
                    except Exception:
                        pass
                else:
                    # New remote file or remotely edited after local delete -> pull
                    try:
                        g = self._http_json(
                            "GET", "/api/sync/files/get?path=" + urllib.parse.quote(rel), timeout=30.0
                        )
                        raw = base64.b64decode(g["contentB64"])
                        self.put_workspace_file(rel, raw, mtime=float(g.get("mtime") or 0) or None)
                        baseline[rel] = dict(rem)
                        baseline_dirty = True
                        res["pulled"] += 1
                        ops_done += 1
                    except Exception:
                        pass
                continue

            # Both exist with DIFFERENT hashes
            assert loc is not None and rem is not None
            loc_changed = (not base) or (loc["sha256"] != base.get("sha256"))
            rem_changed = (not base) or (rem["sha256"] != base.get("sha256"))

            if loc_changed and not rem_changed:
                # Only local edited -> push
                try:
                    raw, meta = self.get_workspace_file(rel)
                    self._http_json(
                        "POST",
                        "/api/sync/files/put",
                        {
                            "path": rel,
                            "mtime": meta["mtime"],
                            "sha256": meta["sha256"],
                            "contentB64": base64.b64encode(raw).decode("ascii"),
                        },
                        timeout=30.0,
                    )
                    baseline[rel] = dict(loc)
                    baseline_dirty = True
                    res["pushed"] += 1
                    ops_done += 1
                except Exception:
                    pass
            elif rem_changed and not loc_changed:
                # Only remote edited -> pull
                try:
                    g = self._http_json(
                        "GET", "/api/sync/files/get?path=" + urllib.parse.quote(rel), timeout=30.0
                    )
                    raw = base64.b64decode(g["contentB64"])
                    self.put_workspace_file(rel, raw, mtime=float(g.get("mtime") or 0) or None)
                    baseline[rel] = dict(rem)
                    baseline_dirty = True
                    res["pulled"] += 1
                    ops_done += 1
                except Exception:
                    pass
            else:
                # True conflict: keep newer mtime at rel, preserve older copy as .sync-conflict-*
                try:
                    stem, ext = os.path.splitext(rel)
                    conflict_rel = f"{stem}.sync-conflict-{int(time.time())}{ext}"
                    g = self._http_json(
                        "GET", "/api/sync/files/get?path=" + urllib.parse.quote(rel), timeout=30.0
                    )
                    rem_raw = base64.b64decode(g["contentB64"])
                    loc_raw, loc_meta = self.get_workspace_file(rel)
                    if float(loc["mtime"]) >= float(rem["mtime"]):
                        # Local is newer -> save remote copy as conflict file, push local as canonical
                        self.put_workspace_file(conflict_rel, rem_raw, mtime=float(rem["mtime"]))
                        self._http_json(
                            "POST",
                            "/api/sync/files/put",
                            {
                                "path": rel,
                                "mtime": loc_meta["mtime"],
                                "sha256": loc_meta["sha256"],
                                "contentB64": base64.b64encode(loc_raw).decode("ascii"),
                            },
                            timeout=30.0,
                        )
                        baseline[rel] = dict(loc)
                        res["pushed"] += 1
                    else:
                        # Remote is newer -> save local copy as conflict file, pull remote as canonical
                        self.put_workspace_file(conflict_rel, loc_raw, mtime=float(loc["mtime"]))
                        self.put_workspace_file(rel, rem_raw, mtime=float(rem["mtime"]))
                        baseline[rel] = dict(rem)
                        res["pulled"] += 1
                    baseline_dirty = True
                    res["conflicts"] += 1
                    ops_done += 1
                except Exception:
                    pass

        if baseline_dirty:
            self._save_file_baseline(baseline)
        # If we hit max_ops batch cap, immediately re-wake worker to finish remaining files
        if ops_done >= max_ops:
            self._wake_ev.set()
        return res

    def sync_once(self, include_files: bool = True) -> dict[str, Any]:
        if not self.cfg.get("peerUrl") or not self.cfg.get("peerToken"):
            return {"ok": False, "error": "未配置远端 VPS 地址或 Token"}
        if not self._sync_lock.acquire(blocking=False):
            return {"ok": True, "skipped": "busy"}
        t0 = time.monotonic()
        with self._lock:
            self.stats["state"] = "syncing"
        try:
            remote_m = self._http_json("GET", "/api/sync/manifest", timeout=15.0)
            if remote_m.get("nodeId") == self.node_id:
                raise RuntimeError("对端 nodeId 与本机相同，已中止防自回环")

            local_m = self.build_manifest()
            pushed_msgs = 0
            pulled_msgs = 0
            uploads_synced = 0
            sessions_touched = 0

            if self.cfg.get("syncChat", True):
                rem_uploads = set(remote_m.get("uploads") or [])
                loc_sess = local_m.get("sessions") or {}
                rem_sess = remote_m.get("sessions") or {}
                all_sids = sorted(set(loc_sess.keys()) | set(rem_sess.keys()))
                for sid in all_sids:
                    ld = (loc_sess.get(sid) or {}).get("digest") or ""
                    rd = (rem_sess.get(sid) or {}).get("digest") or ""
                    if ld and ld == rd:
                        continue
                    td = self.trans_load_fn(sid)
                    local_msgs = list(td.get("messages") or [])
                    local_by_id = {}
                    for m in local_msgs:
                        if isinstance(m, dict):
                            mid = ensure_msg_sync_id(m)
                            mc = dict(m)
                            mc.setdefault("syncId", mid)
                            local_by_id[mid] = mc

                    rem_ids_resp = self._http_json(
                        "GET", "/api/sync/session/ids?sid=" + urllib.parse.quote(sid), timeout=15.0
                    )
                    rem_ids = list(rem_ids_resp.get("syncIds") or [])
                    rem_id_set = set(rem_ids)
                    to_push = [m for mid, m in local_by_id.items() if mid not in rem_id_set]
                    want_ids = [mid for mid in rem_ids if mid not in local_by_id]
                    if not to_push and not want_ids:
                        continue

                    if to_push:
                        uploads_synced += self._sync_uploads_for_messages(to_push, "push", remote_uploads=rem_uploads)

                    ex = self._http_json(
                        "POST",
                        "/api/sync/session/exchange",
                        {"sid": sid, "push": to_push, "wantIds": want_ids},
                        timeout=30.0,
                    )
                    pushed_msgs += int(ex.get("added") or 0)
                    pulled = list(ex.get("pulled") or [])
                    if pulled:
                        uploads_synced += self._sync_uploads_for_messages(pulled, "pull")
                        merged, added_local, _ = merge_messages(local_msgs, pulled)
                        if added_local > 0:
                            td["messages"] = merged
                            td["acpNeedsHistorySync"] = True
                            self.trans_save_fn(sid, td)
                            pulled_msgs += added_local
                            if callable(self.on_session_updated):
                                try:
                                    self.on_session_updated(sid)
                                except Exception:
                                    pass
                    sessions_touched += 1

            # Meta + memory.jsonl sync
            if self.cfg.get("syncMemory", True):
                if (
                    local_m.get("metaHash") != remote_m.get("metaHash")
                    or local_m.get("memoryHash") != remote_m.get("memoryHash")
                ):
                    loc_meta = self._load_meta_dict()
                    loc_mem = self._read_memory_jsonl()
                    ex_m = self._http_json(
                        "POST",
                        "/api/sync/meta/exchange",
                        {"sessionMeta": loc_meta, "memoryJsonl": loc_mem},
                        timeout=20.0,
                    )
                    rm_meta = ex_m.get("sessionMeta")
                    if isinstance(rm_meta, dict):
                        merged_meta, changed = merge_session_meta(loc_meta, rm_meta)
                        if changed:
                            self._save_meta_dict(merged_meta)
                            if callable(self.on_meta_updated):
                                try:
                                    self.on_meta_updated()
                                except Exception:
                                    pass
                    rm_mem = ex_m.get("memoryJsonl")
                    if isinstance(rm_mem, str):
                        merged_mem, changed = merge_jsonl_lines(loc_mem, rm_mem)
                        if changed:
                            self._write_memory_jsonl(merged_mem)

            # Workspace files sync
            f_res = {"pushed": 0, "pulled": 0, "deleted": 0, "conflicts": 0, "total": 0, "skipped": 0}
            if include_files and self.cfg.get("syncFiles", True):
                rem_f_digest = ((remote_m.get("files") or {}).get("treeDigest")) or ""
                f_res = self._sync_workspace_files(remote_tree_digest=rem_f_digest)

            dur_ms = int((time.monotonic() - t0) * 1000)
            with self._lock:
                self.stats["state"] = "ok"
                self.stats["lastSyncAt"] = time.time()
                self.stats["lastError"] = ""
                self.stats["lastDurationMs"] = dur_ms
                self.stats["peerNodeId"] = remote_m.get("nodeId") or ""
                self.stats["sessionsSynced"] = len(set((local_m.get("sessions") or {}).keys()) | set((remote_m.get("sessions") or {}).keys()))
                self.stats["msgsPushed"] += pushed_msgs
                self.stats["msgsPulled"] += pulled_msgs
                self.stats["uploadsSynced"] += uploads_synced
                self.stats["filesPushed"] += f_res["pushed"]
                self.stats["filesPulled"] += f_res["pulled"]
                self.stats["filesDeleted"] += f_res["deleted"]
                self.stats["conflicts"] += f_res["conflicts"]
                self.stats["workspaceFiles"] = f_res["total"] or ((local_m.get("files") or {}).get("count") or 0)
                self.stats["skippedOversize"] = f_res["skipped"]
                self.stats["cycles"] += 1
            return {
                "ok": True,
                "durationMs": dur_ms,
                "sessionsTouched": sessions_touched,
                "msgsPushed": pushed_msgs,
                "msgsPulled": pulled_msgs,
                "uploadsSynced": uploads_synced,
                "files": f_res,
            }
        except Exception as e:
            err = str(e)[:220]
            with self._lock:
                self.stats["state"] = "error"
                self.stats["lastError"] = err
                self.stats["lastDurationMs"] = int((time.monotonic() - t0) * 1000)
            return {"ok": False, "error": err}
        finally:
            self._sync_lock.release()

    def notify_local_change(self) -> None:
        if self.cfg.get("enabled") and self.cfg.get("peerUrl"):
            self._wake_ev.set()

    def start(self) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._stop_ev.clear()
            self._thread = threading.Thread(target=self._loop, name="peer-sync", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop_ev.set()
        self._wake_ev.set()

    def _loop(self) -> None:
        # Short initial delay so HTTP server binds first
        self._wake_ev.wait(timeout=1.5)
        while not self._stop_ev.is_set():
            self._wake_ev.clear()
            if self.cfg.get("enabled") and self.cfg.get("peerUrl") and self.cfg.get("peerToken"):
                self._tick_count += 1
                # Sync workspace files on first tick and every 2nd tick (~6s), chat every tick (~3s)
                include_files = (self._tick_count == 1) or (self._tick_count % 2 == 0)
                self.sync_once(include_files=include_files)
            wait_s = max(2, int(self.cfg.get("intervalSec") or 3))
            self._wake_ev.wait(timeout=wait_s)
