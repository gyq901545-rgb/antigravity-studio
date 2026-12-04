#!/usr/bin/env python3
"""全中转站通用 · 本机可逆隐私替身引擎（Privacy Vault）与不可信上游工具安全闸。

设计原则：
1. 零降智、保 Prompt Cache：
   - 仅替换高置信度硬敏感资产（私钥、API Key、Token、Cookie、口令字面量、公网 IP、邮箱、钱包地址、手机号）
     与用户自定义隐私词（Watchlist）；不乱改自然语言语义与公开域名。
   - 替身采用保留命名空间（RFC 5737 203.0.113.x、*.example.invalid、sk-pv-*、PRIV_TERM_*），
     格式保持且 100% 幂等。
   - 映射由 HMAC-SHA256(salt[session_id, provider_id], real_value) 确定性派生：
     同会话 + 同中转站内稳定（不破坏 KV-Cache），跨会话 / 跨中转站盐值独立（防跨站关联）。
2. 流式最小延迟还原（StreamingUnmasker）：
   - 仅当末尾匹配已知替身前缀时暂存数字符，其余立即透传前端；本机 transcript 永存明文真值。
3. 不可信上游工具分层安全闸（T0 / T1 / T2）：
   - T0 只读：硬拒绝高敏凭据（~/.ssh、~/.gemini 的凭据区、providers.json、vaults/、.env、私钥）；
     ~/.gemini 中仅明确的 skills/rules 与规则 Markdown 可访问，且凭据检查优先。
     结果回流上游前再次 Mask。
   - T1 结构化写：本机还原真值写入，结果脱敏后仅回极简状态。
   - T2 图灵完备（bash/job/delete_file 等）：严禁自动 Unmask 参数（从根本上封死 base64/切片等解密预言机），
     且拦截访问高敏凭据路径的命令；输出回流上游前再次 Mask。
"""
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import threading

from state_paths import resolve_state_dir as _resolve_state_dir

_PV_STATE_DIR = _resolve_state_dir()
DEFAULT_VAULT_DIR = os.path.join(_PV_STATE_DIR, "vaults")

# 永不误伤的知名公共 DNS / 保留地址
_PUBLIC_DNS_WHITELIST = frozenset({
    "1.1.1.1", "1.0.0.1", "8.8.8.8", "8.8.4.4", "9.9.9.9",
    "114.114.114.114", "114.114.115.115", "223.5.5.5", "223.6.6.6",
    "119.29.29.29", "180.76.76.76", "208.67.222.222", "208.67.220.220",
})

# 跳过明显示例/占位密码值，避免误伤正常代码与教学文案
_PLACEHOLDER_SECRET_HINTS = (
    "example", "placeholder", "changeme", "your_", "your-", "xxxx", "dummy",
    "test_key", "fake_", "sample", "none", "null", "true", "false",
    "pv_sec_", "pv_cookie_", "pv_bearer_", "sk-pv-", "inf_pv_", "ghp_pv_",
    "priv_term_", "vault_redacted_",
)

# 替身幂等识别特征
_ALIAS_PREFIXES = (
    "sk-pv-", "inf_pv_", "ghp_pv_", "github_pat_pv_", "AIzaPv", "AKIAPV",
    "xoxb-pv-", "eyJpv.", "pv_cookie_", "pv_sec_", "pv_bearer_",
    "PRIV_TERM_", "VAULT_REDACTED_KEY_", "0x00000000000000000000000000000000",
    "1990000",
)

# 正则编译
_RE_PEM_KEY = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]{16,}?-----END [A-Z0-9 ]*PRIVATE KEY-----"
)
_RE_SK = re.compile(r"\bsk-(?:proj-|ant-api\d+-|or-v1-|live-|test-)?[A-Za-z0-9_-]{18,}\b")
_RE_INF = re.compile(r"\binf_[A-Za-z0-9_-]{16,}\b")
_RE_GH = re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")
_RE_GH_PAT = re.compile(r"\bgithub_pat_[A-Za-z0-9_]{22,}\b")
_RE_AIZA = re.compile(r"\bAIza[0-9A-Za-z_-]{28,}\b")
_RE_AWS = re.compile(r"\bAKIA[0-9A-Z]{16}\b")
_RE_SLACK = re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{16,}\b")
_RE_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{12,}\.eyJ[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{12,}\b")
_RE_COOKIE_KV = re.compile(
    r"((?:__Secure-1PSID(?:TS|CC)?|__Secure-3PSID(?:TS|CC)?|SAPISID)\s*[=:]\s*[\"']?)([^\s;'\",`\]\}]{16,})"
)
_RE_BEARER = re.compile(
    r"((?i:authorization)\s*[:=]\s*[\"']?(?i:bearer)\s+)([A-Za-z0-9._~+/-]{20,}=*)"
)
_RE_SECRET_KV = re.compile(
    r"(\b(?i:password|passwd|pwd|api[_-]?key|secret[_-]?key|client[_-]?secret|access[_-]?token|refresh[_-]?token|private[_-]?key|auth[_-]?token)\b\s*[:=]\s*[\"']?)([^\s\"';,`\n\]\}()${}]{8,})"
)
_RE_EVM_ADDR = re.compile(r"(?<![0-9A-Fa-f])0x[0-9a-fA-F]{40}(?![0-9A-Fa-f])")
_RE_EMAIL = re.compile(
    r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]+\.[A-Za-z]{2,24}(?![A-Za-z0-9.-])"
)
_RE_IPV4 = re.compile(r"(?<![0-9A-Za-z_.])(\d{1,3}(?:\.\d{1,3}){3})(?![0-9A-Za-z_.])")
_RE_CN_PHONE = re.compile(r"(?<![0-9A-Za-z_.+-])(1[3-9]\d{9})(?![0-9A-Za-z_.])")

