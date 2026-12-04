import assert from 'node:assert/strict';
import { execFileSync, spawnSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import http from 'node:http';
import https from 'node:https';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { createPanelServer } from '../src/server/standalone.mjs';

const HAS_OPENSSL = spawnSync('openssl', ['version'], { stdio: 'ignore' }).status === 0;

function assertSecurityHeaders(headers, label) {
  const csp = headers.get('content-security-policy') || '';
  assert.match(csp, /object-src 'none'/, `${label}: missing object-src 'none'`);
  assert.match(csp, /frame-ancestors 'none'/, `${label}: missing frame-ancestors 'none'`);
  assert.equal(headers.get('referrer-policy'), 'no-referrer', `${label}: missing Referrer-Policy`);
  assert.equal(headers.get('x-frame-options'), 'DENY', `${label}: missing X-Frame-Options`);
  assert.equal(headers.get('x-content-type-options'), 'nosniff', `${label}: missing X-Content-Type-Options`);
}

function rawHttpRequest({ port, method, path, headers = {}, body = '' }) {
  return new Promise((resolve, reject) => {
    const req = http.request({ host: '127.0.0.1', port, method, path, headers }, (res) => {
      const chunks = [];
      res.on('data', (c) => chunks.push(c));
      res.on('end', () => {
        const hdrs = new Map();
        for (const [k, v] of Object.entries(res.headers)) {
          hdrs.set(k.toLowerCase(), Array.isArray(v) ? v.join('; ') : String(v));
        }
        resolve({ status: res.statusCode, headers: hdrs, body: Buffer.concat(chunks).toString('utf8') });
      });
    });
    req.on('error', reject);
    if (body) req.write(body);
    req.end();
  });
}

function createFixtureDist() {
  const dir = mkdtempSync(join(tmpdir(), 'xiaoguo-dist-'));
  mkdirSync(join(dir, 'assets'), { recursive: true });
  writeFileSync(join(dir, 'index.html'), '<!doctype html><html lang="zh-CN"><body><div id="app"></div><script type="module" src="./assets/standalone-1a2b3c.js"></script></body></html>', 'utf8');
  writeFileSync(join(dir, 'app.js'), 'export function mountXiaoguoPanel() { return { refresh() {}, destroy() {} }; }\n', 'utf8');
  writeFileSync(join(dir, 'assets', 'standalone-1a2b3c.js'), `console.log(${JSON.stringify('x'.repeat(2048))});\n`, 'utf8');
  return dir;
}

test('server enforces non-loopback token, ?token= 303 strip, 413 body cap, and unified headers across all status codes', async () => {
  assert.throws(() => {
    createPanelServer({ host: '0.0.0.0', token: 'remote-secret' });
  }, /without TLS certificate and key/);
  assert.throws(() => {
    createPanelServer({ host: '0.0.0.0' });
  }, /without --token/);

  const distDir = createFixtureDist();
  const srv = createPanelServer({
    host: '127.0.0.1',
    token: 'super-secret-123',
    geminiRoot: '/nonexistent-xiaoguo-test-gemini',
    disableRelay: true,
    distDir,
    inlineCollector: true,
  });

  await new Promise((resolve) => srv.listen(0, '127.0.0.1', resolve));
  const { port } = srv.address();
  const baseUrl = `http://127.0.0.1:${port}`;

  try {
    // 1. 401 on malformed Cookie
    const badCookieRes = await fetch(`${baseUrl}/api/overview`, {
      headers: { Cookie: 'xiaoguo_token=%E0%A4%A; other=%' },
    });
    assert.equal(badCookieRes.status, 401);
    assertSecurityHeaders(badCookieRes.headers, '401');

    // 2. 303 strip on /?token=... without setting Cookie or authenticating
    const queryRes = await fetch(`${baseUrl}/?token=super-secret-123`, { redirect: 'manual' });
    assert.equal(queryRes.status, 303);
    assert.equal(queryRes.headers.get('location'), '/');
    assert.equal(queryRes.headers.get('set-cookie'), null);
    assertSecurityHeaders(queryRes.headers, '303-strip');

    // API paths also strip query tokens before returning auth status; token never authenticates.
    const queryApiRes = await fetch(`${baseUrl}/api/overview?token=super-secret-123&range=7d`, { redirect: 'manual' });
    assert.equal(queryApiRes.status, 303);
    assert.equal(queryApiRes.headers.get('location'), '/api/overview?range=7d');
    assert.equal(queryApiRes.headers.get('set-cookie'), null);
    assertSecurityHeaders(queryApiRes.headers, '303-api-strip');

    // 3. 413 on oversized POST /auth/login body (> 4096 bytes)
    const oversized = `token=${'a'.repeat(5000)}`;
    const res413 = await rawHttpRequest({
      port,
      method: 'POST',
      path: '/auth/login',
      headers: {
        'Content-Type': 'application/x-www-form-urlencoded',
        'Content-Length': String(Buffer.byteLength(oversized)),
      },
      body: oversized,
    });
    assert.equal(res413.status, 413);
    assertSecurityHeaders(res413.headers, '413');

    // 4. 303 login on valid POST /auth/login
    const loginRes = await fetch(`${baseUrl}/auth/login`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
      body: 'token=super-secret-123',
      redirect: 'manual',
    });
    assert.equal(loginRes.status, 303);
    assert.equal(loginRes.headers.get('location'), '/');
    assertSecurityHeaders(loginRes.headers, '303-login');
    const cookiePair = (loginRes.headers.get('set-cookie') || '').split(';')[0];
    assert.match(cookiePair, /xiaoguo_token=super-secret-123/);

    const authenticatedApiQuery = await fetch(`${baseUrl}/api/overview?range=7d&token=super-secret-123`, {
      headers: { Cookie: cookiePair },
      redirect: 'manual',
    });
    assert.equal(authenticatedApiQuery.status, 303);
    assert.equal(authenticatedApiQuery.headers.get('location'), '/api/overview?range=7d');
    assert.equal(authenticatedApiQuery.headers.get('set-cookie'), null);
    assertSecurityHeaders(authenticatedApiQuery.headers, '303-authenticated-api-strip');

    // 5. 200 on authenticated GET /api/overview and GET /
    const res200Api = await fetch(`${baseUrl}/api/overview`, { headers: { Cookie: cookiePair } });
    assert.equal(res200Api.status, 200);
    assertSecurityHeaders(res200Api.headers, '200-api');

    const res200Html = await fetch(`${baseUrl}/`, { headers: { Cookie: cookiePair } });
    assert.equal(res200Html.status, 200);
    assertSecurityHeaders(res200Html.headers, '200-html');

    // 6. 404 on unknown route
    const res404 = await fetch(`${baseUrl}/api/does-not-exist`, { headers: { Cookie: cookiePair } });
    assert.equal(res404.status, 404);
    assertSecurityHeaders(res404.headers, '404');

    // 7. Malformed percent-encoded session path returns 400 with unified headers (D3)
    const res400 = await rawHttpRequest({
      port,
      method: 'GET',
      path: '/api/session/%',
      headers: { Cookie: cookiePair },
    });
    assert.equal(res400.status, 400);
    assertSecurityHeaders(res400.headers, '400');

    // 8. 405 on unsupported method
    const res405 = await fetch(`${baseUrl}/api/overview`, { method: 'DELETE', headers: { Cookie: cookiePair } });
    assert.equal(res405.status, 405);
    assertSecurityHeaders(res405.headers, '405');
  } finally {
    await new Promise((resolve) => srv.close(resolve));
    rmSync(distDir, { recursive: true, force: true });
  }

  // 8. 403 on bad Host header in loopback mode without token
  const noTokSrv = createPanelServer({
    host: '127.0.0.1',
    geminiRoot: '/nonexistent-xiaoguo-test-gemini',
    disableRelay: true,
  });
  await new Promise((resolve) => noTokSrv.listen(0, '127.0.0.1', resolve));
  const { port: p2 } = noTokSrv.address();
  try {
    const res403 = await rawHttpRequest({
      port: p2,
      method: 'GET',
      path: '/api/overview',
      headers: { Host: 'evil.example' },
    });
    assert.equal(res403.status, 403);
    assertSecurityHeaders(res403.headers, '403');
  } finally {
    await new Promise((resolve) => noTokSrv.close(resolve));
  }
});

