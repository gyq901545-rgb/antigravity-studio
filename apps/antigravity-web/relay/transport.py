"""Relay HTTP transport pool, SSRF/redirect guards, error parsing and stop-aware backoff."""
import json
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

try:
    import httpx as _httpx
except Exception:
    _httpx = None

from .contracts import (
    StopRequested,
    UpstreamHTTPError,
    _BLOCKED_METADATA_HOSTS,
    _SENSITIVE_REDIRECT_HDRS,
    _STREAM_INCOMPLETE_CODES,
    _TRANSIENT_HTTP_STATUSES,
    _TRANSIENT_STREAM_CODES,
)

_TRANSIENT_RETRY_DELAYS = (2.0, 5.0, 10.0)


def _is_stream_incomplete_err(ecode, emsg):
    ec = str(ecode or "").strip().lower()
    if ec in _STREAM_INCOMPLETE_CODES:
        return True
    low = str(emsg or "").lower()
    return ("ended without a finish_reason" in low) or ("stream ended prematurely" in low)


def _is_transient_stream_err(ecode, emsg):
    if _is_stream_incomplete_err(ecode, emsg):
        return True
    ec = str(ecode or "").strip().lower()
    return ec in _TRANSIENT_STREAM_CODES


def _clean_html_err(status, txt):
    """把 Cloudflare/Nginx 502/503/504 大段 HTML 错误页压缩为清晰可读摘要。"""
    low = txt.lstrip().lower()
    is_html = (
        low.startswith("<!doctype html")
        or low.startswith("<html")
        or ("<html" in low[:300] and ("<title>" in low or "cloudflare" in low or "bad gateway" in low))
    )
    if not is_html:
        return None
    title = ""
    m_title = re.search(r"<title[^>]*>(.*?)</title>", txt, re.I | re.S)
    if m_title:
        title = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", m_title.group(1))).strip()
    ray = ""
    m_ray = re.search(r"Ray ID:\s*<[^>]*>([0-9a-fA-F]+)", txt, re.I) or re.search(r"Ray ID:\s*([0-9a-fA-F]+)", txt, re.I)
    if m_ray:
        ray = " · Ray ID: " + m_ray.group(1)
    is_cf = "cloudflare" in low or bool(ray)
    if title:
        return ("%s%s" % (title, ray))[:260]
    if is_cf:
        return ("Cloudflare 网关临时错误 (%d，上游源站短暂不可达)%s" % (status, ray))[:260]
    return "网关返回 HTML 错误页 (%d，上游服务暂时不可用)" % status


def _is_transient_http_err(exc):
    if not isinstance(exc, UpstreamHTTPError):
        return False
    if exc.status not in _TRANSIENT_HTTP_STATUSES:
        return False
    if exc.code == "model_catalog_unavailable":
        return False
    return True


def _httpx_retryable_exc_types():
    if _httpx is None:
        return ()
    return tuple(
        t for t in (
            getattr(_httpx, "RemoteProtocolError", None),
            getattr(_httpx, "ConnectError", None),
            getattr(_httpx, "WriteError", None),
            getattr(_httpx, "ReadError", None),
        ) if t is not None
    )


def _sleep_with_stop(delay, should_stop=None, ping_cb=None):
    end = time.monotonic() + max(0.0, float(delay))
    last_ping = time.monotonic()
    while True:
        if should_stop and should_stop():
            raise StopRequested("用户已停止")
        rem = end - time.monotonic()
        if rem <= 0:
            return
        if ping_cb and time.monotonic() - last_ping >= 5.0:
            last_ping = time.monotonic()
            try:
                ping_cb()
            except Exception:
                pass
        time.sleep(min(0.2, rem))


def _with_retry_exhausted_note(exc, retries):
    if retries <= 0:
        return exc
    msg = "%s（已自动重试 %d 次仍失败，属上游临时波动，请稍后重试或切换节点）" % (exc.body, retries)
    prefix = str(exc).split(" ", 1)[0] if " " in str(exc) else "上游"
    return UpstreamHTTPError(exc.status, msg, code=exc.code, param=exc.param, prefix=prefix)


def _parse_http_err(status, raw_bytes, prefix="上游"):
    txt = (raw_bytes or b"")[:4096].decode("utf-8", "ignore")
    code = None
    param = None
    try:
        d = json.loads(txt)
        er = d.get("error") if isinstance(d, dict) else None
        if isinstance(er, dict):
            code = er.get("code") or er.get("type")
            param = er.get("param")
    except Exception:
        pass
    cleaned = _clean_html_err(status, txt) if code is None else None
    body = cleaned if cleaned else txt[:400]
    return UpstreamHTTPError(status, body, code=code, param=param, prefix=prefix)


def _read_httpx_err(resp, limit=4096):
    buf = bytearray()
    try:
        for ch in resp.iter_bytes(1024):
            buf.extend(ch)
            if len(buf) >= limit:
                break
    except Exception:
        try:
            buf.extend(resp.read()[:limit])
        except Exception:
            pass
    return bytes(buf[:limit])



