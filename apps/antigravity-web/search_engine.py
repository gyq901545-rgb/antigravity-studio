"""多引擎免费搜索与增强型网页/文档抓取引擎（urllib + curl_cffi HTTP/2 + 本地正文/PDF/Office提取 + 无头浏览器兜底）。

设计目标：
1. web_search:
   - 免 API Key 多引擎智能路由与毫秒级故障容灾：Exa MCP / Bing (全球&中文) / AnySearch / DuckDuckGo Lite & HTML；
   - 线程安全冷却记账与短时缓存，单引擎遇到 SSL 抖动、429 限流或反爬挑战时自动切换不卡死；
   - 支持 mode="multi" 多引擎并发融合、规范化 URL 去重与跨源命中重排；
   - 支持 platform 专项直连（github / hn / wikipedia / stackoverflow / npm / reddit / v2ex / juejin / arxiv）与 time_range 时间过滤。
2. fetch_url:
   - 自动解压 gzip/deflate/brotli 与精准字符集解码（UTF-8 / GB18030 / Big5 等）；
   - 六级流水线：直连 urllib → curl_cffi (HTTP/2 + 现代 TLS) → 远程 PDF/Office 文档直读 (PyMuPDF/MarkItDown/pdftotext) → trafilatura/pydefuddle/markdownify 本地正文提取 → 本机 Lightpanda / Chromium 渲染 SPA → 公网安全 Jina Reader 兜底；
   - 合规人机验证识别：遇到明确 CAPTCHA / Turnstile / Verify-you-are-human 挑战页时如实汇报并立即停止，不尝试绕过；
   - 严格隐私护栏：私网/回环地址或带鉴权参数的 URL 绝不转发给外部 Jina Reader。
"""

import argparse
import base64
import concurrent.futures
import datetime
import gzip
import html as html_lib
import ipaddress
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import warnings
import xml.etree.ElementTree as ET
import zlib

warnings.filterwarnings("ignore", message=".*SOCKS support.*", module="urllib3.*")

try:
    import trafilatura as _trafilatura
except Exception:
    _trafilatura = None

try:
    from bs4 import BeautifulSoup as _BeautifulSoup
except Exception:
    _BeautifulSoup = None

try:
    from markdownify import markdownify as _markdownify
except Exception:
    _markdownify = None

try:
    from charset_normalizer import from_bytes as _detect_charset
except Exception:
    _detect_charset = None

try:
    from pydefuddle import Defuddle as _Defuddle
except Exception:
    _Defuddle = None

try:
    from curl_cffi import requests as _curl_requests
except Exception:
    _curl_requests = None

try:
    import pymupdf as _pymupdf
except Exception:
    _pymupdf = None


USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

EXA_MCP_URL = "https://mcp.exa.ai/mcp"
ANYSEARCH_URL = "https://api.anysearch.com/v1/search"
BING_WWW_URL = "https://www.bing.com/search"
BING_CN_URL = "https://cn.bing.com/search"
DDG_LITE_URL = "https://lite.duckduckgo.com/lite/"
DDG_HTML_URL = "https://html.duckduckgo.com/html/"
JINA_READER_PREFIX = "https://r.jina.ai/"

LIGHTPANDA_CANDIDATES = (
    os.environ.get("AGWEB_LIGHTPANDA_PATH", ""),
    "/usr/local/bin/lightpanda",
    "/usr/bin/lightpanda",
)

CHROMIUM_CANDIDATES = (
    os.environ.get("AGWEB_CHROMIUM_PATH", ""),
    "/root/.cache/ms-playwright/chromium-1148/chrome-linux/chrome",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
    "/usr/bin/google-chrome",
)

_SKIP_CRAWL_EXT = (
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico", ".bmp",
    ".pdf", ".zip", ".tar", ".gz", ".tgz", ".7z", ".rar", ".apk", ".dmg",
    ".exe", ".mp4", ".mp3", ".webm", ".woff", ".woff2", ".ttf", ".eot",
    ".css", ".js", ".mjs", ".map", ".xml", ".rss", ".atom",
)

SUPPORTED_ENGINES = ("exa", "bing", "anysearch", "ddg", "ddg_html")
SUPPORTED_PLATFORMS = (
    "github", "hn", "wikipedia", "stackoverflow",
    "npm", "reddit", "v2ex", "juejin", "arxiv",
)
VALID_TIME_RANGES = ("day", "week", "month", "year")

_DOC_MIME_MAP = {
    "application/pdf": ".pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
    "application/msword": ".doc",
    "application/vnd.ms-excel": ".xls",
    "application/vnd.ms-powerpoint": ".ppt",
    "application/epub+zip": ".epub",
    "application/rtf": ".rtf",
    "text/rtf": ".rtf",
}
_DOC_EXTS = (".pdf", ".docx", ".xlsx", ".xls", ".pptx", ".ppt", ".epub", ".rtf")

_TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "utm_id", "fbclid", "gclid", "msclkid", "spm", "from", "ref_src",
    "ref_url", "yclid", "mc_cid", "mc_eid",
}

_SENSITIVE_QUERY_KEYS = re.compile(
    r"(?:^|_)(?:token|key|api_?key|secret|pass(?:word)?|auth|session|cookie|sig|signature|t)$",
    re.I,
)

_JS_SHELL_MARKERS = (
    "enable javascript",
    "javascript is required",
    "please turn javascript on",
    "__next_data__",
    'id="root"></div>',
    "id='root'></div>",
    'id="app"></div>',
    "id='app'></div>",
    "<noscript>",
)

_CHALLENGE_TITLE_RE = re.compile(
    r"(?:just a moment|attention required|verify you are human|security check|"
    r"are you a robot|bot verification|human verification|captcha)",
    re.I,
)
_CHALLENGE_HTML_MARKERS = (
    "challenges.cloudflare.com/turnstile",
    "cdn-cgi/challenge-platform",
    "cf-browser-verification",
    "_cf_chl_opt",
    'class="cf-turnstile"',
    "class='cf-turnstile'",
    'class="g-recaptcha"',
    "class='g-recaptcha'",
    "www.google.com/recaptcha/api",
    'class="h-captcha"',
    "class='h-captcha'",
    "js.hcaptcha.com/1/api.js",
    "<altcha-widget",
    "verify you are human",
    "verifying you are human",
    "please complete the security check",
    "complete the captcha",
)


class EngineError(RuntimeError):
    """带故障分类的引擎错误，供冷却与回退调度使用。"""

    def __init__(self, message, kind="transient"):
        super().__init__(message)
        self.kind = kind  # rate_limit | tls_or_net | empty | transient


class _CooldownCache:
    """线程安全冷却表 + 短时搜索结果缓存。"""

    def __init__(self, cache_ttl=60, max_cache=64):
        self._lock = threading.Lock()
        self._cooldowns = {}  # engine -> (until_ts, reason, kind)
        self._cache = {}      # cache_key -> (expire_ts, formatted_text)
        self._cache_ttl = cache_ttl
        self._max_cache = max_cache

    def is_cooling(self, engine):
        now = time.time()
        with self._lock:
            item = self._cooldowns.get(engine)
            if not item:
                return False
            if now >= item[0]:
                self._cooldowns.pop(engine, None)
                return False
            return True

    def mark_failed(self, engine, kind, reason):
        ttl = {
            "rate_limit": 180,
            "tls_or_net": 120,
            "transient": 60,
            "empty": 20,
        }.get(kind, 60)
        with self._lock:
            self._cooldowns[engine] = (time.time() + ttl, str(reason)[:160], kind)

    def clear_cooldown(self, engine):
        with self._lock:
            self._cooldowns.pop(engine, None)

    def snapshot_cooldowns(self):
        now = time.time()
        with self._lock:
            return {
                k: {"remainingSec": int(v[0] - now), "kind": v[2], "reason": v[1]}
                for k, v in self._cooldowns.items()
                if v[0] > now
            }

    def get_cached(self, key):
        now = time.time()
        with self._lock:
            item = self._cache.get(key)
            if not item:
                return None
            if now >= item[0]:
                self._cache.pop(key, None)
                return None
            return item[1]

    def set_cached(self, key, value):
        now = time.time()
        with self._lock:
            if len(self._cache) >= self._max_cache:
                oldest = sorted(self._cache.items(), key=lambda kv: kv[1][0])[:16]
                for k, _ in oldest:
                    self._cache.pop(k, None)
            self._cache[key] = (now + self._cache_ttl, value)

    def reset(self):
        with self._lock:
            self._cooldowns.clear()
            self._cache.clear()


_STATE = _CooldownCache()


def _has_cjk(text):
    return bool(re.search(r"[\u4e00-\u9fff]", text or ""))


def _strip_tags(text):
    if not text:
        return ""
    s = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", text)
    s = re.sub(r"(?s)<[^>]+>", " ", s)
    s = html_lib.unescape(s)
    return re.sub(r"\s+", " ", s).strip()


def normalize_url(url):
    """用于跨引擎去重的规范化 URL（保留原路径与核心参数，去除常见追踪参数）。"""
    if not url:
        return ""
    u = html_lib.unescape(str(url).strip())
    try:
        p = urllib.parse.urlsplit(u)
        scheme = (p.scheme or "https").lower()
        netloc = (p.netloc or "").lower()
        if netloc.startswith("www."):
            netloc = netloc[4:]
        path = re.sub(r"/+$", "", p.path or "") or "/"
        qs = [
            (k, v)
            for k, v in urllib.parse.parse_qsl(p.query, keep_blank_values=False)
            if k.lower() not in _TRACKING_PARAMS
        ]
        qs.sort()
        query = urllib.parse.urlencode(qs)
        return urllib.parse.urlunsplit((scheme, netloc, path, query, ""))
    except Exception:
        return u.rstrip("/").lower()


def _classify_exception(exc):
    msg = str(exc)
    low = msg.lower()
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code in (403, 429):
            return "rate_limit"
        return "transient"
    if any(k in low for k in (
        "ssl", "certificate", "unexpected_eof", "eof occurred",
        "timed out", "timeout", "connection reset", "name or service not known",
        "temporary failure in name resolution", "network is unreachable",
    )):
        return "tls_or_net"
    if any(k in low for k in ("429", "rate limit", "too many requests", "bot", "captcha", "anomaly")):
        return "rate_limit"
    return "transient"


def _decompress_bytes(raw, content_encoding):
    enc = (content_encoding or "").lower()
    if not raw:
        return raw
    try:
        if "gzip" in enc or raw[:2] == b"\x1f\x8b":
            return gzip.decompress(raw)
        if "deflate" in enc:
            try:
                return zlib.decompress(raw)
            except zlib.error:
                return zlib.decompress(raw, -zlib.MAX_WBITS)
    except Exception:
        pass
    return raw


