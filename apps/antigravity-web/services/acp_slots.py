"""Official Antigravity 6-slot configuration, country-lock proxy probing, and subprocess env.

CRITICAL INVARIANT (anti-ban country lock):
- Every slot is strictly locked to a single country (US/JP) with fail-closed proxy enforcement.
- Never falls back to host direct IP across countries.
- Preserves ``tests/test_agy_slots_country_lock.py`` behavior verbatim.
- Zero import-time side effects (no directory creation, no subprocesses, no network probes on import).
"""
import glob
import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid

import quota_dashboard as quota_dashboard_mod
from state_paths import resolve_state_dir as _resolve_state_dir

STATE = _resolve_state_dir()
AGY = os.environ.get("AGY_BIN") or shutil.which("agy") or "/root/.local/bin/agy"
AGY_SLOTS_FILE = os.path.join(STATE, "agy_slots.json")
_AGY_SLOTS_LOCK = threading.Lock()
SLOT_SWITCH_LOCK = threading.Lock()
MAX_AGY_SLOTS = 12
_AGY_SLOT_DIR_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_VALID_SLOT_HEALTH = ("healthy", "verify_required", "forbidden", "rate_limited")
_TUNNEL_PROBE_CACHE = {}
_TUNNEL_PROBE_LOCK = threading.Lock()
_TUNNEL_PROBE_TTL = 300.0

_EMAIL_LOG_RE = re.compile(
    r"(?:authenticated successfully as |applyAuthResult:\s*email=)([^\s,;]+@[^\s,;]+)"
)

# 国家硬锁定义：每个槽位只允许绑定单一国家，严禁跨国串 IP
AGY_COUNTRIES = {
    "US": {"code": "US", "label": "🇺🇸 美国", "flag": "🇺🇸", "name": "美国"},
    "JP": {"code": "JP", "label": "🇯🇵 日本", "flag": "🇯🇵", "name": "日本"},
}
_HOST_COUNTRY = (os.environ.get("AGY_HOST_COUNTRY") or "US").strip().upper()
if _HOST_COUNTRY not in AGY_COUNTRIES:
    _HOST_COUNTRY = "US"

# 仅对 Google/Antigravity 域名走对应地区出口（sing-box 本地精准分流，非 Google 走 direct 不污染节点 IP）
_DIRECT_LABEL = (os.environ.get("AGY_DIRECT_LABEL") or "🇺🇸 本机直连 (Direct)").strip()
_DIRECT_SHORT = (os.environ.get("AGY_DIRECT_SHORT") or "🇺🇸 本机直连").strip()
AGY_REGIONS = {
    "direct": {
        "id": "direct",
        "country": _HOST_COUNTRY,
        "label": _DIRECT_LABEL,
        "short": _DIRECT_SHORT,
        "proxyUrl": "",
    },
    "jp": {
        "id": "jp",
        "country": "JP",
        "label": (os.environ.get("AGY_JP_LABEL") or "🇯🇵 日本出口 (JP Proxy)").strip(),
        "short": "🇯🇵 日本",
        "proxyUrl": (os.environ.get("AGY_PROXY_JP_URL") or "http://127.0.0.1:10809").strip(),
    },
    "us_isp": {
        "id": "us_isp",
        "country": "US",
        "label": (os.environ.get("AGY_US_ISP_LABEL") or "🇺🇸 美国 ISP 出口 (US ISP)").strip(),
        "short": "🇺🇸 美西ISP",
        "proxyUrl": (os.environ.get("AGY_PROXY_US_URL") or os.environ.get("AGY_PROXY_URL") or "http://127.0.0.1:10808").strip(),
    },
    "us_home": {
        "id": "us_home",
        "country": "US",
        "label": (os.environ.get("AGY_US_HOME_LABEL") or "🏠 美国住宅出口 (US Residential)").strip(),
        "short": "🏠 美国住宅",
        "proxyUrl": (os.environ.get("AGY_PROXY_US_HOME_URL") or "http://127.0.0.1:10810").strip(),
    },
}

# Optional callback wired by bootstrap.py so Layer-0 acp_slots never imports acp_client or server.
_ACP_LOGGED_OUT_CHECKER = None


def set_acp_logged_out_checker(fn):
    global _ACP_LOGGED_OUT_CHECKER
    _ACP_LOGGED_OUT_CHECKER = fn


def _is_acp_logged_out():
    fn = _ACP_LOGGED_OUT_CHECKER
    if callable(fn):
        try:
            return bool(fn())
        except Exception:
            return False
    return False


def _country_label(code):
    c = AGY_COUNTRIES.get(str(code or "").upper())
    return c["label"] if c else str(code or "未知")


def _default_region_for_country(country_code):
    cc = str(country_code or "US").upper()
    # 优先挑同国家且端口可达的出口
    for r in AGY_REGIONS.values():
        if r.get("country") == cc and (not r.get("proxyUrl") or _agy_proxy_reachable(r["proxyUrl"])):
            return r["id"]
    for r in AGY_REGIONS.values():
        if r.get("country") == cc:
            return r["id"]
    return "direct"


def _gemini_root_dir():
    return os.path.join(os.path.expanduser("~"), ".gemini")