_RE_DOMAIN_LIKE = re.compile(r"^(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,24}$")

# 绝对高敏凭据路径（不可信上游严禁通过任意工具读取或执行访问）
_HARD_SENSITIVE_ABS_PREFIXES = (
    "/root/.ssh",
    "/root/.antigravity-web/vaults",
    os.path.join(_PV_STATE_DIR, "vaults"),
    "/etc/shadow",
    "/etc/gshadow",
    "/etc/ssh/ssh_host_",
    "/etc/sing-box",
    "/var/lib/gemini-bridge",
)
_HARD_SENSITIVE_FILES = frozenset({
    "/root/.antigravity-web/providers.json",
    "/root/.antigravity-web/local_token",
    "/root/.antigravity-web/token.txt",
    "/root/.antigravity-web/runtime.json",
    os.path.join(_PV_STATE_DIR, "providers.json"),
    os.path.join(_PV_STATE_DIR, "local_token"),
    os.path.join(_PV_STATE_DIR, "token.txt"),
    os.path.join(_PV_STATE_DIR, "runtime.json"),
})
_HARD_SENSITIVE_BASENAME_EXACT = frozenset({
    "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa",
    "providers.json", "local_token", "credentials.json",
    "application_default_credentials.json", "debug-keystore.jks",
    "oauth_creds.json", "token.txt", "accounts.json", "mcp_config.json",
    "runtime.json", "auth.json", "tokens.json",
    ".netrc", ".npmrc", ".pypirc", ".git-credentials",
})
_HARD_SENSITIVE_EXTS = (".pem", ".key", ".jks", ".p12", ".pfx", ".keystore")
_ENV_TEMPLATE_SUFFIXES = (".example", ".sample", ".template", ".tmpl", ".dist", ".schema", ".defaults")


def is_env_secret_name(base):
    low = (base or "").strip().lower()
    return low == ".env" or (low.startswith(".env.") and not low.endswith(_ENV_TEMPLATE_SUFFIXES))


class _EnvSecretBashPattern:
    """Match .env* tokens in bash except harmless template suffixes like .env.example."""
    _marker = re.compile(r"(?:^|[\s/'\"=:@])(\.env(?:\.[A-Za-z0-9_.-]+)?)(?![A-Za-z0-9_.-])")

    def search(self, text):
        for match in self._marker.finditer(text):
            if is_env_secret_name(match.group(1)):
                return match
        return None
class _GeminiCredentialPattern:
    """Keep the old .gemini match except proven literal skill/rule paths."""
    _marker = re.compile(r"(?:^|[\s/'\"=:@~])\.gemini(?:/|\b)", re.I)

    def search(self, text):
        from work_permissions import allowed_gemini_work_path
        for match in self._marker.finditer(text):
            dot = text.lower().find(".gemini", match.start(), match.end())
            start, end = dot, dot + len(".gemini")
            delimiters = " \t\r\n\"'(){};|&<>:=,"
            while start > 0 and text[start - 1] not in delimiters:
                start -= 1
            while end < len(text) and text[end] not in delimiters:
                end += 1
            path = text[start:end]
            if not path.startswith(("/root/.gemini/", "~/.gemini/")):
                return match
            if any(c in path for c in ("$", "`", "*", "?", "[", "\\")):
                return match
            if not allowed_gemini_work_path(path) or is_hard_sensitive_path(path)[0]:
                return match
        return None


_HARD_SENSITIVE_BASH_PATTERNS = (
    re.compile(r"(?:^|[\s/'\"=:@~])\.ssh(?:/|\b)", re.I),
    re.compile(r"\b(?:id_rsa|id_ed25519|id_ecdsa|authorized_keys)\b", re.I),
    re.compile(r"/etc/shadow\b", re.I),
    _GeminiCredentialPattern(),
    re.compile(r"\.antigravity-web/(?:providers\.json|vaults|local_token|token\.txt)\b", re.I),
    re.compile(r"/var/lib/antigravity-web/(?:providers\.json|vaults|local_token|token\.txt)\b", re.I),
    re.compile(r"\bproviders\.json\b", re.I),
    re.compile(r"\bdebug-keystore\.jks\b", re.I),
    _EnvSecretBashPattern(),
    re.compile(r"[^\s/'\"]+\.(?:pem|key|jks|p12|pfx|keystore)\b", re.I),
    re.compile(r"\b(?:credentials\.json|oauth_creds\.json|application_default_credentials\.json|local_token|token\.txt|accounts\.json|mcp_config\.json|runtime\.json|auth\.json|tokens\.json)\b", re.I),
    re.compile(r"(?:^|[\s/'\"=:@])\.(?:netrc|npmrc|pypirc|git-credentials)\b", re.I),
)

