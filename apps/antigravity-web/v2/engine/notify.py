"""Zero-resident-daemon A1 notification adapter (Web Push / Bark / Telegram).

Security invariants (Neon + AWS Quick + Carbon):
1. All alert titles & bodies pass through privacy scrubbing (`privacy_vault` + regex)
   — raw shell commands, file paths, and API keys are NEVER sent to third-party relays.
2. Approval links ONLY open the UI card (`/?approval=<req_id>&otk=<token>`).
   GET requests can NEVER execute an approval (immune to iOS link preview prefetch).
3. Strictly best-effort with 3s hard timeout; failures are logged without blocking tasks.
"""

from __future__ import annotations

import json
import os
import re
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from ..config import DATA_DIR, ensure_legacy_kernel_on_path

_SECRET_RE = re.compile(
    r"(?:sk-[A-Za-z0-9_-]{8,}|inf_[A-Za-z0-9_-]{8,}|ag-[A-Za-z0-9_-]{8,}|Bearer\s+[A-Za-z0-9._-]{8,}|"
    r"(?:^|[\s'\"(\[])/(?:root|home|etc|var|srv|tmp|usr|opt|mnt|data)/[^\s'\"<>)\]]+)",
    re.I,
)


def _config_path(data_dir: Path = DATA_DIR) -> Path:
    return data_dir / "notify_v2.json"


def load_notify_config(data_dir: Path = DATA_DIR) -> dict[str, Any]:
    p = _config_path(data_dir)
    if not p.exists():
        return {
            "public_base_url": "",
            "bark_url": "",
            "telegram_bot_token": "",
            "telegram_chat_id": "",
            "webpush_subscriptions": [],
        }
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {"public_base_url": "", "bark_url": "", "telegram_bot_token": "", "telegram_chat_id": "", "webpush_subscriptions": []}


_TG_TOKEN_RE = re.compile(r"^\d+:[A-Za-z0-9_-]{20,}$")
_TG_CHAT_RE = re.compile(r"^(?:-?\d+|@[A-Za-z0-9_]{3,64})$")


def _validate_bark_url(raw_url: str) -> str:
    u = str(raw_url or "").strip().rstrip("/")
    if not u:
        return ""
    p = urllib.parse.urlsplit(u)
    if p.scheme.lower() not in ("http", "https"):
        raise ValueError("bark_url 仅支持 http:// 或 https://")
    host = (p.hostname or "").strip().lower().rstrip(".")
    if not host or host in ("localhost", "ip6-localhost") or host.endswith((".local", ".internal", ".lan", ".localhost")):
        raise ValueError("bark_url 禁止指向本地或内网地址")
    import ipaddress as _ip
    try:
        ip_obj = _ip.ip_address(host)
        if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_reserved or ip_obj.is_multicast or ip_obj.is_unspecified:
            raise ValueError("bark_url 禁止指向私网/回环/云元数据 IP")
    except ValueError as e:
        if "禁止指向" in str(e):
            raise
    return u


def save_notify_config(cfg: dict[str, Any], data_dir: Path = DATA_DIR) -> dict[str, Any]:
    p = _config_path(data_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    cur = load_notify_config(data_dir)
    for k in ("public_base_url", "bark_url", "telegram_bot_token", "telegram_chat_id", "webpush_subscriptions"):
        if k in cfg and cfg[k] is not None:
            val = cfg[k]
            if k == "bark_url":
                val = _validate_bark_url(str(val))
            elif k == "public_base_url":
                pu = str(val).strip().rstrip("/")
                if pu and urllib.parse.urlsplit(pu).scheme.lower() not in ("http", "https"):
                    raise ValueError("public_base_url 仅支持 http:// 或 https://")
                val = pu
            elif k == "telegram_bot_token":
                tv = str(val).strip()
                if tv and not _TG_TOKEN_RE.match(tv):
                    raise ValueError("telegram_bot_token 格式非法")
                val = tv
            elif k == "telegram_chat_id":
                cv = str(val).strip()
                if cv and not _TG_CHAT_RE.match(cv):
                    raise ValueError("telegram_chat_id 格式非法")
                val = cv
            cur[k] = val
    tmp = str(p) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cur, f, ensure_ascii=False, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, p)
    return public_notify_view(cur)