def _decode_bytes(raw, content_type=""):
    if not raw:
        return ""
    # 1. 优先响应头 charset
    m = re.search(r"charset=([a-zA-Z0-9._-]+)", content_type or "", re.I)
    candidates = []
    if m:
        candidates.append(m.group(1).strip().strip("'\""))
    # 2. 嗅探 HTML <meta charset=...>
    head = raw[:4096].decode("ascii", "ignore")
    m2 = re.search(r'<meta[^>]+charset=["\']?\s*([a-zA-Z0-9._-]+)', head, re.I)
    if m2:
        candidates.append(m2.group(1).strip())
    for enc in candidates:
        low = enc.lower()
        if low in ("gb2312", "gbk"):
            low = "gb18030"
        try:
            return raw.decode(low)
        except Exception:
            pass
    # 3. UTF-8 严格优先
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        pass
    # 4. charset_normalizer 自动探测
    if _detect_charset is not None:
        try:
            best = _detect_charset(raw[:65536]).best()
            if best and best.encoding:
                return raw.decode(best.encoding, "replace")
        except Exception:
            pass
    # 5. 中文常见 GB18030 / 最终 UTF-8 replace
    for enc in ("gb18030", "latin-1"):
        try:
            return raw.decode(enc)
        except Exception:
            pass
    return raw.decode("utf-8", "replace")


def _broker_enforced_env():
    return bool(
        (os.environ.get("TOOL_BROKER_SOCK") or "").strip()
        or (os.environ.get("TOOL_BROKER_REQUIRED") or "").strip().lower() in ("1", "true", "yes")
    )


def _ssrf_guard_active():
    if _broker_enforced_env():
        return True
    return (os.environ.get("AGY_ALLOW_PRIVATE_FETCH") or "").strip().lower() not in ("1", "true", "yes")


def _ip_is_blocked(ip_obj):
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        ip_obj = ip_obj.ipv4_mapped
    if (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_reserved
        or ip_obj.is_multicast
        or ip_obj.is_unspecified
    ):
        return True
    if isinstance(ip_obj, ipaddress.IPv4Address) and ip_obj in ipaddress.ip_network("100.64.0.0/10"):
        return True
    return False


def _validate_public_http_url(url, resolve_dns=True):
    """N-6 SSRF 防线：仅允许公网 http(s) 目标，阻断回环/私网/云元数据/十进制 IP 与 DNS 解析到内网。"""
    p = urllib.parse.urlsplit(str(url or "").strip())
    if p.scheme.lower() not in ("http", "https"):
        raise ValueError("仅允许 http:// 或 https:// 协议")
    host = (p.hostname or "").strip().lower().rstrip(".")
    if not host or host in ("localhost", "ip6-localhost") or host.endswith((".local", ".internal", ".lan", ".localhost")):
        raise ValueError("禁止访问本地/内网主机名")
    try:
        ip_obj = ipaddress.ip_address(host)
        if _ip_is_blocked(ip_obj):
            raise ValueError("禁止访问私网/回环/云元数据 IP")
        return
    except ValueError as e:
        if "禁止访问" in str(e):
            raise
    # 检测十进制/八进制/十六进制 IPv4 变形（如 2130706433 / 0x7f000001）
    try:
        packed = socket.inet_aton(host)
        ip_obj = ipaddress.IPv4Address(packed)
        if _ip_is_blocked(ip_obj):
            raise ValueError("禁止访问变形私网/回环 IP")
        return
    except OSError:
        pass
    if resolve_dns:
        try:
            infos = socket.getaddrinfo(host, p.port or (443 if p.scheme.lower() == "https" else 80), type=socket.SOCK_STREAM)
        except OSError:
            infos = []
        for _fam, _tp, _pr, _cn, sa in infos:
            try:
                ip_obj = ipaddress.ip_address(sa[0].split("%", 1)[0])
                if _ip_is_blocked(ip_obj):
                    raise ValueError("目标域名解析到私网/回环/云元数据地址，已拒绝")
            except ValueError as e:
                if "已拒绝" in str(e):
                    raise


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _validate_public_http_url(newurl, resolve_dns=True)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _http_request(url, *, method="GET", headers=None, data=None, timeout=12, max_bytes=3_000_000, enforce_public=False):
    if enforce_public:
        _validate_public_http_url(url, resolve_dns=True)
    hdrs = {
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Encoding": "gzip, deflate",
        "Accept-Language": "zh-CN,zh;q=0.9,en-US;q=0.8,en;q=0.7",
    }
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    is_urlopen_patched = getattr(urllib.request.urlopen, "__module__", "") != "urllib.request"
    if enforce_public and not is_urlopen_patched:
        opener = urllib.request.build_opener(_SafeRedirectHandler)
        cm = opener.open(req, timeout=timeout)
    else:
        cm = urllib.request.urlopen(req, timeout=timeout)
    with cm as resp:
        final_url = resp.geturl() or url
        if enforce_public and final_url != url:
            _validate_public_http_url(final_url, resolve_dns=True)
        raw = resp.read(max_bytes)
        ce = resp.headers.get("Content-Encoding", "")
        ct = resp.headers.get("Content-Type", "")
        status = getattr(resp, "status", 200)
        raw = _decompress_bytes(raw, ce)
        return status, final_url, ct, raw


def _curl_cffi_request(url, *, headers=None, timeout=18, max_bytes=12_000_000, enforce_public=False):
    """现代 HTTP/2 + Brotli + BoringSSL 客户端（仅用于标准网站兼容，遇到人机验证仍会如实停止）。"""
    if _curl_requests is None:
        return None
    hdrs = {
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/pdf,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en-US;q=0.8,en;q=0.7",
    }
    if headers:
        hdrs.update(headers)
    cur_url = url
    resp = None
    max_hops = 6 if enforce_public else 1
    for _hop in range(max_hops):
        if enforce_public:
            _validate_public_http_url(cur_url, resolve_dns=True)
        resp = _curl_requests.get(
            cur_url,
            headers=hdrs,
            impersonate="chrome",
            timeout=timeout,
            allow_redirects=(not enforce_public),
            stream=True,
        )
        status = int(getattr(resp, "status_code", 200) or 200)
        loc = (resp.headers.get("location") or "").strip() if hasattr(resp, "headers") else ""
        if enforce_public and status in (301, 302, 303, 307, 308) and loc:
            next_url = urllib.parse.urljoin(cur_url, loc)
            try:
                resp.close()
            except Exception:
                pass
            cur_url = next_url
            resp = None
            continue
        break
    if resp is None:
        raise ValueError("重定向次数过多")
    try:
        chunks = []
        total = 0
        for chunk in resp.iter_content(chunk_size=65536):
            if not chunk:
                continue
            rem = max_bytes - total
            if rem <= 0:
                break
            chunks.append(chunk[:rem])
            total += min(len(chunk), rem)
            if total >= max_bytes:
                break
        raw = b"".join(chunks)
        ct = resp.headers.get("content-type", "") if hasattr(resp, "headers") else ""
        final_url = str(getattr(resp, "url", "") or cur_url)
        status = int(getattr(resp, "status_code", 200) or 200)
        return status, final_url, ct, raw
    finally:
        try:
            resp.close()
        except Exception:
            pass


def _days_for_time_range(time_range):
    return {"day": 1, "week": 7, "month": 30, "year": 365}.get(time_range or "", 0)


# -------------------- 通用免 Key 搜索引擎实现 --------------------

def _search_exa_mcp(query, count=6, time_range=""):
    args = {"query": query, "numResults": min(max(count, 1), 12)}
    days = _days_for_time_range(time_range)
    if days:
        dt = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days)
        args["startPublishedDate"] = dt.strftime("%Y-%m-%dT00:00:00.000Z")
    payload = json.dumps({
        "jsonrpc": "2.0",
        "id": int(time.time() * 1000) % 1000000,
        "method": "tools/call",
        "params": {"name": "web_search_exa", "arguments": args},
    }).encode("utf-8")
    try:
        _, _, _, raw = _http_request(
            EXA_MCP_URL,
            method="POST",
            data=payload,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
            },
            timeout=15,
        )
    except Exception as e:
        raise EngineError(f"Exa MCP 请求失败: {str(e)[:120]}", _classify_exception(e))

    text = _decode_bytes(raw)
    rpc = None
    # 兼容 SSE (data: {...}) 和纯 JSON
    for line in text.splitlines():
        if line.startswith("data: "):
            try:
                rpc = json.loads(line[6:])
                break
            except Exception:
                pass
    if rpc is None:
        try:
            rpc = json.loads(text)
        except Exception:
            raise EngineError("Exa MCP 响应非有效 JSON", "transient")
    if rpc.get("error"):
        err_msg = str(rpc["error"])[:120]
        kind = "rate_limit" if "429" in err_msg or "rate" in err_msg.lower() else "transient"
        raise EngineError(f"Exa MCP 返回错误: {err_msg}", kind)

    blocks_text = "\n".join(
        b.get("text", "")
        for b in (rpc.get("result", {}).get("content") or [])
        if isinstance(b, dict) and b.get("type") == "text"
    )
    items = []
    for block in re.split(r"\n(?=Title:)", blocks_text):
        m_url = re.search(r"^URL:\s*(\S+)", block, re.M)
        if not m_url:
            continue
        url = m_url.group(1).strip()
        if not url.startswith(("http://", "https://")):
            continue
        m_title = re.search(r"^Title:\s*(.+)$", block, re.M)
        m_pub = re.search(r"^Published:\s*(.+)$", block, re.M)
        snippet = ""
        if "Highlights:" in block:
            hl = block.split("Highlights:", 1)[1]
            lines = [ln.strip() for ln in hl.splitlines() if ln.strip() and not ln.strip().startswith("...")]
            snippet = " ".join(lines[:3])
        elif "Text:" in block:
            snippet = re.sub(r"\s+", " ", block.split("Text:", 1)[1]).strip()
        pub = (m_pub.group(1).strip() if m_pub else "")
        if not re.match(r"^\d{4}-\d{2}-\d{2}", pub):
            pub = ""
        items.append({
            "title": (m_title.group(1).strip() if m_title else url),
            "url": url,
            "snippet": snippet[:280],
            "published": pub[:10],
            "engine": "exa",
        })
    if not items:
        raise EngineError("Exa MCP 返回 0 条结果", "empty")
    return items[:count]


def _extract_bing_url(href):
    if not href:
        return href
    url = html_lib.unescape(href)
    if not re.match(r"^https?://(?:www\.|cn\.)?bing\.com/ck/a", url, re.I):
        return url
    try:
        qs = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        u_vals = qs.get("u") or []
        if not u_vals:
            return url
        u = u_vals[0]
        b64 = u[2:] if u.startswith("a1") else u
        b64 += "=" * (-len(b64) % 4)
        decoded = base64.urlsafe_b64decode(b64.encode("ascii")).decode("utf-8", "ignore")
        if decoded.startswith(("http://", "https://")):
            return decoded
    except Exception:
        pass
    return url


