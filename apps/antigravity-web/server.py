#!/usr/bin/env python3
"""Antigravity 网页客户端（ACP 版）薄入口壳（Phase 3b）。

职责收敛为：
- CLI 启动与自守护（main / _supervise）
- 应用装配（bootstrap.build_application）与兼容门面（_ServerFacade）
- 认证 / Cookie CSRF / HTTP 传输原语与 4 域 routes/* 分发
"""
import gzip
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
os.environ.pop("LD_PRELOAD", None)
os.environ.pop("MALLOC_CONF", None)
import re
import secrets
import shutil
import sys
import threading
import time
import types
from urllib.parse import parse_qs, urlparse
import uuid

import agent_tools
import attachment_pipeline as attachments_mod
import bootstrap as bootstrap_mod
import compress as compress_mod
import model_verify as verify_mod
import operation_permissions as operation_permissions_mod
import peer_sync as peer_sync_mod
import privacy_vault as privacy_vault_mod
import providers as providers_mod
import quota_dashboard as quota_dashboard_mod
import routes as _routes_mod
from routes import (
    COMMANDS,
    DEFAULT_SETTINGS,
    RELOAD_DRAIN_TIMEOUT,
    RouteContext,
    UNHANDLED as _UNHANDLED,
    _SETTINGS_LOCK,
    _VALID_EFFORT_LEVELS,
    admin_quota as _admin_quota,
    chat_stream as _chat_stream,
    normalize_upload_path,
    pages_static as _pages_static,
    workbench as _workbench,
)
import runtime_ctl as rtctl
import scheduler as sched
from services import (
    acp_client as _acp_client,
    acp_slots as _acp_slots,
    colab_status as _colab_status,
    event_hub as _event_hub,
    interaction_service as _interaction_service,
    observers as _observers,
    session_service as _session_service,
    transcript_repo as _transcript_repo,
    workbench_service as _workbench_service,
)
from session_titles import safe_session_title
from state_paths import resolve_state_dir as _resolve_state_dir
import task_spaces as task_spaces_mod
import tool_engine as tool_eng
import transcript_db
from v2.engine import git_ops as git_ops_mod

HERE = os.path.dirname(os.path.abspath(__file__))

_discover_watch_srv_files = _observers._discover_watch_srv_files
_WATCH_SRV_FILES = _discover_watch_srv_files(HERE)
_WATCH_UI_FILES = _observers._WATCH_UI_FILES
_max_mtime = _observers._max_mtime
_files_signature = _observers._files_signature
_ASSET_HASH_CACHE = _pages_static._ASSET_HASH_CACHE


def _asset_hash(rel):
    return _pages_static._asset_hash(rel, here=HERE, cache=_ASSET_HASH_CACHE)


def _ui_version(edition="studio"):
    return _pages_static._ui_version(
        edition, here=HERE, watch_ui_files=_WATCH_UI_FILES, cache=_ASSET_HASH_CACHE
    )


def _inject_asset_hashes(html, edition="studio"):
    return _pages_static._inject_asset_hashes(
        html, edition, here=HERE, watch_ui_files=_WATCH_UI_FILES, cache=_ASSET_HASH_CACHE
    )


_BOOT_SRV_MTIME = _max_mtime(_WATCH_SRV_FILES)
_BOOT_UI_MTIME = _max_mtime(_WATCH_UI_FILES)
_BOOT_SRV_SIG = _files_signature(_WATCH_SRV_FILES)
_BOOT_UI_SIG = _files_signature(_WATCH_UI_FILES)
_BOOT_ID = "%d-%s" % (os.getpid(), uuid.uuid4().hex[:8])

STATE = _resolve_state_dir()
AGY = os.environ.get("AGY_BIN") or shutil.which("agy") or "/root/.local/bin/agy"
PORT = int(os.environ.get("PORT") or 4099)
WORKDIR = os.environ.get("AGY_WORKDIR") or "/root"
UPLOAD_DIR = os.path.join(STATE, "uploads")
SETTINGS_FILE = os.path.join(STATE, "settings.json")


def local_token():
    os.makedirs(STATE, exist_ok=True)
    p = os.path.join(STATE, "token.txt")
    if os.path.exists(p):
        t = open(p, encoding="utf-8").read().strip()
        if t:
            return t
    t = "ag-" + secrets.token_urlsafe(18)
    with open(p, "w", encoding="utf-8") as f:
        f.write(t)
    os.chmod(p, 0o600)
    return t