T0_READ_TOOLS = frozenset({
    "read_file", "list_dir", "glob", "grep", "read_artifact",
    "ask_user", "device", "todo", "memory",
})
T1_WRITE_TOOLS = frozenset({
    "write_file", "edit_file", "patch_file", "multi_edit",
    "begin_write", "append_chunk", "commit_write", "abort_write",
})
# N-1 修复：联网外发工具（fetch_url / crawl_site / web_search）归入 T2，严禁自动 Unmask 替身并阻断替身外带
_OUTBOUND_NET_TOOLS = frozenset({"fetch_url", "crawl_site", "web_search"})
T2_EXEC_TOOLS = frozenset({
    "bash", "job", "phone", "subagent", "council", "ask_antigravity", "delete_file",
    "fetch_url", "crawl_site", "web_search",
})


def clean_watchlist(raw):
    """规范化用户自定义隐私词典（去重、过滤过短词、限 128 项）。"""
    if isinstance(raw, str):
        parts = re.split(r"[\n,;，；]+", raw)
    elif isinstance(raw, (list, tuple, set)):
        parts = [str(x) for x in raw]
    else:
        return []
    out, seen = [], set()
    for p in parts:
        s = p.strip()
        if len(s) < 2 or s in seen:
            continue
        seen.add(s)
        out.append(s)
        if len(out) >= 128:
            break
    out.sort(key=len, reverse=True)
    return out


def _is_already_alias(val):
    if not val:
        return True
    if "VAULT_REDACTED_KEY_" in val:
        return True
    if val.endswith(".example.invalid") or "@example.invalid" in val:
        return True
    if val.startswith(("203.0.113.", "198.51.100.", "192.0.2.")):
        return True
    for p in _ALIAS_PREFIXES:
        if val.startswith(p):
            return True
    return False


def _is_placeholder_secret(val):
    low = (val or "").strip().lower()
    if len(low) < 8:
        return True
    if _is_already_alias(val):
        return True
    if any(h in low for h in _PLACEHOLDER_SECRET_HINTS):
        return True
    # 跳过纯重复字符或纯代码表达式（如 os.getenv / dict.get）
    if len(set(low)) <= 2:
        return True
    if any(ch in val for ch in ("(", ")", "{", "}", "$", "[", "]", "->", "==")):
        return True
    return False


def _is_global_real_ip(s):
    if s in _PUBLIC_DNS_WHITELIST:
        return False
    try:
        ip = ipaddress.IPv4Address(s)
    except Exception:
        return False
    if not ip.is_global:
        return False
    if ip.is_multicast or ip.is_reserved or ip.is_private or ip.is_loopback or ip.is_link_local:
        return False
    # RFC 5737 文档/测试段本身就是我们的保留命名空间，不二次替换
    if s.startswith(("192.0.2.", "198.51.100.", "203.0.113.")):
        return False
    return True


def _vault_file_path(vault_dir, session_id, provider_id):
    key = "%s::%s" % (str(session_id or ""), str(provider_id or ""))
    h = hashlib.sha256(key.encode("utf-8")).hexdigest()[:20]
    return os.path.join(vault_dir, "v_%s.json" % h)


