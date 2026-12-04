/**
 * Standalone HTTP API & Visualization Server for Xiaoguo TPS Panel.
 * Zero external dependencies (`node:http`, `node:crypto`).
 * Security hardening (Audit §4):
 * - Non-loopback binding requires `--token` / `XIAOGUO_PANEL_TOKEN` and a TLS certificate/key by default;
 *   plaintext remote HTTP is refused unless `allowInsecureHttp` (`--allow-insecure-http`) is explicitly passed
 *   for trusted LAN, encrypted VPN (Tailscale/WireGuard), or TLS-terminating reverse proxy backends.
 * - Browser auth via `POST /auth/login` -> `HttpOnly; SameSite=Strict` cookie + `303` redirect to `/`.
 * - Query-string `?token=` never authenticates and is stripped with a `303` on every route (the initial request can still appear in upstream access logs).
 * - Malformed cookies handled safely without throwing 500.
 * - Unified CSP (`object-src 'none'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'`),
 *   `Referrer-Policy: no-referrer`, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff` on ALL responses.
 */

import { createHash, timingSafeEqual } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { createServer as createHttpServer } from 'node:http';
import { createServer as createHttpsServer } from 'node:https';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { exportOverviewToCsv, exportOverviewToMarkdown, exportRequestsToCsv } from './exporter.mjs';
import { createStaticHost, makeEncodedBody, sendEncoded, sendJsonBody } from './http-utils.mjs';
import { TelemetryHub } from './telemetry-hub.mjs';
import {
  buildAllRequestRows,
  buildLegacyOverview,
  buildSessionDetail,
  buildSessionsView,
  buildSummaryView,
  buildSwarmView,
  parseScope,
  queryRequestRows,
  scopeKey,
} from './views.mjs';

const HERE = dirname(fileURLToPath(import.meta.url));
export const DIST_UI_DIR = join(HERE, '..', '..', 'dist', 'ui');
const PKG_VERSION = (() => {
  try {
    return JSON.parse(readFileSync(join(HERE, '..', '..', 'package.json'), 'utf8')).version || '0.0.0';
  } catch {
    return '0.0.0';
  }
})();
export const API_FEATURES = Object.freeze(['v2', 'sse', 'gzip', 'br', 'export-json', 'export-requests']);

const LOOPBACK_HOSTS = new Set(['127.0.0.1', 'localhost', '::1', '[::1]']);
const MAX_LOGIN_BODY_BYTES = 4096;

export function isLoopbackHost(host) {
  return LOOPBACK_HOSTS.has(String(host || '').trim().toLowerCase());
}

export function safeTokenEquals(provided, expected) {
  if (!expected || !provided) return false;
  const hA = createHash('sha256').update(String(provided)).digest();
  const hB = createHash('sha256').update(String(expected)).digest();
  return timingSafeEqual(hA, hB);
}

function isAllowedLoopbackHeader(hostHeader) {
  if (!hostHeader) return false;
  const raw = String(hostHeader).trim().toLowerCase();
  const hostOnly = raw.startsWith('[')
    ? raw.slice(0, raw.indexOf(']') + 1)
    : raw.split(':')[0];
  return LOOPBACK_HOSTS.has(hostOnly);
}

/**
 * Safely parse Cookie header without crashing on malformed percent-encoding.
 * @param {string} cookieHeader
 */
export function parseCookies(cookieHeader) {
  const out = {};
  for (const part of String(cookieHeader || '').split(';')) {
    const idx = part.indexOf('=');
    if (idx === -1) continue;
    const k = part.slice(0, idx).trim();
    const rawV = part.slice(idx + 1).trim();
    if (!k) continue;
    try {
      out[k] = decodeURIComponent(rawV);
    } catch {
      // Malformed percent-encoding: ignore safely rather than throwing 500
    }
  }
  return out;
}

function applySecurityHeaders(res, options = {}) {
  const ideWebview = Boolean(options.allowIdeWebview);
  const sameOriginFrame = Boolean(options.allowSameOriginFrame);
  const frameDirective = ideWebview
    ? "'self' vscode-webview:"
    : sameOriginFrame
      ? "'self'"
      : "'none'";
  res.setHeader('X-Content-Type-Options', 'nosniff');
  res.setHeader('Referrer-Policy', 'no-referrer');
  if (!ideWebview) {
    res.setHeader('X-Frame-Options', sameOriginFrame ? 'SAMEORIGIN' : 'DENY');
  }
  res.setHeader(
    'Content-Security-Policy',
    `default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'self'; font-src 'self'; worker-src 'self' blob:; manifest-src 'self'; object-src 'none'; frame-ancestors ${frameDirective}; base-uri 'self'; form-action 'self';`,
  );
}

