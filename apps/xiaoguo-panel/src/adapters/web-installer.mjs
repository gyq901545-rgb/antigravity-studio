/**
 * Idempotent installer that mounts `/xiaoguo/*` reverse proxy, in-app modal drawer,
 * and clickable TPS Panel buttons into an `antigravity-web` installation.
 * Dry-run by default; pass `{ apply: true }` to write changes with `.bak-xiaoguo` backups.
 */

import { copyFileSync, existsSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

export function buildServerProxySnippet(port = 8787) {
  const safePort = Number.isInteger(Number(port)) && Number(port) > 0 ? Number(port) : 8787;
  return `    def _proxy_xiaoguo(self, sub_path):
        # xiaoguo-proxy-v2.1 (SSE streaming + gzip/br + HEAD + 3xx prefix rewrite)
        parsed_u = urlparse(self.path)
        target = (sub_path or "/") + (("?" + parsed_u.query) if parsed_u.query else "")
        method = self.command if self.command in ("GET", "HEAD") else "GET"
        is_stream = sub_path == "/api/stream" and method == "GET"
        fwd_headers = {}
        for h_name in ("accept", "if-none-match", "last-event-id", *( () if is_stream else ("accept-encoding",) )):
            val = self.headers.get(h_name)
            if val:
                fwd_headers[h_name] = val
        conn = None
        try:
            conn = http.client.HTTPConnection("127.0.0.1", ${safePort}, timeout=(120 if is_stream else 30))
            conn.request(method, target, headers=fwd_headers)
            resp = conn.getresponse()
            ctype = resp.getheader("Content-Type") or "application/octet-stream"
            if is_stream and resp.status == 200 and "text/event-stream" in ctype.lower():
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Cache-Control", "no-cache, no-transform")
                self.send_header("X-Accel-Buffering", "no")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Connection", "close")
                self.end_headers()
                while True:
                    chunk = resp.read1(4096) if hasattr(resp, "read1") else resp.read(1024)
                    if not chunk:
                        break
                    try:
                        self.wfile.write(chunk)
                        self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError, OSError):
                        break
                self.close_connection = True
                return
            body = b"" if method == "HEAD" else resp.read()
            if resp.status == 304:
                self.send_response(304)
                for h_name in ("etag", "cache-control", "vary", "x-content-type-options", "x-xiaoguo-revision"):
                    val = resp.getheader(h_name)
                    if val:
                        self.send_header(h_name, val)
                self.end_headers()
                return
            extra = []
            if resp.status in (301, 302, 303, 307, 308):
                loc = resp.getheader("location") or ""
                if loc.startswith("/") and not loc.startswith("//"):
                    xg_prefix = self._prefix() + "/xiaoguo"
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
                csp = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'self'; object-src 'none'; frame-ancestors 'self'; base-uri 'self'; form-action 'self';"
            extra.append(("content-security-policy", csp))
            return self._send(resp.status, body, ctype, extra=extra)
        except Exception as exc:
            err_msg = "小果 TPS 看板服务 (127.0.0.1:${safePort}) 暂不可用: %s" % type(exc).__name__
            if sub_path in ("/", "/index.html"):
                html = ("<!doctype html><meta charset='utf-8'><title>TPS 看板未就绪</title>"
                        "<body style='font-family:sans-serif;padding:32px;background:#0f172a;color:#e2e8f0'>"
                        "<h2>%s</h2><p>请确认 xiaoguo-panel 服务正在本机 ${safePort} 端口运行。</p></body>" % err_msg)
                return self._send(502, html.encode("utf-8"), "text/html; charset=utf-8")
            return self._json(502, {"error": err_msg})
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass`;
}

const MODAL_HTML = `<!-- 小果 TPS 看板页内浮窗 (零 iframe 原生 Shadow DOM，兼容严格 Nginx/CSP DENY) -->
<div class="panel" id="tpsPanel">
  <div class="box" style="max-width:96vw;width:1280px;height:90vh;max-height:92vh;display:flex;flex-direction:column">
    <div class="hd" style="flex:0 0 auto;gap:8px">
      <button class="btn ghost sm" id="tpsBackBtn" data-close="tpsPanel" style="width:auto;padding:4px 10px">← 返回对话</button>
      <b>⚡ 小果 TPS 看板</b>
      <span style="font-size:12px;color:var(--dim2)">多槽位 · 上下文拆解 · 掉缓存诊断</span>
      <span style="flex:1"></span>
      <button class="btn ghost sm" id="tpsPopBtn" style="width:auto;padding:4px 10px" title="在新标签页中独立打开">↗ 新窗</button>
      <button class="iconbtn" data-close="tpsPanel" title="关闭并返回对话">✕</button>
    </div>
    <div class="bd" style="padding:0;flex:1;overflow:hidden;min-height:0">
      <div id="tpsHost" style="width:100%;height:100%;overflow:auto;background:#0c0f14"></div>
    </div>
  </div>
</div>`;

const SCRIPT_SNIPPET = `  function xiaoguoTpsUrl(embed){
    const base = (window.__AGY_BASE__ || '').replace(/\\/+$/, '');
    return base + '/xiaoguo/' + (embed ? '?embed=1' : '');
  }
  async function openXiaoguoTpsPanel(){
    if (typeof ensureAuthCookie === 'function') await ensureAuthCookie().catch(()=>{});
    const modal = $('tpsPanel');
    const host = $('tpsHost');
    if (modal && host) {
      modal.classList.add('on');
      const base = (window.__AGY_BASE__ || '').replace(/\\/+$/, '');
      if (!host.__xiaoguoLoading && !host.__xiaoguoMounted) {
        host.__xiaoguoLoading = true;
        host.textContent = '正在加载小果 TPS 看板…';
        try {
          const mod = await import(base + '/xiaoguo/app.js');
          mod.mountXiaoguoPanel(host, {
            apiBase: base + '/xiaoguo/',
            embed: true,
            getHeaders: hdrs,
            isVisible: () => modal.classList.contains('on'),
            onClose: () => modal.classList.remove('on'),
          });
        } catch (err) {
          host.textContent = '加载失败，请刷新页面或点右上角「↗ 新窗」打开。';
        } finally {
          host.__xiaoguoLoading = false;
        }
      } else if (host.__xiaoguoApi) {
        host.__xiaoguoApi.refresh();
      }
      return;
    }
    window.open(xiaoguoTpsUrl(false), '_blank', 'noopener');
  }
  if ($('tpsBtn')) $('tpsBtn').onclick = openXiaoguoTpsPanel;
  if ($('tpsTopBtn')) $('tpsTopBtn').onclick = openXiaoguoTpsPanel;
  if ($('tpsPopBtn')) $('tpsPopBtn').onclick = () => window.open(xiaoguoTpsUrl(false), '_blank', 'noopener');
  window.addEventListener('message', (ev) => {
    if (ev.origin !== window.location.origin) return;
    if (ev.data && ev.data.type === 'xiaoguo-close' && $('tpsPanel')) {
      $('tpsPanel').classList.remove('on');
    }
  });`;

function patchServerPy(text, port) {
  let next = text;
  let changed = false;

  if (!next.includes('import http.client')) {
    const anchor = 'import hashlib\n';
    if (!next.includes(anchor)) return { text, changed: false, reason: 'missing import hashlib anchor' };
    next = next.replace(anchor, 'import hashlib\nimport http.client\n', 1);
    changed = true;
  }

  if (!next.includes('def _proxy_xiaoguo(')) {
    const prefixAnchor = '    def _prefix(self):\n        raw = (self.headers.get("X-Forwarded-Prefix") or "").strip().rstrip("/")\n        if raw and re.fullmatch(r"(?:/[A-Za-z0-9_-]+)+", raw):\n            return raw\n        return ""';
    if (!next.includes(prefixAnchor)) return { text, changed: false, reason: 'missing _prefix anchor' };
    next = next.replace(prefixAnchor, `${prefixAnchor}\n\n${buildServerProxySnippet(port)}`, 1);
    changed = true;
  } else if (!next.includes('# xiaoguo-proxy-v2.1')) {
    const existingRe = /    def _proxy_xiaoguo\(self, sub_path\):[\s\S]*?(?=\n    def |\nclass |\n# ===|$)/;
    if (existingRe.test(next)) {
      next = next.replace(existingRe, buildServerProxySnippet(port));
      changed = true;
    }
  }

  if (!next.includes('p.startswith("/xiaoguo/")')) {
    const routeAnchor = '        if not self._auth():\n            return self._json(401, {"error": "token 无效"})\n';
    if (!next.includes(routeAnchor)) return { text, changed: false, reason: 'missing do_GET auth anchor' };
    const replacement = `${routeAnchor}        if p == "/xiaoguo":
            dest = (prefix + "/xiaoguo/") if prefix else "/xiaoguo/"
            return self._send(302, b"", "text/plain; charset=utf-8", extra=[("Location", dest)])
        if p.startswith("/xiaoguo/"):
            return self._proxy_xiaoguo(p[len("/xiaoguo"):])
`;
    next = next.replace(routeAnchor, replacement, 1);
    changed = true;
  }

  return { text: next, changed, reason: changed ? 'patched' : 'already installed' };
}

function patchWebHtml(text) {
  let next = text;
  let changed = false;

  if (!next.includes('id="tpsBtn"')) {
    const sideAnchor = '<button class="btn ghost sm" id="accountQuotaBtn"';
    const idx = next.indexOf(sideAnchor);
    if (idx >= 0) {
      const lineEnd = next.indexOf('\n', idx);
      if (lineEnd >= 0) {
        const btn = '\n    <button class="btn ghost sm" id="tpsBtn" style="min-height:40px;font-size:13.5px" title="直接在当前页面打开小果 TPS 与上下文诊断看板">⚡ TPS 看板</button>';
        next = next.slice(0, lineEnd) + btn + next.slice(lineEnd);
        changed = true;
      }
    }
  }

  if (!next.includes('id="tpsTopBtn"')) {
    const topAnchor = '<button class="iconbtn" id="wbTopBtn"';
    const idx = next.indexOf(topAnchor);
    if (idx >= 0) {
      const lineEnd = next.indexOf('\n', idx);
      if (lineEnd >= 0) {
        const btn = '\n    <button class="iconbtn" id="tpsTopBtn" title="打开小果 TPS 看板" style="font-size:15px">⚡</button>';
        next = next.slice(0, lineEnd) + btn + next.slice(lineEnd);
        changed = true;
      }
    }
  }

  const oldModalRe = /<!-- 小果 TPS 看板页内浮窗 -->[\s\S]*?<\/div>\s*<\/div>\s*<\/div>/;
  if (!next.includes('id="tpsPanel"')) {
    const modalAnchor = '<!-- 用量面板 -->';
    if (next.includes(modalAnchor)) {
      next = next.replace(modalAnchor, `${MODAL_HTML}\n\n${modalAnchor}`, 1);
      changed = true;
    }
  } else if (next.includes('id="tpsFrame"') && oldModalRe.test(next)) {
    next = next.replace(oldModalRe, MODAL_HTML);
    changed = true;
  }

  const handlerAnchor = "  $('usageBtn').onclick = openUsage;";
  if (!next.includes("mountXiaoguoPanel")) {
    const oldAnyBlockRe = /  function (?:xiaoguoTpsUrl|openXiaoguoTpsPanel)\([\s\S]*?(?:window\.addEventListener\('message'[\s\S]*?\}\);|if \(\$\('tpsTopBtn'\)\) \$\('tpsTopBtn'\)\.onclick = openXiaoguoTpsPanel;)/;
    if (oldAnyBlockRe.test(next)) {
      next = next.replace(oldAnyBlockRe, SCRIPT_SNIPPET);
      changed = true;
    } else if (next.includes(handlerAnchor)) {
      next = next.replace(handlerAnchor, `${handlerAnchor}\n${SCRIPT_SNIPPET}`, 1);
      changed = true;
    }
  }

  return { text: next, changed, reason: changed ? 'patched' : 'already installed' };
}

export function installIntoAntigravityWeb({ webDir = '/srv/antigravity-web', port = 8787, apply = false } = {}) {
  const results = [];
  const serverPy = join(webDir, 'server.py');
  if (!existsSync(serverPy)) {
    return { found: false, webDir, results: [{ file: serverPy, status: 'missing', reason: 'antigravity-web server.py not found' }] };
  }

  const applyOne = (filePath, patchFn) => {
    if (!existsSync(filePath)) return;
    const before = readFileSync(filePath, 'utf8');
    const res = patchFn(before);
    if (!res.changed) {
      results.push({ file: filePath, status: res.reason === 'already installed' ? 'unchanged' : 'skipped', reason: res.reason });
      return;
    }
    if (!apply) {
      results.push({ file: filePath, status: 'would-update', reason: 'dry-run' });
      return;
    }
    copyFileSync(filePath, `${filePath}.bak-xiaoguo`);
    writeFileSync(filePath, res.text, 'utf8');
    results.push({ file: filePath, status: 'updated', reason: 'backup created (.bak-xiaoguo)' });
  };

  applyOne(serverPy, (t) => patchServerPy(t, port));
  applyOne(join(webDir, 'index.html'), patchWebHtml);
  applyOne(join(webDir, 'index_classic.html'), patchWebHtml);

  return { found: true, webDir, results };
}
