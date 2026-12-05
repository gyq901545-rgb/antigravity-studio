"""Route package for Antigravity Web (Phase 3b).

Provides:
- ``RouteContext``: dependency accessor backed by ``AppServices`` (never imports ``server``).
- Shared settings schema (Phase 5 whitelist), thread-safe read-merge-write patch persistence,
  and upload path canonicalization (``normalize_upload_path``).
- Strictly zero import-time side effects.
"""
import copy
import importlib
import json
import os
import threading
import time
from urllib.parse import urlparse

import operation_permissions as operation_permissions_mod
import privacy_vault as privacy_vault_mod

_VALID_EFFORT_LEVELS = ("", "low", "medium", "high", "xhigh", "max")
RELOAD_DRAIN_TIMEOUT = 600.0
UNHANDLED = object()

DEFAULT_SETTINGS = {
    # Legacy settings (100% preserved)
    "theme": "dark",
    "accent": "#4c9aff",
    "fontSize": 15,
    "density": "normal",
    "msgWidth": 100,
    "showThinking": True,
    "showTools": True,
    "markdown": True,
    "sendKey": "enter",
    "sidebarWidth": 280,
    "highRiskConfirm": False,
    "userName": "你",
    "userNote": "",
    "userAvatar": "",
    "privacyShield": True,
    "privacyStrictTools": True,
    "privacyWatchlist": [],
    # Phase 5 pre-requisite schema whitelist
    "uiEdition": "studio",
    "themeMode": "manual",
    "dayTheme": "warm-paper",
    "nightTheme": "catppuccin-mocha",
    "activeTheme": "dark",
    "accentColor": "#4c9aff",
    "customThemes": [],
    "aiName": "Antigravity",
    "aiAvatar": "",
    "aiAvatarShape": "circle",
    "modelAvatars": {},
    "wallpaper": "",
    "wallpaperOpacity": 0.55,
    "wallpaperBlur": 0,
    "mascotImage": "",
    "mascotEnabled": False,
    "mascotStyle": "peek",
    "mascotSize": 96,
    "mascotOffsetX": 0,
    "mascotOffsetY": 0,
    "thinkIcon": "orbit",
    "avatarSize": 28,
    "bubbleColor": "",
    "composerColor": "",
    "panelOpacity": 0.62,
    "panelBlur": 0,
    "customTags": [],
    "projectGroups": [],
    "sessionTags": {},
    "codeFontSize": 14,
    "wideMode": False,
    "readMode": "focus",
    "readWidth": 720,
}

COMMANDS = [
    {"name": "goal", "desc": "设定目标，持续多轮推进直到完成"},
    {"name": "plan", "desc": "先出方案再动手，不直接改代码"},
    {"name": "compact", "desc": "压缩当前上下文，保留关键信息"},
    {"name": "schedule", "desc": "安排定时任务"},
    {"name": "browser", "desc": "打开浏览器操作网页"},
    {"name": "teamwork", "desc": "多角色协作处理复杂任务"},
    {"name": "swarm", "desc": "并行派多个子任务同时跑"},
    {"name": "learn", "desc": "系统学习一个代码库或技术"},
    {"name": "boost", "desc": "提升输出质量，深入分析"},
    {"name": "grill-me", "desc": "反复质询你的方案，找漏洞"},
    {"name": "troubleshooting", "desc": "系统排查故障"},
    {"name": "a11y-debugging", "desc": "无障碍问题调试"},
    {"name": "cookie-debugging", "desc": "Cookie 相关问题排查"},
    {"name": "memory-leak-debugging", "desc": "内存泄漏定位"},
    {"name": "debug-optimize-lcp", "desc": "优化 LCP 性能指标"},
    {"name": "chrome-devtools", "desc": "用 Chrome 开发者工具调试"},
    {"name": "context7-mcp", "desc": "查最新的库文档"},
    {"name": "agy-customizations", "desc": "自定义 agy 配置"},
    {"name": "antigravity-guide", "desc": "Antigravity 使用指南"},
]

_SETTINGS_LOCK = threading.RLock()
_UPLOAD_URL_KEYS = frozenset(("userAvatar", "aiAvatar", "wallpaper", "mascotImage"))
_DEEP_MERGE_DICT_KEYS = frozenset(("sessionTags", "modelAvatars", "wallpaper", "customThemes"))