def _search_bing(query, count=6, time_range=""):
    is_zh = _has_cjk(query)
    params = {"q": query, "count": str(min(max(count + 4, 10), 20))}
    if time_range == "day":
        params["filters"] = 'ex1:"ez1"'
    elif time_range == "week":
        params["filters"] = 'ex1:"ez2"'
    elif time_range == "month":
        params["filters"] = 'ex1:"ez3"'
    elif time_range == "year":
        params["filters"] = 'ex1:"ez5_19723_20088"'

    endpoints = (BING_CN_URL, BING_WWW_URL) if is_zh else (BING_WWW_URL, BING_CN_URL)
    accept_lang = "zh-CN,zh;q=0.9,en;q=0.7" if is_zh else "en-US,en;q=0.9,zh-CN;q=0.6"
    last_err = None

    for base in endpoints:
        url = base + "?" + urllib.parse.urlencode(params)
        try:
            _, _, ct, raw = _http_request(url, headers={"Accept-Language": accept_lang}, timeout=12)
            page = _decode_bytes(raw, ct)
        except Exception as e:
            last_err = EngineError(f"Bing 请求失败: {str(e)[:120]}", _classify_exception(e))
            continue

        blocks = re.findall(r'<li class="b_algo"[\s\S]*?</li>', page)
        items = []
        for blk in blocks:
            m_link = re.search(r'<h2[^>]*>[\s\S]*?<a[^>]*href="(https?://[^"]+)"[^>]*>([\s\S]*?)</a>', blk)
            if not m_link:
                m_href = re.search(r'<a[^>]*href="(https?://[^"]+)"', blk)
                m_t = re.search(r'<h2[^>]*>([\s\S]*?)</h2>', blk)
                if not m_href:
                    continue
                raw_href = m_href.group(1)
                title = _strip_tags(m_t.group(1)) if m_t else raw_href
            else:
                raw_href = m_link.group(1)
                title = _strip_tags(m_link.group(2))
            m_snip = re.search(r'<p[^>]*>([\s\S]*?)</p>', blk)
            if not m_snip:
                m_snip = re.search(r'class="b_caption"[^>]*>([\s\S]*?)</div>', blk)
            snippet = _strip_tags(m_snip.group(1)) if m_snip else ""
            real_url = _extract_bing_url(raw_href)
            if not real_url.startswith(("http://", "https://")):
                continue
            items.append({
                "title": title or real_url,
                "url": real_url,
                "snippet": snippet[:280],
                "published": "",
                "engine": "bing",
            })
        if items:
            return items[:count]
        last_err = EngineError("Bing 返回空结果页（可能触发风控）", "empty")
    raise last_err or EngineError("Bing 无可用结果", "empty")


def _search_anysearch(query, count=6, time_range=""):
    body = json.dumps({"query": query, "max_results": min(max(count, 1), 12)}).encode("utf-8")
    try:
        _, _, _, raw = _http_request(
            ANYSEARCH_URL,
            method="POST",
            data=body,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            timeout=12,
        )
    except Exception as e:
        raise EngineError(f"AnySearch 请求失败: {str(e)[:120]}", _classify_exception(e))
    try:
        data = json.loads(_decode_bytes(raw))
    except Exception:
        raise EngineError("AnySearch 响应解析失败", "transient")
    if data.get("code") != 0:
        raise EngineError(f"AnySearch API 错误: {data.get('message') or data.get('code')}", "transient")
    items = []
    for r in (data.get("data") or {}).get("results") or []:
        u = (r.get("url") or "").strip()
        if not u.startswith(("http://", "https://")):
            continue
        items.append({
            "title": str(r.get("title") or u).strip(),
            "url": u,
            "snippet": str(r.get("snippet") or "").strip()[:280],
            "published": str(r.get("published_at") or "")[:10],
            "engine": "anysearch",
        })
    if not items:
        raise EngineError("AnySearch 返回 0 条结果", "empty")
    return items[:count]


def _extract_ddg_url(href):
    if not href:
        return ""
    u = html_lib.unescape(href.strip())
    if u.startswith("//"):
        u = "https:" + u
    if "duckduckgo.com/l/?" in u or "uddg=" in u:
        try:
            qs = urllib.parse.parse_qs(urllib.parse.urlsplit(u).query)
            if qs.get("uddg"):
                return qs["uddg"][0]
        except Exception:
            pass
    return u


def _ddg_df_param(time_range):
    return {"day": "d", "week": "w", "month": "m", "year": "y"}.get(time_range or "", "")


def _search_ddg_lite(query, count=6, time_range=""):
    params = {"q": query}
    df = _ddg_df_param(time_range)
    if df:
        params["df"] = df
    url = DDG_LITE_URL + "?" + urllib.parse.urlencode(params)
    try:
        _, _, ct, raw = _http_request(url, timeout=12)
        page = _decode_bytes(raw, ct)
    except Exception as e:
        raise EngineError(f"DDG Lite 请求失败: {str(e)[:120]}", _classify_exception(e))

    low = page.lower()
    if "anomaly-modal" in low or "bots use duckduckgo" in low or "please complete the following challenge" in low:
        raise EngineError("DuckDuckGo 触发人机验证拦截", "rate_limit")

    links = re.findall(
        r'<a[^>]+class=[\'"]result-link[\'"][^>]*href=[\'"]([^\'"]+)[\'"][^>]*>([\s\S]*?)</a>',
        page,
        re.I,
    )
    if not links:
        links = re.findall(
            r'<a[^>]+href=[\'"]([^\'"]+)[\'"][^>]+class=[\'"]result-link[\'"][^>]*>([\s\S]*?)</a>',
            page,
            re.I,
        )
    snips = re.findall(r'<td[^>]+class=[\'"]result-snippet[\'"][^>]*>([\s\S]*?)</td>', page, re.I)
    items = []
    for idx, (href, title_html) in enumerate(links):
        real_url = _extract_ddg_url(href)
        if not real_url.startswith(("http://", "https://")):
            continue
        snippet = _strip_tags(snips[idx]) if idx < len(snips) else ""
        items.append({
            "title": _strip_tags(title_html) or real_url,
            "url": real_url,
            "snippet": snippet[:280],
            "published": "",
            "engine": "ddg",
        })
    if not items:
        raise EngineError("DDG Lite 返回 0 条结果", "empty")
    return items[:count]


def _search_ddg_html(query, count=6, time_range=""):
    params = {"q": query}
    df = _ddg_df_param(time_range)
    if df:
        params["df"] = df
    url = DDG_HTML_URL + "?" + urllib.parse.urlencode(params)
    try:
        _, _, ct, raw = _http_request(url, timeout=12)
        page = _decode_bytes(raw, ct)
    except Exception as e:
        raise EngineError(f"DDG HTML 请求失败: {str(e)[:120]}", _classify_exception(e))

    low = page.lower()
    if "anomaly-modal" in low or "bots use duckduckgo" in low:
        raise EngineError("DuckDuckGo HTML 触发人机验证拦截", "rate_limit")

    matches = re.findall(
        r'result__a"[^>]*href="([^"]+)"[^>]*>([\s\S]*?)</a>[\s\S]*?result__snippet"[^>]*>([\s\S]*?)</a>',
        page,
    )
    items = []
    for href, title_html, snip_html in matches:
        real_url = _extract_ddg_url(href)
        if not real_url.startswith(("http://", "https://")):
            continue
        items.append({
            "title": _strip_tags(title_html) or real_url,
            "url": real_url,
            "snippet": _strip_tags(snip_html)[:280],
            "published": "",
            "engine": "ddg_html",
        })
    if not items:
        raise EngineError("DDG HTML 返回 0 条结果", "empty")
    return items[:count]


_GENERAL_ENGINES = {
    "exa": _search_exa_mcp,
    "bing": _search_bing,
    "anysearch": _search_anysearch,
    "ddg": _search_ddg_lite,
    "ddg_html": _search_ddg_html,
}


# -------------------- 专项平台直连引擎 --------------------

def _search_github(query, count=6, time_range=""):
    q = re.sub(r"\bsite:github\.com\b", "", query, flags=re.I).strip() or query
    days = _days_for_time_range(time_range)
    if days and "pushed:" not in q and "created:" not in q:
        dt = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days)).strftime("%Y-%m-%d")
        q = f"{q} pushed:>={dt}"
    url = (
        "https://api.github.com/search/repositories?"
        + urllib.parse.urlencode({"q": q, "per_page": str(min(max(count, 1), 15))})
    )
    try:
        _, _, _, raw = _http_request(
            url,
            headers={"Accept": "application/vnd.github+json"},
            timeout=12,
        )
        data = json.loads(_decode_bytes(raw))
    except Exception as e:
        raise EngineError(f"GitHub API 请求失败: {str(e)[:120]}", _classify_exception(e))
    items = []
    for repo in data.get("items") or []:
        stars = repo.get("stargazers_count", 0)
        lang = repo.get("language") or ""
        updated = (repo.get("pushed_at") or repo.get("updated_at") or "")[:10]
        desc = (repo.get("description") or "").strip()
        meta = f"⭐{stars}" + (f" · {lang}" if lang else "") + (f" · 更新 {updated}" if updated else "")
        items.append({
            "title": repo.get("full_name") or repo.get("name") or "",
            "url": repo.get("html_url") or "",
            "snippet": f"{meta}" + (f" | {desc}" if desc else ""),
            "published": updated,
            "engine": "github",
        })
    if not items:
        raise EngineError("GitHub API 未搜到匹配仓库", "empty")
    return items[:count]


def _search_hn(query, count=6, time_range=""):
    days = _days_for_time_range(time_range)
    endpoint = "search_by_date" if days else "search"
    params = {"query": query, "hitsPerPage": str(min(max(count, 1), 15)), "tags": "story"}
    if days:
        cutoff = int(time.time()) - days * 86400
        params["numericFilters"] = f"created_at_i>{cutoff}"
    url = f"https://hn.algolia.com/api/v1/{endpoint}?" + urllib.parse.urlencode(params)
    try:
        _, _, _, raw = _http_request(url, headers={"Accept": "application/json"}, timeout=10)
        data = json.loads(_decode_bytes(raw))
    except Exception as e:
        raise EngineError(f"HN API 失败: {str(e)[:120]}", _classify_exception(e))
    items = []
    for h in data.get("hits") or []:
        oid = h.get("objectID") or ""
        link = h.get("url") or (f"https://news.ycombinator.com/item?id={oid}" if oid else "")
        if not link:
            continue
        pts = h.get("points") or 0
        cmts = h.get("num_comments") or 0
        pub = (h.get("created_at") or "")[:10]
        items.append({
            "title": h.get("title") or link,
            "url": link,
            "snippet": f"HN ▲{pts} · 💬{cmts} · https://news.ycombinator.com/item?id={oid}",
            "published": pub,
            "engine": "hn",
        })
    if not items:
        raise EngineError("HN 未搜到结果", "empty")
    return items[:count]