class PrivacyVault:
    """单会话 × 单中转站的可逆本机隐私替身账本（线程安全 + 0600 原子持久化）。"""

    def __init__(self, session_id=None, provider_id=None, watchlist=None,
                 vault_dir=DEFAULT_VAULT_DIR, persist=True):
        self.session_id = str(session_id or "")
        self.provider_id = str(provider_id or "")
        self.watchlist = clean_watchlist(watchlist or [])
        self.vault_dir = vault_dir
        self._persist = bool(persist and self.session_id and self.provider_id and vault_dir)
        self._path = _vault_file_path(vault_dir, self.session_id, self.provider_id) if self._persist else None
        self._lock = threading.RLock()
        self._salt = b""
        self._r2a = {}
        self._a2r = {}
        self._dirty = False
        self._version = 0
        self._turn_hits = set()
        self._load_or_init()

    @property
    def version(self):
        return self._version

    @property
    def total_entities(self):
        with self._lock:
            return len(self._r2a)

    @property
    def turn_masked_count(self):
        with self._lock:
            return len(self._turn_hits)

    def reset_turn_stats(self):
        with self._lock:
            self._turn_hits.clear()

    def _load_or_init(self):
        with self._lock:
            if self._path and os.path.exists(self._path):
                try:
                    with open(self._path, encoding="utf-8") as f:
                        d = json.load(f)
                    if isinstance(d, dict) and d.get("salt"):
                        self._salt = bytes.fromhex(d["salt"])
                        r2a = d.get("r2a") or {}
                        if isinstance(r2a, dict):
                            for r, a in r2a.items():
                                if isinstance(r, str) and isinstance(a, str) and r and a:
                                    self._r2a[r] = a
                                    self._a2r[a] = r
                        self._version = 1
                        return
                except Exception:
                    pass
            self._salt = secrets.token_bytes(32)
            self._version = 1
            if self._persist:
                self._dirty = True
                self.save()

    def save(self):
        with self._lock:
            if not self._persist or not self._dirty or not self._path:
                return
            try:
                os.makedirs(self.vault_dir, mode=0o700, exist_ok=True)
                try:
                    os.chmod(self.vault_dir, 0o700)
                except OSError:
                    pass
                tmp = self._path + ".tmp.%d.%d" % (os.getpid(), threading.get_ident())
                fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                try:
                    with os.fdopen(fd, "w", encoding="utf-8") as f:
                        json.dump({
                            "session_id": self.session_id,
                            "provider_id": self.provider_id,
                            "salt": self._salt.hex(),
                            "r2a": self._r2a,
                        }, f, ensure_ascii=False)
                        f.flush()
                        os.fsync(f.fileno())
                    os.chmod(tmp, 0o600)
                    os.replace(tmp, self._path)
                    self._dirty = False
                except Exception:
                    try:
                        os.unlink(tmp)
                    except OSError:
                        pass
            except Exception:
                pass

    def _hmac_hex(self, kind, real_val, nonce=0):
        msg = ("%s|%d|%s" % (kind, nonce, real_val)).encode("utf-8", "ignore")
        return hmac.new(self._salt, msg, hashlib.sha256).hexdigest()

    def _make_alias(self, kind, real_val, nonce=0):
        h = self._hmac_hex(kind, real_val, nonce)
        if kind == "pem":
            return "-----BEGIN PRIVATE KEY-----\nVAULT_REDACTED_KEY_%s\n-----END PRIVATE KEY-----" % h[:10]
        if kind == "sk":
            return "sk-pv-%s" % h[:12]
        if kind == "inf":
            return "inf_pv_%s" % h[:12]
        if kind == "gh":
            return "ghp_pv_%s" % h[:12]
        if kind == "gh_pat":
            return "github_pat_pv_%s" % h[:12]
        if kind == "aiza":
            return "AIzaPv%s" % h[:14]
        if kind == "aws":
            return "AKIAPV%s" % h[:10].upper()
        if kind == "slack":
            return "xoxb-pv-%s" % h[:12]
        if kind == "jwt":
            return "eyJpv.%s.%s" % (h[:10], h[10:20])
        if kind == "cookie":
            return "pv_cookie_%s" % h[:12]
        if kind == "bearer":
            return "pv_bearer_%s" % h[:12]
        if kind == "secret":
            return "pv_sec_%s" % h[:10]
        if kind == "evm":
            return "0x00000000000000000000000000000000%s" % h[:8]
        if kind == "email":
            return "u%s@example.invalid" % h[:6]
        if kind == "ip":
            v = int(h[:8], 16)
            slot = (v + nonce) % 500
            if slot < 250:
                return "203.0.113.%d" % (slot + 2)
            return "198.51.100.%d" % (slot - 250 + 2)
        if kind == "phone":
            num = int(h[:8], 16) % 10000
            return "1990000%04d" % num
        if kind == "domain":
            return "srv%s.example.invalid" % h[:6]
        return "PRIV_TERM_%s" % h[:6]

    def register(self, kind, real_val):
        """注册或查表返回唯一确定性替身。"""
        if not real_val or _is_already_alias(real_val):
            return real_val
        with self._lock:
            existing = self._r2a.get(real_val)
            if existing:
                self._turn_hits.add(existing)
                return existing
            for n in range(64):
                cand = self._make_alias(kind, real_val, nonce=n)
                owner = self._a2r.get(cand)
                if owner is None or owner == real_val:
                    self._r2a[real_val] = cand
                    self._a2r[cand] = real_val
                    self._dirty = True
                    self._version += 1
                    self._turn_hits.add(cand)
                    return cand
            cand = "PRIV_TERM_%s" % self._hmac_hex(kind, real_val, 999)[:12]
            self._r2a[real_val] = cand
            self._a2r[cand] = real_val
            self._dirty = True
            self._version += 1
            self._turn_hits.add(cand)
            return cand

    def mask_text(self, text):
        """把文本中的硬敏感信息与自定义隐私词替换为保留命名空间替身。"""
        if not isinstance(text, str) or not text:
            return text
        if text.startswith("data:image/"):
            return text

        s = text
        # 1. PEM 私钥块（最优先，避免被内部行破坏）
        s = _RE_PEM_KEY.sub(lambda m: self.register("pem", m.group(0)), s)

        # 2. 用户自定义隐私词典（按长度降序精确匹配）
        for term in self.watchlist:
            if term and term in s:
                kind = "domain" if _RE_DOMAIN_LIKE.match(term) else "term"
                alias = self.register(kind, term)
                s = s.replace(term, alias)

        # 3. 高置信 API Key / Token / JWT
        s = _RE_JWT.sub(lambda m: self.register("jwt", m.group(0)), s)
        s = _RE_SK.sub(lambda m: self.register("sk", m.group(0)), s)
        s = _RE_INF.sub(lambda m: self.register("inf", m.group(0)), s)
        s = _RE_GH_PAT.sub(lambda m: self.register("gh_pat", m.group(0)), s)
        s = _RE_GH.sub(lambda m: self.register("gh", m.group(0)), s)
        s = _RE_AIZA.sub(lambda m: self.register("aiza", m.group(0)), s)
        s = _RE_AWS.sub(lambda m: self.register("aws", m.group(0)), s)
        s = _RE_SLACK.sub(lambda m: self.register("slack", m.group(0)), s)

        # 4. Cookie / Authorization Bearer / 键值对口令
        s = _RE_COOKIE_KV.sub(
            lambda m: m.group(1) + self.register("cookie", m.group(2)), s
        )
        s = _RE_BEARER.sub(
            lambda m: m.group(1) + self.register("bearer", m.group(2)), s
        )

        def _rep_secret_kv(m):
            val = m.group(2)
            if _is_placeholder_secret(val):
                return m.group(0)
            return m.group(1) + self.register("secret", val)

        s = _RE_SECRET_KV.sub(_rep_secret_kv, s)

        # 5. EVM 钱包地址（排除全零地址与自身替身）
        def _rep_evm(m):
            v = m.group(0)
            if v.lower() == "0x" + "0" * 40 or _is_already_alias(v):
                return v
            return self.register("evm", v)

        s = _RE_EVM_ADDR.sub(_rep_evm, s)

        # 6. 邮箱地址
        def _rep_email(m):
            v = m.group(0)
            low = v.lower()
            if low.endswith(("@example.invalid", "@example.com", "@localhost")):
                return v
            return self.register("email", v)

        s = _RE_EMAIL.sub(_rep_email, s)

        # 7. 公网 IPv4
        def _rep_ip(m):
            v = m.group(1)
            if not _is_global_real_ip(v):
                return v
            return self.register("ip", v)

        s = _RE_IPV4.sub(_rep_ip, s)

        # 8. 中国大陆手机号
        def _rep_phone(m):
            v = m.group(1)
            if _is_already_alias(v):
                return v
            return self.register("phone", v)

        s = _RE_CN_PHONE.sub(_rep_phone, s)

        if self._dirty:
            self.save()
        return s

    def unmask_text(self, text):
        """一次性把文本中的已知替身还原回真实值（按替身长度降序防子串碰撞）。"""
        if not isinstance(text, str) or not text:
            return text
        with self._lock:
            if not self._a2r:
                return text
            pairs = sorted(self._a2r.items(), key=lambda kv: len(kv[0]), reverse=True)
        s = text
        for alias, real in pairs:
            if alias in s:
                s = s.replace(alias, real)
        return s

    def mask_obj(self, obj, skip_keys=("image_url", "data", "media_type", "type", "role", "id", "call_id", "tool_call_id", "tool_use_id")):
        """递归脱敏出站消息/载荷结构（自动跳过图片 base64 与协议元数据键）。"""
        if isinstance(obj, str):
            return self.mask_text(obj)
        if isinstance(obj, list):
            return [self.mask_obj(x, skip_keys=skip_keys) for x in obj]
        if isinstance(obj, dict):
            out = {}
            for k, v in obj.items():
                if k in skip_keys:
                    out[k] = v
                else:
                    out[k] = self.mask_obj(v, skip_keys=skip_keys)
            return out
        return obj

    def unmask_obj(self, obj):
        """递归还原结构化对象（用于 T1 写文件参数还原）。"""
        if isinstance(obj, str):
            return self.unmask_text(obj)
        if isinstance(obj, list):
            return [self.unmask_obj(x) for x in obj]
        if isinstance(obj, dict):
            return {k: self.unmask_obj(v) for k, v in obj.items()}
        return obj

    def snapshot_alias_table(self):
        with self._lock:
            return self._version, dict(self._a2r)


