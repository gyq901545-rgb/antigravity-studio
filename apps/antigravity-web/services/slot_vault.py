"""Encrypted slot vault (AES-256-GCM), native OAuth token JSON import, and desensitized audit log.

Strictly zero import-time side effects. Never logs raw access/refresh tokens.
"""
import base64
import hashlib
import json
import os
import re
import tempfile
import threading
import time

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_AUDIT_LOCK = threading.Lock()
_AUDIT_FILENAME = "account_audit.jsonl"
_AUDIT_MAX_LINES = 500
_VAULT_FORMAT = "antigravity-slot-vault-v1"
_PBKDF2_ITERS = 200_000
_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


def mask_email(email):
    """Desensitize email for audit logs / privacy UI (e.g. al***ce@example.com)."""
    s = str(email or "").strip()
    if "@" not in s:
        return s[:2] + "***" if len(s) > 2 else s
    local, domain = s.split("@", 1)
    if len(local) <= 2:
        masked = local[:1] + "***"
    elif len(local) <= 4:
        masked = local[:1] + "***" + local[-1:]
    else:
        masked = local[:2] + "***" + local[-2:]
    return "%s@%s" % (masked, domain)


def _audit_path(state_dir):
    return os.path.join(state_dir, _AUDIT_FILENAME)