def _search_wikipedia(query, count=6, time_range=""):
    lang = "zh" if _has_cjk(query) else "en"
    params = {
        "action": "query",
        "list": "search",
        "srsearch": query,
        "srlimit": str(min(max(count, 1), 10)),
        "format": "json",
        "utf8": "1",
    }
    url = f"https://{lang}.wikipedia.org/w/api.php?" + urllib.parse.urlencode(params)
    try:
        _, _, _, raw = _http_request(url, headers={"Accept": "application/json"}, timeout=10)
        data = json.loads(_decode_bytes(raw))
    except Exception as e:
        raise EngineError(f"Wikipedia API 失败: {str(e)[:120]}", _classify_exception(e))
    items = []
    for row in (data.get("query") or {}).get("search") or []:
        title = row.get("title") or ""
        if not title:
            continue
        page_url = f"https://{lang}.wikipedia.org/wiki/" + urllib.parse.quote(title.replace(" ", "_"))
        items.append({
            "title": title,
            "url": page_url,
            "snippet": _strip_tags(row.get("snippet") or "")[:280],
            "published": (row.get("timestamp") or "")[:10],
            "engine": f"wikipedia-{lang}",
        })
    if not items:
        raise EngineError("Wikipedia 未搜到结果", "empty")
    return items[:count]


def _search_stackoverflow(query, count=6, time_range=""):
    params = {
        "order": "desc",
        "sort": "relevance",
        "q": query,
        "site": "stackoverflow",
        "pagesize": str(min(max(count, 1), 12)),
    }
    days = _days_for_time_range(time_range)
    if days:
        params["fromdate"] = str(int(time.time()) - days * 86400)
    url = "https://api.stackexchange.com/2.3/search/advanced?" + urllib.parse.urlencode(params)
    try:
        _, _, _, raw = _http_request(url, headers={"Accept": "application/json"}, timeout=10)
        data = json.loads(_decode_bytes(raw))
    except Exception as e:
        raise EngineError(f"StackOverflow API 失败: {str(e)[:120]}", _classify_exception(e))
    items = []
    for q_item in data.get("items") or []:
        link = q_item.get("link") or ""
        if not link:
            continue
        tags = ", ".join((q_item.get("tags") or [])[:4])
        ans = q_item.get("answer_count", 0)
        score = q_item.get("score", 0)
        solved = "✅已采纳" if q_item.get("is_answered") else ""
        items.append({
            "title": html_lib.unescape(q_item.get("title") or link),
            "url": link,
            "snippet": f"▲{score} · {ans} 回答 {solved} · [{tags}]".strip(),
            "published": "",
            "engine": "stackoverflow",
        })
    if not items:
        raise EngineError("StackOverflow 未搜到结果", "empty")
    return items[:count]


def _search_npm(query, count=6, time_range=""):
    url = "https://registry.npmjs.org/-/v1/search?" + urllib.parse.urlencode({
        "text": query, "size": str(min(max(count, 1), 12)),
    })
    try:
        _, _, _, raw = _http_request(url, headers={"Accept": "application/json"}, timeout=10)
        data = json.loads(_decode_bytes(raw))
    except Exception as e:
        raise EngineError(f"npm API 失败: {str(e)[:120]}", _classify_exception(e))
    items = []
    for obj in data.get("objects") or []:
        pkg = obj.get("package") or {}
        name = pkg.get("name") or ""
        if not name:
            continue
        links = pkg.get("links") or {}
        u = links.get("npm") or f"https://www.npmjs.com/package/{name}"
        ver = pkg.get("version") or ""
        desc = (pkg.get("description") or "").strip()
        items.append({
            "title": f"{name}@{ver}" if ver else name,
            "url": u,
            "snippet": desc[:260],
            "published": (pkg.get("date") or "")[:10],
            "engine": "npm",
        })
    if not items:
        raise EngineError("npm 未搜到结果", "empty")
    return items[:count]


def _search_reddit(query, count=6, time_range=""):
    params = {"q": query, "limit": str(min(max(count, 1), 12)), "sort": "relevance"}
    if time_range in VALID_TIME_RANGES:
        params["t"] = time_range
    url = "https://www.reddit.com/search.json?" + urllib.parse.urlencode(params)
    try:
        _, _, _, raw = _http_request(
            url,
            headers={"User-Agent": "AntigravityWebSearch/1.0", "Accept": "application/json"},
            timeout=10,
        )
        data = json.loads(_decode_bytes(raw))
    except Exception as e:
        raise EngineError(f"Reddit API 失败: {str(e)[:120]}", _classify_exception(e))
    items = []
    for ch in (data.get("data") or {}).get("children") or []:
        d = ch.get("data") or {}
        perma = d.get("permalink") or ""
        if not perma:
            continue
        sub = d.get("subreddit_name_prefixed") or ""
        score = d.get("score", 0)
        cmts = d.get("num_comments", 0)
        body = re.sub(r"\s+", " ", (d.get("selftext") or "")).strip()[:180]
        items.append({
            "title": d.get("title") or perma,
            "url": "https://www.reddit.com" + perma,
            "snippet": f"{sub} ▲{score} · 💬{cmts}" + (f" | {body}" if body else ""),
            "published": "",
            "engine": "reddit",
        })
    if not items:
        raise EngineError("Reddit 未搜到结果", "empty")
    return items[:count]


def _search_v2ex(query, count=6, time_range=""):
    # V2EX 官方未开放全文搜索 API，直接走站内多引擎更稳更快
    return _run_general_chain(f"site:v2ex.com {query}", count=count, time_range=time_range)[0]


def _search_juejin(query, count=6, time_range=""):
    return _run_general_chain(f"site:juejin.cn {query}", count=count, time_range=time_range)[0]


def _search_arxiv(query, count=6, time_range=""):
    q = re.sub(r"\bsite:arxiv\.org\b", "", query, flags=re.I).strip() or query
    sort_by = "submittedDate" if _days_for_time_range(time_range) else "relevance"
    url = "https://export.arxiv.org/api/query?" + urllib.parse.urlencode({
        "search_query": f"all:{q}",
        "start": "0",
        "max_results": str(min(max(count, 1), 15)),
        "sortBy": sort_by,
        "sortOrder": "descending",
    })
    try:
        _, _, ct, raw = _http_request(url, headers={"Accept": "application/atom+xml"}, timeout=15)
        xml_txt = _decode_bytes(raw, ct)
        root = ET.fromstring(xml_txt)
    except Exception as e:
        raise EngineError(f"arXiv API 失败: {str(e)[:120]}", _classify_exception(e))

    ns = {"atom": "http://www.w3.org/2005/Atom"}
    items = []
    for entry in root.findall("atom:entry", ns):
        link = (entry.findtext("atom:id", default="", namespaces=ns) or "").strip()
        if not link.startswith(("http://", "https://")):
            continue
        title = re.sub(r"\s+", " ", entry.findtext("atom:title", default="", namespaces=ns) or "").strip()
        summary = re.sub(r"\s+", " ", entry.findtext("atom:summary", default="", namespaces=ns) or "").strip()
        pub = (entry.findtext("atom:published", default="", namespaces=ns) or "").strip()[:10]
        authors = [
            (a.findtext("atom:name", default="", namespaces=ns) or "").strip()
            for a in entry.findall("atom:author", ns)
        ]
        authors = [a for a in authors if a]
        author_prefix = (", ".join(authors[:3]) + (" et al." if len(authors) > 3 else "") + " | ") if authors else ""
        items.append({
            "title": title or link,
            "url": link,
            "snippet": (author_prefix + summary)[:280],
            "published": pub,
            "engine": "arxiv",
        })
    if not items:
        raise EngineError("arXiv 未搜到匹配论文", "empty")
    return items[:count]


_PLATFORM_ENGINES = {
    "github": (_search_github, "site:github.com"),
    "hn": (_search_hn, "site:news.ycombinator.com"),
    "wikipedia": (_search_wikipedia, "site:wikipedia.org"),
    "stackoverflow": (_search_stackoverflow, "site:stackoverflow.com"),
    "npm": (_search_npm, "site:npmjs.com"),
    "reddit": (_search_reddit, "site:reddit.com"),
    "v2ex": (_search_v2ex, "site:v2ex.com"),
    "juejin": (_search_juejin, "site:juejin.cn"),
    "arxiv": (_search_arxiv, "site:arxiv.org"),
}


# -------------------- 路由、并发融合与格式化 --------------------

def _default_engine_order(query):
    if _has_cjk(query):
        return ["bing", "exa", "anysearch", "ddg", "ddg_html"]
    return ["exa", "bing", "anysearch", "ddg", "ddg_html"]


def _merge_and_rank(engine_results, limit):
    """跨源规范化 URL 去重 + RRF（倒数排名融合）+ 多源交集加权。"""
    merged = {}
    for eng_name, items in engine_results:
        for rank, it in enumerate(items, 1):
            norm = normalize_url(it.get("url", ""))
            if not norm:
                continue
            score = 1.0 / (10.0 + rank)
            if norm not in merged:
                merged[norm] = {
                    "title": it.get("title") or it.get("url") or "",
                    "url": it.get("url") or "",
                    "snippet": it.get("snippet") or "",
                    "published": it.get("published") or "",
                    "engines": [eng_name],
                    "score": score,
                }
            else:
                cur = merged[norm]
                if eng_name not in cur["engines"]:
                    cur["engines"].append(eng_name)
                    cur["score"] += score + 0.08  # 跨引擎同时命中显著加权
                if len(it.get("snippet") or "") > len(cur["snippet"]):
                    cur["snippet"] = it["snippet"]
                if not cur["published"] and it.get("published"):
                    cur["published"] = it["published"]
                if len(it.get("title") or "") > len(cur["title"]) and len(cur["title"]) < 12:
                    cur["title"] = it["title"]

    ranked = sorted(merged.values(), key=lambda x: (-x["score"], -len(x["engines"])))
    return ranked[:limit]