def _slot_abs_dir(app_data_dir):
    name = (app_data_dir or "antigravity-cli").strip()
    if not _AGY_SLOT_DIR_RE.match(name):
        name = "antigravity-cli"
    return os.path.join(_gemini_root_dir(), name)


def _ensure_slot_dir(slot):
    """确保槽位目录存在并拥有独立的 installation_id（不覆盖已有指纹），为非默认槽位建轻量配额查询 HOME 壳。"""
    app_dir = (slot.get("appDataDir") or "antigravity-cli").strip()
    abs_dir = _slot_abs_dir(app_dir)
    os.makedirs(abs_dir, exist_ok=True)
    iid_path = os.path.join(abs_dir, "installation_id")
    if not os.path.isfile(iid_path) or os.path.getsize(iid_path) < 8:
        try:
            with open(iid_path, "w", encoding="utf-8") as f:
                f.write(str(uuid.uuid4()))
            os.chmod(iid_path, 0o644)
        except Exception:
            pass
    if app_dir != "antigravity-cli":
        slot_id = re.sub(r"[^A-Za-z0-9_-]", "_", str(slot.get("id") or app_dir))
        fake_home = os.path.join(STATE, "slot_homes", slot_id)
        fake_gem = os.path.join(fake_home, ".gemini")
        os.makedirs(fake_gem, exist_ok=True)
        real_gem = _gemini_root_dir()
        links = {
            "antigravity-cli": abs_dir,
            "config": os.path.join(real_gem, "config"),
            "memory": os.path.join(real_gem, "memory"),
            "tools": os.path.join(real_gem, "tools"),
            "cache": os.path.join(real_gem, "cache"),
        }
        for name, target in links.items():
            lp = os.path.join(fake_gem, name)
            if not os.path.exists(target) and name != "antigravity-cli":
                continue
            try:
                if os.path.islink(lp):
                    if os.readlink(lp) != target:
                        os.unlink(lp)
                        os.symlink(target, lp)
                elif not os.path.exists(lp):
                    os.symlink(target, lp)
            except Exception:
                pass
    return abs_dir


def _slot_installation_id(app_data_dir):
    try:
        with open(os.path.join(_slot_abs_dir(app_data_dir), "installation_id"), encoding="utf-8") as f:
            return f.read().strip()
    except Exception:
        return ""


def _slot_has_token(app_data_dir):
    try:
        tp = os.path.join(_slot_abs_dir(app_data_dir), "antigravity-oauth-token")
        return os.path.isfile(tp) and os.path.getsize(tp) > 20
    except Exception:
        return False