def normalize_upload_path(raw_path, prefix=""):
    """Normalize an upload URL/path to canonical relative ``/uploads/<name>``.

    Strips reverse-proxy prefixes (including repeated prefixes and query strings),
    rejects path traversal, and leaves empty strings, ``data:``/``blob:`` URIs,
    and external non-upload URLs intact.
    """
    if not isinstance(raw_path, str):
        return ""
    s = raw_path.strip()
    if not s:
        return ""
    if s.startswith(("data:", "blob:")):
        return s
    parsed = urlparse(s)
    path_part = parsed.path if (parsed.scheme or parsed.netloc) else s.split("?", 1)[0].split("#", 1)[0]
    p_norm = path_part.replace("\\", "/")
    clean_pref = (prefix or "").strip().rstrip("/")
    if clean_pref:
        while p_norm.startswith(clean_pref + "/"):
            p_norm = p_norm[len(clean_pref):]
    marker = "/uploads/"
    idx = p_norm.find(marker)
    if idx == -1:
        if p_norm.startswith("uploads/"):
            rest = p_norm[len("uploads/"):]
        else:
            mascot_marker = "/static/mascots/"
            midx = p_norm.find(mascot_marker)
            if midx != -1:
                mrest = p_norm[midx + len(mascot_marker):].lstrip("/")
                if not mrest or ".." in mrest or "\x00" in mrest:
                    return ""
                mbase = os.path.basename(mrest)
                return ("/static/mascots/" + mbase) if mbase and mbase not in (".", "..") else ""
            if p_norm.startswith("static/mascots/"):
                mrest = p_norm[len("static/mascots/"):].lstrip("/")
                if not mrest or ".." in mrest or "\x00" in mrest:
                    return ""
                mbase = os.path.basename(mrest)
                return ("/static/mascots/" + mbase) if mbase and mbase not in (".", "..") else ""
            return s
    else:
        rest = p_norm[idx + len(marker):]
    rest = rest.lstrip("/")
    if not rest or ".." in rest or "\x00" in rest:
        return ""
    if "/" in rest:
        rest = os.path.basename(rest)
        if not rest or rest in (".", ".."):
            return ""
    return "/uploads/" + rest


def _normalize_setting_value(key, val, prefix=""):
    if key == "wallpaperOpacity":
        try:
            return max(0.05, min(1.0, float(val)))
        except Exception:
            return DEFAULT_SETTINGS["wallpaperOpacity"]
    if key == "wallpaperBlur":
        try:
            return max(0, min(24, int(round(float(val)))))
        except Exception:
            return DEFAULT_SETTINGS["wallpaperBlur"]
    if key == "mascotStyle":
        s = str(val or "peek").strip().lower()
        return s if s in ("peek", "badge") else "peek"
    if key == "mascotSize":
        try:
            return max(56, min(160, int(round(float(val)))))
        except Exception:
            return DEFAULT_SETTINGS["mascotSize"]
    if key in ("mascotOffsetX", "mascotOffsetY"):
        try:
            return max(-2400, min(2400, int(round(float(val)))))
        except Exception:
            return 0
    if key == "thinkIcon":
        s = str(val or "orbit").strip().lower()
        return s if s in ("orbit", "star", "bubbles") else "orbit"
    if key == "avatarSize":
        try:
            return max(20, min(64, int(round(float(val)))))
        except Exception:
            return DEFAULT_SETTINGS["avatarSize"]
    if key == "panelOpacity":
        try:
            return max(0.15, min(0.98, float(val)))
        except Exception:
            return DEFAULT_SETTINGS["panelOpacity"]
    if key == "panelBlur":
        try:
            return max(0, min(24, int(round(float(val)))))
        except Exception:
            return DEFAULT_SETTINGS["panelBlur"]
    if key in ("bubbleColor", "composerColor"):
        return str(val or "").strip()[:64]
    if key == "privacyWatchlist":
        return privacy_vault_mod.clean_watchlist(val)
    if key in _UPLOAD_URL_KEYS:
        if isinstance(val, str):
            return normalize_upload_path(val, prefix=prefix)
        if isinstance(val, dict):
            out = dict(val)
            for sub_k in ("canonicalPath", "url", "path", "src"):
                if isinstance(out.get(sub_k), str):
                    out[sub_k] = normalize_upload_path(out[sub_k], prefix=prefix)
            return out
    if key == "modelAvatars" and isinstance(val, dict):
        out = {}
        for mk, mv in val.items():
            if not isinstance(mk, str):
                continue
            if mv is None:
                out[mk] = None
            elif isinstance(mv, str):
                out[mk] = normalize_upload_path(mv, prefix=prefix)
            elif isinstance(mv, dict):
                item = dict(mv)
                for sub_k in ("canonicalPath", "url", "avatar", "src"):
                    if isinstance(item.get(sub_k), str):
                        item[sub_k] = normalize_upload_path(item[sub_k], prefix=prefix)
                out[mk] = item
            else:
                out[mk] = mv
        return out
    return val