test('non-loopback HTTPS listener sets Secure authentication cookies', { skip: !HAS_OPENSSL }, async () => {
  const root = mkdtempSync(join(tmpdir(), 'xiaoguo-tls-test-'));
  let srv;
  try {
    const certPath = join(root, 'cert.pem');
    const keyPath = join(root, 'key.pem');
    execFileSync('openssl', [
      'req', '-x509', '-newkey', 'rsa:2048', '-nodes',
      '-keyout', keyPath, '-out', certPath, '-days', '1', '-subj', '/CN=localhost',
    ], { stdio: 'ignore' });

    srv = createPanelServer({
      host: '0.0.0.0',
      token: 'tls-test-token',
      tlsCert: certPath,
      tlsKey: keyPath,
      geminiRoot: '/nonexistent-xiaoguo-test-gemini',
      disableRelay: true,
    });
    assert.ok(srv instanceof https.Server, 'remote listener must be an HTTPS server');
    await new Promise((resolve) => srv.listen(0, '127.0.0.1', resolve));

    const { port } = srv.address();
    const response = await new Promise((resolve, reject) => {
      const req = https.request({
        hostname: '127.0.0.1',
        port,
        method: 'POST',
        path: '/auth/login',
        rejectUnauthorized: false,
        headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
      }, (res) => {
        res.resume();
        res.on('end', () => resolve(res));
      });
      req.on('error', reject);
      req.end('token=tls-test-token');
    });

    assert.equal(response.statusCode, 303);
    assert.equal(response.headers.location, '/');
    const secureCookie = Array.isArray(response.headers['set-cookie'])
      ? response.headers['set-cookie'].join('; ')
      : String(response.headers['set-cookie'] || '');
    assert.match(secureCookie, /; Secure(?:;|$)/);
    const headers = new Map(Object.entries(response.headers).map(([k, v]) => [k.toLowerCase(), String(v)]));
    assertSecurityHeaders(headers, 'https-login');
  } finally {
    if (srv?.listening) await new Promise((resolve) => srv.close(resolve));
    rmSync(root, { recursive: true, force: true });
  }
});