def _run_general_chain(query, count=6, time_range="", forced_engine=""):
    order = [forced_engine] if forced_engine in _GENERAL_ENGINES else _default_engine_order(query)
    if not forced_engine:
        ready = [e for e in order if not _STATE.is_cooling(e)]
        cooling = [e for e in order if _STATE.is_cooling(e)]
        order = ready + cooling  # 全部冷却时兜底复试一遍

    notes = []
    for eng in order:
        fn = _GENERAL_ENGINES[eng]
        try:
            items = fn(query, count=count, time_range=time_range)
            if items:
                _STATE.clear_cooldown(eng)
                return items, eng, notes
        except EngineError as e:
            _STATE.mark_failed(eng, e.kind, str(e))
            notes.append(f"{eng}:{e.kind}")
        except Exception as e:
            kind = _classify_exception(e)
            _STATE.mark_failed(eng, kind, str(e))
            notes.append(f"{eng}:{kind}")
    return [], "", notes


def _run_multi_search(query, count=10, time_range=""):
    order = _default_engine_order(query)
    ready = [e for e in order if not _STATE.is_cooling(e)]
    cooling = [e for e in order if _STATE.is_cooling(e)]
    # 并发选取前 3 个健康引擎（排除 ddg_html 以免与 ddg 重复）
    pick = [e for e in (ready + cooling) if e != "ddg_html"][:3]

    results = []
    notes = []

    def _call(eng):
        try:
            items = _GENERAL_ENGINES[eng](query, count=min(count, 10), time_range=time_range)
            if items:
                _STATE.clear_cooldown(eng)
                return eng, items, None
            return eng, [], EngineError("empty", "empty")
        except EngineError as e:
            _STATE.mark_failed(eng, e.kind, str(e))
            return eng, [], e
        except Exception as e:
            kind = _classify_exception(e)
            _STATE.mark_failed(eng, kind, str(e))
            return eng, [], EngineError(str(e), kind)

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(pick))) as pool:
        futs = [pool.submit(_call, eng) for eng in pick]
        for fut in concurrent.futures.as_completed(futs):
            eng, items, err = fut.result()
            if items:
                results.append((eng, items))
            elif err:
                notes.append(f"{eng}:{err.kind}")

    if not results:
        # 兜底尝试剩余引擎
        rest = [e for e in order if e not in pick]
        for eng in rest:
            eng_, items, err = _call(eng)
            if items:
                results.append((eng_, items))
                break
            elif err:
                notes.append(f"{eng_}:{err.kind}")

    if not results:
        return [], [], notes
    merged = _merge_and_rank(results, limit=count)
    used = [e for e, _ in results]
    return merged, used, notes


def _format_results(items, header_meta):
    lines = [header_meta, ""]
    for idx, it in enumerate(items, 1):
        title = (it.get("title") or it.get("url") or "").strip()
        url = (it.get("url") or "").strip()
        snip = (it.get("snippet") or "").strip()
        pub = (it.get("published") or "").strip()
        engs = it.get("engines")
        badge = ""
        if isinstance(engs, list) and len(engs) > 1:
            badge = f" [{'+'.join(engs)}]"
        date_tag = f" ({pub})" if pub else ""
        lines.append(f"{idx}. {title}{date_tag}{badge}")
        lines.append(f"   {url}")
        if snip:
            lines.append(f"   {snip[:280]}")
        lines.append("")
    return "\n".join(lines).strip()


def web_search(query, count=6, mode="auto", platform="", time_range="", engine=""):
    """多引擎免费搜索主入口，返回模型可直接消费的紧凑结构化文本。"""
    q = str(query or "").strip()
    if not q:
        return "错误：query 为空"
    try:
        n = min(max(int(count or (10 if mode == "multi" else 6)), 1), 15)
    except Exception:
        n = 6
    mode = str(mode or "auto").strip().lower()
    platform = str(platform or "").strip().lower()
    time_range = str(time_range or "").strip().lower()
    engine = str(engine or "").strip().lower()

    if time_range and time_range not in VALID_TIME_RANGES:
        time_range = ""
    if platform and platform not in _PLATFORM_ENGINES:
        return f"错误：不支持的 platform={platform}，可选：{', '.join(SUPPORTED_PLATFORMS)}"
    if engine and engine not in _GENERAL_ENGINES:
        return f"错误：不支持的 engine={engine}，可选：{', '.join(SUPPORTED_ENGINES)}"

    cache_key = (q.lower(), n, mode, platform, time_range, engine)
    cached = _STATE.get_cached(cache_key)
    if cached:
        return cached

    t0 = time.time()
    notes = []

    # 1. 显式平台直连（或自动识别 site:github.com）
    auto_github = (
        not platform and not engine and mode != "multi"
        and bool(re.search(r"\bsite:github\.com\b", q, re.I))
    )
    target_platform = platform or ("github" if auto_github else "")

    if target_platform:
        pfn, site_prefix = _PLATFORM_ENGINES[target_platform]
        try:
            items = pfn(q, count=n, time_range=time_range)
            if items:
                dt = time.time() - t0
                meta = f"[搜索来源: {target_platform} API | 结果: {len(items)} 条 | {dt:.2f}s]"
                out = _format_results(items, meta)
                _STATE.set_cached(cache_key, out)
                return out
        except EngineError as e:
            notes.append(f"{target_platform}:{e.kind}")
        except Exception as e:
            notes.append(f"{target_platform}:{_classify_exception(e)}")

        # 专项 API 失败时无感回落通用多引擎 + site: 限定
        fb_q = q if site_prefix.lower() in q.lower() else f"{site_prefix} {q}"
        items, used_eng, fb_notes = _run_general_chain(fb_q, count=n, time_range=time_range)
        notes.extend(fb_notes)
        if items:
            dt = time.time() - t0
            fallback_txt = f" (回退自 {', '.join(notes)})" if notes else ""
            meta = f"[搜索来源: {used_eng}{fallback_txt} | 结果: {len(items)} 条 | {dt:.2f}s]"
            out = _format_results(items, meta)
            _STATE.set_cached(cache_key, out)
            return out
        return f"错误：搜索失败（已尝试 {', '.join(notes) or target_platform}，均无可用结果）"

    # 2. 多引擎并发融合模式
    if mode == "multi" and not engine:
        items, used_list, m_notes = _run_multi_search(q, count=n, time_range=time_range)
        notes.extend(m_notes)
        if items:
            dt = time.time() - t0
            fail_txt = f" | 已跳过: {', '.join(notes)}" if notes else ""
            meta = f"[多引擎融合: {'+'.join(used_list)}{fail_txt} | 去重结果: {len(items)} 条 | {dt:.2f}s]"
            out = _format_results(items, meta)
            _STATE.set_cached(cache_key, out)
            return out
        return f"错误：多引擎搜索全部失败（{', '.join(notes) or '无可用源'}）"

    # 3. 默认智能自动容灾链
    items, used_eng, c_notes = _run_general_chain(
        q, count=n, time_range=time_range, forced_engine=engine
    )
    notes.extend(c_notes)
    if items:
        dt = time.time() - t0
        fail_txt = f" (已自动绕过: {', '.join(notes)})" if notes else ""
        meta = f"[搜索来源: {used_eng}{fail_txt} | 结果: {len(items)} 条 | {dt:.2f}s]"
        out = _format_results(items, meta)
        _STATE.set_cached(cache_key, out)
        return out
    return f"错误：所有搜索引擎均失败（{', '.join(notes) or '无结果'}）"


# -------------------- 增强型网页抓取（fetch_url） --------------------

def _is_private_or_sensitive_url(url):
    """判断 URL 是否指向私网/回环地址或包含敏感鉴权参数（若是则禁止发给外部 Jina Reader）。"""
    try:
        p = urllib.parse.urlsplit(url)
        host = (p.hostname or "").strip().lower().rstrip(".")
        if not host or host in ("localhost", "ip6-localhost") or host.endswith((".local", ".internal", ".lan", ".localhost")):
            return True
        if p.username or p.password:
            return True
        for k, _ in urllib.parse.parse_qsl(p.query, keep_blank_values=True):
            if _SENSITIVE_QUERY_KEYS.search(k):
                return True
        try:
            ip = ipaddress.ip_address(host)
            if _ip_is_blocked(ip):
                return True
        except ValueError:
            try:
                ip4 = ipaddress.IPv4Address(socket.inet_aton(host))
                if _ip_is_blocked(ip4):
                    return True
            except OSError:
                pass
    except Exception:
        return True
    return False


def _find_chromium():
    import glob as _glob
    for path in CHROMIUM_CANDIDATES:
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    for base in (os.path.expanduser("~/.cache/ms-playwright"), "/root/.cache/ms-playwright"):
        matches = sorted(
            _glob.glob(os.path.join(base, "chromium-*", "chrome-linux*", "chrome")),
            reverse=True,
        )
        for m in matches:
            if os.path.isfile(m) and os.access(m, os.X_OK):
                return m
    for name in ("chromium", "chromium-browser", "google-chrome"):
        found = shutil.which(name)
        if found:
            return found
    return None


def _extract_html_title(html_text):
    m = re.search(r"(?is)<title[^>]*>([\s\S]*?)</title>", html_text or "")
    return _strip_tags(m.group(1))[:160] if m else ""


def _html_to_clean_markdown(html_text, url=""):
    """优先 trafilatura 提取干净正文 Markdown，过短时用 BeautifulSoup+markdownify 回退，再兜底正则。"""
    if not html_text:
        return "", "empty"

    title = _extract_html_title(html_text)
    best_text = ""
    method = "regex"

    # 1. trafilatura（文章、文档、新闻、中文页面效果极佳）
    if _trafilatura is not None:
        try:
            md = _trafilatura.extract(
                html_text,
                url=url or None,
                output_format="markdown",
                include_links=True,
                include_tables=True,
                include_comments=False,
                favor_recall=True,
            )
            if md and len(md.strip()) >= 120:
                best_text = md.strip()
                method = "trafilatura"
        except Exception:
            pass

    # 1.5 pydefuddle（Obsidian 同源正文去噪，适合现代文档站/论坛/GitHub）
    if len(best_text) < 250 and _Defuddle is not None and _markdownify is not None:
        try:
            dres = _Defuddle(html_text, url=url or None).parse()
            dhtml = getattr(dres, "content", "") or ""
            if dhtml:
                md_d = _markdownify(dhtml, heading_style="ATX", strip=["img"])
                md_d = re.sub(r"\n{3,}", "\n\n", md_d).strip()
                if len(md_d) > len(best_text):
                    best_text = md_d
                    method = "defuddle"
                    if not title and getattr(dres, "title", ""):
                        title = str(dres.title)[:160]
        except Exception:
            pass

    # 2. 若仍过短（例如列表页/目录页），用 BS4 + markdownify 补全
    if len(best_text) < 250 and _BeautifulSoup is not None and _markdownify is not None:
        try:
            soup = _BeautifulSoup(html_text, "lxml")
            for tag in soup.find_all(["script", "style", "noscript", "iframe", "svg", "nav", "footer", "aside"]):
                tag.decompose()
            root = soup.find("main") or soup.find("article") or soup.body or soup
            md2 = _markdownify(str(root), heading_style="ATX", strip=["img"])
            md2 = re.sub(r"\n{3,}", "\n\n", md2).strip()
            if len(md2) > len(best_text):
                best_text = md2
                method = "markdownify"
        except Exception:
            pass

    # 3. 纯正则兜底
    if not best_text:
        txt = re.sub(r"(?s)<!--.*?-->", " ", html_text)
        txt = re.sub(r"(?is)<(script|style|nav|footer|header|aside|noscript|iframe)[^>]*>.*?</\1>", " ", txt)
        txt = re.sub(r"(?s)<[^>]+>", " ", txt)
        txt = html_lib.unescape(txt)
        txt = re.sub(r"[ \t\r\f\v]+", " ", txt)
        txt = re.sub(r"\n\s*\n+", "\n\n", txt).strip()
        best_text = txt
        method = "regex"

    if title and title not in best_text[:200]:
        best_text = f"# {title}\n\n{best_text}"
    return best_text, method