def _load_settings_unlocked(settings_file):
    out = copy.deepcopy(DEFAULT_SETTINGS)
    try:
        with open(settings_file, encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict):
            for k, v in d.items():
                if k in DEFAULT_SETTINGS:
                    out[k] = _normalize_setting_value(k, v)
        return operation_permissions_mod.apply_to_settings(out)
    except Exception:
        return operation_permissions_mod.apply_to_settings(out)


def _save_settings_unlocked(d, settings_file, state_dir=None):
    d = operation_permissions_mod.apply_to_settings(d)
    parent = os.path.dirname(settings_file) or state_dir
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = "%s.%d.%d.tmp" % (settings_file, os.getpid(), threading.get_ident())
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(tmp, settings_file)
    return d


def load_settings(settings_file):
    with _SETTINGS_LOCK:
        return _load_settings_unlocked(settings_file)


def save_settings(d, settings_file, state_dir=None):
    with _SETTINGS_LOCK:
        cleaned = {}
        if isinstance(d, dict):
            for k, v in d.items():
                if k in DEFAULT_SETTINGS:
                    cleaned[k] = _normalize_setting_value(k, v)
                else:
                    cleaned[k] = v
        return _save_settings_unlocked(cleaned, settings_file, state_dir=state_dir)


def patch_settings(incoming, settings_file, state_dir=None, *, mode="merge", prefix=""):
    """Thread-safe read-merge-write for /api/settings (supports incremental patch & Classic full payload)."""
    with _SETTINGS_LOCK:
        cur = _load_settings_unlocked(settings_file)
        if isinstance(incoming, dict):
            for k, v in incoming.items():
                if not isinstance(k, str) or k not in DEFAULT_SETTINGS:
                    continue
                norm_v = _normalize_setting_value(k, v, prefix=prefix)
                if mode != "replace" and k in _DEEP_MERGE_DICT_KEYS and isinstance(cur.get(k), dict) and isinstance(norm_v, dict):
                    merged = dict(cur[k])
                    for dk, dv in norm_v.items():
                        if dv is None:
                            merged.pop(dk, None)
                        else:
                            merged[dk] = dv
                    cur[k] = merged
                else:
                    if isinstance(norm_v, dict) and k in _DEEP_MERGE_DICT_KEYS:
                        cur[k] = {dk: dv for dk, dv in norm_v.items() if dv is not None}
                    else:
                        cur[k] = norm_v
        cur = operation_permissions_mod.apply_to_settings(cur)
        _save_settings_unlocked(cur, settings_file, state_dir=state_dir)
        return cur


_STATIC_VALUES = {
    "operation_permissions_mod": operation_permissions_mod,
    "privacy_vault_mod": privacy_vault_mod,
    "time": time,
    "COMMANDS": COMMANDS,
    "DEFAULT_SETTINGS": DEFAULT_SETTINGS,
    "_VALID_EFFORT_LEVELS": _VALID_EFFORT_LEVELS,
    "RELOAD_DRAIN_TIMEOUT": RELOAD_DRAIN_TIMEOUT,
    "normalize_upload_path": normalize_upload_path,
}