test('non-loopback HTTP requires explicit allowInsecureHttp opt-in and still enforces token auth', async () => {
  assert.throws(() => {
    createPanelServer({ host: '0.0.0.0', token: 'secret-1', allowInsecureHttp: false });
  }, /without TLS certificate and key/);

  // Even with allowInsecureHttp, token is still mandatory
  assert.throws(() => {
    createPanelServer({ host: '0.0.0.0', allowInsecureHttp: true });
  }, /without --token/);

  const srv = createPanelServer({
    host: '0.0.0.0',
    token: 'lan-secret',
    allowInsecureHttp: true,
    geminiRoot: '/nonexistent-xiaoguo-test-gemini',
    disableRelay: true,
  });
  assert.ok(srv instanceof http.Server, 'allowInsecureHttp listener should be HTTP server');
  await new Promise((resolve) => srv.listen(0, '127.0.0.1', resolve));
  const { port } = srv.address();
  try {
    const unauth = await fetch(`http://127.0.0.1:${port}/api/overview`);
    assert.equal(unauth.status, 401);

    const auth = await fetch(`http://127.0.0.1:${port}/api/overview`, {
      headers: { Authorization: 'Bearer lan-secret' },
    });
    assert.equal(auth.status, 200);

    // Behind TLS reverse proxy (X-Forwarded-Proto: https), login cookie gets Secure attribute
    const proxiedLogin = await fetch(`http://127.0.0.1:${port}/auth/login`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/x-www-form-urlencoded',
        'X-Forwarded-Proto': 'https',
      },
      body: 'token=lan-secret',
      redirect: 'manual',
    });
    assert.equal(proxiedLogin.status, 303);
    const cookie = proxiedLogin.headers.get('set-cookie') || '';
    assert.match(cookie, /; Secure(?:;|$)/);
  } finally {
    await new Promise((resolve) => srv.close(resolve));
  }
});

test('server supports allowSameOriginFrame for in-app modal embedding while keeping default DENY', async () => {
  const distDir = createFixtureDist();
  const embeddedSrv = createPanelServer({
    host: '127.0.0.1',
    allowSameOriginFrame: true,
    geminiRoot: '/nonexistent-xiaoguo-test-gemini',
    disableRelay: true,
    distDir,
    inlineCollector: true,
  });
  await new Promise((resolve) => embeddedSrv.listen(0, '127.0.0.1', resolve));
  const { port } = embeddedSrv.address();
  try {
    const res = await fetch(`http://127.0.0.1:${port}/`);
    assert.equal(res.status, 200);
    assert.equal(res.headers.get('x-frame-options'), 'SAMEORIGIN');
    assert.match(res.headers.get('content-security-policy') || '', /frame-ancestors 'self'/);
    const html = await res.text();
    assert.ok(html.includes('id="app"'));
  } finally {
    await new Promise((resolve) => embeddedSrv.close(resolve));
    rmSync(distDir, { recursive: true, force: true });
  }
});