_SSL_CTX = ssl.create_default_context()
_HTTPX_LOCK = threading.Lock()
_HTTPX_CLIENT = None


def _check_upstream_url_safe(url):
    u = urllib.parse.urlparse(str(url or "").strip())
    scheme = (u.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise RuntimeError("禁止跳转至非 HTTP/HTTPS 协议: %s" % scheme)
    host = (u.hostname or "").strip().lower().strip("[]")
    if not host or host in _BLOCKED_METADATA_HOSTS or host.startswith("169.254."):
        raise RuntimeError("禁止访问云元数据地址: %s" % host)
    return u


def _should_strip_auth_on_redirect(orig_url, next_url):
    u1 = urllib.parse.urlparse(str(orig_url or ""))
    u2 = urllib.parse.urlparse(str(next_url or ""))
    s1, s2 = (u1.scheme or "").lower(), (u2.scheme or "").lower()
    if s1 == "https" and s2 == "http":
        return True
    h1, h2 = (u1.hostname or "").lower(), (u2.hostname or "").lower()
    p1 = u1.port or (443 if s1 == "https" else 80)
    p2 = u2.port or (443 if s2 == "https" else 80)
    return (h1 != h2) or (p1 != p2)


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _check_upstream_url_safe(newurl)
        new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new_req is not None and _should_strip_auth_on_redirect(req.full_url, newurl):
            for hdr_dict in (new_req.headers, new_req.unredirected_hdrs):
                for k in list(hdr_dict.keys()):
                    if k.lower() in _SENSITIVE_REDIRECT_HDRS:
                        hdr_dict.pop(k, None)
        return new_req


def _safe_urlopen(req, timeout=30, context=_SSL_CTX):
    target_url = req.full_url if isinstance(req, urllib.request.Request) else str(req)
    _check_upstream_url_safe(target_url)
    if getattr(urllib.request.urlopen, "__module__", "") != "urllib.request":
        return urllib.request.urlopen(req, timeout=timeout, context=context)
    opener = urllib.request.build_opener(
        _SafeRedirectHandler(),
        urllib.request.HTTPSHandler(context=context),
    )
    return opener.open(req, timeout=timeout)


if _httpx is not None:
    class _SafeHttpxClient(_httpx.Client):
        """F-2/N-13：跨主机或 https->http 降级重定向自动剥离认证头，并阻断云元数据与非 HTTP(S) 协议跳转。"""

        def _build_redirect_request(self, request, response):
            loc = response.headers.get("location") or ""
            if loc:
                resolved = urllib.parse.urljoin(str(request.url), loc)
                _check_upstream_url_safe(resolved)
            nxt = super()._build_redirect_request(request, response)
            _check_upstream_url_safe(str(nxt.url))
            if _should_strip_auth_on_redirect(str(request.url), str(nxt.url)):
                for k in list(nxt.headers.keys()):
                    if k.lower() in _SENSITIVE_REDIRECT_HDRS:
                        del nxt.headers[k]
            return nxt
else:
    _SafeHttpxClient = None


def _get_httpx_client():
    """进程级同步 _SafeHttpxClient 连接池（兼容 httpx 0.22+，线程安全，带重定向凭据防漏与元数据阻断）。"""
    global _HTTPX_CLIENT
    if _httpx is None or _SafeHttpxClient is None:
        return None
    if _HTTPX_CLIENT is not None:
        return _HTTPX_CLIENT
    with _HTTPX_LOCK:
        if _HTTPX_CLIENT is None:
            _HTTPX_CLIENT = _SafeHttpxClient(
                limits=_httpx.Limits(
                    max_connections=32,
                    max_keepalive_connections=16,
                    keepalive_expiry=30.0,
                ),
                timeout=_httpx.Timeout(connect=10.0, read=300.0, write=30.0, pool=10.0),
                follow_redirects=True,
                verify=_SSL_CTX,
            )
    return _HTTPX_CLIENT



def _norm_base(raw_base):
    b = (raw_base or "").strip().rstrip("/")
    for suf in ("/v1/chat/completions", "/v1/responses", "/v1/messages", "/v1/models", "/v1"):
        if b.endswith(suf):
            b = b[:-len(suf)].rstrip("/")
            break
    return b



def _match_optional_param(exc, candidates):
    """从 400/422 错误中精确识别被上游拒绝的可选参数名（永不误匹配 tools）。"""
    if not isinstance(exc, UpstreamHTTPError) or exc.status not in (400, 422):
        return None
    if exc.param in candidates:
        return exc.param
    low = (exc.body or "").lower()
    for p in candidates:
        if p.lower() in low:
            return p
    if "reasoning_effort" in candidates and any(k in low for k in ("reasoning_effort", "reasoning effort")):
        return "reasoning_effort"
    if "reasoning" in candidates and "reasoning" in low:
        return "reasoning"
    if "include" in candidates and ("encrypted_content" in low or "include" in low):
        return "include"
    return None