TOKEN = local_token()

# 可选第二道源站 Cloudflare Access JWT 强验签（设置 CF_ACCESS_REQUIRED=1 或 CF_ACCESS_TEAM_DOMAIN/AUD 即启用，fail-closed）
_CF_ACCESS_REQUIRED = (os.environ.get("CF_ACCESS_REQUIRED") or "").strip().lower() in ("1", "true", "yes")
_CF_ACCESS_TEAM = (os.environ.get("CF_ACCESS_TEAM_DOMAIN") or "").strip()
_CF_ACCESS_AUD = (os.environ.get("CF_ACCESS_AUD") or "").strip()
_CF_ACCESS_EMAILS = [
    e.strip() for e in (os.environ.get("CF_ACCESS_ALLOWED_EMAILS") or "").split(",") if e.strip()
]
_CF_ACCESS_SERVICE_TOKENS = [
    c.strip() for c in (os.environ.get("CF_ACCESS_ALLOWED_SERVICE_TOKENS") or "").split(",") if c.strip()
]
_CF_ACCESS_ENABLED = bool(_CF_ACCESS_REQUIRED or _CF_ACCESS_TEAM or _CF_ACCESS_AUD)
_CF_VERIFIER = None
_CF_VERIFIER_ERR = ""
if _CF_ACCESS_ENABLED:
    if not _CF_ACCESS_TEAM or not _CF_ACCESS_AUD:
        _CF_VERIFIER_ERR = "CF_ACCESS_TEAM_DOMAIN 与 CF_ACCESS_AUD 必须同时设置（fail-closed）"
    else:
        try:
            from cf_access_jwt_verify import CloudflareAccessVerifier
            _CF_VERIFIER = CloudflareAccessVerifier(
                _CF_ACCESS_TEAM,
                _CF_ACCESS_AUD,
                allowed_emails=_CF_ACCESS_EMAILS or None,
                allowed_common_names=_CF_ACCESS_SERVICE_TOKENS or None,
            )
        except Exception as _cfe:
            _CF_VERIFIER_ERR = "CloudflareAccessVerifier 初始化失败: %s" % _cfe


def _verify_cf_access_headers(headers):
    if not _CF_ACCESS_ENABLED:
        return True
    if _CF_VERIFIER is None:
        return False
    try:
        _CF_VERIFIER.verify_headers(dict(headers.items()))
        return True
    except Exception:
        return False


_MAX_JSON_BODY_BYTES = 8 * 1024 * 1024


class _BodyReadError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = int(status)
        self.message = str(message)


def load_settings():
    return _routes_mod.load_settings(SETTINGS_FILE)


def save_settings(d):
    return _routes_mod.save_settings(d, SETTINGS_FILE, STATE)


def patch_settings(incoming, *, mode="merge", prefix=""):
    return _routes_mod.patch_settings(incoming, SETTINGS_FILE, STATE, mode=mode, prefix=prefix)


# Assemble application services via bootstrap.py (explicit lifecycle, zero import side effects in services/*)
APP = bootstrap_mod.build_application(
    bootstrap_mod.AppConfig(
        here=HERE,
        state_dir=STATE,
        workdir=WORKDIR,
        agy_bin=AGY,
        port=PORT,
        boot_id=_BOOT_ID,
        upload_dir=UPLOAD_DIR,
        settings_file=SETTINGS_FILE,
    ),
    bind_globals=True,
)
APP.observers._boot_srv_sig = _BOOT_SRV_SIG
APP.observers._boot_ui_sig = _BOOT_UI_SIG

ACP = APP.acp
LOGIN_FLOW = APP.login_flow
CHECKPOINTS = APP.checkpoints
EVENTS = APP.events
QUOTA_DASHBOARD = APP.quota_dashboard
TASK_SPACES = APP.task_spaces
COLAB_STATUS = APP.colab_status
OBSERVERS = APP.observers

_default_sync_workspace = bootstrap_mod.default_sync_workspace
_get_peer_sync = APP.get_peer_sync
_notify_peer_sync = APP.notify_peer_sync
_task_space_active = bootstrap_mod._task_space_active_for(lambda: ACP)
_task_space_allowed_file = bootstrap_mod._task_space_allowed_file
_task_space_save = bootstrap_mod._task_space_save