def _slot_token_email(app_data_dir):
    """Authoritatively read id_token_email from antigravity-oauth-token JSON, falling back to logs."""
    try:
        tp = os.path.join(_slot_abs_dir(app_data_dir), "antigravity-oauth-token")
        if os.path.isfile(tp) and os.path.getsize(tp) > 20:
            with open(tp, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                em = str(data.get("id_token_email") or "").strip()
                if "@" in em:
                    return em
    except Exception:
        pass
    return _slot_last_email(app_data_dir)


def find_duplicate_email_slots(email, exclude_slot_id=""):
    """Return list of other slots that already hold the same email (case-insensitive)."""
    target = str(email or "").strip().lower()
    if not target or "@" not in target:
        return []
    hits = []
    data = load_agy_slots()
    for s in data.get("slots") or []:
        if exclude_slot_id and s.get("id") == exclude_slot_id:
            continue
        if not _slot_has_token(s.get("appDataDir")):
            continue
        em = _slot_token_email(s.get("appDataDir")).strip().lower()
        if em and em == target:
            hits.append({"id": s["id"], "name": s.get("name") or s["id"], "email": em})
    return hits


def cleanup_slot_home(slot_id):
    """Clean up lightweight quota HOME symlink shell when a slot is deleted (never deletes OAuth tokens)."""
    sid = re.sub(r"[^A-Za-z0-9_-]", "_", str(slot_id or ""))
    if not sid:
        return
    fake_home = os.path.join(STATE, "slot_homes", sid)
    if os.path.isdir(fake_home):
        try:
            shutil.rmtree(fake_home, ignore_errors=True)
        except Exception:
            pass


def _probe_slot_google_tunnel(slot, force=False):
    """Probe end-to-end Google domain reachability through the slot's exact proxy tunnel.

    Uses https://www.google.com/generate_204 (NOT third-party IP-Geo sites) because sing-box
    selectively routes only Google/Antigravity domains through the JP/US proxy while sending
    non-Google traffic direct. Cached for 5 minutes; never called during passive GETs.
    """
    alert = _evaluate_slot_country_health(slot)
    if alert and alert.get("level") == "error":
        return {
            "ok": False,
            "status": 0,
            "latencyMs": 0,
            "checkedAt": int(time.time()),
            "error": alert.get("message") or "国家硬锁或代理离线阻断",
            "code": alert.get("code") or "BLOCKED",
        }
    reg = AGY_REGIONS.get(slot.get("region") or "direct", AGY_REGIONS["direct"])
    proxy_url = (reg.get("proxyUrl") or "").strip()
    cache_key = (slot.get("id") or "", reg["id"], proxy_url)
    now = time.time()
    if not force:
        with _TUNNEL_PROBE_LOCK:
            cached = _TUNNEL_PROBE_CACHE.get(cache_key)
            if cached and (now - cached.get("checkedAt", 0)) < _TUNNEL_PROBE_TTL:
                return dict(cached)

    import urllib.request
    t0 = time.monotonic()
    try:
        proxies = {"http": proxy_url, "https": proxy_url} if proxy_url else {}
        opener = urllib.request.build_opener(urllib.request.ProxyHandler(proxies))
        req = urllib.request.Request(
            "https://www.google.com/generate_204",
            headers={"User-Agent": "antigravity-tunnel-probe/1.0"},
        )
        with opener.open(req, timeout=4.5) as resp:
            code = int(getattr(resp, "status", 204) or 204)
        ms = max(1, int(round((time.monotonic() - t0) * 1000)))
        res = {
            "ok": 200 <= code < 400,
            "status": code,
            "latencyMs": ms,
            "checkedAt": int(time.time()),
            "error": "" if 200 <= code < 400 else ("HTTP %d" % code),
            "code": "OK" if 200 <= code < 400 else "HTTP_ERROR",
        }
    except Exception as exc:
        ms = max(1, int(round((time.monotonic() - t0) * 1000)))
        res = {
            "ok": False,
            "status": 0,
            "latencyMs": ms,
            "checkedAt": int(time.time()),
            "error": "Google 隧道探测失败：%s" % str(exc)[:120],
            "code": "TUNNEL_UNREACHABLE",
        }
    with _TUNNEL_PROBE_LOCK:
        _TUNNEL_PROBE_CACHE[cache_key] = dict(res)
    return res


def _cached_slot_tunnel_probe(slot):
    reg = AGY_REGIONS.get(slot.get("region") or "direct", AGY_REGIONS["direct"])
    cache_key = (slot.get("id") or "", reg["id"], (reg.get("proxyUrl") or "").strip())
    with _TUNNEL_PROBE_LOCK:
        cached = _TUNNEL_PROBE_CACHE.get(cache_key)
        return dict(cached) if cached else None


def _slot_last_email(app_data_dir):
    try:
        log_dir = os.path.join(_slot_abs_dir(app_data_dir), "log")
        patterns = [
            os.path.join(log_dir, "acp-server-*.log"),
            os.path.join(log_dir, "acp-login-*.log"),
            os.path.join(log_dir, "cli-*.log"),
        ]
        files = []
        for pat in patterns:
            files.extend(glob.glob(pat))
        files = sorted(files, key=os.path.getmtime, reverse=True)[:8]
        for fp in files:
            try:
                sz = os.path.getsize(fp)
                with open(fp, "rb") as f:
                    if sz <= 81920:
                        txt = f.read().decode("utf-8", errors="ignore")
                    else:
                        head = f.read(16384)
                        f.seek(sz - 65536)
                        tail = f.read(65536)
                        txt = (head + b"\n" + tail).decode("utf-8", errors="ignore")
                hits = _EMAIL_LOG_RE.findall(txt)
                if hits:
                    return hits[-1].strip()
            except Exception:
                continue
    except Exception:
        pass
    return ""


def _agy_proxy_reachable(proxy_url):
    if not proxy_url:
        return True
    try:
        from urllib.parse import urlsplit
        import socket as _sock
        u = urlsplit(proxy_url)
        host = u.hostname or "127.0.0.1"
        port = u.port or (443 if u.scheme == "https" else 80)
        with _sock.create_connection((host, port), timeout=0.35):
            return True
    except Exception:
        return False


def _available_agy_regions():
    """仅列出本机直连及本地代理端口真实可达的地区，同时附带国家代码。"""
    out = []
    for r in AGY_REGIONS.values():
        reachable = (not r.get("proxyUrl")) or _agy_proxy_reachable(r["proxyUrl"])
        if reachable:
            out.append({
                "id": r["id"],
                "country": r["country"],
                "countryLabel": _country_label(r["country"]),
                "label": r["label"],
                "short": r["short"],
                "reachable": True,
            })
    return out


def _evaluate_slot_country_health(slot):
    """核查槽位是否满足国家硬锁与出口代理在线状态；任一异常返回严重告警字典。"""
    locked = str(slot.get("lockedCountry") or "").upper()
    reg = AGY_REGIONS.get(slot.get("region") or "direct", AGY_REGIONS["direct"])
    reg_country = reg.get("country", _HOST_COUNTRY)
    if locked and reg_country != locked:
        return {
            "level": "error",
            "code": "COUNTRY_MISMATCH",
            "message": (
                "🚨 高危跨国冲突！「%s」已锁定仅限【%s】IP，当前却指向【%s · %s】，"
                "已阻断切出以防 Google 账号封禁，请立即改回【%s】出口！"
            ) % (slot.get("name") or slot.get("id"), _country_label(locked),
                 _country_label(reg_country), reg["label"], _country_label(locked)),
        }
    proxy_url = (reg.get("proxyUrl") or "").strip()
    if proxy_url and not _agy_proxy_reachable(proxy_url):
        return {
            "level": "error",
            "code": "PROXY_OFFLINE_BLOCKED",
            "message": (
                "🚨 出口代理离线保护！「%s」锁定【%s】出口（%s），但本地代理 %s 当前不可达；"
                "为防止误用【%s】本机 IP 串国封号，已严禁回退直连！"
            ) % (slot.get("name") or slot.get("id"), _country_label(locked or reg_country),
                 reg["label"], proxy_url, _country_label(_HOST_COUNTRY)),
        }
    return None


def _default_slots_data():
    """默认 4 槽位：2 个固定美国 IP + 2 个固定日本 IP，互不串国。"""
    return {
        "activeSlot": "slot-1",
        "lastSwitchTs": 0.0,
        "cooldownSec": 0,
        "activeWorkGuard": False,
        "slots": [
            {"id": "slot-1", "name": "槽位 1 · 美国主力 A", "appDataDir": "antigravity-cli", "lockedCountry": "US", "region": _default_region_for_country("US")},
            {"id": "slot-2", "name": "槽位 2 · 美国主力 B", "appDataDir": "antigravity-cli-slot2", "lockedCountry": "US", "region": _default_region_for_country("US")},
            {"id": "slot-3", "name": "槽位 3 · 日本主力 A", "appDataDir": "antigravity-cli-slot3", "lockedCountry": "JP", "region": "jp"},
            {"id": "slot-4", "name": "槽位 4 · 日本主力 B", "appDataDir": "antigravity-cli-slot4", "lockedCountry": "JP", "region": "jp"},
        ],
    }


def load_agy_slots():
    with _AGY_SLOTS_LOCK:
        need_save = False
        data = None
        if os.path.isfile(AGY_SLOTS_FILE):
            try:
                with open(AGY_SLOTS_FILE, encoding="utf-8") as f:
                    data = json.load(f)
            except Exception:
                data = None
        if not isinstance(data, dict) or not isinstance(data.get("slots"), list) or not data["slots"]:
            data = _default_slots_data()
            need_save = True
        clean_slots = []
        seen_ids = set()
        for idx, s in enumerate(data["slots"]):
            if not isinstance(s, dict):
                continue
            sid = re.sub(r"[^A-Za-z0-9_-]", "", str(s.get("id") or f"slot-{idx+1}"))[:24] or f"slot-{idx+1}"
            if sid in seen_ids:
                continue
            seen_ids.add(sid)
            app_dir = str(s.get("appDataDir") or ("antigravity-cli" if sid == "slot-1" else f"antigravity-cli-{sid}")).strip()
            if not _AGY_SLOT_DIR_RE.match(app_dir):
                app_dir = "antigravity-cli" if sid == "slot-1" else f"antigravity-cli-{sid}"
            reg = str(s.get("region") or "direct").strip()
            if reg not in AGY_REGIONS:
                reg = "direct"
            locked = str(s.get("lockedCountry") or "").strip().upper()
            if locked not in AGY_COUNTRIES:
                locked = AGY_REGIONS[reg]["country"]
                need_save = True
            nm = str(s.get("name") or sid).strip()[:32] or sid
            note = str(s.get("note") or "").strip()[:64]
            disabled = bool(s.get("disabled"))
            health = str(s.get("health") or "healthy").strip()
            if health not in _VALID_SLOT_HEALTH:
                health = "healthy"
            try:
                last_used_at = float(s.get("lastUsedAt") or 0.0)
            except (TypeError, ValueError):
                last_used_at = 0.0
            slot_obj = {
                "id": sid,
                "name": nm,
                "appDataDir": app_dir,
                "lockedCountry": locked,
                "region": reg,
                "note": note,
                "disabled": disabled,
                "health": health,
                "lastUsedAt": last_used_at,
            }
            _ensure_slot_dir(slot_obj)
            clean_slots.append(slot_obj)
        if not clean_slots:
            data = _default_slots_data()
            for s in data["slots"]:
                _ensure_slot_dir(s)
            clean_slots = data["slots"]
            need_save = True
        active_id = str(data.get("activeSlot") or clean_slots[0]["id"])
        if active_id not in {s["id"] for s in clean_slots}:
            active_id = clean_slots[0]["id"]
            need_save = True
        try:
            low_thresh = max(1, min(50, int(data.get("lowQuotaThreshold") if data.get("lowQuotaThreshold") is not None else 10)))
        except (TypeError, ValueError):
            low_thresh = 10
        out = {
            "activeSlot": active_id,
            "lastSwitchTs": float(data.get("lastSwitchTs") or 0.0),
            "cooldownSec": max(0, min(600, int(data.get("cooldownSec") if data.get("cooldownSec") is not None else 0))),
            "lowQuotaThreshold": low_thresh,
            "activeWorkGuard": bool(data.get("activeWorkGuard") if data.get("activeWorkGuard") is not None else False),
            "maskEmailsDefault": bool(data.get("maskEmailsDefault") or False),
            "slots": clean_slots,
        }
        if need_save:
            _save_agy_slots_unlocked(out)
        return out


def _save_agy_slots_unlocked(data):
    os.makedirs(STATE, exist_ok=True)
    tmp = AGY_SLOTS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, AGY_SLOTS_FILE)