function readFormBody(req, maxBytes = MAX_LOGIN_BODY_BYTES) {
  return new Promise((resolve, reject) => {
    let size = 0;
    let settled = false;
    const chunks = [];
    req.on('data', (chunk) => {
      if (settled) return;
      size += chunk.length;
      if (size > maxBytes) {
        settled = true;
        req.pause();
        reject(Object.assign(new Error('Payload too large'), { statusCode: 413 }));
        return;
      }
      chunks.push(chunk);
    });
    req.on('end', () => {
      if (settled) return;
      settled = true;
      resolve(Buffer.concat(chunks).toString('utf8'));
    });
    req.on('error', (err) => {
      if (settled) return;
      settled = true;
      reject(err);
    });
  });
}

function shouldUseSecureCookie(req, options) {
  if (options.secureCookie || req.socket?.encrypted) return true;
  const proto = String(req.headers['x-forwarded-proto'] || '').split(',')[0].trim().toLowerCase();
  return proto === 'https';
}

export function createPanelServer(options = {}) {
  const host = options.host || '127.0.0.1';
  const token = options.token || process.env.XIAOGUO_PANEL_TOKEN || '';
  const loopbackOnly = isLoopbackHost(host);

  if (!loopbackOnly && !token) {
    throw new Error(`Refusing to bind non-loopback host "${host}" without --token or XIAOGUO_PANEL_TOKEN.`);
  }
  const tlsCertPath = options.tlsCert || '';
  const tlsKeyPath = options.tlsKey || '';
  const allowInsecureHttp = Boolean(options.allowInsecureHttp);
  if (Boolean(tlsCertPath) !== Boolean(tlsKeyPath)) {
    throw new Error('TLS requires both tlsCert and tlsKey.');
  }
  if (!loopbackOnly && (!tlsCertPath || !tlsKeyPath) && !allowInsecureHttp) {
    throw new Error(
      `Refusing to bind non-loopback host "${host}" without TLS certificate and key (pass --allow-insecure-http only behind a TLS reverse proxy, VPN, or trusted LAN).`,
    );
  }

  const staticHost = createStaticHost(options.distDir || DIST_UI_DIR, {
    devMode: Boolean(options.devMode),
    requireAuth: Boolean(token),
  });
  const collectorOpts = {
    geminiRoot: options.geminiRoot,
    relayDir: options.relayDir,
    disableRelay: options.disableRelay,
    skipRelay: options.disableRelay,
    catalogPath: options.catalogPath,
  };
  /** @type {TelemetryHub | null} */
  let hub = null;
  const getHub = () => {
    if (!hub) hub = options.hub || new TelemetryHub({ collectorOpts, inline: Boolean(options.inlineCollector), ...(options.hubOptions || {}) });
    return hub;
  };
  /** @type {Set<import('node:http').ServerResponse>} */
  const sseClients = new Set();

  const makeServer = tlsCertPath
    ? (handler) => createHttpsServer({ cert: readFileSync(tlsCertPath), key: readFileSync(tlsKeyPath) }, handler)
    : (handler) => createHttpServer(handler);

  const server = makeServer(async (req, res) => {
    try {
      applySecurityHeaders(res, options);

      const url = new URL(req.url || '/', `http://${req.headers.host || '127.0.0.1'}`);

      if (url.searchParams.has('token')) {
        // Never authenticate from query tokens; clean them from browser history and every route, including APIs.
        url.searchParams.delete('token');
        const cleanLocation = `${url.pathname || '/'}${url.search}`;
        req.resume();
        res.writeHead(303, {
          Location: cleanLocation,
          'Cache-Control': 'no-store',
        });
        res.end();
        return;
      }

      if (loopbackOnly && !token && !isAllowedLoopbackHeader(req.headers.host)) {
        res.writeHead(403, { 'Content-Type': 'application/json; charset=utf-8' });
        res.end(JSON.stringify({ error: 'Forbidden Host header' }));
        return;
      }

      if (url.pathname === '/api/health' && (req.method === 'GET' || req.method === 'HEAD')) {
        sendJsonBody(req, res, {
          ok: true,
          name: 'xiaoguo-panel',
          version: PKG_VERSION,
          features: API_FEATURES,
          ui: staticHost.available() ? 'dist' : 'missing',
        });
        return;
      }

      if (token) {
        if (url.pathname === '/auth/login' && req.method === 'POST') {
          let body;
          try {
            body = await readFormBody(req);
          } catch (err) {
            const code = err?.statusCode === 413 ? 413 : 400;
            res.writeHead(code, {
              'Content-Type': 'text/html; charset=utf-8',
              'Cache-Control': 'no-store',
              Connection: 'close',
            });
            res.end(renderTokenPromptHtml(code === 413 ? '请求体过大（超过 4 KiB 限制）' : '请求格式无效'), () => {
              try { req.destroy(); } catch {}
            });
            return;
          }

          const params = new URLSearchParams(body);
          const submitted = String(params.get('token') || '').trim();
          if (!safeTokenEquals(submitted, token)) {
            res.writeHead(401, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' });
            res.end(renderTokenPromptHtml('Token 无效，请重试'));
            return;
          }

          const secureAttr = shouldUseSecureCookie(req, options) ? '; Secure' : '';
          res.writeHead(303, {
            Location: '/',
            'Set-Cookie': `xiaoguo_token=${encodeURIComponent(token)}; Path=/; HttpOnly; SameSite=Strict${secureAttr}`,
            'Cache-Control': 'no-store',
          });
          res.end();
          return;
        }

        if (url.pathname === '/auth/logout' && req.method === 'POST') {
          const secureAttr = shouldUseSecureCookie(req, options) ? '; Secure' : '';
          res.writeHead(303, {
            Location: '/',
            'Set-Cookie': `xiaoguo_token=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict${secureAttr}`,
            'Cache-Control': 'no-store',
          });
          res.end();
          return;
        }

        const authHeader = String(req.headers.authorization || '');
        const bearer = authHeader.startsWith('Bearer ') ? authHeader.slice(7).trim() : '';
        const headerToken = String(req.headers['x-xiaoguo-token'] || '').trim();
        const cookies = parseCookies(req.headers.cookie);
        const cookieToken = String(cookies.xiaoguo_token || '').trim();

        const matched = [bearer, headerToken, cookieToken].some((c) => safeTokenEquals(c, token));
        if (!matched) {
          if (url.pathname.startsWith('/api/')) {
            res.writeHead(401, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' });
            res.end(JSON.stringify({ error: 'Unauthorized: valid token required' }));
            return;
          }
          res.writeHead(401, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' });
          res.end(renderTokenPromptHtml());
          return;
        }
      }

      if (req.method !== 'GET' && req.method !== 'HEAD') {
        res.writeHead(405, { 'Content-Type': 'application/json; charset=utf-8' });
        res.end(JSON.stringify({ error: 'Method not allowed' }));
        return;
      }

      if (url.pathname === '/api/stream') {
        handleStream(req, res);
        return;
      }

      if (url.pathname.startsWith('/api/')) {
        await handleApi(req, res, url);
        return;
      }

      if (staticHost.handle(req, res, url.pathname)) return;

      res.writeHead(404, { 'Content-Type': 'application/json; charset=utf-8' });
      res.end(JSON.stringify({ error: 'Not found' }));
    } catch (err) {
      if (err?.statusCode === 400) {
        if (!res.headersSent) res.writeHead(400, { 'Content-Type': 'application/json; charset=utf-8' });
        res.end(JSON.stringify({ error: 'Bad request' }));
        return;
      }
      if (!options.quiet) console.error('[xiaoguo-panel] request failed:', err);
      if (!res.headersSent) res.writeHead(500, { 'Content-Type': 'application/json; charset=utf-8' });
      res.end(JSON.stringify({ error: 'Internal Server Error' }));
    }
  });

  /** Stable ETag: telemetry revision + route/filter key (+ minute bucket for time-sliding windows). */
  async function cachedJson(req, res, key, build) {
    const h = getHub();
    await h.getSnapshot();
    const minute = Math.floor(Date.now() / 60000);
    const fullKey = `${key}|${minute}`;
    const encoded = await h.derive(fullKey, async () => {
      const data = await build(h.snapshot, Date.now() / 1000);
      if (data === null) return null;
      const etag = `"${h.revision}-${createHash('sha1').update(fullKey).digest('hex').slice(0, 12)}"`;
      return makeEncodedBody(Buffer.from(JSON.stringify(data)), etag);
    });
    if (encoded === null) return false;
    sendEncoded(req, res, encoded, {
      contentType: 'application/json; charset=utf-8',
      cacheControl: token ? 'private, no-cache' : 'no-cache',
      vary: 'Accept-Encoding, Authorization, Cookie',
      extraHeaders: { 'X-Xiaoguo-Revision': h.revision },
    });
    return true;
  }

  function decodeSessionKey(raw) {
    try {
      return decodeURIComponent(raw);
    } catch {
      throw Object.assign(new Error('Malformed session key'), { statusCode: 400 });
    }
  }

  async function handleApi(req, res, url) {
    const scope = parseScope(url.searchParams);
    const sKey = scopeKey(scope);

    if (url.pathname === '/api/overview') {
      await cachedJson(req, res, `overview|${sKey}`, (snap, nowSec) => buildLegacyOverview(getHub(), snap, scope, nowSec));
      return;
    }

    if (url.pathname.startsWith('/api/session/') || url.pathname.startsWith('/api/v2/session/')) {
      const prefix = url.pathname.startsWith('/api/v2/') ? '/api/v2/session/' : '/api/session/';
      const sessionKey = decodeSessionKey(url.pathname.slice(prefix.length));
      const found = await cachedJson(req, res, `session|${sessionKey}`, (snap) => buildSessionDetail(getHub(), snap, sessionKey));
      if (!found) {
        res.writeHead(404, { 'Content-Type': 'application/json; charset=utf-8' });
        res.end(JSON.stringify({ error: 'Session not found' }));
      }
      return;
    }

    if (url.pathname === '/api/v2/summary') {
      await cachedJson(req, res, `summary|${sKey}`, (snap, nowSec) => buildSummaryView(getHub(), snap, scope, nowSec));
      return;
    }

    if (url.pathname === '/api/v2/requests') {
      const qKey = normalizedQuery(url.searchParams, ['q', 'model', 'provider', 'flag', 'sort', 'dir', 'offset', 'limit']);
      await cachedJson(req, res, `requests|${sKey}|${qKey}`, async (snap, nowSec) => {
        const h = getHub();
        const minute = Math.floor(nowSec / 60);
        const all = await h.derive(`requestRows|${sKey}|${minute}`, () => buildAllRequestRows(snap, scope, nowSec));
        return { generatedAt: Math.round(nowSec), revision: h.revision, ...queryRequestRows(all, url.searchParams) };
      });
      return;
    }

    if (url.pathname === '/api/v2/sessions') {
      const qKey = normalizedQuery(url.searchParams, ['q', 'sort', 'dir', 'limit']);
      await cachedJson(req, res, `sessions|${sKey}|${qKey}`, (snap) => buildSessionsView(snap, scope, url.searchParams));
      return;
    }

    if (url.pathname === '/api/v2/swarm') {
      await cachedJson(req, res, `swarm|${sKey}`, (snap) => buildSwarmView(snap, scope));
      return;
    }

    if (url.pathname === '/api/export') {
      const format = (url.searchParams.get('format') || 'md').toLowerCase();
      const view = url.searchParams.get('view') || 'overview';
      const h = getHub();
      const snap = await h.getSnapshot();
      const nowSec = Date.now() / 1000;
      const stamp = new Date().toISOString().slice(0, 16).replace(/[-:T]/g, '');
      let body;
      let ctype;
      let filename;
      if (view === 'requests') {
        const all = buildAllRequestRows(snap, scope, nowSec);
        const params = new URLSearchParams(url.searchParams);
        params.set('offset', '0');
        params.set('limit', '5000');
        const { rows } = queryRequestRows(all, params);
        if (format === 'json') {
          body = JSON.stringify({ filters: scope, rows }, null, 2);
          ctype = 'application/json; charset=utf-8';
          filename = `xiaoguo-requests-${stamp}.json`;
        } else {
          body = exportRequestsToCsv(rows);
          ctype = 'text/csv; charset=utf-8';
          filename = `xiaoguo-requests-${stamp}.csv`;
        }
      } else {
        const overview = await buildLegacyOverview(h, snap, scope, nowSec);
        if (format === 'csv') {
          body = exportOverviewToCsv(overview);
          ctype = 'text/csv; charset=utf-8';
          filename = 'xiaoguo-tps-report.csv';
        } else if (format === 'json') {
          body = JSON.stringify(overview, null, 2);
          ctype = 'application/json; charset=utf-8';
          filename = `xiaoguo-overview-${stamp}.json`;
        } else {
          body = exportOverviewToMarkdown(overview);
          ctype = 'text/markdown; charset=utf-8';
          filename = 'xiaoguo-tps-report.md';
        }
      }
      sendEncoded(req, res, makeEncodedBody(Buffer.from(body)), {
        contentType: ctype,
        cacheControl: 'private, no-store',
        vary: 'Accept-Encoding, Authorization, Cookie',
        extraHeaders: { 'Content-Disposition': `attachment; filename="${filename}"` },
      });
      return;
    }

    res.writeHead(404, { 'Content-Type': 'application/json; charset=utf-8' });
    res.end(JSON.stringify({ error: 'Not found' }));
  }

  /** SSE invalidation channel: `hello` / `revision` events + heartbeat. Clients refetch with ETags. */
  function handleStream(req, res) {
    const h = getHub();
    res.writeHead(200, {
      'Content-Type': 'text/event-stream; charset=utf-8',
      'Cache-Control': 'no-cache, no-transform',
      'X-Accel-Buffering': 'no',
      Connection: 'keep-alive',
    });
    if (req.method === 'HEAD') {
      res.end();
      return;
    }
    res.flushHeaders?.();
    let sentRevision = h.revision;
    const send = (event, data) => {
      if (!res.writableEnded) res.write(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`);
    };
    res.write('retry: 3000\n\n');
    send('hello', h.revisionInfo());
    const onRevision = (info) => {
      sentRevision = info.revision;
      send('revision', info);
    };
    h.on('revision', onRevision);
    const unwatch = h.addWatcher();
    h.getSnapshot().then(() => {
      if (h.revision && h.revision !== sentRevision) onRevision(h.revisionInfo());
    }).catch(() => {});
    const heartbeat = setInterval(() => {
      if (!res.writableEnded) res.write(`: hb ${Math.round(Date.now() / 1000)}\n\n`);
    }, options.sseHeartbeatMs || 15000);
    heartbeat.unref?.();
    const cleanup = () => {
      clearInterval(heartbeat);
      h.off('revision', onRevision);
      unwatch();
      sseClients.delete(res);
    };
    sseClients.add(res);
    req.on('close', cleanup);
    res.on('close', cleanup);
  }

  const originalClose = server.close.bind(server);
  server.close = (cb) => {
    for (const client of sseClients) {
      try { client.end(); } catch {}
    }
    sseClients.clear();
    if (hub) hub.close();
    hub = null;
    const result = originalClose(cb);
    server.closeIdleConnections?.();
    return result;
  };
  server.getTelemetryHub = getHub;

  return server;
}

function normalizedQuery(params, keys) {
  return keys.map((k) => `${k}=${String(params.get(k) ?? '').slice(0, 200)}`).join('&');
}

function escapeHtml(s) {
  return String(s || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function renderTokenPromptHtml(notice = '') {
  const errBanner = notice
    ? `<p style="margin:8px 0 0;font-size:12px;color:#f87171">${escapeHtml(notice)}</p>`
    : '';
  return `<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8"><title>Xiaoguo TPS Panel - Token Auth</title>
<style>body{font-family:system-ui,sans-serif;background:#0f1117;color:#e6edf3;display:grid;place-items:center;min-height:100vh;margin:0}
form{background:#161b22;border:1px solid #30363d;border-radius:12px;padding:24px;width:340px}
input,button{width:100%;box-sizing:border-box;padding:10px;border-radius:8px;margin-top:10px;font-size:14px}
input{background:#0d1117;border:1px solid #30363d;color:#e6edf3}
button{background:#2563eb;border:none;color:#fff;cursor:pointer;font-weight:600}</style></head>
<body><form method="POST" action="/auth/login">
  <h3 style="margin:0 0 8px">Xiaoguo TPS Panel</h3>
  <p style="margin:0;font-size:13px;color:#8b949e">请输入访问 Token（通过 POST 换取 HttpOnly Cookie）：</p>
  ${errBanner}
  <input type="password" name="token" placeholder="Access Token" required autofocus />
  <button type="submit">进入面板</button>
</form></body></html>`;
}