# Canonical service re-exports & attribute sync map for backwards compatibility with legacy tests.
_SERVICE_EXPORTS = (
    (_event_hub, ("EventBus",)),
    (_observers, ("RuntimeObservers",)),
    (_colab_status, ("ColabStatusTracker", "get_colab_status", "SESSION_PUBLIC_FIELDS")),
    (_acp_slots, (
        "AGY_SLOTS_FILE", "_AGY_SLOTS_LOCK", "_AGY_SLOT_DIR_RE", "AGY_COUNTRIES",
        "_HOST_COUNTRY", "_DIRECT_LABEL", "_DIRECT_SHORT", "AGY_REGIONS", "_EMAIL_LOG_RE",
        "_country_label", "_default_region_for_country", "_gemini_root_dir", "_slot_abs_dir",
        "_ensure_slot_dir", "_slot_installation_id", "_slot_has_token", "_slot_last_email",
        "_agy_proxy_reachable", "_available_agy_regions", "_evaluate_slot_country_health",
        "_default_slots_data", "load_agy_slots", "_save_agy_slots_unlocked", "save_agy_slots",
        "get_active_agy_slot", "get_active_agy_data_dir", "get_agy_slots_public",
        "_agy_subprocess_env", "_resolve_agy_verify_env",
        "_quota_dashboard_slots", "_query_dashboard_slot",
    )),
    (_acp_client, (
        "ACP_PROMPT_IDLE_TIMEOUT", "ACP_PROMPT_MAX_TOTAL_TIMEOUT",
        "RUNTIME_DEFAULT", "RUNTIME_FILE", "load_runtime", "save_runtime",
        "_ACP_OBSERVATION_LOCK", "_ACP_OBSERVATION_PREVIOUS",
        "_cache_prefix_fingerprints", "_is_transient_acp_404", "_acp_prompt_with_404_retry",
        "_ANSI_CLEAN_RE", "_OAUTH_URL_RE", "_FALLBACK_AUTH_URL_RE", "_VALIDATION_URL_RE",
        "_agy_project_id", "_agy_current_email", "_agy_verification_url",
        "AcpClient", "LoginFlow",
    )),
    (_transcript_repo, (
        "TRANS_DIR", "META_FILE", "AGY_BRAIN_DIR", "AGY_CONV_DIR",
        "_TRANS_LOCK", "_TRANS_DB_INSTANCES",
        "_UI_TRANS_CACHE_LOCK", "_UI_TRANS_CACHE", "_UI_TRANS_CACHE_MAX",
        "_LOCAL_SID_RE", "_TRANS_INDEX_LOCK", "_TRANS_INDEX_CACHE", "_USER_REQ_RE",
        "_get_trans_db", "_trans_path", "trans_load", "trans_load_meta",
        "_save_session_model_meta", "_extract_session_ctx", "_resolve_session_ctx",
        "_save_session_ctx_meta", "_format_usage_payload", "_new_generation_meter",
        "_mark_generation_chunk", "_pause_generation_meter", "_build_turn_usage_record",
        "_slim_messages_for_ui", "trans_save", "_trim_think_for_storage", "trans_add",
        "_parse_iso_ts", "_fmt_tool_call", "_file_stat_sig", "_agy_transcript_path",
        "_load_agy_transcript", "trans_messages_for_ui", "_summarize_transcript_file",
        "_scan_local_transcript_index", "_paginate_messages", "trans_search",
        "trans_export", "usage_all", "_meta", "_save_meta", "rename_session", "delete_session",
    )),
    (_session_service, (
        "_RELAY_SYNC_HEAD", "_RELAY_SYNC_MARKER", "_RECOVERY_HEAD", "_RECOVERY_MARKER",
        "_MODE_TAG_HEAD", "_MODE_TAG_MARKER", "_SHORT_RETRY_USER_RE", "_MAX_ACP_SYNC_UTF8_BYTES",
        "_RECOVERY_NOISE_RE", "_RECOVERY_MILESTONE_RE", "CKPT_DIR", "_CKPT_EXTS", "_CKPT_SKIP_DIRS",
        "_apply_mode_prefix", "_resolve_acp_sid", "_is_missing_acp_session_err",
        "_session_cwd", "_ensure_or_bridge_acp_session", "_rebind_acp_after_truncate",
        "_should_drop_orphan_user_before", "_extract_clean_raw_history",
        "_clean_history_for_compact", "_build_compacted_sync_prefix",
        "_archive_acp_compaction_source", "_rebind_acp_with_compacted",
        "_trim_utf8_bytes", "_build_relay_sync_prefix", "_mark_relay_synced",
        "_extract_readable_step_text", "_build_interrupted_recovery_prefix",
        "_mark_interrupted_recovered", "_strip_relay_sync_prefix", "CheckpointManager",
    )),
    (_interaction_service, (
        "PENDING_CONFIRM", "SESSION_ALLOWS", "CONFIRM_LOCK",
        "PENDING_ASK", "ASK_LOCK", "PENDING_STEER", "STEER_LOCK",
        "_LIVE_LOCK", "_LIVE_RUNS",
        "_live_ckpt_dir", "_live_ckpt_path", "_live_begin", "_live_checkpoint_flush",
        "_live_end", "_salvage_interrupted_checkpoints", "_strip_error_banner",
        "_build_partial_resume_draft", "_live_snapshot", "_trim_live_tail_for_ui",
        "cancel_pending_confirms", "ask_confirm", "cancel_pending_asks",
        "ask_user_prompt", "list_pending_interactions", "push_steer", "drain_steer",
    )),
    (_workbench_service, (
        "_SENSITIVE_NAME_RE", "_AGY_LIST_CACHE_LOCK", "_AGY_LIST_CACHE",
        "_AGY_LIST_TTL", "_SAFE_GIT_FLAGS",
        "_resolve_memory_jsonl_path", "_is_sensitive_abs_path", "_is_within_dir",
        "_is_broker_enforced", "_is_under_dir", "_is_allowed_attachment_path",
        "_sanitize_add_dirs", "_run_agy", "_fetch_mcp_list_raw", "_fetch_plugin_list_raw",
        "_cached_agy_list", "_invalidate_agy_list", "mcp_list", "mcp_action",
        "plugin_list", "plugin_action", "file_tree", "_parse_skill_md",
        "list_skills", "list_subagent_runs", "is_agy_subagent_active",
        "has_active_subagent_activity", "list_artifacts", "suggest_files",
        "preview_file", "git_diff_summary", "read_memory_graph",
    )),
)