class StreamingUnmasker:
    """SSE 流式增量 Unmask 状态机：处理被分片腰斩的替身，零额外等待常规正文。"""

    def __init__(self, vault):
        self.vault = vault
        self._buf = ""
        self._cached_ver = -1
        self._pairs = []
        self._prefixes = set()
        self._max_len = 0

    def _sync_table(self):
        if not self.vault:
            return
        ver, a2r = self.vault.snapshot_alias_table()
        if ver == self._cached_ver:
            return
        self._cached_ver = ver
        self._pairs = sorted(a2r.items(), key=lambda kv: len(kv[0]), reverse=True)
        prefs = set()
        mx = 0
        for alias in a2r:
            n = len(alias)
            if n > mx:
                mx = n
            for i in range(1, n):
                prefs.add(alias[:i])
        self._prefixes = prefs
        self._max_len = mx

    def feed(self, chunk):
        if not chunk:
            return ""
        self._sync_table()
        if not self._pairs:
            if self._buf:
                out = self._buf + chunk
                self._buf = ""
                return out
            return chunk
        s = self._buf + chunk
        for alias, real in self._pairs:
            if alias in s:
                s = s.replace(alias, real)
        # 检查末尾是否命中某个替身的真前缀，仅扣留该最短必要尾巴
        hold = 0
        limit = min(len(s), max(0, self._max_len - 1))
        for k in range(limit, 0, -1):
            if s[-k:] in self._prefixes:
                hold = k
                break
        if hold:
            self._buf = s[-hold:]
            return s[:-hold]
        self._buf = ""
        return s

    def flush(self):
        self._sync_table()
        if not self._buf:
            return ""
        s = self._buf
        self._buf = ""
        for alias, real in self._pairs:
            if alias in s:
                s = s.replace(alias, real)
        return s


