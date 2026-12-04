"""Relay provider/history JSON persistence and health cache (preserves Lock vs RLock semantics)."""
import json
import os
import threading
import time
import urllib.parse

from session_titles import safe_session_title
from state_paths import resolve_state_dir as _resolve_state_dir
from . import messages as _msgs
from .contracts import DEFAULT_PROVIDERS

STATE = _resolve_state_dir()
PROVIDERS_FILE = os.path.join(STATE, "providers.json")
HISTORY_FILE = os.path.join(STATE, "history.json")

_PROVIDERS_LOCK = threading.Lock()
_HISTORY_LOCK = threading.RLock()


def load_providers(strict=False):
    if not os.path.exists(PROVIDERS_FILE):
        save_providers(DEFAULT_PROVIDERS)
        return [dict(x) for x in DEFAULT_PROVIDERS]
    try:
        with open(PROVIDERS_FILE, encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, list):
            return d
        if strict:
            raise ValueError("providers.json 格式非法（非数组）")
        return [dict(x) for x in DEFAULT_PROVIDERS]
    except Exception:
        if strict:
            raise
        return [dict(x) for x in DEFAULT_PROVIDERS]


def save_providers(lst):
    os.makedirs(STATE, exist_ok=True)
    tmp = PROVIDERS_FILE + ".tmp.%d.%d" % (os.getpid(), threading.get_ident())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(lst, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, PROVIDERS_FILE)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


_PROVIDER_HEALTH_LOCK = threading.Lock()
_PROVIDER_HEALTH = {}


def _provider_health_key(provider):
    # 配置/密钥变化后旧认证失败不再沿用；不把摘要或密钥返回浏览器。
    import hashlib
    return hashlib.sha256(json.dumps([provider.get(k) for k in ("id", "base", "key", "api")],
                                     sort_keys=True).encode()).hexdigest()


def note_provider_result(provider, ok, status=None):
    state = "reachable" if ok else "unavailable" if status in (401, 403) else "unknown"
    reason = "最近请求成功（不代表模型能力已验证）" if ok else (
        "最近请求认证失败，请检查密钥/权限" if state == "unavailable" else "最近请求失败，尚不能判定上游不可用")
    with _PROVIDER_HEALTH_LOCK:
        _PROVIDER_HEALTH[_provider_health_key(provider)] = {
            "state": state, "reason": reason, "checkedAt": time.time(), "source": "observed"}
        if len(_PROVIDER_HEALTH) > 128:
            _PROVIDER_HEALTH.pop(next(iter(_PROVIDER_HEALTH)))


def provider_health(provider):
    """远程仅使用实际请求结果；只对字面回环地址做低成本 TCP 检查，不发送凭据。"""
    import socket
    key = _provider_health_key(provider)
    now = time.time()
    with _PROVIDER_HEALTH_LOCK:
        hit = _PROVIDER_HEALTH.get(key)
        if hit and now - hit["checkedAt"] < (30 if hit["source"] == "local_tcp" else 300):
            return dict(hit)
    try:
        u = urllib.parse.urlsplit(provider.get("base") or "")
        if u.scheme not in ("http", "https") or u.hostname not in ("127.0.0.1", "::1", "localhost"):
            return {"state": "unknown", "reason": "未主动探测远程上游", "source": "none"}
        with socket.create_connection((u.hostname, u.port or (443 if u.scheme == "https" else 80)), timeout=0.15):
            info = {"state": "reachable", "reason": "本地端口可达，API认证尚未验证"}
    except (OSError, ValueError):
        info = {"state": "unavailable", "reason": "本地端口未监听或连接失败；配置与历史保留"}
    info.update(checkedAt=now, source="local_tcp")
    with _PROVIDER_HEALTH_LOCK:
        _PROVIDER_HEALTH[key] = info
    return dict(info)


