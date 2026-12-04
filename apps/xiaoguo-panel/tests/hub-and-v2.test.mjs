import assert from 'node:assert/strict';
import { spawn, spawnSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import http from 'node:http';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import test from 'node:test';
import { brotliDecompressSync, gunzipSync } from 'node:zlib';
import { withReadOnlySqlite } from '../src/adapters/antigravity-sqlite.mjs';
import { buildSwarmTree, resolveSwarmParents } from '../src/adapters/collector.mjs';
import { buildOverview, localIsoKey } from '../src/core/tps-engine.mjs';
import { createPanelServer } from '../src/server/standalone.mjs';
import { TelemetryHub } from '../src/server/telemetry-hub.mjs';

function makeFixtureWorkspace() {
  const root = mkdtempSync(join(tmpdir(), 'xiaoguo-m1-'));
  const geminiRoot = join(root, 'gemini');
  const distDir = join(root, 'dist');
  mkdirSync(join(distDir, 'assets'), { recursive: true });
  writeFileSync(join(distDir, 'index.html'), '<!doctype html><div id="app"></div>\n', 'utf8');
  writeFileSync(join(distDir, 'app.js'), 'export function mountXiaoguoPanel() {}\n', 'utf8');
  writeFileSync(join(distDir, 'assets', 'chunk-ab12cd.js'), `export const payload = ${JSON.stringify('a'.repeat(4096))};\n`, 'utf8');

  const logDir = join(geminiRoot, 'antigravity-cli', 'brain', 'sess-alpha', '.system_generated', 'logs');
  mkdirSync(logDir, { recursive: true });
  const now = new Date();
  const t0 = new Date(now.getTime() - 20_000).toISOString();
  const t1 = new Date(now.getTime() - 18_000).toISOString();
  const t2 = new Date(now.getTime() - 14_000).toISOString();
  writeFileSync(join(logDir, 'transcript.jsonl'), [
    JSON.stringify({ type: 'USER_INPUT', step_index: 0, created_at: t0 }),
    JSON.stringify({
      type: 'PLANNER_RESPONSE',
      step_index: 1,
      created_at: t1,
      model: 'gemini-4-hydrogen-high',
      input_tokens: 1500,
      cache_read_tokens: 8500,
      output_tokens: 400,
    }),
    JSON.stringify({ type: 'GENERIC', step_index: 2, created_at: t2 }),
  ].join('\n'), 'utf8');

  return { root, geminiRoot, distDir, logDir };
}

function rawGet(port, path, headers = {}) {
  return new Promise((resolve, reject) => {
    const req = http.request({ host: '127.0.0.1', port, method: 'GET', path, headers }, (res) => {
      const chunks = [];
      res.on('data', (c) => chunks.push(c));
      res.on('end', () => resolve({ status: res.statusCode, headers: res.headers, body: Buffer.concat(chunks) }));
    });
    req.on('error', reject);
    req.end();
  });
}

test('Swarm tree cuts self-references, 2-cycles, 3-cycles, and over-deep chains without throwing', () => {
  const summaries = [
    { key: 'self', parentSessionId: 'self', agentName: 'self-bot' },
    { key: 'a', parentSessionId: 'b', agentName: 'bot-a' },
    { key: 'b', parentSessionId: 'a', agentName: 'bot-b' },
    { key: 'c1', parentSessionId: 'c3', agentName: 'c1' },
    { key: 'c2', parentSessionId: 'c1', agentName: 'c2' },
    { key: 'c3', parentSessionId: 'c2', agentName: 'c3' },
  ];
  const parents = resolveSwarmParents(summaries);
  assert.equal(parents.has('self'), false);
  const tree = buildSwarmTree(summaries);
  const json = JSON.stringify(tree);
  assert.ok(json.length > 20, 'acyclic swarm tree must serialize cleanly');

  // Deep chain > SWARM_MAX_DEPTH (32)
  const deep = Array.from({ length: 40 }, (_, i) => ({
    key: `n${i}`,
    parentSessionId: i > 0 ? `n${i - 1}` : '',
    agentName: `agent-${i}`,
  }));
  const deepTree = buildSwarmTree(deep);
  assert.ok(deepTree.length >= 2, 'over-deep chain should be cut into a new root');
  assert.doesNotThrow(() => JSON.stringify(deepTree));
});

test('localIsoKey and heatmap respect client tzOffsetMin instead of UTC day cutoff', () => {
  // 2026-12-03T03:00:00Z is 2026-12-02T19:00:00 in UTC-8 (tzOffsetMin = 480)
  const ts = Date.parse('2026-12-03T03:00:00Z') / 1000;
  assert.equal(localIsoKey(ts, 0).slice(0, 10), '2026-12-03');
  assert.equal(localIsoKey(ts, 480).slice(0, 10), '2026-12-02');

  const overviewUtc = buildOverview({
    sessions: [{ key: 's1', slot: 'slot-1', source: 'official' }],
    turns: [{
      sessionKey: 's1', slot: 'slot-1', source: 'official', canonicalModel: 'm1', modelLabel: 'M1', modelFamily: 'M',
      ts, inputUncached: 100, cacheRead: 900, outputTokens: 200, totalTokens: 1200, costUsd: 0.01, savedUsd: 0.02,
      decodeTps: 100, visibleDecodeTps: 100, e2eTps: 80, ttftSec: 1, streamSec: 2, cacheHitPct: 90,
      eligibleDecode: true, eligibleE2e: true, hasThinkingSplit: false, thinkingTokens: null,
    }],
    nowSec: ts + 60,
    tzOffsetMin: 0,
  });
  const overviewPst = buildOverview({
    sessions: [{ key: 's1', slot: 'slot-1', source: 'official' }],
    turns: [{
      sessionKey: 's1', slot: 'slot-1', source: 'official', canonicalModel: 'm1', modelLabel: 'M1', modelFamily: 'M',
      ts, inputUncached: 100, cacheRead: 900, outputTokens: 200, totalTokens: 1200, costUsd: 0.01, savedUsd: 0.02,
      decodeTps: 100, visibleDecodeTps: 100, e2eTps: 80, ttftSec: 1, streamSec: 2, cacheHitPct: 90,
      eligibleDecode: true, eligibleE2e: true, hasThinkingSplit: false, thinkingTokens: null,
    }],
    nowSec: ts + 60,
    tzOffsetMin: 480,
  });
  assert.equal(overviewUtc.heatmap[0].date, '2026-12-03');
  assert.equal(overviewPst.heatmap[0].date, '2026-12-02');
});

test('TelemetryHub worker mode deduplicates concurrent refreshes and emits revision on source change', async () => {
  const { root, geminiRoot, logDir } = makeFixtureWorkspace();
  const hub = new TelemetryHub({
    collectorOpts: { geminiRoot, disableRelay: true, skipRelay: true },
    minCheckIntervalMs: 10,
    watchIntervalMs: 60,
  });
  try {
    const [s1, s2] = await Promise.all([hub.refresh(), hub.refresh()]);
    assert.equal(s1, s2, 'single-flight must share one collection');
    assert.equal(hub.mode, 'worker');
    const rev1 = hub.revision;
    assert.ok(rev1.length === 16);

    const revChanged = new Promise((resolve) => hub.once('revision', resolve));
    const unwatch = hub.addWatcher();
    try {
      const now = new Date();
      writeFileSync(join(logDir, 'transcript.jsonl'), `${readFileSync(join(logDir, 'transcript.jsonl'), 'utf8')}\n${JSON.stringify({
        type: 'PLANNER_RESPONSE',
        step_index: 3,
        created_at: now.toISOString(),
        model: 'gemini-4-hydrogen-high',
        input_tokens: 900,
        cache_read_tokens: 9100,
        output_tokens: 350,
      })}`, 'utf8');
      const info = await Promise.race([
        revChanged,
        new Promise((_, rej) => setTimeout(() => rej(new Error('timed out waiting for revision event')), 4000)),
      ]);
      assert.notEqual(info.revision, rev1);
    } finally {
      unwatch();
    }
  } finally {
    hub.close();
    rmSync(root, { recursive: true, force: true });
  }
});

test('server v2 endpoints, stable ETag 304, gzip/br, SSE stream, and static dist hardening', async () => {
  const { root, geminiRoot, distDir } = makeFixtureWorkspace();
  const pkgVersion = JSON.parse(readFileSync(new URL('../package.json', import.meta.url), 'utf8')).version;
  const srv = createPanelServer({
    host: '127.0.0.1',
    geminiRoot,
    disableRelay: true,
    distDir,
    hubOptions: { minCheckIntervalMs: 5000 },
  });
  await new Promise((resolve) => srv.listen(0, '127.0.0.1', resolve));
  const { port } = srv.address();
  try {
    // Health exposes package.json version and feature list
    const healthRes = await rawGet(port, '/api/health');
    assert.equal(healthRes.status, 200);
    const health = JSON.parse(healthRes.body.toString('utf8'));
    assert.equal(health.version, pkgVersion);
    assert.ok(health.features.includes('v2') && health.features.includes('sse'));
    assert.equal(health.ui, 'dist');

    // Stable ETag + 304 on /api/v2/summary
    const sum1 = await rawGet(port, '/api/v2/summary?range=7d&tz=480');
    assert.equal(sum1.status, 200);
    assert.ok(sum1.headers.etag);
    const sum304 = await rawGet(port, '/api/v2/summary?range=7d&tz=480', { 'If-None-Match': sum1.headers.etag });
    assert.equal(sum304.status, 304);
    assert.equal(sum304.body.length, 0);

    // Gzip & Brotli negotiation on /api/overview
    const gzRes = await rawGet(port, '/api/overview?range=7d', { 'Accept-Encoding': 'gzip' });
    assert.equal(gzRes.status, 200);
    const parsedGz = JSON.parse((gzRes.headers['content-encoding'] === 'gzip' ? gunzipSync(gzRes.body) : gzRes.body).toString('utf8'));
    assert.equal(parsedGz.kpis.totalCalls, 1);

    // Static assets: hashed asset gets gzip/br + immutable, traversal rejected
    const brAsset = await rawGet(port, '/assets/chunk-ab12cd.js', { 'Accept-Encoding': 'br' });
    assert.equal(brAsset.status, 200);
    assert.equal(brAsset.headers['content-encoding'], 'br');
    assert.match(brAsset.headers['cache-control'], /immutable/);
    assert.ok(brotliDecompressSync(brAsset.body).toString('utf8').includes('payload'));

    for (const badPath of ['/assets/../index.html', '/assets/..%2fpackage.json', '/assets/../../package.json', '/../package.json', '/assets/evil.sh']) {
      const r = await rawGet(port, badPath);
      assert.equal(r.status, 404, `path ${badPath} must be rejected`);
    }

    // v2 requests, sessions, swarm, session detail, exports
    const reqs = JSON.parse((await rawGet(port, '/api/v2/requests?range=7d&q=hydrogen')).body.toString('utf8'));
    assert.equal(reqs.total, 1);
    assert.equal(reqs.rows.length, 1);
    const sessList = JSON.parse((await rawGet(port, '/api/v2/sessions?range=7d')).body.toString('utf8'));
    assert.equal(sessList.total, 1);
    assert.equal(sessList.rows[0].recentSteps, undefined, 'v2/sessions must be slim');
    const detail = JSON.parse((await rawGet(port, `/api/v2/session/${encodeURIComponent(sessList.rows[0].key)}`)).body.toString('utf8'));
    assert.equal(detail.turns.length, 1);
    const swarm = JSON.parse((await rawGet(port, '/api/v2/swarm?range=7d')).body.toString('utf8'));
    assert.ok(Array.isArray(swarm.roots));
    const expCsv = await rawGet(port, '/api/export?view=requests&format=csv&range=7d');
    assert.equal(expCsv.status, 200);
    assert.match(expCsv.body.toString('utf8'), /gemini-4-hydrogen/i);

    // SSE /api/stream sends hello event
    const sseText = await new Promise((resolve, reject) => {
      const req = http.request({ host: '127.0.0.1', port, method: 'GET', path: '/api/stream' }, (res) => {
        assert.equal(res.statusCode, 200);
        assert.match(res.headers['content-type'], /text\/event-stream/);
        let buf = '';
        res.on('data', (chunk) => {
          buf += chunk.toString('utf8');
          if (buf.includes('event: hello') && buf.includes('\n\n')) {
            req.destroy();
            resolve(buf);
          }
        });
      });
      req.on('error', (err) => {
        if (err.code !== 'ECONNRESET') reject(err);
      });
      req.end();
    });
    assert.match(sseText, /event: hello/);
    assert.match(sseText, /"mode":"worker"/);
  } finally {
    await new Promise((resolve) => srv.close(resolve));
    rmSync(root, { recursive: true, force: true });
  }
});

test('authenticated API responses include Vary: Authorization, Cookie and private Cache-Control, and HEAD returns empty body', async () => {
  const { root, geminiRoot, distDir } = makeFixtureWorkspace();
  const srv = createPanelServer({
    host: '127.0.0.1',
    token: 'vary-secret-1',
    geminiRoot,
    disableRelay: true,
    distDir,
    inlineCollector: true,
  });
  await new Promise((resolve) => srv.listen(0, '127.0.0.1', resolve));
  const { port } = srv.address();
  try {
    const res = await rawGet(port, '/api/v2/summary?range=7d', { Authorization: 'Bearer vary-secret-1' });
    assert.equal(res.status, 200);
    assert.match(res.headers.vary || '', /Authorization/i);
    assert.match(res.headers.vary || '', /Cookie/i);
    assert.match(res.headers['cache-control'] || '', /private/i);

    const headRes = await new Promise((resolve, reject) => {
      const req = http.request({
        host: '127.0.0.1',
        port,
        method: 'HEAD',
        path: '/api/v2/summary?range=7d',
        headers: { Authorization: 'Bearer vary-secret-1' },
      }, (r) => {
        const chunks = [];
        r.on('data', (c) => chunks.push(c));
        r.on('end', () => resolve({ status: r.statusCode, headers: r.headers, len: Buffer.concat(chunks).length }));
      });
      req.on('error', reject);
      req.end();
    });
    assert.equal(headRes.status, 200);
    assert.equal(headRes.len, 0, 'HEAD must not transmit a response body');
  } finally {
    await new Promise((resolve) => srv.close(resolve));
    rmSync(root, { recursive: true, force: true });
  }
});

test('CLI suppresses node:sqlite ExperimentalWarning on stderr', () => {
  const res = spawnSync(process.execPath, ['bin/xiaoguo-panel.mjs', '--help'], {
    cwd: process.cwd(),
    encoding: 'utf8',
  });
  assert.equal(res.status, 0);
  assert.doesNotMatch(res.stderr, /ExperimentalWarning/i);
});

test('multi-process WAL concurrent write/read stress: primary MVCC snapshot and fallback fail-closed integrity', async () => {
  const root = mkdtempSync(join(tmpdir(), 'xiaoguo-wal-stress-'));
  const dbPath = join(root, 'live.db');
  const writerScript = join(root, 'writer.mjs');
  let child;
  try {
    const initDb = new DatabaseSync(dbPath);
    initDb.exec(`
      PRAGMA journal_mode = WAL;
      CREATE TABLE pairs (id INTEGER PRIMARY KEY, a INTEGER NOT NULL, b INTEGER NOT NULL);
      INSERT INTO pairs (id, a, b) VALUES (1, 0, 100000);
    `);
    initDb.close();

    // Child process writes paired invariants (a + b === 100000) continuously in WAL mode with periodic checkpoints
    writeFileSync(writerScript, `
      import { DatabaseSync } from 'node:sqlite';
      const db = new DatabaseSync(${JSON.stringify(dbPath)});
      db.exec('PRAGMA journal_mode = WAL; PRAGMA synchronous = NORMAL; PRAGMA busy_timeout = 2000;');
      const upd = db.prepare('UPDATE pairs SET a = ?, b = ? WHERE id = 1');
      const ins = db.prepare('INSERT INTO pairs (a, b) VALUES (?, ?)');
      for (let i = 1; i <= 250; i++) {
        db.exec('BEGIN IMMEDIATE');
        upd.run(i, 100000 - i);
        ins.run(i, 100000 - i);
        db.exec('COMMIT');
        if (i % 40 === 0) db.exec('PRAGMA wal_checkpoint(PASSIVE)');
      }
      db.close();
    `, 'utf8');

    child = spawn(process.execPath, [writerScript], { stdio: 'ignore' });
    const childDone = new Promise((resolve, reject) => {
      child.on('exit', (code) => (code === 0 ? resolve() : reject(new Error(`writer exited ${code}`))));
      child.on('error', reject);
    });
    childDone.catch(() => {});

    let primaryReads = 0;
    let fallbackOk = 0;
    let fallbackRejected = 0;
    let lastA = -1;

    // Hammer the DB concurrently while the writer is active
    for (let i = 0; i < 60; i++) {
      // 1. Primary path: native SQLite readOnly MVCC atomic snapshot
      const row = withReadOnlySqlite(dbPath, (db) => {
        const pair = db.prepare('SELECT a, b FROM pairs WHERE id = 1').get();
        const bad = db.prepare('SELECT COUNT(*) AS c FROM pairs WHERE a + b != 100000').get();
        assert.equal(Number(bad.c), 0, 'Primary WAL MVCC read must never see torn transaction');
        return pair;
      });
      assert.equal(Number(row.a) + Number(row.b), 100000);
      assert.ok(Number(row.a) >= lastA, 'Monotonic progress across primary reads');
      lastA = Number(row.a);
      primaryReads += 1;

      // 2. Fallback snapshot-copy path: must either return an intact snapshot or fail closed cleanly
      if (i % 5 === 0) {
        let firstCall = true;
        try {
          const snapRow = withReadOnlySqlite(
            dbPath,
            (db) => {
              const bad = db.prepare('SELECT COUNT(*) AS c FROM pairs WHERE a + b != 100000').get();
              assert.equal(Number(bad.c), 0, 'Fallback snapshot must never see torn transaction');
              return db.prepare('SELECT a, b FROM pairs WHERE id = 1').get();
            },
            {
              openDatabase: (p, opts) => {
                if (firstCall) {
                  firstCall = false;
                  throw new Error('simulated busy lock');
                }
                return new DatabaseSync(p, opts);
              },
            },
          );
          assert.equal(Number(snapRow.a) + Number(snapRow.b), 100000);
          fallbackOk += 1;
        } catch (err) {
          assert.match(String(err.message), /Concurrent modification|inconsistent snapshot|Could not fingerprint|database is locked/i);
          fallbackRejected += 1;
        }
      }
      await new Promise((r) => setTimeout(r, 4));
    }

    await childDone;
    assert.equal(primaryReads, 60);
    assert.equal(fallbackOk + fallbackRejected, 12);
    // Final settled read sees all 250 commits intact
    const finalState = withReadOnlySqlite(dbPath, (db) => db.prepare('SELECT COUNT(*) AS cnt, MAX(a) AS maxA FROM pairs').get());
    assert.equal(Number(finalState.cnt), 251);
    assert.equal(Number(finalState.maxA), 250);
  } finally {
    try { child?.kill('SIGKILL'); } catch {}
    rmSync(root, { recursive: true, force: true });
  }
});

test('server returns 503 hint when dist/ui is missing', async () => {
  const srv = createPanelServer({
    host: '127.0.0.1',
    geminiRoot: '/nonexistent-xiaoguo-test-gemini',
    disableRelay: true,
    distDir: '/nonexistent-xiaoguo-dist-dir',
    inlineCollector: true,
  });
  await new Promise((resolve) => srv.listen(0, '127.0.0.1', resolve));
  const { port } = srv.address();
  try {
    const res = await rawGet(port, '/');
    assert.equal(res.status, 503);
    assert.match(res.body.toString('utf8'), /npm run build/);
  } finally {
    await new Promise((resolve) => srv.close(resolve));
  }
});