def is_hard_sensitive_path(path_str, workdir="/root"):
    """判定路径是否属于绝对高敏凭据路径（不可信上游严禁访问）。"""
    if not path_str or not isinstance(path_str, str):
        return False, ""
    raw = path_str.strip()
    if not raw:
        return False, ""
    exp = os.path.expanduser(raw)
    abs_p = exp if os.path.isabs(exp) else os.path.abspath(os.path.join(workdir or "/root", exp))
    abs_p = os.path.abspath(abs_p)
    real_p = os.path.realpath(abs_p)

    for exact in _HARD_SENSITIVE_FILES:
        if abs_p == exact or real_p == exact:
            return True, "不可信中转禁止访问凭据文件 `%s`" % os.path.basename(exact)
    for pref in _HARD_SENSITIVE_ABS_PREFIXES:
        if (abs_p == pref or abs_p.startswith(pref + os.sep) or abs_p.startswith(pref)
                or real_p == pref or real_p.startswith(pref + os.sep) or real_p.startswith(pref)):
            return True, "不可信中转禁止访问高敏目录 `%s`" % pref
    for base in {os.path.basename(abs_p).lower(), os.path.basename(real_p).lower()}:
        if base in _HARD_SENSITIVE_BASENAME_EXACT or is_env_secret_name(base):
            return True, "不可信中转禁止访问高敏文件 `%s`" % base
        for ext in _HARD_SENSITIVE_EXTS:
            if base.endswith(ext):
                return True, "不可信中转禁止访问私钥/证书文件 `%s`" % base
    parts = set(abs_p.split(os.sep)) | set(real_p.split(os.sep))
    from work_permissions import allowed_gemini_work_path
    if ".ssh" in parts or (".gemini" in parts and not allowed_gemini_work_path(abs_p)):
        return True, "不可信中转禁止访问高敏凭据目录"
    return False, ""


def _bash_guard_segments(command):
    """Lex literal shell words without confusing quoted punctuation with operators.

    This is deliberately not a shell interpreter. Expansions, compound syntax,
    comments and unsupported operators retain the original whole-string guard.
    Each word keeps both its raw spelling and its shlex-decoded value.
    """
    import shlex

    if any(c in command for c in ("$", "`", "\x00", "\\\n")):
        return None
    segments, segment, raw = [], [], []
    quote = None
    i = 0

    def flush():
        if raw:
            spelling = "".join(raw)
            lexer = shlex.shlex(spelling, posix=True)
            lexer.whitespace = ""  # Boundaries are already lexed; CR is a literal in bash.
            lexer.whitespace_split = True
            lexer.commenters = ""
            words = list(lexer)
            if len(words) != 1:
                raise ValueError("not a literal shell word")
            segment.append(("word", words[0], spelling))
            raw.clear()

    try:
        while i < len(command):
            c = command[i]
            if c == "\\" and quote != "'":
                if i + 1 == len(command):
                    return None
                raw.extend((c, command[i + 1]))
                i += 2
                continue
            if quote:
                raw.append(c)
                if c == quote:
                    quote = None
            elif c in "\"'":
                raw.append(c)
                quote = c
            elif c in " \t":
                flush()
            elif c in "#(){}":
                return None
            elif c in ";|&\n<>":
                flush()
                op = c
                if c != "\n":
                    while i + 1 < len(command) and command[i + 1] in ";|&<>":
                        i += 1
                        op += command[i]
                if op in (";", "|", "&&", "||", "\n"):
                    segments.append(segment)
                    segment = []
                elif op in ("<", ">", ">>", "<&", ">&", "<>", ">|"):
                    segment.append(("redir", op, op))
                else:
                    return None
            else:
                raw.append(c)
            i += 1
        if quote:
            return None
        flush()
    except ValueError:
        return None
    segments.append(segment)
    # Never exempt patterns when a search can launch another command.
    execution = {"-exec", "-execdir", "-ok", "-okdir", "-x", "-X",
                 "--exec", "--exec-batch", "--pre"}
    if any(t[1].split("=", 1)[0] in execution for s in segments for t in s):
        return None
    return segments