def _detect_access_challenge(html_text, extracted_text=""):
    """识别明确的 CAPTCHA / Turnstile / 人机验证挑战页。若命中返回原因字符串，否则返回空串。"""
    if not html_text:
        return ""
    if len((extracted_text or "").strip()) >= 800:
        return ""
    title = _extract_html_title(html_text)
    if title and _CHALLENGE_TITLE_RE.search(title) and len((extracted_text or "").strip()) < 600:
        return f"标题匹配人机验证/拦截页 ({title[:60]})"
    low = html_text[:65536].lower()
    for marker in _CHALLENGE_HTML_MARKERS:
        if marker in low:
            return f"检测到人机验证/反爬门禁标记 ({marker})"
    return ""


def _detect_doc_ext(url, content_type, raw):
    """判断远端响应是否为可直读文档（PDF / DOCX / XLSX / PPTX / EPUB / RTF）。"""
    if not raw:
        return ""
    if raw[:5] == b"%PDF-":
        return ".pdf"
    ct_base = (content_type or "").split(";", 1)[0].strip().lower()
    if ct_base in _DOC_MIME_MAP:
        return _DOC_MIME_MAP[ct_base]
    # 若明显返回 HTML 软错误页，不要按后缀当文档解析
    head_l = raw[:256].lstrip().lower()
    if head_l.startswith((b"<!doctype html", b"<html")):
        return ""
    try:
        path_low = (urllib.parse.urlsplit(url or "").path or "").lower()
    except Exception:
        path_low = ""
    for ext in _DOC_EXTS:
        if path_low.endswith(ext):
            return ext
    return ""


def _extract_document_markdown(raw, ext, url=""):
    """将远端下载的 PDF / Office 文档字节转为干净 Markdown（PyMuPDF → MarkItDown CLI → pdftotext）。"""
    if not raw or not ext:
        return "", ""

    # 1. PDF 优先走进程内 PyMuPDF（毫秒级、零子进程噪音）
    if ext == ".pdf" and _pymupdf is not None:
        doc = None
        try:
            doc = _pymupdf.open(stream=raw, filetype="pdf")
            pages_out = []
            max_pages = min(len(doc), 120)
            for idx in range(max_pages):
                txt = (doc[idx].get_text("text") or "").strip()
                if txt:
                    pages_out.append(f"## Page {idx + 1}\n\n{txt}")
            if len(doc) > max_pages:
                pages_out.append(f"\n...(共 {len(doc)} 页，已提取前 {max_pages} 页)")
            merged = "\n\n".join(pages_out).strip()
            if len(merged) >= 20:
                return merged, "pdf:pymupdf"
        except Exception:
            pass
        finally:
            if doc is not None:
                try:
                    doc.close()
                except Exception:
                    pass

    # N-6 修复：生产隔离模式（tool-broker）下禁止在控制面直跑外部文档解析子进程
    if _broker_enforced_env():
        return "", ""

    # 2. 写临时文件供 MarkItDown CLI / pdftotext 解析
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(prefix="agweb-doc-", suffix=ext, delete=False) as tf:
            tf.write(raw)
            tmp_path = tf.name

        md_bin = shutil.which("markitdown")
        if md_bin:
            try:
                p = subprocess.run(
                    [md_bin, tmp_path],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    timeout=25,
                    start_new_session=True,
                )
                if p.returncode == 0 and p.stdout:
                    out = p.stdout.decode("utf-8", "replace").strip()
                    if len(out) >= 15:
                        return out, f"doc({ext.lstrip('.')}):markitdown"
            except Exception:
                pass

        if ext == ".pdf":
            pt_bin = shutil.which("pdftotext")
            if pt_bin:
                try:
                    p = subprocess.run(
                        [pt_bin, tmp_path, "-"],
                        stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL,
                        timeout=20,
                        start_new_session=True,
                    )
                    if p.returncode == 0 and p.stdout:
                        out = p.stdout.decode("utf-8", "replace").strip()
                        if len(out) >= 15:
                            return out, "pdf:pdftotext"
                except Exception:
                    pass
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
    return "", ""


def _looks_like_js_shell(html_text, extracted_text):
    if len(extracted_text.strip()) >= 260:
        return False
    low = (html_text or "").lower()
    if any(marker in low for marker in _JS_SHELL_MARKERS):
        return True
    # HTML 体积不小但抽出字极少，大概率是纯 JS 渲染壳
    return len(html_text or "") > 4000 and len(extracted_text.strip()) < 160


def _chromium_dump_dom(url, timeout_sec=18):
    # N-6 修复：生产隔离模式下严禁在控制面启动 --no-sandbox 无头浏览器
    if _broker_enforced_env():
        return None
    if _ssrf_guard_active():
        try:
            _validate_public_http_url(url, resolve_dns=True)
        except ValueError:
            return None
    chrome = _find_chromium()
    if not chrome:
        return None
    tmp_dir = tempfile.mkdtemp(prefix="agweb-chrome-")
    proc = None
    try:
        cmd = [
            chrome,
            "--headless=new",
            "--no-sandbox",
            "--disable-dev-shm-usage",
            "--disable-gpu",
            "--no-first-run",
            "--disable-breakpad",
            "--disable-crashpad",
            "--disable-component-update",
            "--disable-sync",
            "--disable-background-networking",
            f"--user-data-dir={tmp_dir}",
            "--virtual-time-budget=8000",
            "--dump-dom",
            url,
        ]
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        out, _ = proc.communicate(timeout=timeout_sec)
        if out and len(out) > 60:
            return out[:4_000_000].decode("utf-8", "replace")
        return None
    except subprocess.TimeoutExpired:
        if proc and proc.pid:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        return None
    except Exception:
        return None
    finally:
        if proc and proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _find_lightpanda():
    for path in LIGHTPANDA_CANDIDATES:
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return shutil.which("lightpanda")


def _lightpanda_fetch(url, dump="markdown", timeout_sec=14):
    """使用原生 ARM64 Lightpanda 超轻量无头浏览器渲染页面（比 Chromium 省 ~16x 内存）。"""
    if _broker_enforced_env():
        return None
    if _ssrf_guard_active():
        try:
            _validate_public_http_url(url, resolve_dns=True)
        except ValueError:
            return None
    lp = _find_lightpanda()
    if not lp:
        return None
    proc = None
    try:
        cmd = [lp, "fetch", "--dump", dump, url]
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        out, _ = proc.communicate(timeout=timeout_sec)
        if out and len(out) > 40:
            txt = out[:4_000_000].decode("utf-8", "replace").strip()
            if txt:
                return txt
        return None
    except subprocess.TimeoutExpired:
        if proc and proc.pid:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        return None
    except Exception:
        return None
    finally:
        if proc and proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass


def _probe_llms_txt(url, max_chars=30000):
    """探测目标站点根目录的 /llms-full.txt 或 /llms.txt（2026 文档站官方 AI 直读标准）。"""
    try:
        p = urllib.parse.urlsplit(url)
        if p.scheme not in ("http", "https") or not p.netloc:
            return None, ""
        base = f"{p.scheme}://{p.netloc}"
    except Exception:
        return None, ""

    for suffix in ("/llms-full.txt", "/llms.txt"):
        cand = base + suffix
        try:
            status, final_url, ct, raw = _http_request(
                cand,
                headers={"Accept": "text/plain, text/markdown;q=0.9"},
                timeout=8,
                max_bytes=2_000_000,
                enforce_public=_ssrf_guard_active(),
            )
            if status != 200:
                continue
            ct_low = (ct or "").lower()
            txt = _decode_bytes(raw, ct).strip()
            if not txt or len(txt) < 80:
                continue
            head_low = txt[:300].lower()
            # 过滤伪装成 200 的 HTML 软 404 页
            if "text/html" in ct_low or head_low.startswith(("<!doctype html", "<html")):
                continue
            return txt[:max_chars], final_url
        except Exception:
            continue
    return None, ""


def _fetch_via_jina(url, timeout_sec=18):
    if _is_private_or_sensitive_url(url):
        return None
    if _ssrf_guard_active():
        try:
            _validate_public_http_url(url, resolve_dns=True)
        except ValueError:
            return None
    jina_url = JINA_READER_PREFIX + url
    try:
        _, _, ct, raw = _http_request(
            jina_url,
            headers={"Accept": "text/plain, text/markdown;q=0.9"},
            timeout=timeout_sec,
            enforce_public=_ssrf_guard_active(),
        )
        txt = _decode_bytes(raw, ct).strip()
        if len(txt) >= 80:
            return txt
    except Exception:
        pass
    return None


def _process_fetched_response(final_url, ct, raw, mx, transport_label):
    """处理已获取的 HTTP 响应字节，返回 (formatted_or_none, html_text, extracted_text, method, challenge_reason)。"""
    doc_ext = _detect_doc_ext(final_url, ct, raw)
    if doc_ext:
        doc_md, doc_method = _extract_document_markdown(raw, doc_ext, final_url)
        if doc_md:
            body = doc_md[:mx]
            return (
                f"[网页来源: {final_url} | 方式: {transport_label}+{doc_method} | 字符: {len(body)}]\n\n{body}",
                "",
                doc_md,
                doc_method,
                "",
            )
        return (
            f"错误：检测到远端 {doc_ext} 文档（{len(raw)} 字节），但本地解析器未能提取出有效文本",
            "",
            "",
            "",
            "",
        )

    ct_low = (ct or "").lower()
    decoded = _decode_bytes(raw, ct)
    if any(t in ct_low for t in ("application/json", "text/plain", "text/markdown", "application/xml", "text/xml")):
        if "application/json" in ct_low:
            try:
                decoded = json.dumps(json.loads(decoded), ensure_ascii=False, indent=2)
            except Exception:
                pass
        body = decoded.strip()[:mx] or "(响应为空)"
        return (
            f"[网页来源: {final_url} | 方式: {transport_label}-raw | 字符: {len(body)}]\n\n{body}",
            "",
            decoded,
            "raw",
            "",
        )

    extracted, method = _html_to_clean_markdown(decoded, final_url)
    challenge = _detect_access_challenge(decoded, extracted)
    return None, decoded, extracted, method, challenge


