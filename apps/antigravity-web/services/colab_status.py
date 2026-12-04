"""Read-only, strictly redacted local Colab GPU session status aggregator (3A).

Aggregates:
- Default ``colab-cli`` sessions file (``~/.config/colab-cli/sessions.json``)
- Multi-account ``colab-pool`` per-account ``sessions.json`` under ``~/.colab-pool``

Security & honesty guarantees:
- Strict positive field whitelist only: ``name``, ``accelerator``, ``variant``,
  ``machine_shape``, ``running``, ``token_expires_at``, ``last_execution``,
  plus backend-tracked ``first_seen_at`` and non-sensitive ``account`` / ``source`` labels.
- Never emits ``token``, ``url``, ``endpoint``, headers, cookies, emails, or file paths.
- Resilient ``try/except`` JSON parsing for concurrent/partial/corrupt writes.
- Clearly distinguishes recent execution time, local recorded sessions, and uncalibrated
  cloud status (explicitly noting that missing local files do NOT mean no cloud GPU).
- Zero import-time side effects, zero file writes, zero network calls.
"""
import json
import os
import re
import threading
import time

_FORBIDDEN_VALUE_RE = re.compile(
    r"(?:^|\s)(?:https?://|wss?://|bearer\s+|ya29\.|sk-|ghp_|xox[baprs]-)",
    re.I,
)
_SAFE_ACCOUNT_RE = re.compile(r"[^A-Za-z0-9._-]")

# Strict positive whitelist for every session item returned to callers.
SESSION_PUBLIC_FIELDS = (
    "name",
    "accelerator",
    "variant",
    "machine_shape",
    "running",
    "token_expires_at",
    "last_execution",
    "first_seen_at",
    "account",
    "source",
)


def _clean_short_str(value, max_len=64):
    if value is None or isinstance(value, (bool, dict, list, tuple, set)):
        return ""
    text = str(value).strip()
    if not text or _FORBIDDEN_VALUE_RE.search(text):
        return ""
    return text[:max_len]


def _clean_timestamp_value(value):
    """Accept only numeric timestamps or short non-secret timestamp strings."""
    if value is None or isinstance(value, (bool, dict, list, tuple, set)):
        return None
    if isinstance(value, (int, float)):
        if value != value or value in (float("inf"), float("-inf")):
            return None
        return value
    text = str(value).strip()
    if not text or len(text) > 64:
        return None
    if _FORBIDDEN_VALUE_RE.search(text):
        return None
    # Guard against accidental token-like opaque blobs without timestamp punctuation/digits.
    if not any(ch.isdigit() for ch in text):
        return None
    return text


def _clean_account_label(label, fallback="default"):
    raw = str(label or "").strip()
    if not raw or "@" in raw or "/" in raw or "\\" in raw:
        return fallback
    cleaned = _SAFE_ACCOUNT_RE.sub("_", raw)[:48].strip("._-")
    return cleaned or fallback


def _extract_raw_session_items(payload):
    """Normalize dict/list/wrapped sessions.json structures into [(name_hint, entry_dict)]."""
    if isinstance(payload, list):
        out = []
        for idx, item in enumerate(payload):
            if isinstance(item, dict):
                out.append((str(item.get("name") or f"session-{idx + 1}"), item))
        return out
    if not isinstance(payload, dict):
        return []
    inner = payload.get("sessions")
    if isinstance(inner, dict):
        return [(str(k), v) for k, v in inner.items() if isinstance(v, dict)]
    if isinstance(inner, list):
        return [
            (str(v.get("name") or f"session-{idx + 1}"), v)
            for idx, v in enumerate(inner)
            if isinstance(v, dict)
        ]
    # Direct mapping: {"job-name": {"accelerator": "T4", ...}}
    items = []
    for k, v in payload.items():
        if isinstance(v, dict):
            items.append((str(k), v))
    return items


def _timestamp_sort_key(val):
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return (1, float(val), "")
    if isinstance(val, str) and val:
        return (2, 0.0, val)
    return (0, 0.0, "")