def public_view(lst):
    out = []
    names = {}
    for item in lst:
        name = item.get("name") or item.get("id") or ""
        names[name] = names.get(name, 0) + 1
    for p in lst:
        k = p.get("key") or ""
        kind = p.get("kind") or "openai"
        api = p.get("api") or ("anthropic" if kind == "anthropic" else (
            "responses" if p.get("id") == "vulcan-gpt" else "chat"
        ))
        models = p.get("models") or []
        raw_meta = p.get("modelMeta")
        if isinstance(raw_meta, dict) and models:
            enabled = set(models)
            trimmed_meta = {m: raw_meta[m] for m in models if m in raw_meta and m in enabled}
        else:
            trimmed_meta = {}
        name = p.get("name") or p.get("id") or ""
        out.append({"id": p.get("id"), "name": p.get("name"),
                    "displayName": name + (" [" + str(p.get("id") or "") + "]" if names.get(name, 0) > 1 else ""),
                    "health": provider_health(p),
                    "kind": kind, "base": p.get("base"),
                    "models": models,
                    "api": api,
                    "toolMode": p.get("toolMode") or "native",
                    "modelMeta": trimmed_meta,
                    "bridgeStats": bool(p.get("bridgeStats")),
                    "vision": bool(p.get("vision", True)),
                    "contextWindow": int(p.get("contextWindow") or 0),
                    "maxTokens": int(p.get("maxTokens") or 0),
                    "providersBlocked": _msgs._clean_providers_blocked(p.get("providersBlocked")),
                    "maskSecrets": bool(p.get("maskSecrets", False)),
                    "trust": "trusted" if p.get("trust") == "trusted" else "untrusted",
                    "keyHint": (k[:6] + "…" + k[-4:]) if len(k) > 12
                    else ("已设置" if k else "")})
    return out


def get_provider(pid):
    for p in load_providers():
        if p.get("id") == pid:
            return p
    return None


def load_history():
    with _HISTORY_LOCK:
        if not os.path.exists(HISTORY_FILE):
            return {}
        try:
            with open(HISTORY_FILE, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}


def save_history(h):
    with _HISTORY_LOCK:
        os.makedirs(STATE, exist_ok=True)
        tmp = HISTORY_FILE + ".tmp.%d.%d" % (os.getpid(), threading.get_ident())
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(h, f, ensure_ascii=False)
        os.replace(tmp, HISTORY_FILE)


def append_msg(sid, role, text, meta=None):
    with _HISTORY_LOCK:
        h = load_history()
        s = h.setdefault(sid, {"messages": [], "title": "", "updated": 0})
        s["messages"].append({"role": role, "text": text, "meta": meta or {}})
        if not s["title"] and role == "user":
            s["title"] = (safe_session_title(text.strip().replace("\n", " "), 40) or "新对话")
        s["updated"] = int(time.time())
        save_history(h)


def truncate(sid, keep):
    """只保留前 keep 条消息，返回被删掉的内容（用于回填输入框）。"""
    with _HISTORY_LOCK:
        h = load_history()
        s = h.get(sid)
        if not s:
            return None
        msgs = s.get("messages") or []
        if keep < 0 or keep >= len(msgs):
            return None
        removed = msgs[keep:]
        s["messages"] = msgs[:keep]
        s["updated"] = int(time.time())
        save_history(h)
        return removed


def fork(sid, at, new_sid):
    """从 sid 的第 at 条之前分出新会话。"""
    with _HISTORY_LOCK:
        h = load_history()
        s = h.get(sid)
        if not s:
            return False
        msgs = (s.get("messages") or [])[:at]
        h[new_sid] = {"messages": [dict(m) for m in msgs],
                      "title": (s.get("title") or "分支") + " · 分支",
                      "updated": int(time.time())}
        save_history(h)
        return True


def pop_last(sid):
    """删掉最后一条助手回复（用于重新生成）。"""
    with _HISTORY_LOCK:
        h = load_history()
        s = h.get(sid)
        if not s:
            return False
        msgs = s.get("messages") or []
        while msgs and msgs[-1].get("role") == "assistant":
            msgs.pop()
        if not msgs:
            return False
        s["messages"] = msgs
        s["updated"] = int(time.time())
        save_history(h)
        return True


def get_msgs(sid):
    return (load_history().get(sid) or {}).get("messages") or []


def save_msgs(sid, msgs):
    """覆盖写回指定会话的纯文本历史（供编辑重发 / 回滚倒带与官方 ACP 保持同步）。"""
    with _HISTORY_LOCK:
        h = load_history()
        s = h.setdefault(sid, {"messages": [], "title": "", "updated": 0})
        norm = []
        for m in (msgs or []):
            if not isinstance(m, dict):
                continue
            role = m.get("role") or ""
            if role not in ("user", "assistant"):
                continue
            norm.append({"role": role, "text": m.get("text") or "", "meta": m.get("meta") or {}})
        s["messages"] = norm
        s["updated"] = int(time.time())
        save_history(h)


def list_history():
    h = load_history()
    out = [{"sessionId": k, "title": v.get("title") or "新对话",
            "updatedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                       time.gmtime(v.get("updated") or 0))}
           for k, v in h.items()]
    out.sort(key=lambda x: x["updatedAt"], reverse=True)
    return out