def fetch_url(url, max_chars=20000, render="auto"):
    """六级智能网页与远程文档抓取：urllib → curl_cffi(HTTP/2) → 远程PDF/Office直读 → trafilatura/defuddle → Lightpanda → Chromium → 公网安全 Jina。"""
    u = str(url or "").strip()
    if not u.startswith(("http://", "https://")):
        return "错误：url 需以 http(s):// 开头"
    guard = _ssrf_guard_active()
    try:
        mx = min(max(int(max_chars or 20000), 500), 60000)
    except Exception:
        mx = 20000
    render = str(render or "auto").strip().lower()
    if render not in ("auto", "fast", "curl", "doc", "lightpanda", "browser", "jina"):
        render = "auto"

    # 显式强制走 Jina（优先保留原有隐私拦截提示语义）
    if render == "jina":
        if _is_private_or_sensitive_url(u):
            return "错误：出于隐私保护，私网/本地或含鉴权参数的 URL 禁止经由外部 Jina Reader 抓取"
        if guard:
            try:
                _validate_public_http_url(u, resolve_dns=True)
            except ValueError as e:
                return f"错误：SSRF 防护拦截（{e}）"
        jina_txt = _fetch_via_jina(u)
        if jina_txt:
            body = jina_txt[:mx]
            return f"[网页来源: {u} | 方式: jina | 字符: {len(body)}]\n\n{body}"
        return "错误：Jina Reader 抓取失败"

    if guard:
        try:
            _validate_public_http_url(u, resolve_dns=True)
        except ValueError as e:
            return f"错误：SSRF 防护拦截（{e}）"

    # 显式强制走 Lightpanda
    if render == "lightpanda":
        lp_md = _lightpanda_fetch(u, dump="markdown")
        if lp_md:
            ch = _detect_access_challenge(lp_md, lp_md)
            if ch:
                return f"[访问受阻: {u} | {ch}，已停止抓取（不绕过人机验证）]"
            body = lp_md[:mx]
            return f"[网页来源: {u} | 方式: lightpanda | 字符: {len(body)}]\n\n{body}"
        return "错误：Lightpanda 渲染抓取失败"

    # 显式强制走本机无头 Chromium
    if render == "browser":
        dom = _chromium_dump_dom(u)
        if dom:
            md, m = _html_to_clean_markdown(dom, u)
            ch = _detect_access_challenge(dom, md)
            if ch:
                return f"[访问受阻: {u} | {ch}，已停止抓取（不绕过人机验证）]"
            if md:
                body = md[:mx]
                return f"[网页来源: {u} | 方式: chromium+{m} | 字符: {len(body)}]\n\n{body}"
        return "错误：本机无头浏览器渲染抓取失败"

    path_low = (urllib.parse.urlsplit(u).path or "").lower()
    byte_limit = 12_000_000 if (render == "doc" or path_low.endswith(_DOC_EXTS)) else 5_000_000

    # 显式强制走 curl_cffi
    if render == "curl":
        if _curl_requests is None:
            return "错误：本机未安装 curl_cffi"
        try:
            c_status, c_url, c_ct, c_raw = _curl_cffi_request(u, timeout=22, max_bytes=byte_limit, enforce_public=guard)
            if c_status >= 400:
                err_html = _decode_bytes(c_raw[:65536], c_ct)
                ch = _detect_access_challenge(err_html, "")
                if ch:
                    return f"[访问受阻: {c_url} | HTTP {c_status} · {ch}，已停止抓取（不绕过人机验证）]"
                return f"错误：curl_cffi 抓取失败（HTTP {c_status}）"
            done, c_html, c_ext, c_m, ch = _process_fetched_response(c_url, c_ct, c_raw, mx, "curl_cffi")
            if done:
                return done
            if ch:
                return f"[访问受阻: {c_url} | {ch}，已停止抓取（不绕过人机验证）]"
            if c_ext:
                body = c_ext[:mx]
                return f"[网页来源: {c_url} | 方式: curl_cffi+{c_m} | 字符: {len(body)}]\n\n{body}"
            return "错误：curl_cffi 页面无有效正文"
        except Exception as e:
            return f"错误：curl_cffi 抓取失败（{str(e)[:120]}）"

    # L0 + L1: 直连 urllib HTTP + 文档直读 / 本地正文提取
    direct_err = None
    final_url = u
    html_text = ""
    extracted = ""
    method = ""
    transport_used = "direct"

    try:
        status, final_url, ct, raw = _http_request(u, timeout=25, max_bytes=byte_limit, enforce_public=guard)
        done, html_text, extracted, method, ch = _process_fetched_response(final_url, ct, raw, mx, "direct")
        if done:
            return done
        if ch:
            return f"[访问受阻: {final_url} | {ch}，已停止抓取（不绕过人机验证）]"
    except urllib.error.HTTPError as e:
        direct_err = f"HTTP {e.code}"
        if getattr(e, "fp", None) is not None:
            try:
                err_raw = e.read(65536)
                err_ct = e.headers.get("Content-Type", "") if getattr(e, "headers", None) else ""
                err_html = _decode_bytes(err_raw, err_ct)
                ch = _detect_access_challenge(err_html, "")
                if ch:
                    return f"[访问受阻: {u} | HTTP {e.code} · {ch}，已停止抓取（不绕过人机验证）]"
            except Exception:
                pass
    except Exception as e:
        direct_err = str(e)[:120]

    # L0.5: 若 urllib 因 HTTP/2、Brotli 或旧 TLS 握手失败（非明确人机验证），自动切换现代 curl_cffi 客户端
    if (direct_err or not extracted) and render != "fast" and _curl_requests is not None:
        try:
            c_res = _curl_cffi_request(u, timeout=20, max_bytes=byte_limit, enforce_public=guard)
            if c_res is not None:
                c_status, c_url, c_ct, c_raw = c_res
                if c_status >= 400:
                    err_html = _decode_bytes(c_raw[:65536], c_ct)
                    ch = _detect_access_challenge(err_html, "")
                    if ch:
                        return f"[访问受阻: {c_url} | HTTP {c_status} · {ch}，已停止抓取（不绕过人机验证）]"
                else:
                    done, c_html, c_ext, c_m, ch = _process_fetched_response(c_url, c_ct, c_raw, mx, "curl_cffi")
                    if done:
                        return done
                    if ch:
                        return f"[访问受阻: {c_url} | {ch}，已停止抓取（不绕过人机验证）]"
                    if len(c_ext.strip()) > len(extracted.strip()):
                        final_url = c_url
                        html_text = c_html
                        extracted = c_ext
                        method = c_m
                        transport_used = "curl_cffi"
                        direct_err = None
        except Exception:
            pass

    if render == "doc":
        if extracted:
            body = extracted[:mx]
            return f"[网页来源: {final_url} | 方式: {transport_used}+{method} | 字符: {len(body)}]\n\n{body}"
        return f"错误：文档直读失败（{direct_err or '非支持文档且无有效文本'}）"

    # 直连 / curl_cffi 成功且不是 JS 空壳，或用户要求 fast 模式 → 直接返回
    if extracted and (render == "fast" or not _looks_like_js_shell(html_text, extracted)):
        body = extracted[:mx]
        return f"[网页来源: {final_url} | 方式: {transport_used}+{method} | 字符: {len(body)}]\n\n{body}"

    if render == "fast":
        return f"错误：直连抓取失败（{direct_err or '页面无有效正文'}）"

    # L2: 优先超轻量 Lightpanda 无头渲染（快且极省手机内存，适合 SPA）
    lp_md = _lightpanda_fetch(u, dump="markdown")
    if lp_md:
        ch = _detect_access_challenge(lp_md, lp_md)
        if ch:
            return f"[访问受阻: {u} | {ch}，已停止抓取（不绕过人机验证）]"
        if len(lp_md.strip()) > max(len(extracted.strip()), 120):
            body = lp_md[:mx]
            note = f"direct:{direct_err}->" if direct_err else "js-shell->"
            return f"[网页来源: {u} | 方式: {note}lightpanda | 字符: {len(body)}]\n\n{body}"

    # L3: 本机无头 Chromium 渲染兜底（应对复杂 SPA）
    dom = _chromium_dump_dom(u)
    if dom:
        md_browser, m_browser = _html_to_clean_markdown(dom, u)
        ch = _detect_access_challenge(dom, md_browser)
        if ch:
            return f"[访问受阻: {u} | {ch}，已停止抓取（不绕过人机验证）]"
        if md_browser and len(md_browser.strip()) > max(len(extracted.strip()), 120):
            body = md_browser[:mx]
            note = f"direct:{direct_err}->" if direct_err else "js-shell->"
            return f"[网页来源: {u} | 方式: {note}chromium+{m_browser} | 字符: {len(body)}]\n\n{body}"

    # L4: 公网安全 Jina Reader 终极兜底
    if not _is_private_or_sensitive_url(u):
        jina_txt = _fetch_via_jina(u)
        if jina_txt and len(jina_txt) > len(extracted.strip()):
            body = jina_txt[:mx]
            note = f"direct:{direct_err}->" if direct_err else "fallback->"
            return f"[网页来源: {u} | 方式: {note}jina | 字符: {len(body)}]\n\n{body}"

    # 若直连至少拿到少量文本，优先返回而不是报错
    if extracted:
        body = extracted[:mx]
        return f"[网页来源: {final_url} | 方式: {transport_used}+{method} | 字符: {len(body)}]\n\n{body}"

    return f"错误：网页抓取失败（直连: {direct_err or '空页'}；curl_cffi、Lightpanda、Chromium 与 Jina 兜底均未获取到正文）"