_LAZY_MODULE_SPECS = {
    "agent_tools": "agent_tools",
    "attachments_mod": "attachment_pipeline",
    "compress_mod": "compress",
    "git_ops_mod": "v2.engine.git_ops",
    "providers_mod": "providers",
    "rtctl": "runtime_ctl",
    "sched": "scheduler",
    "task_spaces_mod": "task_spaces",
    "tool_eng": "tool_engine",
    "verify_mod": "model_verify",
}
_LAZY_MODULE_CACHE = {}


class RouteContext:
    """Explicit dependency accessor passed from entrypoint to ``routes/*.py``.

    Resolves dependencies from ``AppServices`` and canonical service modules without
    ever importing ``server``. An optional read-through ``overrides`` mapping lets
    ``server.py`` preserve full compatibility with legacy ``monkeypatch.setattr(server, ...)``.
    """

    def __init__(self, app, *, overrides=None, token_getter=None, exit_fn=None):
        object.__setattr__(self, "_app", app)
        object.__setattr__(self, "_overrides", overrides)
        object.__setattr__(self, "_token_getter", token_getter)
        object.__setattr__(self, "_exit_fn", exit_fn or os._exit)
        object.__setattr__(self, "_service_mods", (
            app.event_hub,
            app.observers_mod,
            app.colab_status_mod,
            app.acp_slots,
            app.acp_client,
            app.transcript_repo,
            app.session_service,
            app.interaction_service,
            app.workbench_service,
        ))

    def _app_fields(self):
        app = self._app
        cfg = app.config
        return {
            "APP": app,
            "HERE": cfg.here,
            "STATE": cfg.state_dir,
            "WORKDIR": cfg.workdir,
            "AGY": cfg.agy_bin,
            "UPLOAD_DIR": cfg.upload_dir,
            "SETTINGS_FILE": cfg.settings_file,
            "_BOOT_ID": cfg.boot_id,
            "ACP": app.acp,
            "LOGIN_FLOW": app.login_flow,
            "CHECKPOINTS": app.checkpoints,
            "EVENTS": app.events,
            "QUOTA_DASHBOARD": app.quota_dashboard,
            "TASK_SPACES": app.task_spaces,
            "COLAB_STATUS": app.colab_status,
            "OBSERVERS": app.observers,
            "_get_peer_sync": app.get_peer_sync,
            "_notify_peer_sync": app.notify_peer_sync,
            "_BOOT_SRV_SIG": getattr(app.observers, "_boot_srv_sig", None),
            "_BOOT_UI_MTIME": 0,
            "_WATCH_UI_FILES": cfg.watch_ui_files,
            "exit_process": self._exit_fn,
        }

    def __getattr__(self, name):
        ov = object.__getattribute__(self, "_overrides")
        if ov is not None and name in ov:
            return ov[name]
        if name == "TOKEN":
            tg = object.__getattribute__(self, "_token_getter")
            return tg() if callable(tg) else ""
        app_fields = self._app_fields()
        if name in app_fields:
            return app_fields[name]
        if name == "load_settings":
            sf = self.SETTINGS_FILE
            return lambda: load_settings(sf)
        if name == "save_settings":
            sf = self.SETTINGS_FILE
            st = self.STATE
            return lambda d: save_settings(d, sf, st)
        if name == "patch_settings":
            sf = self.SETTINGS_FILE
            st = self.STATE
            return lambda inc, mode="merge", prefix="": patch_settings(inc, sf, st, mode=mode, prefix=prefix)
        if name in _STATIC_VALUES:
            return _STATIC_VALUES[name]
        if name in _LAZY_MODULE_SPECS:
            mod = _LAZY_MODULE_CACHE.get(name)
            if mod is None:
                mod = importlib.import_module(_LAZY_MODULE_SPECS[name])
                _LAZY_MODULE_CACHE[name] = mod
            return mod
        for mod in object.__getattribute__(self, "_service_mods"):
            if hasattr(mod, name):
                return getattr(mod, name)
        raise AttributeError(name)

    def get(self, name, default=None):
        try:
            return getattr(self, name)
        except AttributeError:
            return default

    def set_reload_pending_flag(self, val):
        ov = object.__getattribute__(self, "_overrides")
        if isinstance(ov, dict):
            ov["_RELOAD_PENDING"] = bool(val)
