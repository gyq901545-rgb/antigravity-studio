/**
 * HTTP response helpers: negotiated gzip/brotli compression (zero deps) and the `dist/ui` static host.
 * Static routing is an allowlist (fixed entry names + `/assets/<hashed-name>.<ext>`), so traversal is impossible.
 */

import { createHash } from 'node:crypto';
import { existsSync, readFileSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { brotliCompressSync, constants as zc, gzipSync } from 'node:zlib';

const MIN_COMPRESS_BYTES = 1024;

export function pickEncoding(req) {
  const ae = String(req.headers['accept-encoding'] || '').toLowerCase();
  if (/\bbr\b/.test(ae)) return 'br';
  if (/\bgzip\b/.test(ae)) return 'gzip';
  return '';
}

export function compress(buf, encoding) {
  if (encoding === 'br') {
    return brotliCompressSync(buf, { params: { [zc.BROTLI_PARAM_QUALITY]: 5, [zc.BROTLI_PARAM_SIZE_HINT]: buf.length } });
  }
  if (encoding === 'gzip') return gzipSync(buf, { level: 6 });
  return buf;
}

/**
 * A cacheable encoded body: raw bytes + lazily memoized compressed variants.
 * @param {Buffer} raw
 */
export function makeEncodedBody(raw, etag = '') {
  const variants = new Map();
  return {
    raw,
    etag: etag || `"${createHash('sha1').update(raw).digest('hex').slice(0, 20)}"`,
    get(encoding) {
      if (!encoding || raw.length < MIN_COMPRESS_BYTES) return { body: raw, encoding: '' };
      if (!variants.has(encoding)) variants.set(encoding, compress(raw, encoding));
      return { body: variants.get(encoding), encoding };
    },
  };
}

function etagMatches(req, etag) {
  const inm = String(req.headers['if-none-match'] || '');
  if (!inm) return false;
  return inm.split(',').map((s) => s.trim().replace(/^W\//, '')).includes(etag);
}

/**
 * Send an encoded body with conditional GET + content negotiation.
 * @param {import('node:http').IncomingMessage} req
 * @param {import('node:http').ServerResponse} res
 */
export function sendEncoded(req, res, encoded, { contentType, cacheControl = 'no-cache', vary = 'Accept-Encoding', status = 200, extraHeaders = {} } = {}) {
  const common = { ETag: encoded.etag, 'Cache-Control': cacheControl, Vary: vary, ...extraHeaders };
  if (status === 200 && etagMatches(req, encoded.etag)) {
    res.writeHead(304, common);
    res.end();
    return;
  }
  const { body, encoding } = encoded.get(pickEncoding(req));
  const headers = { 'Content-Type': contentType, 'Content-Length': body.length, ...common };
  if (encoding) headers['Content-Encoding'] = encoding;
  res.writeHead(status, headers);
  res.end(req.method === 'HEAD' ? undefined : body);
}

export function sendJsonBody(req, res, data, opts = {}) {
  const raw = Buffer.from(JSON.stringify(data));
  sendEncoded(req, res, makeEncodedBody(raw, opts.etag), { contentType: 'application/json; charset=utf-8', ...opts });
}

const CONTENT_TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'application/javascript; charset=utf-8',
  '.mjs': 'application/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.ico': 'image/x-icon',
  '.woff2': 'font/woff2',
  '.json': 'application/json; charset=utf-8',
  '.webmanifest': 'application/manifest+json; charset=utf-8',
  '.txt': 'text/plain; charset=utf-8',
};

const ENTRY_FILES = new Map([
  ['/', 'index.html'],
  ['/index.html', 'index.html'],
  ['/app.js', 'app.js'],
  ['/manifest.webmanifest', 'manifest.webmanifest'],
  ['/icon.svg', 'icon.svg'],
  ['/favicon.ico', 'icon.svg'],
]);
const ASSET_RE = /^\/assets\/([A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*\.(js|css|svg|png|woff2|json))$/;

export function createStaticHost(distDir, { devMode = false, requireAuth = false } = {}) {
  const cache = new Map();

  function load(rel) {
    const abs = join(distDir, rel);
    let mtimeMs = 0;
    if (devMode) {
      try {
        mtimeMs = statSync(abs).mtimeMs;
      } catch {
        return null;
      }
    }
    const hit = cache.get(rel);
    if (hit && (!devMode || hit.mtimeMs === mtimeMs)) return hit;
    if (!existsSync(abs)) return null;
    const entry = { mtimeMs, encoded: makeEncodedBody(readFileSync(abs)) };
    cache.set(rel, entry);
    return entry;
  }

  return {
    available() {
      return existsSync(join(distDir, 'index.html')) && existsSync(join(distDir, 'app.js'));
    },
    /** @returns {boolean} true when the request was handled */
    handle(req, res, pathname) {
      const rawPath = String(req.url || '').split('?')[0];
      if (/(?:^|\/)\.\.(?:\/|$)|%2e%2e/i.test(rawPath)) return false;
      let rel = ENTRY_FILES.get(pathname);
      let immutable = false;
      if (!rel) {
        const m = ASSET_RE.exec(pathname);
        if (!m || m[1].includes('..')) return false;
        rel = join('assets', m[1]);
        immutable = true;
      }
      const entry = load(rel);
      if (!entry) {
        if (rel === 'index.html' || rel === 'app.js') {
          res.writeHead(503, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' });
          res.end('<!doctype html><meta charset="utf-8"><title>xiaoguo-panel</title><p>前端构建产物缺失：请在项目目录运行 <code>npm install &amp;&amp; npm run build</code>。</p>');
          return true;
        }
        return false;
      }
      const ext = rel.slice(rel.lastIndexOf('.'));
      sendEncoded(req, res, entry.encoded, {
        contentType: CONTENT_TYPES[ext] || 'application/octet-stream',
        cacheControl: immutable && !devMode
          ? `${requireAuth ? 'private' : 'public'}, max-age=31536000, immutable`
          : (requireAuth ? 'private, no-cache' : 'no-cache'),
        vary: requireAuth ? 'Accept-Encoding, Authorization, Cookie' : 'Accept-Encoding',
      });
      return true;
    },
  };
}