def save_agy_slots(data):
    with _AGY_SLOTS_LOCK:
        _save_agy_slots_unlocked(data)


def get_active_agy_slot():
    data = load_agy_slots()
    for s in data["slots"]:
        if s["id"] == data["activeSlot"]:
            return s
    return data["slots"][0]


def get_active_agy_data_dir():
    return _slot_abs_dir(get_active_agy_slot().get("appDataDir"))


def get_agy_slots_public():
    data = load_agy_slots()
    now = time.time()
    left = max(0, int(round(data["cooldownSec"] - (now - data["lastSwitchTs"])))) if data["lastSwitchTs"] > 0 else 0
    avail_regions = _available_agy_regions()
    avail_ids = {r["id"] for r in avail_regions}
    items = []
    active_alert = None
    for s in data["slots"]:
        reg = AGY_REGIONS.get(s["region"], AGY_REGIONS["direct"])
        if reg["id"] not in avail_ids:
            avail_regions.append({
                "id": reg["id"],
                "country": reg["country"],
                "countryLabel": _country_label(reg["country"]),
                "label": reg["label"] + "（代理离线）",
                "short": reg["short"],
                "reachable": False,
            })
            avail_ids.add(reg["id"])
        iid = _slot_installation_id(s["appDataDir"])
        is_active = s["id"] == data["activeSlot"]
        has_tok = _slot_has_token(s["appDataDir"])
        if is_active and _is_acp_logged_out():
            has_tok = False
        em = _slot_token_email(s["appDataDir"]) if has_tok else ""
        alert = _evaluate_slot_country_health(s)
        if is_active and alert:
            active_alert = alert
        locked = s.get("lockedCountry") or reg["country"]
        from services.slot_vault import mask_email as _mask_email
        items.append({
            "id": s["id"],
            "name": s["name"],
            "note": s.get("note") or "",
            "disabled": bool(s.get("disabled")),
            "health": s.get("health") or "healthy",
            "lastUsedAt": float(s.get("lastUsedAt") or 0.0),
            "appDataDir": s["appDataDir"],
            "lockedCountry": locked,
            "lockedCountryLabel": _country_label(locked),
            "region": reg["id"],
            "regionCountry": reg["country"],
            "regionLabel": reg["label"],
            "regionShort": reg["short"],
            "loggedIn": has_tok,
            "email": em,
            "maskedEmail": _mask_email(em) if em else "",
            "installationIdShort": iid[:8] if iid else "",
            "active": is_active,
            "countryAlert": alert,
            "tunnelProbe": _cached_slot_tunnel_probe(s),
        })
    return {
        "activeSlot": data["activeSlot"],
        "cooldownSec": data["cooldownSec"],
        "cooldownLeft": left,
        "maxSlots": MAX_AGY_SLOTS,
        "lowQuotaThreshold": data.get("lowQuotaThreshold", 10),
        "activeWorkGuard": bool(data.get("activeWorkGuard", False)),
        "maskEmailsDefault": bool(data.get("maskEmailsDefault", False)),
        "countries": list(AGY_COUNTRIES.values()),
        "regions": avail_regions,
        "slots": items,
        "activeAlert": active_alert,
    }