def append_audit(
    state_dir,
    event,
    slot_id="",
    email="",
    status="ok",
    detail="",
    duration_ms=None,
    meta=None,
):
    """Append a desensitized audit entry to account_audit.jsonl with automatic rotation."""
    if not state_dir:
        return
    entry = {
        "ts": round(time.time(), 3),
        "event": str(event or "unknown")[:48],
        "slotId": str(slot_id or "")[:32],
        "maskedEmail": mask_email(email) if email else "",
        "status": str(status or "ok")[:24],
        "detail": str(detail or "")[:240],
    }
    if duration_ms is not None:
        try:
            entry["durationMs"] = max(0, int(round(float(duration_ms))))
        except (TypeError, ValueError):
            pass
    if isinstance(meta, dict) and meta:
        safe_meta = {}
        for k, v in list(meta.items())[:12]:
            ks = str(k)[:32]
            if any(bad in ks.lower() for bad in ("token", "secret", "password", "passphrase", "verifier")):
                continue
            if isinstance(v, (str, int, float, bool)) or v is None:
                safe_meta[ks] = v[:120] if isinstance(v, str) else v
        if safe_meta:
            entry["meta"] = safe_meta
    line = json.dumps(entry, ensure_ascii=False) + "\n"
    path = _audit_path(state_dir)
    with _AUDIT_LOCK:
        try:
            os.makedirs(state_dir, exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
                f.write(line)
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
            # Rotate if file grows beyond limit + slack
            if os.path.getsize(path) > 180_000:
                with open(path, "r", encoding="utf-8", errors="ignore") as f:
                    lines = f.readlines()
                if len(lines) > _AUDIT_MAX_LINES:
                    keep = lines[-_AUDIT_MAX_LINES:]
                    fd, tmp = tempfile.mkstemp(prefix=".audit-", dir=state_dir)
                    try:
                        with os.fdopen(fd, "w", encoding="utf-8") as tf:
                            tf.writelines(keep)
                        os.chmod(tmp, 0o600)
                        os.replace(tmp, path)
                    finally:
                        if os.path.exists(tmp):
                            os.unlink(tmp)
        except Exception:
            pass


def read_audit(state_dir, limit=200, only_errors=False):
    """Return newest-first desensitized audit log entries."""
    limit = max(1, min(500, int(limit or 200)))
    path = _audit_path(state_dir)
    if not os.path.isfile(path):
        return []
    out = []
    with _AUDIT_LOCK:
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                lines = f.readlines()
        except OSError:
            return []
    for raw in reversed(lines):
        raw = raw.strip()
        if not raw:
            continue
        try:
            item = json.loads(raw)
        except Exception:
            continue
        if not isinstance(item, dict):
            continue
        if only_errors and str(item.get("status") or "ok").lower() == "ok":
            continue
        out.append(item)
        if len(out) >= limit:
            break
    return out


def parse_oauth_token_json(raw_input):
    """Validate and normalize native antigravity-oauth-token JSON.

    Accepts either:
    1) Full native format: {"token": {"refresh_token": ..., ...}, "auth_method": ..., "id_token_email": ...}
    2) Bare token dict:    {"refresh_token": ..., "access_token": ..., ...}
    """
    if isinstance(raw_input, dict):
        obj = raw_input
    else:
        txt = str(raw_input or "").strip()
        if not txt:
            raise ValueError("凭证内容不能为空")
        if len(txt) > 65536:
            raise ValueError("凭证内容过大（超过 64KB）")
        try:
            obj = json.loads(txt)
        except Exception as exc:
            raise ValueError("不是合法的 JSON 格式：%s" % str(exc)[:80])
    if not isinstance(obj, dict):
        raise ValueError("凭证 JSON 顶层必须是对象")

    if isinstance(obj.get("token"), dict):
        tok = dict(obj["token"])
        auth_method = str(obj.get("auth_method") or "oauth-personal").strip()
        email = str(obj.get("id_token_email") or obj.get("email") or "").strip().lower()
    else:
        tok = dict(obj)
        auth_method = str(obj.get("auth_method") or "oauth-personal").strip()
        email = str(obj.get("id_token_email") or obj.get("email") or "").strip().lower()
        for k in ("auth_method", "id_token_email", "email"):
            tok.pop(k, None)

    refresh_tok = str(tok.get("refresh_token") or "").strip()
    if len(refresh_tok) < 16:
        raise ValueError("凭证缺少有效的 token.refresh_token 字段")
    if email and not _EMAIL_RE.match(email):
        email = ""
    if "token_type" not in tok:
        tok["token_type"] = "Bearer"

    normalized = {
        "token": tok,
        "auth_method": auth_method or "oauth-personal",
        "id_token_email": email,
    }
    return normalized, email


def write_slot_token_atomic(slot_abs_dir, token_obj):
    """Atomically write antigravity-oauth-token with 0600 permissions."""
    os.makedirs(slot_abs_dir, exist_ok=True)
    target = os.path.join(slot_abs_dir, "antigravity-oauth-token")
    fd, tmp = tempfile.mkstemp(prefix=".oauth-tok-", dir=slot_abs_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(token_obj, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, target)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return target


def read_slot_token_file(slot_abs_dir):
    """Read raw antigravity-oauth-token JSON dict if present, else None."""
    target = os.path.join(slot_abs_dir, "antigravity-oauth-token")
    if not os.path.isfile(target):
        return None
    try:
        with open(target, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _derive_key(passphrase, salt):
    pw = str(passphrase or "").encode("utf-8")
    if len(pw) < 6:
        raise ValueError("加密口令至少需要 6 个字符")
    return hashlib.pbkdf2_hmac("sha256", pw, salt, _PBKDF2_ITERS, dklen=32)


def export_vault_encrypted(slots_data, slot_abs_dir_fn, passphrase, slot_id=None):
    """Encrypt one or all slots (metadata + installation_id + oauth token) with AES-256-GCM."""
    slots = slots_data.get("slots") or []
    if slot_id:
        slots = [s for s in slots if s.get("id") == slot_id]
        if not slots:
            raise ValueError("未找到指定槽位：%s" % slot_id)

    exported = []
    for s in slots:
        abs_dir = slot_abs_dir_fn(s.get("appDataDir"))
        tok = read_slot_token_file(abs_dir)
        iid = ""
        iid_path = os.path.join(abs_dir, "installation_id")
        if os.path.isfile(iid_path):
            try:
                iid = open(iid_path, "r", encoding="utf-8").read().strip()
            except OSError:
                iid = ""
        exported.append({
            "id": s.get("id"),
            "name": s.get("name"),
            "note": s.get("note") or "",
            "lockedCountry": s.get("lockedCountry") or "US",
            "region": s.get("region") or "direct",
            "disabled": bool(s.get("disabled")),
            "installationId": iid,
            "oauthToken": tok,
        })

    plaintext = json.dumps(
        {
            "format": _VAULT_FORMAT,
            "exportedAt": int(time.time()),
            "count": len(exported),
            "slots": exported,
        },
        ensure_ascii=False,
    ).encode("utf-8")

    salt = os.urandom(16)
    nonce = os.urandom(12)
    key = _derive_key(passphrase, salt)
    ct = AESGCM(key).encrypt(nonce, plaintext, _VAULT_FORMAT.encode("ascii"))

    return {
        "format": _VAULT_FORMAT,
        "kdf": "pbkdf2-sha256",
        "iterations": _PBKDF2_ITERS,
        "alg": "aes-256-gcm",
        "salt": base64.b64encode(salt).decode("ascii"),
        "nonce": base64.b64encode(nonce).decode("ascii"),
        "ciphertext": base64.b64encode(ct).decode("ascii"),
        "exportedAt": int(time.time()),
        "slotCount": len(exported),
    }


def decrypt_vault_encrypted(payload, passphrase):
    """Decrypt and validate an AES-256-GCM .agvault envelope."""
    if isinstance(payload, str):
        try:
            env = json.loads(payload)
        except Exception as exc:
            raise ValueError("加密包不是合法 JSON：%s" % str(exc)[:80])
    elif isinstance(payload, dict):
        env = payload
    else:
        raise ValueError("加密包格式无效")

    if env.get("format") != _VAULT_FORMAT or env.get("alg") != "aes-256-gcm":
        raise ValueError("不支持的加密包版本或算法")
    try:
        salt = base64.b64decode(env["salt"])
        nonce = base64.b64decode(env["nonce"])
        ct = base64.b64decode(env["ciphertext"])
        iters = int(env.get("iterations") or _PBKDF2_ITERS)
        if iters < 50_000 or iters > 1_000_000:
            raise ValueError("KDF 迭代次数异常")
    except Exception as exc:
        raise ValueError("加密包字段损坏：%s" % str(exc)[:80])

    pw = str(passphrase or "").encode("utf-8")
    if len(pw) < 6:
        raise ValueError("解密口令至少需要 6 个字符")
    key = hashlib.pbkdf2_hmac("sha256", pw, salt, iters, dklen=32)
    try:
        pt = AESGCM(key).decrypt(nonce, ct, _VAULT_FORMAT.encode("ascii"))
    except Exception:
        raise ValueError("解密失败：口令错误或加密包已被篡改")

    try:
        data = json.loads(pt.decode("utf-8"))
    except Exception:
        raise ValueError("解密后的载荷不是有效 JSON")
    if not isinstance(data, dict) or not isinstance(data.get("slots"), list):
        raise ValueError("加密包内缺少 slots 列表")
    return data