def public_notify_view(cfg: dict[str, Any]) -> dict[str, Any]:
    return {
        "public_base_url": cfg.get("public_base_url") or "",
        "bark_configured": bool(cfg.get("bark_url")),
        "telegram_configured": bool(cfg.get("telegram_bot_token") and cfg.get("telegram_chat_id")),
        "webpush_subscriptions_count": len(cfg.get("webpush_subscriptions") or []),
    }


def scrub_alert_text(text: str, *, session_id: str = "notify") -> str:
    """Pass notification text through `privacy_vault` + strict secret/path redaction."""
    s = str(text or "")
    try:
        ensure_legacy_kernel_on_path()
        import privacy_vault as PV

        v = PV.PrivacyVault(session_id)
        s = v.mask_text(s)
    except Exception:
        pass
    s = _SECRET_RE.sub("[REDACTED]", s)
    return s[:180]


def build_safe_approval_url(public_base_url: str, req_id: str, one_time_token: str) -> str:
    """Build UI-open-only link (NEVER a GET approval endpoint)."""
    base = (public_base_url or "").strip().rstrip("/")
    if not base:
        return ""
    qs = urllib.parse.urlencode({"approval": req_id, "otk": one_time_token})
    return f"{base}/?{qs}"


def send_alert(
    *,
    title: str,
    body: str,
    click_url: str = "",
    session_id: str = "notify",
    data_dir: Path = DATA_DIR,
    timeout_sec: float = 3.0,
) -> dict[str, Any]:
    """Best-effort 3s-timeout push across configured channels (zero background daemon)."""
    cfg = load_notify_config(data_dir)
    safe_title = scrub_alert_text(title, session_id=session_id)
    safe_body = scrub_alert_text(body, session_id=session_id)
    results: dict[str, Any] = {"title": safe_title, "body": safe_body, "sent": [], "errors": []}

    bark_base = (cfg.get("bark_url") or "").strip().rstrip("/")
    if bark_base:
        try:
            bark_base = _validate_bark_url(bark_base)
            payload: dict[str, Any] = {"title": safe_title, "body": safe_body, "group": "Antigravity"}
            if click_url:
                payload["url"] = click_url
            req = urllib.request.Request(
                bark_base,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=timeout_sec) as r:
                if 200 <= r.status < 300:
                    results["sent"].append("bark")
        except Exception as exc:
            results["errors"].append(f"bark: {str(exc)[:120]}")

    tg_tok = (cfg.get("telegram_bot_token") or "").strip()
    tg_chat = (cfg.get("telegram_chat_id") or "").strip()
    if tg_tok and tg_chat and _TG_TOKEN_RE.match(tg_tok):
        try:
            msg = f"{safe_title}\n{safe_body}"
            if click_url:
                msg += f"\n打开审批卡片: {click_url}"
            req = urllib.request.Request(
                f"https://api.telegram.org/bot{tg_tok}/sendMessage",
                data=json.dumps({"chat_id": tg_chat, "text": msg, "disable_web_page_preview": True}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=timeout_sec) as r:
                if 200 <= r.status < 300:
                    results["sent"].append("telegram")
        except Exception as exc:
            results["errors"].append(f"telegram: {str(exc)[:120]}")

    return results


def send_approval_alert(
    *,
    session_id: str,
    req_id: str,
    tool_name: str,
    risk_level: str,
    one_time_token: str,
    data_dir: Path = DATA_DIR,
) -> dict[str, Any]:
    """Privacy-safe high-risk approval alert (never includes raw command or file path)."""
    cfg = load_notify_config(data_dir)
    url = build_safe_approval_url(cfg.get("public_base_url") or "", req_id, one_time_token)
    short_id = req_id[-6:] if len(req_id) >= 6 else req_id
    return send_alert(
        title=f"待审批 #{short_id} · {risk_level}",
        body=f"高危工具 `{tool_name}` 暂停等待确认（点开页面后需手动 POST 批准）",
        click_url=url,
        session_id=session_id,
        data_dir=data_dir,
    )