class ColabStatusTracker:
    """Thread-safe read-only aggregator for local colab-cli & colab-pool session files."""

    def __init__(self, *, default_sessions_path=None, pool_root=None, clock=None):
        self._default_sessions_path = default_sessions_path
        self._pool_root = pool_root
        self._clock = clock or time.time
        self._lock = threading.Lock()
        self._first_seen = {}  # (account_label, session_name) -> float epoch seconds

    def _resolve_default_path(self):
        if self._default_sessions_path is not None:
            return str(self._default_sessions_path)
        return os.path.expanduser("~/.config/colab-cli/sessions.json")

    def _resolve_pool_root(self):
        if self._pool_root is not None:
            return str(self._pool_root)
        return os.path.expanduser("~/.colab-pool")

    def _discover_sources(self):
        """Return deduplicated list of (account_label, source_kind, file_path)."""
        default_path = self._resolve_default_path()
        pool_root = self._resolve_pool_root()
        sources = []
        seen_realpaths = set()

        def _add(account_label, source_kind, fp):
            if not fp:
                return
            rp = os.path.realpath(fp)
            if rp in seen_realpaths:
                return
            seen_realpaths.add(rp)
            sources.append((_clean_account_label(account_label, fallback=source_kind), source_kind, fp))

        # 1. Inspect colab-pool accounts.json if present (never expose email/home/paths)
        reg_path = os.path.join(pool_root, "accounts.json") if pool_root else ""
        if reg_path and os.path.isfile(reg_path):
            try:
                with open(reg_path, encoding="utf-8", errors="replace") as f:
                    reg = json.load(f)
                if isinstance(reg, dict):
                    for acct_name in sorted(reg.keys()):
                        cfg = reg.get(acct_name)
                        if not isinstance(cfg, dict):
                            continue
                        home = cfg.get("home")
                        if home:
                            _add(acct_name, "colab-pool", os.path.join(str(home), "sessions.json"))
                        else:
                            _add(acct_name, "default", default_path)
            except Exception:
                pass

        # 2. Always include default colab-cli sessions.json (deduplicated against pool main)
        _add("default", "default", default_path)

        # 3. Also discover any pool subdirectories with a sessions.json even if accounts.json is absent/corrupt
        if pool_root and os.path.isdir(pool_root):
            try:
                for entry in sorted(os.listdir(pool_root)):
                    if not entry or entry.startswith("."):
                        continue
                    sub = os.path.join(pool_root, entry)
                    if os.path.isdir(sub):
                        cand = os.path.join(sub, "sessions.json")
                        if os.path.isfile(cand):
                            _add(entry, "colab-pool", cand)
            except OSError:
                pass

        return sources

    def snapshot(self):
        """Read all local Colab session files and return a strictly redacted status summary."""
        now = float(self._clock())
        sources_spec = self._discover_sources()

        sessions = []
        source_reports = []
        local_files_found = 0
        parse_errors = 0
        clean_accounts = set()
        seen_keys = set()
        latest_exec = None

        for acct_label, source_kind, fp in sources_spec:
            exists = os.path.isfile(fp)
            readable = False
            parse_err = False
            count = 0

            if exists:
                local_files_found += 1
                try:
                    with open(fp, encoding="utf-8", errors="replace") as f:
                        raw_text = f.read()
                    readable = True
                    payload = json.loads(raw_text) if raw_text.strip() else {}
                    if not isinstance(payload, (dict, list)):
                        raise ValueError("unexpected json root")
                except Exception:
                    parse_err = True
                    parse_errors += 1
                    payload = None

                if not parse_err and payload is not None:
                    clean_accounts.add(acct_label)
                    for name_hint, entry in _extract_raw_session_items(payload):
                        sess_name = _clean_short_str(entry.get("name") or name_hint, max_len=120)
                        if not sess_name:
                            continue
                        key = (acct_label, sess_name)
                        seen_keys.add(key)
                        with self._lock:
                            first_seen = self._first_seen.get(key)
                            if first_seen is None:
                                first_seen = now
                                self._first_seen[key] = first_seen

                        last_exec = _clean_timestamp_value(entry.get("last_execution"))
                        if last_exec is not None:
                            if latest_exec is None or _timestamp_sort_key(last_exec) > _timestamp_sort_key(latest_exec):
                                latest_exec = last_exec

                        item = {
                            "name": sess_name,
                            "accelerator": _clean_short_str(entry.get("accelerator"), max_len=64),
                            "variant": _clean_short_str(entry.get("variant"), max_len=64),
                            "machine_shape": _clean_short_str(entry.get("machine_shape"), max_len=64),
                            "running": bool(entry.get("running")),
                            "token_expires_at": _clean_timestamp_value(entry.get("token_expires_at")),
                            "last_execution": last_exec,
                            "first_seen_at": round(float(first_seen), 3),
                            "account": acct_label,
                            "source": source_kind,
                        }
                        sessions.append(item)
                        count += 1
            else:
                clean_accounts.add(acct_label)

            source_reports.append({
                "account": acct_label,
                "source": source_kind,
                "fileExists": exists,
                "readable": readable,
                "parseError": parse_err,
                "sessionCount": count,
            })

        # Evict disappeared sessions ONLY for accounts read cleanly (preserve first_seen_at across partial-write errors).
        with self._lock:
            stale = [
                k for k in list(self._first_seen.keys())
                if k[0] in clean_accounts and k not in seen_keys
            ]
            for k in stale:
                self._first_seen.pop(k, None)

        sessions.sort(key=lambda s: (not s["running"], s["account"], s["name"]))
        active_count = sum(1 for s in sessions if s["running"])
        local_missing = local_files_found == 0
        cloud_note = (
            "未检测到本机 Colab sessions.json，但本地文件缺失不等于云端无运行中的 GPU（未向云端实时校准）。"
            if local_missing
            else "仅基于本机 sessions.json 只读汇总，未向云端实时校准；云端实际运行状态可能与本地记录存在差异。"
        )
        return {
            "sessions": sessions,
            "activeCount": active_count,
            "localRecordedCount": len(sessions),
            "lastExecutionAt": latest_exec,
            "localFilesFound": local_files_found,
            "parseErrors": parse_errors,
            "sources": source_reports,
            "cloudCalibration": {
                "calibrated": False,
                "status": "local_only_uncalibrated",
                "localFilesMissing": local_missing,
                "note": cloud_note,
            },
            "checkedAt": round(now, 3),
        }

    def reset_tracking(self):
        with self._lock:
            self._first_seen.clear()


DEFAULT_TRACKER = ColabStatusTracker()


def get_colab_status(*, default_sessions_path=None, pool_root=None):
    """Convenience read-only snapshot; uses DEFAULT_TRACKER when no custom paths are supplied."""
    if default_sessions_path is None and pool_root is None:
        return DEFAULT_TRACKER.snapshot()
    return ColabStatusTracker(
        default_sessions_path=default_sessions_path,
        pool_root=pool_root,
    ).snapshot()
