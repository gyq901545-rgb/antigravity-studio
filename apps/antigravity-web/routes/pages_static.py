"""Static pages, asset hashing, manifest, healthz, uploads & 8787 TPS proxy routes (Phase 3b).

Strictly zero import-time side effects. Never imports ``server``.
"""
import base64
import hashlib
import http.client
import json
import os
import re
import secrets
import time
import uuid
from urllib.parse import parse_qs, unquote, urlparse

from routes import UNHANDLED, normalize_upload_path

_ASSET_HASH_CACHE = {}
_STUDIO_BUNDLE_NAME_RE = re.compile(r"^app-studio\.[0-9a-f]{8}\.js$")
_STUDIO_BUNDLE_REL_RE = re.compile(r"^static/app-studio\.[0-9a-f]{8}\.js$")
_HTML_STUDIO_BUNDLE_RE = re.compile(
    r'([\'"])/static/app-studio(?:\.[0-9a-f]{8}|\.__AGY_STUDIO_HASH__|\.bundle)\.js(?:\?v=[A-Za-z0-9_.-]+)?\1'
)


def _studio_bundle_rel(*, here):
    mf_path = os.path.join(here, "static", "app-studio.manifest.json")
    try:
        with open(mf_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        rel = str(data.get("file") or "").lstrip("/")
        if _STUDIO_BUNDLE_REL_RE.fullmatch(rel) and os.path.isfile(os.path.join(here, rel)):
            return rel
    except Exception:
        pass
    return None


def _asset_hash(rel, *, here, cache=None):
    store = _ASSET_HASH_CACHE if cache is None else cache
    fp = os.path.join(here, rel.lstrip("/"))
    try:
        st = os.stat(fp)
        sig = (st.st_mtime_ns, st.st_size)
        hit = store.get(rel)
        if hit and hit[0] == sig:
            return hit[1]
        with open(fp, "rb") as f:
            h = hashlib.sha256(f.read()).hexdigest()[:8]
        store[rel] = (sig, h)
        return h
    except Exception:
        return "1"


def _ui_version(edition="studio", *, here, watch_ui_files, cache=None):
    names = ["index_classic.html" if edition == "classic" else "index.html"]
    for n in watch_ui_files:
        if not n.startswith("static/"):
            continue
        if edition == "classic" and ("/studio/" in n or n == "static/app-studio.manifest.json"):
            continue
        names.append(n)
    if edition != "classic":
        bundle_rel = _studio_bundle_rel(here=here)
        if bundle_rel and bundle_rel not in names:
            names.append(bundle_rel)
    return hashlib.sha256("|".join(_asset_hash(n, here=here, cache=cache) for n in names).encode()).hexdigest()[:16]


def _inject_asset_hashes(html, edition="studio", *, here, watch_ui_files, cache=None):
    ver = _ui_version(edition, here=here, watch_ui_files=watch_ui_files, cache=cache)
    html = re.sub(
        r'(<meta\s+name=["\']agy-ui-build["\']\s+content=["\'])__AGY_UI_BUILD__(["\']\s*/?>)',
        lambda m: m.group(1) + ver + m.group(2),
        html,
        count=1,
    )
    if edition != "classic":
        bundle_rel = _studio_bundle_rel(here=here)
        if bundle_rel:
            html = _HTML_STUDIO_BUNDLE_RE.sub(
                lambda m: m.group(1) + "/" + bundle_rel + m.group(1),
                html,
            )
    for rel in watch_ui_files:
        if not rel.startswith("static/") or rel in ("static/sw.js", "static/app-studio.manifest.json"):
            continue
        h = _asset_hash(rel, here=here, cache=cache)
        html = re.sub(
            r'([\'"])/' + re.escape(rel) + r'(?:\?v=[A-Za-z0-9_.-]+)?\1',
            r'\1/' + rel + '?v=' + h + r'\1',
            html,
        )
    return html


def proxy_xiaoguo(h, ctx, sub_path):
    # xiaoguo-proxy-v2.1 (SSE streaming + gzip/br + HEAD + 3xx prefix rewrite)
    parsed_u = urlparse(h.path)
    target = (sub_path or "/") + (("?" + parsed_u.query) if parsed_u.query else "")
    method = h.command if getattr(h, "command", "GET") in ("GET", "HEAD") else "GET"
    is_stream = sub_path == "/api/stream" and method == "GET"
    fwd_headers = {}
    for h_name in ("accept", "if-none-match", "last-event-id", *(() if is_stream else ("accept-encoding",))):
        val = h.headers.get(h_name)
        if val:
            fwd_headers[h_name] = val
    conn = None
    try:
        conn = http.client.HTTPConnection("127.0.0.1", 8787, timeout=(120 if is_stream else 30))
        conn.request(method, target, headers=fwd_headers)
        resp = conn.getresponse()
        ctype = resp.getheader("Content-Type") or "application/octet-stream"
        if is_stream and resp.status == 200 and "text/event-stream" in ctype.lower():
            h.send_response(200)
            h.send_header("Content-Type", ctype)
            h.send_header("Cache-Control", "no-cache, no-transform")
            h.send_header("X-Accel-Buffering", "no")
            h.send_header("X-Content-Type-Options", "nosniff")
            h.send_header("Connection", "close")
            h.end_headers()
            while True:
                chunk = resp.read1(4096) if hasattr(resp, "read1") else resp.read(1024)
                if not chunk:
                    break
                try:
                    h.wfile.write(chunk)
                    h.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    break
            h.close_connection = True
            return
        body = b"" if method == "HEAD" else resp.read()
        if resp.status == 304:
            h.send_response(304)
            for h_name in ("etag", "cache-control", "vary", "x-content-type-options", "x-xiaoguo-revision"):
                val = resp.getheader(h_name)
                if val:
                    h.send_header(h_name, val)
            h.end_headers()
            return
        extra = []
        if resp.status in (301, 302, 303, 307, 308):
            loc = resp.getheader("location") or ""
            if loc.startswith("/") and not loc.startswith("//"):
                xg_prefix = h._prefix() + "/xiaoguo"
                if not (loc == xg_prefix or loc.startswith(xg_prefix + "/")):
                    loc = xg_prefix + loc
            if loc:
                extra.append(("location", loc))
        for h_name in (
            "cache-control",
            "etag",
            "content-encoding",
            "vary",
            "content-disposition",
            "referrer-policy",
            "x-xiaoguo-revision",
        ):
            val = resp.getheader(h_name)
            if val:
                extra.append((h_name, val))
        extra.append(("x-frame-options", "SAMEORIGIN"))
        csp = resp.getheader("content-security-policy") or ""
        if "frame-ancestors 'none'" in csp:
            csp = csp.replace("frame-ancestors 'none'", "frame-ancestors 'self'")
        elif not csp:
            csp = (
                "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                "img-src 'self' data: blob:; connect-src 'self'; object-src 'none'; "
                "frame-ancestors 'self'; base-uri 'self'; form-action 'self';"
            )
        extra.append(("content-security-policy", csp))
        return h._send(resp.status, body, ctype, extra=extra)
    except Exception as exc:
        err_msg = "小果 TPS 看板服务 (127.0.0.1:8787) 暂不可用: %s" % type(exc).__name__
        if sub_path in ("/", "/index.html"):
            html = (
                "<!doctype html><meta charset='utf-8'><title>TPS 看板未就绪</title>"
                "<body style='font-family:sans-serif;padding:32px;background:#0f172a;color:#e2e8f0'>"
                "<h2>%s</h2><p>请确认 xiaoguo-panel 服务正在本机 8787 端口运行。</p></body>" % err_msg
            )
            return h._send(502, html.encode("utf-8"), "text/html; charset=utf-8")
        return h._json(502, {"error": err_msg})
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def serve_upload(h, ctx, p):
    name = os.path.basename(p)
    path = os.path.join(ctx.UPLOAD_DIR, name)
    if not os.path.exists(path):
        return h._json(404, {"error": "no file"})
    ext = os.path.splitext(name)[1].lower()
    ct = {
        ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
        ".gif": "image/gif", ".webp": "image/webp",
    }.get(ext, "application/octet-stream")
    with open(path, "rb") as f:
        h._send(200, f.read(), ct, extra=[("Cache-Control", "private, max-age=86400, immutable")])


def handle_upload(h, ctx):
    MAX_CHUNK_BYTES = 80 * 1024 * 1024
    MAX_TOTAL_BYTES = 500 * 1024 * 1024
    n = int(h.headers.get("content-length") or 0)
    if n > MAX_CHUNK_BYTES:
        h.close_connection = True
        return h._json(413, {"error": "单次请求过大（单块上限 80MB，大文件请使用分片上传，总上限 500MB）"})
    raw = h.rfile.read(n) if n > 0 else b""
    try:
        if "application/json" in (h.headers.get("content-type") or ""):
            b = json.loads(raw or b"{}")
            name = os.path.basename(b.get("name") or "file.bin")
            data = base64.b64decode(b.get("data") or "")
        else:
            raw_fn = h.headers.get("x-filename") or "file.bin"
            try:
                raw_fn = unquote(raw_fn)
            except Exception:
                pass
            name = os.path.basename(raw_fn.replace("\r", "").replace("\n", "").replace("\\", "/")) or "file.bin"
            data = raw
    except Exception as e:
        return h._json(400, {"error": "附件解析失败：%s" % str(e)[:120]})

    upload_dir = ctx.UPLOAD_DIR
    os.makedirs(upload_dir, exist_ok=True)
    upload_id = (h.headers.get("x-upload-id") or "").strip()
    if upload_id:
        if not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", upload_id):
            return h._json(400, {"error": "无效的分片上传 ID"})
        try:
            chunk_index = int(h.headers.get("x-chunk-index") or 0)
            chunk_total = int(h.headers.get("x-chunk-total") or 1)
            chunk_offset = int(h.headers.get("x-chunk-offset") or 0)
        except Exception:
            return h._json(400, {"error": "无效的分片参数"})
        if chunk_total < 1 or chunk_total > 128 or chunk_index < 0 or chunk_index >= chunk_total or chunk_offset < 0:
            return h._json(400, {"error": "分片索引越界"})
        if chunk_offset + len(data) > MAX_TOTAL_BYTES:
            return h._json(413, {"error": "附件总大小超限（上限 500MB）"})
        part_path = os.path.join(upload_dir, ".part_" + upload_id)
        if chunk_index == 0:
            now_ts = time.time()
            try:
                for fn in os.listdir(upload_dir):
                    if fn.startswith(".part_"):
                        fp_old = os.path.join(upload_dir, fn)
                        if os.path.isfile(fp_old) and (now_ts - os.path.getmtime(fp_old) > 7200):
                            os.remove(fp_old)
            except Exception:
                pass
            with open(part_path, "wb") as f:
                f.write(data)
        else:
            if not os.path.isfile(part_path):
                return h._json(400, {"error": "分片临时文件不存在，请重新上传"})
            cur_sz = os.path.getsize(part_path)
            if chunk_offset > cur_sz:
                return h._json(400, {"error": "分片偏移异常，请重新上传"})
            with open(part_path, "r+b") as f:
                f.seek(chunk_offset)
                f.write(data)
                f.truncate(chunk_offset + len(data))
        if chunk_index < chunk_total - 1:
            return h._json(200, {"ok": True, "chunk": chunk_index, "received": chunk_offset + len(data)})
        safe = "%s_%s" % (uuid.uuid4().hex[:8], name)
        final_path = os.path.join(upload_dir, safe)
        os.replace(part_path, final_path)
        final_size = os.path.getsize(final_path)
        prefix = h._prefix()
        canonical = normalize_upload_path("/uploads/" + safe)
        return h._json(200, {
            "path": final_path,
            "url": (prefix + canonical) if prefix else canonical,
            "canonicalPath": canonical,
            "name": name,
            "size": final_size,
        })

    safe = "%s_%s" % (uuid.uuid4().hex[:8], name)
    final_path = os.path.join(upload_dir, safe)
    with open(final_path, "wb") as f:
        f.write(data)
    prefix = h._prefix()
    canonical = normalize_upload_path("/uploads/" + safe)
    return h._json(200, {
        "path": final_path,
        "url": (prefix + canonical) if prefix else canonical,
        "canonicalPath": canonical,
        "name": name,
        "size": len(data),
    })


def handle_get_public(h, ctx, p, prefix):
    """Handle unauthenticated public GET routes. Returns True if matched."""
    here = ctx.HERE
    token = ctx.TOKEN
    if p in ("/", "/index.html"):
        try:
            q_ui = (parse_qs(urlparse(h.path).query).get("ui") or [""])[0].strip().lower()
            if q_ui in ("classic", "studio"):
                edition = q_ui
            else:
                edition = str(ctx.load_settings().get("uiEdition") or "studio").strip().lower()
            fname = "index_classic.html" if (edition == "classic" and os.path.isfile(os.path.join(here, "index_classic.html"))) else "index.html"
            with open(os.path.join(here, fname), "rb") as f:
                raw = f.read()
            html = raw.decode("utf-8", errors="replace")
            inject_fn = ctx.get("_inject_asset_hashes")
            if callable(inject_fn):
                html = inject_fn(html, "classic" if fname == "index_classic.html" else "studio")
            else:
                html = _inject_asset_hashes(
                    html,
                    "classic" if fname == "index_classic.html" else "studio",
                    here=here,
                    watch_ui_files=ctx._WATCH_UI_FILES,
                )
            if prefix:
                boot = (
                    "<script>(function(){var B=" + json.dumps(prefix) + ";"
                    "window.__AGY_BASE__=B;"
                    "function fix(u){if(typeof u==='string'&&u.startsWith('/')&&!u.startsWith('//')&&u!==B&&!u.startsWith(B+'/'))"
                    "{if(u.startsWith('/api/')||u.startsWith('/uploads/')||u.startsWith('/static/')||u==='/healthz'||u==='/manifest.json')return B+u;}return u;}"
                    "var _f=window.fetch;if(_f){window.fetch=function(i,o){"
                    "if(typeof i==='string')i=fix(i);"
                    "else if(i&&typeof i==='object'&&typeof i.url==='string'){try{var p=new URL(i.url,location.href);if(p.origin===location.origin){var np=fix(p.pathname+p.search);if(np!==p.pathname+p.search)i=new Request(np,i);}}catch(e){}}"
                    "return _f.call(this,i,o);};}"
                    "var _E=window.EventSource;if(_E){window.EventSource=function(u,c){return c?new _E(fix(u),c):new _E(fix(u));};window.EventSource.prototype=_E.prototype;}"
                    "})();</script>"
                )
                html = html.replace('<meta charset="utf-8">', '<meta charset="utf-8">\n' + boot, 1)
                html = html.replace('href="/manifest.json"', 'href="' + prefix + '/manifest.json"')
                html = html.replace('href="/static/', 'href="' + prefix + '/static/')
                html = html.replace('src="/static/', 'src="' + prefix + '/static/')
            raw = html.encode("utf-8")
            extra_h = [("Cache-Control", "no-store, no-cache, must-revalidate")]
            req_t = (parse_qs(urlparse(h.path).query).get("t") or [""])[0]
            if req_t and token and secrets.compare_digest(req_t, token):
                extra_h.append(h._auth_cookie_header(prefix))
            return h._send(200, raw, "text/html; charset=utf-8", extra=extra_h)
        except Exception as e:
            return h._send(500, "index.html 缺失: %s" % e)

    if p == "/manifest.json":
        try:
            with open(os.path.join(here, "static", "manifest.json"), encoding="utf-8") as f:
                mf = json.load(f)
        except Exception:
            mf = {
                "name": "Antigravity", "short_name": "Antigravity",
                "display": "standalone", "scope": "/",
                "start_url": "/", "icons": [],
            }
        q = parse_qs(urlparse(h.path).query)
        req_tok = (q.get("t") or [""])[0]
        base_slash = (prefix + "/") if prefix else "/"
        mf["scope"] = base_slash
        if req_tok and token and secrets.compare_digest(req_tok, token):
            mf["start_url"] = "%s?t=%s&source=pwa" % (base_slash, req_tok)
        else:
            mf["start_url"] = "%s?source=pwa" % base_slash
        if prefix and isinstance(mf.get("icons"), list):
            for ic in mf["icons"]:
                if isinstance(ic, dict) and isinstance(ic.get("src"), str) and ic["src"].startswith("/static/"):
                    ic["src"] = prefix + ic["src"]
        body = json.dumps(mf, ensure_ascii=False).encode()
        return h._send(200, body, "application/manifest+json", extra=[("Cache-Control", "no-cache")])

    if p.startswith("/static/"):
        rel = unquote(p[len("/static/"):]).lstrip("/")
        segs = rel.split("/") if rel else []
        if not rel or ".." in segs or "\\" in rel or "\x00" in rel or any(s.startswith(".") for s in segs):
            return h._json(404, {"error": "not found"})
        static_root = os.path.realpath(os.path.join(here, "static"))
        fp = os.path.realpath(os.path.join(static_root, rel))
        if not (fp == static_root or fp.startswith(static_root + os.sep)) or not os.path.isfile(fp):
            return h._json(404, {"error": "not found"})
        ext = os.path.splitext(fp)[1].lower()
        ct = {
            ".json": "application/manifest+json" if os.path.basename(fp) == "manifest.json" else "application/json; charset=utf-8",
            ".js": "application/javascript; charset=utf-8",
            ".mjs": "application/javascript; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".woff2": "font/woff2",
            ".woff": "font/woff",
            ".ttf": "font/ttf",
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
            ".html": "text/html; charset=utf-8",
            ".svg": "image/svg+xml",
            ".ico": "image/x-icon",
            ".txt": "text/plain; charset=utf-8",
        }.get(ext, "application/octet-stream")
        try:
            with open(fp, "rb") as f:
                data = f.read()
            if _STUDIO_BUNDLE_NAME_RE.fullmatch(rel):
                cache = "public, max-age=31536000, immutable"
            elif rel in ("sw.js", "math-render.js", "artifact-preview.js", "app-studio.manifest.json"):
                cache = "no-cache"
            else:
                cache = "max-age=86400"
            hdrs_extra = [("Cache-Control", cache)]
            if rel == "sw.js":
                hdrs_extra.append(("Service-Worker-Allowed", (prefix + "/") if prefix else "/"))
            return h._send(200, data, ct, extra=hdrs_extra)
        except Exception:
            return h._json(404, {"error": "not found"})
        return None

    if p == "/healthz":
        boot_id = ctx._BOOT_ID
        if not h._auth():
            return h._json(200, {"ok": True, "bootId": boot_id})
        try:
            cur_srv_sig = ctx._files_signature(ctx._discover_watch_srv_files(here))
            cur_ui = ctx._max_mtime(ctx._WATCH_UI_FILES)
        except Exception:
            cur_srv_sig, cur_ui = ctx._BOOT_SRV_SIG, ctx._BOOT_UI_MTIME
        ui_ver_fn = ctx.get("_ui_version")
        if callable(ui_ver_fn):
            uv_studio, uv_classic = ui_ver_fn("studio"), ui_ver_fn("classic")
        else:
            uv_studio = _ui_version("studio", here=here, watch_ui_files=ctx._WATCH_UI_FILES)
            uv_classic = _ui_version("classic", here=here, watch_ui_files=ctx._WATCH_UI_FILES)
        acp = ctx.ACP
        return h._json(200, {
            "ok": True,
            "acp_ready": acp.ready,
            "bootId": boot_id,
            "modelsCount": len(acp.models),
            "loggedOut": bool(acp.logged_out),
            "uiMtime": cur_ui,
            "uiVersions": {"studio": uv_studio, "classic": uv_classic},
            "needsReload": cur_srv_sig != ctx._BOOT_SRV_SIG,
        })

    return UNHANDLED


def handle_get_authed(h, ctx, p, prefix):
    """Handle authenticated GET routes for proxy and uploads. Returns True if matched."""
    if p == "/xiaoguo":
        dest = (prefix + "/xiaoguo/") if prefix else "/xiaoguo/"
        return h._send(302, b"", "text/plain; charset=utf-8", extra=[("Location", dest)])
    if p.startswith("/xiaoguo/"):
        return proxy_xiaoguo(h, ctx, p[len("/xiaoguo"):])
    if p.startswith("/uploads/"):
        return serve_upload(h, ctx, p)
    return UNHANDLED


def handle_post(h, ctx, p):
    """Handle POST routes owned by pages_static. Returns True if matched."""
    if p == "/api/auth/session":
        h._drain_body()
        return h._send(
            200,
            json.dumps({"ok": True}, ensure_ascii=False),
            extra=[h._auth_cookie_header(h._prefix())],
        )
    if p == "/api/upload":
        return handle_upload(h, ctx)
    if p == "/api/ui/edition":
        b = h._body()
        ed = str(b.get("edition") or "studio").strip().lower()
        if ed not in ("studio", "classic"):
            return h._json(400, {"error": "edition must be studio or classic"})
        ctx.patch_settings({"uiEdition": ed}, mode="merge", prefix=h._prefix())
        return h._json(200, {"ok": True, "edition": ed})
    return UNHANDLED