def _extract_sitemap_urls(base_url, path_prefix="", limit=15):
    """读取 /sitemap.xml 并过滤同域、前缀匹配的非静态页面链接。"""
    p = urllib.parse.urlsplit(base_url)
    host = (p.hostname or "").lower()
    sitemap_url = f"{p.scheme}://{p.netloc}/sitemap.xml"
    try:
        status, _, _, raw = _http_request(sitemap_url, timeout=8, max_bytes=1_500_000, enforce_public=_ssrf_guard_active())
        if status != 200:
            return []
        xml_txt = _decode_bytes(raw)
        locs = re.findall(r"<loc>\s*(https?://[^<\s]+)\s*</loc>", xml_txt, re.I)
    except Exception:
        return []

    out = []
    seen = set()
    for loc in locs:
        loc = html_lib.unescape(loc.strip())
        sp = urllib.parse.urlsplit(loc)
        if (sp.hostname or "").lower() != host:
            continue
        if path_prefix and not (sp.path or "/").startswith(path_prefix):
            continue
        if (sp.path or "").lower().endswith(_SKIP_CRAWL_EXT):
            continue
        norm = normalize_url(loc)
        if norm in seen:
            continue
        seen.add(norm)
        out.append(loc)
        if len(out) >= limit:
            break
    return out


def _extract_same_host_links(page_url, html_text, path_prefix="", limit=15):
    p = urllib.parse.urlsplit(page_url)
    host = (p.hostname or "").lower()
    hrefs = re.findall(r'href=["\']([^"\'#]+)["\']', html_text or "", re.I)
    out = []
    seen = {normalize_url(page_url)}
    for h in hrefs:
        h = html_lib.unescape(h.strip())
        if not h or h.startswith(("mailto:", "javascript:", "tel:")):
            continue
        full = urllib.parse.urljoin(page_url, h)
        sp = urllib.parse.urlsplit(full)
        if sp.scheme not in ("http", "https") or (sp.hostname or "").lower() != host:
            continue
        if path_prefix and not (sp.path or "/").startswith(path_prefix):
            continue
        if (sp.path or "").lower().endswith(_SKIP_CRAWL_EXT):
            continue
        full_clean = urllib.parse.urlunsplit((sp.scheme, sp.netloc, sp.path, sp.query, ""))
        norm = normalize_url(full_clean)
        if norm in seen:
            continue
        seen.add(norm)
        out.append(full_clean)
        if len(out) >= limit:
            break
    return out


def crawl_site(url, max_pages=8, max_chars=30000, path_prefix="", use_llms_txt=True):
    """轻量整站文档/专题阅读器：优先 /llms-full.txt & /llms.txt → sitemap.xml → 同域链接并发抽取。"""
    u = str(url or "").strip()
    if not u.startswith(("http://", "https://")):
        return "错误：url 需以 http(s):// 开头"
    guard = _ssrf_guard_active()
    if guard:
        try:
            _validate_public_http_url(u, resolve_dns=True)
        except ValueError as e:
            return f"错误：SSRF 防护拦截（{e}）"
    try:
        n_pages = min(max(int(max_pages or 8), 1), 12)
    except Exception:
        n_pages = 8
    try:
        mx = min(max(int(max_chars or 30000), 1000), 60000)
    except Exception:
        mx = 30000
    prefix = str(path_prefix or "").strip()
    if prefix and not prefix.startswith("/"):
        prefix = "/" + prefix

    t0 = time.time()

    # 1. 文档站官方 AI 直读协议优先：/llms-full.txt -> /llms.txt（零内存开销，1 次请求读全站）
    if use_llms_txt and not prefix:
        llms_body, llms_url = _probe_llms_txt(u, max_chars=mx)
        if llms_body:
            dt = time.time() - t0
            return (
                f"[整站阅读: {llms_url} | 方式: llms.txt 直读 | 字符: {len(llms_body)} | {dt:.2f}s]\n\n"
                f"{llms_body}"
            )

    # 2. 先抓入口页，并结合 sitemap.xml / 同域链接组装待抓列表
    targets = [u]
    seen_norm = {normalize_url(u)}
    discovered_from = "links"

    sm_urls = _extract_sitemap_urls(u, path_prefix=prefix, limit=n_pages * 2)
    if sm_urls:
        discovered_from = "sitemap"
        for su in sm_urls:
            ns = normalize_url(su)
            if ns not in seen_norm:
                seen_norm.add(ns)
                targets.append(su)
            if len(targets) >= n_pages:
                break

    seed_html = ""
    seed_md = ""
    try:
        _, final_u, ct, raw = _http_request(u, timeout=15, max_bytes=3_000_000, enforce_public=guard)
        seed_html = _decode_bytes(raw, ct)
        seed_md, _ = _html_to_clean_markdown(seed_html, final_u)
    except Exception:
        if _curl_requests is not None:
            try:
                cres = _curl_cffi_request(u, timeout=15, max_bytes=3_000_000, enforce_public=guard)
                if cres and cres[0] < 400:
                    seed_html = _decode_bytes(cres[3], cres[2])
                    seed_md, _ = _html_to_clean_markdown(seed_html, cres[1])
            except Exception:
                pass

    if len(targets) < n_pages and seed_html:
        for lu in _extract_same_host_links(u, seed_html, path_prefix=prefix, limit=n_pages * 2):
            nl = normalize_url(lu)
            if nl not in seen_norm:
                seen_norm.add(nl)
                targets.append(lu)
            if len(targets) >= n_pages:
                break

    targets = targets[:n_pages]
    per_page_budget = max(1200, mx // max(1, len(targets)))

    def _grab_one(target_u):
        if target_u == u and seed_md and len(seed_md.strip()) >= 180:
            if _detect_access_challenge(seed_html, seed_md):
                return target_u, ""
            return target_u, seed_md.strip()[:per_page_budget]
        for fetcher in (
            lambda tu: _http_request(tu, timeout=12, max_bytes=2_500_000, enforce_public=guard),
            (lambda tu: _curl_cffi_request(tu, timeout=12, max_bytes=2_500_000, enforce_public=guard)) if _curl_requests is not None else None,
        ):
            if fetcher is None:
                continue
            try:
                res = fetcher(target_u)
                if not res or res[0] >= 400:
                    continue
                _, fu, ct, raw = res
                doc_ext = _detect_doc_ext(fu, ct, raw)
                if doc_ext:
                    dmd, _ = _extract_document_markdown(raw, doc_ext, fu)
                    if dmd:
                        return fu, dmd.strip()[:per_page_budget]
                    return fu, ""
                html_s = _decode_bytes(raw, ct)
                md_s, _ = _html_to_clean_markdown(html_s, fu)
                if _detect_access_challenge(html_s, md_s):
                    return fu, ""
                if md_s and not _looks_like_js_shell(html_s, md_s):
                    return fu, md_s.strip()[:per_page_budget]
            except Exception:
                continue
        # 轻量回退 Lightpanda（仅单个 SPA 页面）
        lp = _lightpanda_fetch(target_u, dump="markdown", timeout_sec=10)
        if lp and not _detect_access_challenge(lp, lp):
            return target_u, lp.strip()[:per_page_budget]
        return target_u, ""

    pages = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        futs = [pool.submit(_grab_one, tu) for tu in targets]
        for fut in futs:
            try:
                pu, content = fut.result()
                if content:
                    pages.append((pu, content))
            except Exception:
                pass

    if not pages:
        return f"错误：整站抓取未能从 {u} 提取到有效正文"

    dt = time.time() - t0
    chunks = [
        f"[整站阅读: {u} | 发现方式: {discovered_from} | 成功页数: {len(pages)}/{len(targets)} | {dt:.2f}s]",
        "",
    ]
    total = len(chunks[0]) + 2
    for idx, (pu, content) in enumerate(pages, 1):
        sec = f"--- 页面 {idx}: {pu} ---\n{content}\n"
        if total + len(sec) > mx:
            remain = mx - total
            if remain > 200:
                chunks.append(sec[:remain] + "\n...(已达总字数上限，截断)")
            break
        chunks.append(sec)
        total += len(sec)
    return "\n".join(chunks).strip()


def get_search_health():
    """供诊断与测试查看当前搜索引擎与本地提取能力状态。"""
    try:
        import scrapling as _sc
        sc_ver = getattr(_sc, "__version__", "installed")
    except Exception:
        sc_ver = ""
    try:
        import curl_cffi as _cc
        cc_ver = getattr(_cc, "__version__", "installed")
    except Exception:
        cc_ver = ""
    return {
        "engines": list(SUPPORTED_ENGINES),
        "platforms": list(SUPPORTED_PLATFORMS),
        "extractors": {
            "curl_cffi": cc_ver,
            "trafilatura": _trafilatura is not None,
            "pydefuddle": _Defuddle is not None,
            "markdownify": _markdownify is not None,
            "beautifulsoup4": _BeautifulSoup is not None,
            "pymupdf": getattr(_pymupdf, "__version__", "") if _pymupdf is not None else "",
            "markitdown": shutil.which("markitdown") or "",
            "pdftotext": shutil.which("pdftotext") or "",
            "lightpanda": _find_lightpanda() or "",
            "chromium": _find_chromium() or "",
            "agent_browser": shutil.which("agent-browser") or "",
            "scrapling": sc_ver,
        },
        "cooldowns": _STATE.snapshot_cooldowns(),
    }


def _cli_main(argv=None):
    ap = argparse.ArgumentParser(prog="ag-web", description="Antigravity 多引擎搜索与六级网页/文档抓取 CLI")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_s = sub.add_parser("search", help="多引擎联网搜索")
    p_s.add_argument("query")
    p_s.add_argument("-n", "--count", type=int, default=6)
    p_s.add_argument("-m", "--mode", default="auto", choices=["auto", "multi"])
    p_s.add_argument("-p", "--platform", default="")
    p_s.add_argument("-t", "--time-range", default="")
    p_s.add_argument("-e", "--engine", default="")

    p_f = sub.add_parser("fetch", help="单页/远程PDF/Office文档抓取转 Markdown")
    p_f.add_argument("url")
    p_f.add_argument("-r", "--render", default="auto")
    p_f.add_argument("-c", "--max-chars", type=int, default=20000)

    p_c = sub.add_parser("crawl", help="整站/文档站阅读（llms.txt + sitemap）")
    p_c.add_argument("url")
    p_c.add_argument("--max-pages", type=int, default=8)
    p_c.add_argument("--max-chars", type=int, default=30000)
    p_c.add_argument("--prefix", default="")
    p_c.add_argument("--no-llms-txt", action="store_true")

    sub.add_parser("health", help="查看搜索与提取能力健康状态")

    args = ap.parse_args(argv)
    if args.cmd == "search":
        print(web_search(args.query, count=args.count, mode=args.mode,
                         platform=args.platform, time_range=args.time_range, engine=args.engine))
    elif args.cmd == "fetch":
        print(fetch_url(args.url, max_chars=args.max_chars, render=args.render))
    elif args.cmd == "crawl":
        print(crawl_site(args.url, max_pages=args.max_pages, max_chars=args.max_chars,
                         path_prefix=args.prefix, use_llms_txt=not args.no_llms_txt))
    elif args.cmd == "health":
        print(json.dumps(get_search_health(), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    _cli_main()