_OWNER_MAP = {}
for _svc_mod, _svc_names in _SERVICE_EXPORTS:
    for _nm in _svc_names:
        globals()[_nm] = getattr(_svc_mod, _nm)
        _OWNER_MAP.setdefault(_nm, []).append(_svc_mod)

# Multi-module shared state/hook mirrors so legacy monkeypatch.setattr(server, ...) stays live everywhere.
_SHARED_SYNC_MIRRORS = {
    "STATE": (_acp_slots, _transcript_repo, _interaction_service, _workbench_service, _acp_client, _session_service),
    "WORKDIR": (_workbench_service, _acp_client, _session_service),
    "UPLOAD_DIR": (_workbench_service,),
    "AGY": (_acp_slots, _workbench_service, _acp_client),
    "AGY_BRAIN_DIR": (_transcript_repo, _session_service, _workbench_service),
    "AGY_CONV_DIR": (_transcript_repo, _session_service),
    "_BOOT_ID": (_acp_client, _interaction_service),
    "ACP": (_acp_client, _session_service, _workbench_service),
    "EVENTS": (_acp_client, _interaction_service),
    "_clean_history_for_compact": (_session_service, _transcript_repo),
    "_trim_live_tail_for_ui": (_interaction_service, _transcript_repo),
    "_strip_relay_sync_prefix": (_session_service, _transcript_repo),
    "_notify_peer_sync": (_transcript_repo,),
}
for _snm, _smods in _SHARED_SYNC_MIRRORS.items():
    bucket = _OWNER_MAP.setdefault(_snm, [])
    for _sm in _smods:
        if _sm not in bucket:
            bucket.append(_sm)
_OWNER_MAP = {k: tuple(v) for k, v in _OWNER_MAP.items()}

_ROUTE_CTX = RouteContext(APP, overrides=globals(), token_getter=lambda: TOKEN)