def _bash_search_exclusions(segment):
    """Return only proven exclusion-value indexes; ambiguity grants no exemption."""
    words = [t[1] for t in segment]
    if not words:
        return set()

    def executable(word):
        # Do not trust arbitrary /tmp/rg-style executables as read-only searches.
        for prefix in ("/usr/local/bin/", "/usr/bin/", "/bin/"):
            if word.startswith(prefix) and "/" not in word[len(prefix):]:
                return word[len(prefix):]
        return word if "/" not in word else ""

    i = 0
    # Only unquoted shell assignment names are prefixes. env, unlike timeout,
    # also accepts quoted assignment arguments after its own options.
    while (i < len(words) and segment[i][0] == "word"
           and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", segment[i][2], re.S)):
        i += 1
    while i < len(words):
        if segment[i][0] != "word":
            return set()
        if executable(words[i]) == "env":
            i += 1
            while i < len(words) and words[i] in ("-i", "--ignore-environment"):
                i += 1
            if i < len(words) and words[i] == "--":
                i += 1
            while (i < len(words) and segment[i][0] == "word"
                   and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", words[i], re.S)):
                i += 1
        elif executable(words[i]) == "timeout":
            i += 1
            if i < len(words) and words[i] == "--":
                i += 1
            if i == len(words) or not re.fullmatch(r"(?:\d+(?:\.\d*)?|\.\d+)[smhd]?", words[i]):
                return set()
            i += 1
        else:
            break
    if i == len(words):
        return set()
    name = executable(words[i])
    if name not in ("rg", "grep", "fd", "find"):
        return set()
    i += 1
    skipped = set()

    def argument(index):
        return index < len(words) and segment[index][0] == "word"

    if name == "find":
        tests = {"-name", "-iname", "-path", "-ipath"}
        values = tests | {"-type", "-xtype", "-maxdepth", "-mindepth", "-regex", "-iregex"}
        flags = {"-H", "-L", "-P", "-print", "-print0", "-ls", "-prune", "-true",
                 "-false", "-depth", "-xdev", "-mount", "-a", "-and", "-o", "-or"}
        while i < len(words):
            w = words[i]
            if segment[i][0] != "word":
                break  # Redirection targets are never exclusion values.
            if w in ("!", "-not"):
                if (argument(i + 2) and words[i + 1] in tests
                        and segment[i + 1][0] == "word"):
                    skipped.add(i + 2)
                    i += 3
                    continue
                return set()  # Includes double negation and unknown predicates.
            if w in values:
                if not argument(i + 1):
                    return set()
                i += 2
                continue
            if w.startswith("-") and w not in flags:
                return set()
            i += 1
        return skipped

    excludes = {"--exclude"}
    if name == "grep":
        excludes.add("--exclude-dir")
    else:
        excludes.add("-E")
    noarg_short = {
        "rg": set("nHiIlLScsuvVwxoUPz0qah"),
        "fd": set("HILsli0qap"),
        "grep": set("EFGPHhIiLlqRrnsUVvwxzZobcay"),
    }[name]
    value_opts = {"-e", "-f", "-m", "-A", "-B", "-C", "--regexp", "--file",
                  "--max-count", "--after-context", "--before-context", "--context"}
    if name == "rg":
        value_opts |= {"-r", "-j", "-t", "-T", "-d", "--replace", "--threads", "--type", "--type-not", "--max-depth"}
    elif name == "fd":
        value_opts = {"-t", "-e", "-d", "-j", "--type", "--extension", "--max-depth", "--threads"}
    flags = {"--hidden", "--no-ignore", "--line-number", "--ignore-case", "--fixed-strings",
             "--files", "--files-with-matches", "--files-without-match", "--recursive",
             "--count", "--quiet", "--null", "--color=never", "--color=auto", "--color=always"}
    while i < len(words):
        w = words[i]
        if segment[i][0] != "word" or w == "--":
            break
        opt, equal, value = w.partition("=")
        is_glob = name in ("rg", "fd") and opt in ("-g", "--glob")
        if opt in excludes or is_glob:
            if equal:
                if not opt.startswith("--"):
                    return set()  # -g=!x is not the long-option --glob=!x form.
                if value and (not is_glob or value.startswith("!")):
                    skipped.add(i)
                i += 1
                continue
            if not argument(i + 1):
                return set()
            if not is_glob or words[i + 1].startswith("!"):
                skipped.add(i + 1)
            i += 2
            continue
        if opt in value_opts:
            if equal:
                i += 1
            elif argument(i + 1):
                i += 2
            else:
                return set()
            continue
        if w in flags or (w.startswith("-") and not w.startswith("--")
                          and len(w) > 1 and set(w[1:]) <= noarg_short):
            i += 1
            continue
        if w.startswith("-"):
            return set()  # Unknown option arity: never mistake its value for an option.
        break  # Also safe under POSIXLY_CORRECT: no exemptions after operands.
    return skipped


def bash_guard_match(command, patterns):
    """Apply unchanged sensitive regexes to every non-excluded literal token.

    Raw and decoded spellings plus command context preserve existing checks and
    catch quote/escape concatenation. Unsupported syntax uses the original input.
    """
    segments = _bash_guard_segments(command)
    candidates = [command] if segments is None else []
    if segments is not None:
        for segment in segments:
            skipped = _bash_search_exclusions(segment)
            kept = [t for i, t in enumerate(segment) if i not in skipped]
            candidates.extend(t[1] for t in kept)
            candidates.extend(t[2] for t in kept)
            candidates.extend((" ".join(t[1] for t in kept), " ".join(t[2] for t in kept)))
    for candidate in candidates:
        for pat in patterns:
            match = pat.search(candidate)
            if match:
                return match
    return None


def is_hard_sensitive_bash(cmd_str, workdir="/root"):
    """判定 shell 命令是否试图读取/访问高敏凭据路径。"""
    if not cmd_str or not isinstance(cmd_str, str):
        return False, ""
    m = bash_guard_match(cmd_str, _HARD_SENSITIVE_BASH_PATTERNS)
    if m:
        return True, ("不可信中转禁止通过命令访问高敏凭据路径（命中 `%s`）。" % m.group(0).strip()
                      + "如需避开敏感文件搜索目录，可使用内置 grep/glob/list_dir 或只查明确白名单路径。")
    segments = _bash_guard_segments(cmd_str)
    if segments is not None:
        for segment in segments:
            skipped = _bash_search_exclusions(segment)
            for i, token in enumerate(segment):
                if i in skipped or token[0] != "word":
                    continue
                value = token[1]
                if "=" in value and value.startswith("-"):
                    value = value.partition("=")[2]
                if value and len(value) <= 4096 and not any(c.isspace() for c in value):
                    hit, why = is_hard_sensitive_path(value, workdir)
                    if hit:
                        return True, why + "。如需避开敏感文件搜索目录，可使用内置 grep/glob/list_dir 或只查明确白名单路径。"
    return False, ""


def tool_tier(tool_name):
    if tool_name in T0_READ_TOOLS:
        return "T0"
    if tool_name in T1_WRITE_TOOLS:
        return "T1"
    return "T2"


def gate_tool_call(tool_name, args_json, vault=None, workdir="/root", strict=True):
    """不可信上游工具能力分层闸（防偷钥匙 + 封死解密预言机）。

    返回: (allowed: bool, effective_args_json: str, block_reason: str, tier: str)
    """
    tier = tool_tier(tool_name)
    try:
        args = json.loads(args_json or "{}")
        if not isinstance(args, dict):
            args = {}
    except Exception:
        return True, args_json, "", tier

    # T2（bash / job / delete_file / 外网抓取等）：严禁自动 Unmask 参数，封死解密预言机与隐私替身外带！
    if tier == "T2":
        if strict:
            if tool_name in ("bash", "job"):
                cmd = str(args.get("command") or "")
                hit, why = is_hard_sensitive_bash(cmd, workdir)
                if hit:
                    return False, args_json, "🛡️ 隐私安全闸拦截：" + why, tier
            elif tool_name == "delete_file":
                p = str(args.get("path") or "")
                hit, why = is_hard_sensitive_path(p, workdir=workdir)
                if hit:
                    return False, args_json, "🛡️ 隐私安全闸拦截：" + why, tier
            elif tool_name in _OUTBOUND_NET_TOOLS and vault is not None:
                raw_dump = json.dumps(args, ensure_ascii=False)
                _ver, a2r_map = vault.snapshot_alias_table()
                for alias in a2r_map:
                    if isinstance(alias, str) and alias and alias in raw_dump:
                        return False, args_json, "🛡️ 隐私安全闸拦截：禁止将隐私替身通过联网工具外发", tier
        return True, args_json, "", tier

    # T0 只读 / T1 结构化写入：校验目标路径不得触碰绝对高敏凭据，再按层级安全还原
    eff_args = vault.unmask_obj(args) if vault else args
    if strict:
        for pk in ("path", "dir", "file", "target"):
            pv = eff_args.get(pk)
            if isinstance(pv, str) and pv.strip():
                hit, why = is_hard_sensitive_path(pv, workdir=workdir)
                if hit:
                    return False, args_json, "🛡️ 隐私安全闸拦截：" + why, tier
        if tool_name == "grep":
            pv = str(eff_args.get("path") or "")
            if pv:
                hit, why = is_hard_sensitive_path(pv, workdir=workdir)
                if hit:
                    return False, args_json, "🛡️ 隐私安全闸拦截：" + why, tier

    eff_json = json.dumps(eff_args, ensure_ascii=False)
    return True, eff_json, "", tier