def _agy_subprocess_env(extra=None, for_cli_quota=False, slot_override=None):
    """构建官方 agy 子进程环境：按当前激活槽位的地区注入定向代理，严格执行国家硬锁 fail-closed，绝不跨国回退直连。"""
    env = dict(os.environ)
    for key in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_GEMINI_BASE_URL",
                "HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY",
                "https_proxy", "http_proxy", "all_proxy"):
        env.pop(key, None)
    slot = slot_override or get_active_agy_slot()
    locked = str(slot.get("lockedCountry") or "").upper()
    reg = AGY_REGIONS.get(slot.get("region") or "direct", AGY_REGIONS["direct"])
    reg_country = reg.get("country", _HOST_COUNTRY)
    proxy_url = (reg.get("proxyUrl") or "").strip()

    # 国家硬锁 Fail-Closed：
    # 1) 若配置文件被手工改坏导致地区与锁定国家不一致，强制指向死端口阻断，绝不带错国家 IP 发包！
    # 2) 若锁定国家 != 本机国家且代理不可达，强制保持代理环境变量（宁可断连报错，绝不静默回退本机异国 IP！）
    force_block_proxy = None
    if locked and reg_country != locked:
        force_block_proxy = "http://127.0.0.1:9"
        print("[AGY] CRITICAL: 槽位 %s 锁定国家=%s 与出口 %s(%s) 冲突，已硬阻断出站防封号！" % (slot["id"], locked, reg["id"], reg_country), flush=True)
    elif proxy_url:
        reachable = _agy_proxy_reachable(proxy_url)
        cross_country_fallback_risk = bool(locked and locked != _HOST_COUNTRY)
        strict = cross_country_fallback_risk or (os.environ.get("AGY_PROXY_STRICT") or "").strip().lower() in ("1", "true", "yes")
        if reachable or strict:
            force_block_proxy = proxy_url
            if not reachable:
                print("[AGY] CRITICAL: 槽位 %s 锁定国家=%s 代理 %s 离线，已严禁回退 %s 本机直连（fail-closed）！" % (slot["id"], locked, proxy_url, _HOST_COUNTRY), flush=True)
        else:
            print("[AGY] WARN: 槽位 %s 同国代理 %s 不可达，已回退同国本机直连" % (slot["id"], proxy_url), flush=True)

    if force_block_proxy:
        for k in ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "https_proxy", "http_proxy", "all_proxy"):
            env[k] = force_block_proxy
        no_proxy = env.get("NO_PROXY") or env.get("no_proxy") or ""
        defaults = ["127.0.0.1", "localhost", "::1", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"]
        merged = [x.strip() for x in no_proxy.split(",") if x.strip()]
        for d in defaults:
            if d not in merged:
                merged.append(d)
        np_val = ",".join(merged)
        env["NO_PROXY"] = np_val
        env["no_proxy"] = np_val

    if for_cli_quota and (slot.get("appDataDir") or "antigravity-cli") != "antigravity-cli":
        _ensure_slot_dir(slot)
        slot_id = re.sub(r"[^A-Za-z0-9_-]", "_", str(slot.get("id") or "slot"))
        env["HOME"] = os.path.join(STATE, "slot_homes", slot_id)
    if extra:
        env.update(extra)
    return env


def _resolve_agy_verify_env(slot_id=""):
    """为模型验真解析槽位环境并执行国家硬锁前置校验。"""
    data = load_agy_slots()
    target = (slot_id or "").strip() or data.get("activeSlot")
    slot = None
    for s in data.get("slots") or []:
        if s.get("id") == target or s.get("appDataDir") == target:
            slot = s
            break
    if slot is None:
        slot = get_active_agy_slot()
    alert = _evaluate_slot_country_health(slot)
    if alert and alert.get("level") == "error":
        raise RuntimeError(alert.get("message") or "槽位国家硬锁校验未通过")
    reg = AGY_REGIONS.get(slot.get("region") or "direct", AGY_REGIONS["direct"])
    env = _agy_subprocess_env(
        extra={"AGY_CLI_DISABLE_AUTO_UPDATE": "1"},
        for_cli_quota=True,
        slot_override=slot,
    )
    desc = "%s · %s" % (slot.get("name") or slot.get("id"), reg.get("label") or reg.get("id"))
    return env, slot, desc


def _quota_dashboard_slots():
    configs = {s["id"]: s for s in load_agy_slots()["slots"]}
    return [{**s, "_slot": configs[s["id"]]} for s in get_agy_slots_public()["slots"]
            if s["id"] in configs]


def _classify_usage_error(stderr_text, stdout_text=""):
    """Translate raw agy usage stderr into a concise, actionable Chinese reason (never leaks tokens)."""
    raw = (stderr_text or "").strip() or (stdout_text or "").strip()
    low = raw.lower()
    if "not currently available in your location" in low or "eligibility check failed" in low or "not eligible" in low:
        return "Google 账号归属地区不支持 Antigravity（not available in your location）"
    if "verify" in low or "verification" in low:
        return "Google 要求先完成账号验证后才能使用"
    if "403" in low or "forbidden" in low or "suspended" in low:
        return "账号权限受限或被封禁（403 Forbidden）"
    if "invalid_grant" in low or "unauthenticated" in low or "not logged in" in low or "token expired" in low:
        return "登录凭证已过期或失效，请重新绑定该槽位"
    if "429" in low or "rate limit" in low or "resource_exhausted" in low:
        return "触发 Google 临时限流（429），请稍后再试"
    if "proxy" in low or "connect" in low or "timeout" in low or "timed out" in low:
        return "代理或网络连接超时，请检查该槽位隧道状态"
    first = next((ln.strip() for ln in raw.splitlines() if ln.strip()), "")
    if first:
        first = re.sub(r"(?i)(ya29\.|1//)[A-Za-z0-9._-]+", "[REDACTED]", first)
        return "额度查询失败：" + first[:95]
    return "额度查询失败，请检查登录状态与网络"


_HUB_QUOTA_UA = "antigravity/hub/2.34.0 (aidev_client; os_type=linux; arch=amd64; cl=1021296516)"


def _query_quota_via_fetch_models(slot):
    """Fallback read-only quota query via CloudCode retrieveUserQuotaSummary (+ fetchAvailableModels).

    Used when `agy usage --json` fails (e.g. CLI eligibility gate false-rejecting a standard-tier
    account that works normally in ACP). Strictly obeys fail-closed country lock.
    """
    alert = _evaluate_slot_country_health(slot)
    if alert and alert.get("level") == "error":
        return None
    tp = os.path.join(_slot_abs_dir(slot.get("appDataDir")), "antigravity-oauth-token")
    if not os.path.isfile(tp):
        return None
    try:
        tok_doc = json.loads(open(tp, "r", encoding="utf-8").read())
        access_token = str(((tok_doc.get("token") or {}).get("access_token")) or "").strip()
    except Exception:
        return None
    if len(access_token) < 20:
        return None

    reg = AGY_REGIONS.get(slot.get("region") or "direct", AGY_REGIONS["direct"])
    proxy_url = (reg.get("proxyUrl") or "").strip()
    import urllib.request
    proxies = {"http": proxy_url, "https": proxy_url} if proxy_url else {}
    opener = urllib.request.build_opener(urllib.request.ProxyHandler(proxies))

    # 1) Primary API fallback: retrieveUserQuotaSummary (returns full 5h + weekly grouped buckets)
    summary = None
    for endpoint in (
        "https://daily-cloudcode-pa.googleapis.com/v1internal:retrieveUserQuotaSummary",
        "https://daily-cloudcode-pa.sandbox.googleapis.com/v1internal:retrieveUserQuotaSummary",
    ):
        req = urllib.request.Request(
            endpoint,
            data=json.dumps({"project": "aicode-consumers"}).encode("utf-8"),
            method="POST",
            headers={
                "Authorization": "Bearer " + access_token,
                "Content-Type": "application/json",
                "User-Agent": _HUB_QUOTA_UA,
            },
        )
        try:
            with opener.open(req, timeout=8.0) as resp:
                if 200 <= int(getattr(resp, "status", 200)) < 300:
                    cand = json.loads(resp.read().decode("utf-8", errors="ignore"))
                    if isinstance(cand, dict) and isinstance(cand.get("groups"), list) and cand["groups"]:
                        summary = cand
                        break
        except Exception:
            continue

    if summary:
        rows = []
        for grp in summary.get("groups") or []:
            if not isinstance(grp, dict):
                continue
            gname = str(grp.get("displayName") or grp.get("name") or "其他")[:100]
            for b in grp.get("buckets") or []:
                if not isinstance(b, dict):
                    continue
                bid = str(b.get("bucketId") or "").strip()
                win = str(b.get("window") or "").strip()
                frac = b.get("remainingFraction")
                # Proto3 omits remainingFraction when exhausted (0.0) while keeping bucketId/window
                if frac is None and bid and win:
                    frac = 0.0
                if isinstance(frac, bool) or not isinstance(frac, (int, float)):
                    continue
                if not (0.0 <= float(frac) <= 1.0):
                    continue
                reset = str(b.get("resetTime") or "").strip()
                if reset.startswith("1970-01-01"):
                    reset = ""
                rows.append({
                    "group": gname,
                    "label": str(b.get("displayName") or bid or win)[:100],
                    "window": win[:32],
                    "pct": round(float(frac) * 100.0, 1),
                    "resetAt": reset[:80],
                })
        if rows:
            return {"ok": True, "quotas": rows, "fetchedAt": int(time.time()), "source": "retrieveUserQuotaSummary"}

    # 2) Secondary fallback: fetchAvailableModels (5h rolling per group)
    body = None
    for endpoint in (
        "https://daily-cloudcode-pa.googleapis.com/v1internal:fetchAvailableModels",
        "https://cloudcode-pa.googleapis.com/v1internal:fetchAvailableModels",
    ):
        req = urllib.request.Request(
            endpoint,
            data=b"{}",
            method="POST",
            headers={
                "Authorization": "Bearer " + access_token,
                "Content-Type": "application/json",
                "User-Agent": _HUB_QUOTA_UA,
            },
        )
        try:
            with opener.open(req, timeout=8.0) as resp:
                if 200 <= int(getattr(resp, "status", 200)) < 300:
                    body = json.loads(resp.read().decode("utf-8", errors="ignore"))
                    if isinstance(body, dict) and isinstance(body.get("models"), dict):
                        break
        except Exception:
            continue
    if not isinstance(body, dict) or not isinstance(body.get("models"), dict):
        return None

    groups = {}
    for mid, info in body["models"].items():
        if not isinstance(info, dict):
            continue
        qi = info.get("quotaInfo")
        if not isinstance(qi, dict):
            continue
        frac = qi.get("remainingFraction")
        if isinstance(frac, bool) or not isinstance(frac, (int, float)):
            continue
        if not (0.0 <= float(frac) <= 1.0):
            continue
        low = str(mid).lower()
        if "tab_" in low or "autocomplete" in low:
            continue
        if "claude" in low or "gpt" in low:
            gname = "Claude and GPT models"
        elif "gemini" in low:
            gname = "Gemini Models"
        else:
            continue
        reset = str(qi.get("resetTime") or "").strip()
        if reset.startswith("1970-01-01"):
            reset = ""
        cur = groups.get(gname)
        if cur is None or float(frac) < cur["frac"]:
            groups[gname] = {"frac": float(frac), "resetAt": reset}

    rows = []
    for gname, gval in groups.items():
        rows.append({
            "group": gname,
            "label": "5-hour rolling (API)",
            "window": "5h",
            "pct": round(gval["frac"] * 100.0, 1),
            "resetAt": gval["resetAt"][:80],
        })
    if not rows:
        return None
    return {"ok": True, "quotas": rows, "fetchedAt": int(time.time()), "source": "fetchAvailableModels"}


def _fetch_slot_tier(slot):
    """Best-effort read-only tier detection via loadCodeAssist through the slot's locked proxy."""
    alert = _evaluate_slot_country_health(slot)
    if alert and alert.get("level") == "error":
        return ""
    tp = os.path.join(_slot_abs_dir(slot.get("appDataDir")), "antigravity-oauth-token")
    if not os.path.isfile(tp):
        return ""
    try:
        tok_doc = json.loads(open(tp, "r", encoding="utf-8").read())
        access_token = str(((tok_doc.get("token") or {}).get("access_token")) or "").strip()
    except Exception:
        return ""
    if len(access_token) < 20:
        return ""
    reg = AGY_REGIONS.get(slot.get("region") or "direct", AGY_REGIONS["direct"])
    proxy_url = (reg.get("proxyUrl") or "").strip()
    import urllib.request
    proxies = {"http": proxy_url, "https": proxy_url} if proxy_url else {}
    opener = urllib.request.build_opener(urllib.request.ProxyHandler(proxies))
    req = urllib.request.Request(
        "https://daily-cloudcode-pa.googleapis.com/v1internal:loadCodeAssist",
        data=json.dumps({"metadata": {"ideType": "ANTIGRAVITY"}}).encode("utf-8"),
        method="POST",
        headers={
            "Authorization": "Bearer " + access_token,
            "Content-Type": "application/json",
            "User-Agent": _HUB_QUOTA_UA,
        },
    )
    try:
        with opener.open(req, timeout=5.0) as resp:
            if 200 <= int(getattr(resp, "status", 200)) < 300:
                lca = json.loads(resp.read().decode("utf-8", errors="ignore"))
                tid = str(((lca.get("currentTier") or {}).get("id")) or "").strip().lower()
                tname = str(((lca.get("currentTier") or {}).get("name")) or "").strip().lower()
                comb = tid + " " + tname
                if "ultra" in comb:
                    return "ULTRA"
                if "standard" in comb or "pro" in comb:
                    return "PRO"
                if "free" in comb:
                    return "FREE"
    except Exception:
        pass
    return ""


def _merge_missing_quota_buckets(primary_quotas, extra_quotas):
    """Fill missing (group, window) buckets from fallback without overwriting primary values."""
    out = list(primary_quotas or [])
    seen = {
        (str(q.get("group") or "").strip().lower(), str(q.get("window") or "").strip().lower())
        for q in out
    }
    for q in extra_quotas or []:
        key = (str(q.get("group") or "").strip().lower(), str(q.get("window") or "").strip().lower())
        if key not in seen:
            out.append(q)
            seen.add(key)
    return out


def _query_dashboard_slot(row):
    slot = row["_slot"]
    alert = _evaluate_slot_country_health(slot)
    if alert and alert.get("level") == "error":
        raise RuntimeError("账号出口保护阻止查询，请检查代理")
    env = _agy_subprocess_env(extra={"AGY_CLI_DISABLE_AUTO_UPDATE": "1"},
                              for_cli_quota=True, slot_override=slot)
    result = subprocess.run([AGY, "usage", "--json"], capture_output=True, text=True,
                            env=env, timeout=15)
    if result.returncode != 0:
        # Automatic fallback to CloudCode retrieveUserQuotaSummary / fetchAvailableModels
        fb_fn = globals().get("_query_quota_via_fetch_models")
        tier_fn = globals().get("_fetch_slot_tier")
        fb = fb_fn(slot) if callable(fb_fn) else None
        if fb and fb.get("ok") and fb.get("quotas"):
            tier = tier_fn(slot) if callable(tier_fn) else ""
            if tier:
                fb["tier"] = tier
            try:
                from services.slot_vault import append_audit
                append_audit(
                    STATE,
                    "quota_query_fallback",
                    slot_id=slot.get("id") or "",
                    email=row.get("email") or "",
                    status="ok",
                    detail="CLI usage 不可用，已自动通过 CloudCode API 兜底查到额度（%d 组）" % len(fb["quotas"]),
                )
            except Exception:
                pass
            try:
                from usage_ledger import get_ledger
                get_ledger(STATE).record_quota(slot["id"], fb)
            except Exception:
                pass
            return fb
        err_fn = globals().get("_classify_usage_error")
        reason = err_fn(result.stderr, result.stdout) if callable(err_fn) else "额度查询失败，请检查登录状态与网络"
        try:
            from services.slot_vault import append_audit
            append_audit(
                STATE,
                "quota_query_error",
                slot_id=slot.get("id") or "",
                email=row.get("email") or "",
                status="error",
                detail=reason,
            )
        except Exception:
            pass
        raise RuntimeError(reason)
    data = quota_dashboard_mod.parse_usage(result.stdout)
    # If CLI usage returned incomplete buckets (< 4), top up missing buckets via retrieveUserQuotaSummary
    if len(data.get("quotas") or []) < 4:
        fb_fn = globals().get("_query_quota_via_fetch_models")
        merge_fn = globals().get("_merge_missing_quota_buckets")
        fb = fb_fn(slot) if callable(fb_fn) else None
        if fb and fb.get("ok") and fb.get("quotas") and callable(merge_fn):
            data["quotas"] = merge_fn(data.get("quotas"), fb.get("quotas"))
    tier_fn = globals().get("_fetch_slot_tier")
    tier = tier_fn(slot) if callable(tier_fn) else ""
    if tier:
        data["tier"] = tier
    try:
        from usage_ledger import get_ledger
        get_ledger(STATE).record_quota(slot["id"], data)
    except Exception as exc:
        print("[quota-dashboard] ledger unavailable: %s" % type(exc).__name__, flush=True)
    return data
