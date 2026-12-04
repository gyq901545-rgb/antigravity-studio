#!/usr/bin/env node
/**
 * Generate 100% synthetic, privacy-safe open-source showcase screenshots into `docs/screenshots/`.
 * Uses an isolated temporary telemetry fixture (zero real user sessions, providers, or costs).
 */

import '../src/core/quiet-sqlite-warning.mjs';
import { existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { chromium } from 'playwright-core';
import { createPanelServer } from '../src/server/standalone.mjs';

const OUT_DIR = resolve(process.cwd(), 'docs/screenshots');
mkdirSync(OUT_DIR, { recursive: true });

const CHROME = process.env.CHROME_PATH
  || ['/usr/local/bin/chromium', '/usr/bin/chromium', '/usr/bin/chromium-browser', '/usr/bin/google-chrome'].find((p) => existsSync(p))
  || undefined;

// Deterministic PRNG for reproducible showcase screenshots
let seed = 20261203;
function rand() {
  seed = (seed * 1664525 + 1013904223) >>> 0;
  return seed / 0x100000000;
}

function createSyntheticFixture() {
  const root = mkdtempSync(join(tmpdir(), 'xiaoguo-demo-'));
  const geminiRoot = join(root, 'gemini');
  const relayDir = join(root, 'relay');
  mkdirSync(relayDir, { recursive: true });

  const nowSec = Math.floor(Date.now() / 1000);

  const slotConfigs = [
    { dirName: 'antigravity-cli', model: 'gemini-4-neon-high', baseTps: 158, baseTtft: 2.2, title: 'Refactor Query Planner' },
    { dirName: 'antigravity-cli-slot2', model: 'gemini-4-hydrogen-high', baseTps: 272, baseTtft: 1.5, title: 'Shadow DOM Style Isolation' },
    { dirName: 'antigravity-cli-slot3', model: 'claude-opus-5-5-high', baseTps: 112, baseTtft: 1.8, title: 'Audit WAL Snapshot Consistency' },
  ];

  // Create rich multi-day official slot sessions with varying context buckets (0-32k .. 192k+)
  for (let si = 0; si < slotConfigs.length; si++) {
    const sc = slotConfigs[si];
    const slotBase = join(geminiRoot, sc.dirName);
    const sessions = [
      { id: `demo-s${si + 1}-a`, title: sc.title, daysAgo: 0, steps: 26, ctxStart: 18000, ctxGrow: 8200 },
      { id: `demo-s${si + 1}-b`, title: `Optimize Cache Prefix #${si + 1}`, daysAgo: 1.4, steps: 18, ctxStart: 24000, ctxGrow: 9500 },
      { id: `demo-s${si + 1}-c`, title: `Benchmark Context Decay #${si + 1}`, daysAgo: 3.2, steps: 16, ctxStart: 12000, ctxGrow: 12500 },
      { id: `demo-s${si + 1}-d`, title: `Parallel Verification Run #${si + 1}`, daysAgo: 5.5, steps: 14, ctxStart: 15000, ctxGrow: 7000 },
      { id: `demo-s${si + 1}-e`, title: `History Baseline #${si + 1}`, daysAgo: 10, steps: 12, ctxStart: 14000, ctxGrow: 6000 },
      { id: `demo-s${si + 1}-f`, title: `Warmup Regression #${si + 1}`, daysAgo: 22, steps: 10, ctxStart: 16000, ctxGrow: 5000 },
      { id: `demo-s${si + 1}-g`, title: `Archive Snapshot #${si + 1}`, daysAgo: 45, steps: 10, ctxStart: 16000, ctxGrow: 5000 },
    ];

    for (const sess of sessions) {
      const logDir = join(slotBase, 'brain', sess.id, '.system_generated', 'logs');
      mkdirSync(logDir, { recursive: true });
      const lines = [];
      const baseTs = nowSec - Math.round(sess.daysAgo * 86400) - sess.steps * 180;
      let stepIdx = 0;

      for (let k = 0; k < sess.steps; k++) {
        const ctx = sess.ctxStart + k * sess.ctxGrow;
        const decayFactor = Math.max(0.72, 1 - (ctx / 260000) * 0.24);
        const tps = sc.baseTps * decayFactor * (0.88 + rand() * 0.24);
        const ttft = sc.baseTtft * (1 + (ctx / 220000) * 1.1) * (0.85 + rand() * 0.35);
        const outTok = Math.round(450 + rand() * 900);
        const streamSec = Math.max(1.2, outTok / tps);
        const hitRatio = k === 0 ? 0.12 : (k % 11 === 0 ? 0.42 : 0.84 + rand() * 0.12);
        const cacheRead = Math.round(ctx * hitRatio);
        const inputUncached = Math.max(400, ctx - cacheRead);
        const turnTs = baseTs + k * (140 + Math.round(rand() * 80));

        lines.push(JSON.stringify({
          type: 'USER_INPUT',
          step_index: stepIdx++,
          created_at: new Date(turnTs * 1000).toISOString(),
          content: 'Review telemetry collector pipeline and benchmark context decay.',
        }));
        lines.push(JSON.stringify({
          type: 'PLANNER_RESPONSE',
          step_index: stepIdx++,
          created_at: new Date((turnTs + ttft) * 1000).toISOString(),
          model: sc.model,
          input_tokens: inputUncached,
          cache_read_tokens: cacheRead,
          output_tokens: outTok,
          content: 'x'.repeat(Math.min(2400, outTok * 3)),
        }));
        lines.push(JSON.stringify({
          type: 'GENERIC',
          step_index: stepIdx++,
          created_at: new Date((turnTs + ttft + streamSec) * 1000).toISOString(),
          content: 'ok '.repeat(120),
        }));
      }
      writeFileSync(join(logDir, 'transcript.jsonl'), `${lines.join('\n')}\n`, 'utf8');
    }
  }

  // Create Relay transcripts.db with BOTH measured per-call relay model AND session-aggregated fallback model
  const relayDb = new DatabaseSync(join(relayDir, 'transcripts.db'));
  relayDb.exec(`
    CREATE TABLE sessions (sid TEXT PRIMARY KEY, updated_at INTEGER, title TEXT, relay INTEGER, alias_acp TEXT, usage_json TEXT);
    CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, sid TEXT, seq INTEGER, role TEXT, ts INTEGER, payload_json TEXT);
  `);
  const insSess = relayDb.prepare('INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?)');
  const insMsg = relayDb.prepare('INSERT INTO messages (sid, seq, role, ts, payload_json) VALUES (?, ?, ?, ?, ?)');

  // 1. Measured Relay model (per-call usageRecord)
  insSess.run('relay-measured-1', nowSec - 900, 'Cross-Model Council Review', 1, '', '{}');
  for (let i = 0; i < 18; i++) {
    const ts = nowSec - 86400 * (i % 5) - 1800 - i * 320;
    const out = 500 + Math.round(rand() * 700);
    const genSec = out / (132 + rand() * 24);
    const ttft = 2.4 + rand() * 2.2;
    insMsg.run('relay-measured-1', i + 1, 'assistant', ts, JSON.stringify({
      role: 'assistant',
      model: 'CloudRelay · gpt-6.1-sol',
      usageRecord: {
        model: 'CloudRelay · gpt-6.1-sol',
        inputTokens: 16000 + i * 2500,
        cacheRead: 36000 + i * 4200,
        outputTokens: out,
        generationSec: Number(genSec.toFixed(2)),
        elapsedSec: Number((genSec + ttft).toFixed(2)),
        outputTps: Number((out / genSec).toFixed(1)),
      },
    }));
  }

  // 2. Session-aggregated fallback Relay models (usage_json only, zero per-call timing)
  insSess.run(
    'relay-agg-1',
    nowSec - 3600,
    'Batch Spec Review (Aggregated)',
    1,
    '',
    JSON.stringify({ in: 1450000, cacheRead: 3800000, out: 185000, turns: 24 }),
  );
  for (let i = 0; i < 6; i++) {
    insMsg.run('relay-agg-1', i + 1, 'assistant', nowSec - 3600 - i * 400, JSON.stringify({
      role: 'assistant',
      model: 'EdgeGateway · deepseek-v4-flash',
    }));
  }

  insSess.run(
    'relay-agg-2',
    nowSec - 7200,
    'Nightly Lint Triage (Aggregated)',
    1,
    '',
    JSON.stringify({ in: 720000, cacheRead: 2100000, out: 98000, turns: 16 }),
  );
  for (let i = 0; i < 6; i++) {
    insMsg.run('relay-agg-2', i + 1, 'assistant', nowSec - 7200 - i * 500, JSON.stringify({
      role: 'assistant',
      model: 'MirrorPool · kimi-k2-thinking',
    }));
  }
  relayDb.close();

  // Create official_usage.db with cache diagnostics, slot quotas, and 1 active request
  const usageDb = new DatabaseSync(join(relayDir, 'official_usage.db'));
  usageDb.exec(`
    CREATE TABLE request_observations (
      request_id TEXT, session_id TEXT, native_sid TEXT, role TEXT, slot TEXT, model TEXT,
      idle_seconds REAL, acp_restarted INTEGER, model_or_slot_changed INTEGER,
      prefix_hash TEXT, agents_hash TEXT, skills_hash TEXT, prefix_changed INTEGER,
      input_uncached INTEGER, cache_read INTEGER, output INTEGER, observed_at INTEGER
    );
    CREATE TABLE quota_snapshots (slot TEXT, ts INTEGER, groups_json TEXT);
    CREATE TABLE requests (request_id TEXT, slot TEXT, native_sid TEXT, parent_request_id TEXT, role TEXT, started_at INTEGER, ended_at INTEGER, status TEXT);
  `);
  const insObs = usageDb.prepare('INSERT INTO request_observations VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)');
  for (let i = 0; i < 42; i++) {
    const ts = nowSec - (42 - i) * 420;
    const isDrop = i === 10 || i === 22 || i === 33;
    const idle = isDrop ? (i === 10 ? 480 : 65) : 18 + Math.round(rand() * 140);
    const acp = i === 22 ? 1 : 0;
    const skillsHash = i >= 33 ? 'sk-v2' : 'sk-v1';
    const cacheRead = isDrop ? 6000 : 48000 + Math.round(rand() * 35000);
    const uncached = isDrop ? 24000 : 3200 + Math.round(rand() * 4500);
    insObs.run(
      `obs-${i}`, `s-${i % 3}`, `demo-s${(i % 3) + 1}-a`, 'main',
      `slot-${(i % 3) + 1}`, i % 2 === 0 ? 'gemini-4-neon-high' : 'gemini-4-hydrogen-high',
      idle, acp, 0, 'pfx-1', 'ag-1', skillsHash, i === 33 ? 1 : 0,
      uncached, cacheRead, 600, ts,
    );
  }
  const insQuota = usageDb.prepare('INSERT INTO quota_snapshots VALUES (?,?,?)');
  insQuota.run('slot-1', nowSec - 60, JSON.stringify([{ label: 'Gemini Models', remainingFraction: 0.84 }, { label: 'Claude Models', remainingFraction: 0.62 }]));
  insQuota.run('slot-2', nowSec - 60, JSON.stringify([{ label: 'Gemini Models', remainingFraction: 0.91 }, { label: 'Claude Models', remainingFraction: 0.78 }]));
  insQuota.run('slot-3', nowSec - 60, JSON.stringify([{ label: 'Gemini Models', remainingFraction: 0.48 }, { label: 'Claude Models', remainingFraction: 0.95 }]));

  usageDb.prepare('INSERT INTO requests VALUES (?,?,?,?,?,?,?,?)').run(
    'demo-active-1', 'slot-1', 'demo-s1-a', '', 'main', nowSec - 9, null, 'running',
  );
  usageDb.close();

  return { root, geminiRoot, relayDir };
}

const fixture = createSyntheticFixture();
const server = createPanelServer({
  host: '127.0.0.1',
  geminiRoot: fixture.geminiRoot,
  relayDir: fixture.relayDir,
  inlineCollector: true,
});
await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
const { port } = server.address();
const baseUrl = `http://127.0.0.1:${port}`;

const browser = await chromium.launch({
  executablePath: CHROME,
  headless: true,
  args: ['--no-sandbox', '--disable-gpu', '--disable-dev-shm-usage'],
});

try {
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, colorScheme: 'dark', deviceScaleFactor: 1 });
  const page = await ctx.newPage();

  // 1. Overview (Dark)
  await page.goto(baseUrl, { waitUntil: 'domcontentloaded' });
  await page.waitForFunction(() => (document.querySelector('#app')?.shadowRoot?.querySelectorAll('canvas').length || 0) >= 4, { timeout: 15000 });
  await page.waitForTimeout(700);
  await page.screenshot({ path: join(OUT_DIR, 'overview-dark.png') });

  const clickTab = async (text) => {
    await page.evaluate((t) => {
      const sr = document.querySelector('#app')?.shadowRoot;
      const btn = [...(sr?.querySelectorAll('button[role="tab"]') || [])].find((b) => b.textContent?.includes(t));
      btn?.click();
    }, text);
    await page.waitForTimeout(700);
  };

  // 2. Models Comparison (Dark)
  await clickTab('模型对比');
  await page.screenshot({ path: join(OUT_DIR, 'models-dark.png') });

  // 3. Usage + Local Heatmap (Light)
  await clickTab('用量');
  await page.evaluate(() => {
    const sr = document.querySelector('#app')?.shadowRoot;
    const btn = sr?.querySelector('button[aria-label*="主题"]');
    btn?.click();
    btn?.click();
  });
  await page.waitForTimeout(700);
  await page.screenshot({ path: join(OUT_DIR, 'usage-light.png') });

  // 4. Embedded Shadow DOM Modal + Session Drawer (isolated fresh dark context)
  const embedCtx = await browser.newContext({ viewport: { width: 1280, height: 820 }, colorScheme: 'dark', deviceScaleFactor: 1 });
  const embedPage = await embedCtx.newPage();
  await embedPage.goto(baseUrl, { waitUntil: 'domcontentloaded' });
  await embedPage.evaluate(async () => {
    document.body.textContent = '';
    document.body.style.cssText = 'margin:0;background:#111827;display:flex;align-items:center;justify-content:center;height:100vh;font-family:system-ui;';
    const box = document.createElement('div');
    box.style.cssText = 'width:1180px;height:740px;border:1px solid #334155;border-radius:14px;overflow:hidden;display:flex;flex-direction:column;background:#0b0e13;box-shadow:0 24px 64px rgba(0,0,0,.55);';
    const hd = document.createElement('div');
    hd.style.cssText = 'height:42px;background:#0f172a;color:#e2e8f0;display:flex;align-items:center;justify-content:space-between;padding:0 16px;font-size:13.5px;font-weight:600;border-bottom:1px solid #1e293b;';
    hd.textContent = 'Host Web App · Embedded Shadow DOM Modal (mountXiaoguoPanel)';
    const host = document.createElement('div');
    host.id = 'demoHost';
    host.style.cssText = 'flex:1;min-height:0;width:100%;overflow:hidden;';
    box.append(hd, host);
    document.body.append(box);
    const mod = await import('/app.js');
    mod.mountXiaoguoPanel(host, { apiBase: '/', embed: true, isVisible: () => true });
  });
  await embedPage.waitForFunction(() => (document.querySelector('#demoHost')?.shadowRoot?.querySelectorAll('canvas').length || 0) >= 4, { timeout: 15000 });
  await embedPage.evaluate(() => {
    const sr = document.querySelector('#demoHost')?.shadowRoot;
    const reqTab = [...(sr?.querySelectorAll('button[role="tab"]') || [])].find((b) => b.textContent?.includes('请求流水'));
    reqTab?.click();
  });
  await embedPage.waitForFunction(() => (document.querySelector('#demoHost')?.shadowRoot?.querySelectorAll('div[role="row"][tabindex="0"]').length || 0) > 0, { timeout: 10000 });
  await embedPage.evaluate(() => {
    document.querySelector('#demoHost')?.shadowRoot?.querySelector('div[role="row"][tabindex="0"]')?.click();
  });
  await embedPage.waitForFunction(() => Boolean(document.querySelector('#demoHost')?.shadowRoot?.querySelector('[role="dialog"] canvas')), { timeout: 10000 });
  await embedPage.waitForTimeout(550);
  await embedPage.screenshot({ path: join(OUT_DIR, 'embed-modal.png') });

  console.log(`[demo-shots] Generated 4 synthetic screenshots in ${OUT_DIR}`);
} finally {
  await browser.close();
  await new Promise((resolve) => server.close(resolve));
  rmSync(fixture.root, { recursive: true, force: true });
}