class Handler(BaseHTTPRequestHandler):
    disable_nagle_algorithm = True
    protocol_version = "HTTP/1.1"
    server_version = "antigravity-web"

    _LOG_TOKEN_RE = re.compile(r"([?&](?:t|key|token|otk)=)[^&\s\"']+", re.I)

    def _ctx(self):
        return _ROUTE_CTX

    def log_message(self, fmt, *a):
        msg = self._LOG_TOKEN_RE.sub(r"\1***", fmt % a)
        sys.stderr.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), msg))

    def _send(self, code, data, ctype="application/json; charset=utf-8", extra=None):
        if isinstance(data, str):
            data = data.encode()
        extra_list = list(extra or [])
        has_ce = any(k.lower() == "content-encoding" for k, _ in extra_list)
        ae = (self.headers.get("accept-encoding") or "").lower()
        ct_l = (ctype or "").lower()
        compressible = (
            ct_l.startswith("application/json")
            or ct_l.startswith("text/")
            or ct_l.startswith("application/javascript")
            or ct_l.startswith("application/manifest+json")
            or ct_l.startswith("image/svg+xml")
        )
        if not has_ce and compressible and len(data) >= 1024 and "gzip" in ae:
            gz = gzip.compress(data, compresslevel=5)
            if len(gz) < len(data):
                data = gz
                extra_list.append(("Content-Encoding", "gzip"))
                if not any(k.lower() == "vary" for k, _ in extra_list):
                    extra_list.append(("Vary", "Accept-Encoding"))
        self.send_response(code)
        self.send_header("content-type", ctype)
        self.send_header("content-length", str(len(data)))
        has_cc = any(k.lower() == "cache-control" for k, _ in extra_list)
        if not has_cc:
            self.send_header("cache-control", "no-store" if not extra else "private")
        self.send_header("x-content-type-options", "nosniff")
        for k, v in extra_list:
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def _json(self, code, obj):
        self._send(code, json.dumps(obj, ensure_ascii=False))

    def _sse_head(self):
        self.send_response(200)
        self.send_header("content-type", "text/event-stream; charset=utf-8")
        self.send_header("transfer-encoding", "chunked")
        self.send_header("cache-control", "no-cache, no-transform")
        self.send_header("x-accel-buffering", "no")
        self.end_headers()

    def _ev(self, obj):
        if getattr(self, "_dead", False):
            return
        lock = getattr(self, "_ev_lock", None)
        if lock is None:
            lock = threading.Lock()
            self._ev_lock = lock
        with lock:
            if getattr(self, "_dead", False):
                return
            try:
                s = "data: " + json.dumps(obj, ensure_ascii=False) + "\n\n"
                b = s.encode()
                self.wfile.write(("%x\r\n" % len(b)).encode() + b + b"\r\n")
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                self._dead = True

    def _sse_ping(self):
        if getattr(self, "_dead", False):
            return
        lock = getattr(self, "_ev_lock", None)
        if lock is None:
            lock = threading.Lock()
            self._ev_lock = lock
        with lock:
            if getattr(self, "_dead", False):
                return
            try:
                b = b": ping\n\n"
                self.wfile.write(("%x\r\n" % len(b)).encode() + b + b"\r\n")
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                self._dead = True

    def _end(self):
        try:
            self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
        except Exception:
            pass

    def _is_https_request(self):
        xfp = (self.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
        if xfp == "https" or _CF_ACCESS_ENABLED:
            return True
        cfv = (self.headers.get("cf-visitor") or "").lower()
        return '"https"' in cfv or "'https'" in cfv

    def _verify_cookie_csrf(self):
        """V17-4：仅靠 Cookie 鉴权的变更请求强制校验同源 Origin / Sec-Fetch-Site（阻断同主域子域 same-site / cross-site / null）。"""
        sfs = (self.headers.get("sec-fetch-site") or "").strip().lower()
        if sfs and sfs not in ("same-origin", "none"):
            return False
        exp_host = (self.headers.get("x-forwarded-host") or self.headers.get("host") or "").split(",")[0].strip().lower()
        origin = (self.headers.get("origin") or "").strip()
        if origin:
            if origin.lower() == "null":
                return False
            ou = urlparse(origin)
            if ou.scheme.lower() not in ("http", "https") or not ou.netloc:
                return False
            return bool(exp_host) and ou.netloc.lower() == exp_host
        ref = (self.headers.get("referer") or "").strip()
        if ref:
            ru = urlparse(ref)
            if ru.scheme.lower() not in ("http", "https") or not ru.netloc:
                return False
            return bool(exp_host) and ru.netloc.lower() == exp_host
        return sfs == "same-origin"

    def _auth(self, for_mutation=False):
        q = parse_qs(urlparse(self.path).query)
        explicit_c = [q[k][0] for k in ("t", "key") if q.get(k)]
        if self.headers.get("x-local-token"):
            explicit_c.append(self.headers.get("x-local-token"))
        a = self.headers.get("authorization") or ""
        if a.lower().startswith("bearer "):
            explicit_c.append(a[7:].strip())
        explicit_ok = any(x and secrets.compare_digest(x, TOKEN) for x in explicit_c)
        cookie_ok = False
        if not explicit_ok:
            raw_ck = self.headers.get("cookie") or ""
            if raw_ck and "agy_auth=" in raw_ck:
                try:
                    ck = SimpleCookie()
                    ck.load(raw_ck)
                    if "agy_auth" in ck and ck["agy_auth"].value:
                        cookie_ok = secrets.compare_digest(ck["agy_auth"].value.strip(), TOKEN)
                except Exception:
                    pass
        if not (explicit_ok or cookie_ok):
            return False
        if _CF_ACCESS_ENABLED and not _verify_cf_access_headers(self.headers):
            return False
        if for_mutation and cookie_ok and (not explicit_ok):
            if not self._verify_cookie_csrf():
                return False
        return True

    def _auth_cookie_header(self, prefix=""):
        path = (prefix + "/") if prefix else "/"
        cookie = "agy_auth=%s; Path=%s; HttpOnly; SameSite=Lax; Max-Age=2592000" % (TOKEN, path)
        if self._is_https_request():
            cookie += "; Secure"
        return ("Set-Cookie", cookie)

    def _drain_body(self):
        """排空未读 POST 请求体，防止 HTTP/1.1 Keep-Alive 连接把残留字节拼到下一条请求触发 501。"""
        try:
            n = int(self.headers.get("content-length") or 0)
            if 0 < n <= 1048576:
                self.rfile.read(n)
            elif n > 1048576:
                self.close_connection = True
        except Exception:
            self.close_connection = True

    def _body(self):
        raw_cl = (self.headers.get("content-length") or "0").strip()
        try:
            n = int(raw_cl)
        except ValueError:
            self.close_connection = True
            raise _BodyReadError(400, "非法 Content-Length")
        if n < 0 or n > _MAX_JSON_BODY_BYTES:
            self.close_connection = True
            raise _BodyReadError(413, "请求体过大或 Content-Length 非法（上限 8MiB）")
        raw = self.rfile.read(n) if n > 0 else b"{}"
        try:
            return json.loads(raw or b"{}")
        except Exception:
            return {}

    def do_OPTIONS(self):
        self._send(204, b"")

    def _prefix(self):
        raw = (self.headers.get("X-Forwarded-Prefix") or "").strip().rstrip("/")
        if raw and re.fullmatch(r"(?:/[A-Za-z0-9_-]+)+", raw):
            return raw
        return ""

    def _proxy_xiaoguo(self, sub_path):
        ctx = self._ctx() if hasattr(self, "_ctx") else _ROUTE_CTX
        return _pages_static.proxy_xiaoguo(self, ctx, sub_path)

    def _serve_upload(self, p):
        ctx = self._ctx() if hasattr(self, "_ctx") else _ROUTE_CTX
        return _pages_static.serve_upload(self, ctx, p)

    def _upload(self):
        ctx = self._ctx() if hasattr(self, "_ctx") else _ROUTE_CTX
        return _pages_static.handle_upload(self, ctx)

    def _prompt(self):
        ctx = self._ctx() if hasattr(self, "_ctx") else _ROUTE_CTX
        return _chat_stream.handle_prompt(self, ctx)

    def _relay_prompt(self, replay=None):
        ctx = self._ctx() if hasattr(self, "_ctx") else _ROUTE_CTX
        return _chat_stream.handle_relay_prompt(self, ctx, replay=replay)

    def _relay_btw(self):
        ctx = self._ctx() if hasattr(self, "_ctx") else _ROUTE_CTX
        return _chat_stream.handle_relay_btw(self, ctx)

    def do_GET(self):
        p = urlparse(self.path).path
        prefix = self._prefix()
        ctx = self._ctx() if hasattr(self, "_ctx") else _ROUTE_CTX
        res = _pages_static.handle_get_public(self, ctx, p, prefix)
        if res is not _UNHANDLED:
            return res
        if not self._auth():
            return self._json(401, {"error": "token 无效"})
        res = _pages_static.handle_get_authed(self, ctx, p, prefix)
        if res is not _UNHANDLED:
            return res
        res = _chat_stream.handle_get(self, ctx, p)
        if res is not _UNHANDLED:
            return res
        res = _workbench.handle_get(self, ctx, p)
        if res is not _UNHANDLED:
            return res
        res = _admin_quota.handle_get(self, ctx, p)
        if res is not _UNHANDLED:
            return res
        return self._json(404, {"error": "not found"})

    def do_POST(self):
        try:
            return self._do_POST_impl()
        except _BodyReadError as be:
            self.close_connection = True
            return self._json(be.status, {"error": be.message})

    def _do_POST_impl(self):
        p = urlparse(self.path).path
        if not self._auth(for_mutation=True):
            self._drain_body()
            return self._json(401, {"error": "token 无效或跨源 CSRF 校验未通过"})
        ctx = self._ctx() if hasattr(self, "_ctx") else _ROUTE_CTX
        res = _pages_static.handle_post(self, ctx, p)
        if res is not _UNHANDLED:
            return res
        res = _admin_quota.handle_post(self, ctx, p)
        if res is not _UNHANDLED:
            return res
        res = _chat_stream.handle_post(self, ctx, p)
        if res is not _UNHANDLED:
            return res
        res = _workbench.handle_post(self, ctx, p)
        if res is not _UNHANDLED:
            return res
        self._drain_body()
        return self._json(404, {"error": "not found"})


class _ThreadedHTTPServer(ThreadingHTTPServer):
    request_queue_size = 128
    daemon_threads = True
    allow_reuse_address = True


def main():
    APP.start(
        start_acp=True,
        start_observers=True,
        start_scheduler=True,
        start_peer_sync=True,
        run_startup_maintenance=True,
    )
    bind_host = os.environ.get("AGY_BIND") or "127.0.0.1"
    srv = _ThreadedHTTPServer((bind_host, PORT), Handler)
    print("antigravity-web 已启动  http://%s:%d/?t=*** (token_file=%s)" % (
        bind_host, PORT, os.path.join(STATE, "token.txt")), flush=True)
    print("agy=%s  workdir=%s  ACP=%s" % (AGY, WORKDIR, ACP.ready), flush=True)
    if ACP.last_error:
        print("警告: %s" % ACP.last_error, flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        APP.close()


def _supervise():
    """自身守护：serve_forever 异常退出时自动重建，不依赖外部脚本。"""
    delay = 3
    while True:
        try:
            main()
            return
        except KeyboardInterrupt:
            return
        except Exception as e:
            import traceback
            try:
                with open("/tmp/agweb-crash.log", "a", encoding="utf-8") as f:
                    f.write("[%s] 崩溃: %s\n%s\n" % (
                        time.strftime("%F %T"), e, traceback.format_exc()))
            except Exception:
                pass
            try:
                time.sleep(delay)
                delay = min(delay * 2, 60)
            except Exception:
                return


if __name__ == "__main__":
    import sys as _sys
    if "--no-supervise" in _sys.argv:
        main()
    else:
        _supervise()


class _ServerFacade(types.ModuleType):
    """Compatibility facade syncing attribute patches on ``server`` to owning ``services/*`` modules."""

    def __setattr__(self, name, value):
        targets = _OWNER_MAP.get(name)
        if targets:
            for mod in targets:
                setattr(mod, name, value)
        super().__setattr__(name, value)

    def __delattr__(self, name):
        targets = _OWNER_MAP.get(name)
        if targets:
            for mod in targets:
                if hasattr(mod, name):
                    delattr(mod, name)
        super().__delattr__(name)


sys.modules[__name__].__class__ = _ServerFacade
