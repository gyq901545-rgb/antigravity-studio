import assert from 'node:assert/strict';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import test from 'node:test';
import { buildCollectedOverview } from '../src/adapters/collector.mjs';
import { readOfficialUsageDiagnostics } from '../src/adapters/official-usage-adapter.mjs';
import { computeContextChannels } from '../src/core/context-channels.mjs';
import { buildContextDecayCurves, enrichTurns } from '../src/core/tps-engine.mjs';

test('official_usage.db adapter classifies cache-drop root causes, slot quotas, and active running requests', () => {
  const root = mkdtempSync(join(tmpdir(), 'xiaoguo-diag-'));
  try {
    const dbPath = join(root, 'official_usage.db');
    const db = new DatabaseSync(dbPath);
    db.exec(`
      CREATE TABLE quota_snapshots (slot TEXT NOT NULL, ts INTEGER NOT NULL, groups_json TEXT NOT NULL, PRIMARY KEY(slot, ts));
      CREATE TABLE requests (request_id TEXT PRIMARY KEY, slot TEXT NOT NULL, native_sid TEXT NOT NULL, web_sid TEXT, task_id TEXT, parent_request_id TEXT, parent_task_id TEXT, parent_native_sid TEXT, role TEXT, started_at REAL NOT NULL, ended_at REAL, status TEXT NOT NULL);
      CREATE TABLE request_observations (request_id TEXT PRIMARY KEY, session_id TEXT, native_sid TEXT, role TEXT, slot TEXT, model TEXT, acp_pid INTEGER, acp_boot_id TEXT, idle_seconds REAL, acp_restarted INTEGER, model_or_slot_changed INTEGER, prefix_hash TEXT, agents_hash TEXT, skills_hash TEXT, prefix_changed INTEGER, input_uncached INTEGER, cache_read INTEGER, output INTEGER, observed_at REAL NOT NULL);
    `);

    const now = 1796310000;
    db.prepare('INSERT INTO quota_snapshots VALUES (?, ?, ?)').run(
      'slot-3', now - 10,
      JSON.stringify([{ group: 'Claude and GPT models', label: 'Five Hour Limit Remaining', pct: 85, resetAt: '' }]),
    );
    db.prepare('INSERT INTO requests VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)').run(
      'req-live-1', 'slot-3', 'sess-live', null, null, null, null, null, 'main', now - 12.5, null, 'running',
    );

    const insObs = db.prepare(`
      INSERT INTO request_observations VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    `);
    // 1. Cold start
    insObs.run('o1', 'ws1', 'ns1', 'main', 'slot-3', 'gemini-4-hydrogen-high', 1, 'b1', null, 0, 0, 'p1', 'a1', 's1', 0, 22000, 0, 500, now - 300);
    // 2. Healthy cache hit
    insObs.run('o2', 'ws1', 'ns1', 'main', 'slot-3', 'gemini-4-hydrogen-high', 1, 'b1', 45, 0, 0, 'p1', 'a1', 's1', 0, 2000, 120000, 600, now - 240);
    // 3. Skills changed -> prefix_changed
    insObs.run('o3', 'ws1', 'ns1', 'main', 'slot-3', 'gemini-4-hydrogen-high', 1, 'b1', 30, 0, 0, 'p2', 'a1', 's2', 1, 24000, 0, 400, now - 180);
    // 4. ACP restarted
    insObs.run('o4', 'ws1', 'ns1', 'main', 'slot-3', 'gemini-4-hydrogen-high', 2, 'b2', 20, 1, 0, 'p2', 'a1', 's2', 0, 24000, 0, 400, now - 120);
    // 5. Unexpected drop (short idle, no flags changed, <50% hit)
    insObs.run('o5', 'ws1', 'ns1', 'main', 'slot-3', 'gemini-4-hydrogen-high', 2, 'b2', 15, 0, 0, 'p2', 'a1', 's2', 0, 40000, 10000, 300, now - 60);

    db.close();

    const diag = readOfficialUsageDiagnostics(dbPath, now);
    assert.equal(diag.available, true);
    assert.equal(diag.quotaSnapshots.length, 1);
    assert.equal(diag.quotaSnapshots[0].groups[0].pct, 85);
    assert.equal(diag.activeRequests.length, 1);
    assert.equal(diag.activeRequests[0].role, 'main');

    const byId = new Map(diag.cacheDiagnostics.map((d) => [d.requestId, d]));
    assert.equal(byId.get('o1').rootCause, 'cold_start');
    assert.equal(byId.get('o2').rootCause, 'healthy');
    assert.equal(byId.get('o3').rootCause, 'skills_changed');
    assert.equal(byId.get('o4').rootCause, 'acp_restarted');
    assert.equal(byId.get('o5').rootCause, 'unexpected_drop');
    assert.equal(byId.get('o5').severity, 'error');
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});

test('10-channel context breakdown resets at CHECKPOINT and attributes measured + estimated channels cleanly', () => {
  const root = mkdtempSync(join(tmpdir(), 'xiaoguo-ctx10-'));
  try {
    const tPath = join(root, 'transcript.jsonl');
    const lines = [
      JSON.stringify({ type: 'USER_INPUT', content: 'old turn before compact '.repeat(50) }),
      JSON.stringify({ type: 'CHECKPOINT', content: 'Compacted summary '.repeat(40) }),
      JSON.stringify({ type: 'USER_INPUT', content: 'new question '.repeat(20) }),
      JSON.stringify({ type: 'PLANNER_RESPONSE', output_tokens: 1200, content: 'answer' }),
      JSON.stringify({ type: 'GENERIC', content: 'tool result '.repeat(100) }),
      JSON.stringify({ type: 'SYSTEM_MESSAGE', content: 'Subagent task completed notification' }),
    ].join('\n');
    writeFileSync(tPath, lines, 'utf8');

    const res = computeContextChannels({ contextUsed: 25000, compactionLimit: 256000, transcriptPath: tPath });
    assert.equal(res.available, true);
    assert.equal(res.hasMeasuredTranscript, true);
    assert.equal(res.channels.length, 10);

    const sumTokens = res.channels.reduce((s, c) => s + c.tokens, 0);
    assert.equal(sumTokens, 25000);

    const modelCh = res.channels.find((c) => c.key === 'modelReplies');
    assert.equal(modelCh.tokens, 1200);
    assert.equal(modelCh.kind, 'measured');

    const sysCh = res.channels.find((c) => c.key === 'systemPrompt');
    assert.equal(sysCh.kind, 'estimated');
    assert.ok(sysCh.tokens > 0);
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});

test('buildContextDecayCurves tracks Decode TPS and TTFT across context buckets and collector integrates complete diagnostics', () => {
  const now = 1796310000;
  const turns = enrichTurns([
    { sessionKey: 's1', sessionId: 's1', slot: 'slot-3', source: 'official', ts: now - 400, rawModel: 'gemini-4-hydrogen-high', inputUncached: 10000, cacheRead: 0, outputTokens: 200, ttftSec: 0.8, streamSec: 2.0 },
    { sessionKey: 's1', sessionId: 's1', slot: 'slot-3', source: 'official', ts: now - 300, rawModel: 'gemini-4-hydrogen-high', inputUncached: 2000, cacheRead: 50000, outputTokens: 200, ttftSec: 1.5, streamSec: 2.5 },
    { sessionKey: 's1', sessionId: 's1', slot: 'slot-3', source: 'official', ts: now - 200, rawModel: 'gemini-4-hydrogen-high', inputUncached: 2000, cacheRead: 130000, outputTokens: 200, ttftSec: 2.4, streamSec: 3.2 },
    { sessionKey: 's1', sessionId: 's1', slot: 'slot-3', source: 'official', ts: now - 100, rawModel: 'gemini-4-hydrogen-high', inputUncached: 2000, cacheRead: 210000, outputTokens: 200, ttftSec: 4.0, streamSec: 4.0 },
  ]);

  const curves = buildContextDecayCurves(turns);
  assert.equal(curves.length, 1);
  assert.equal(curves[0].buckets[0].medianDecodeTps, 100);
  assert.equal(curves[0].buckets[3].medianDecodeTps, 50);
  assert.equal(curves[0].tpsDecayPct, -50);
  assert.equal(curves[0].buckets[0].medianTtftSec, 0.8);
  assert.equal(curves[0].buckets[3].medianTtftSec, 4.0);

  // Verify collector exposes diagnostics & latestContextChannels cleanly even when only official_usage.db exists in relayDir
  const root = mkdtempSync(join(tmpdir(), 'xiaoguo-full-'));
  try {
    const geminiRoot = join(root, 'gemini');
    const logsDir = join(geminiRoot, 'antigravity-cli-slot3', 'brain', 'c1', '.system_generated', 'logs');
    mkdirSync(logsDir, { recursive: true });
    writeFileSync(join(logsDir, 'transcript.jsonl'), [
      JSON.stringify({ type: 'USER_INPUT', step_index: 0, created_at: '2026-12-03T06:00:00.000Z', content: 'hi' }),
      JSON.stringify({ type: 'PLANNER_RESPONSE', step_index: 1, created_at: '2026-12-03T06:00:01.000Z', model: 'gemini-4-hydrogen-high', input_tokens: 15000, cache_read_tokens: 5000, output_tokens: 300 }),
      JSON.stringify({ type: 'GENERIC', step_index: 2, created_at: '2026-12-03T06:00:04.000Z', content: 'done' }),
    ].join('\n'));

    const relayDir = join(root, 'antigravity-web');
    mkdirSync(relayDir, { recursive: true });
    const odb = new DatabaseSync(join(relayDir, 'official_usage.db'));
    odb.exec(`
      CREATE TABLE quota_snapshots (slot TEXT NOT NULL, ts INTEGER NOT NULL, groups_json TEXT NOT NULL, PRIMARY KEY(slot, ts));
      CREATE TABLE requests (request_id TEXT PRIMARY KEY, slot TEXT NOT NULL, native_sid TEXT NOT NULL, web_sid TEXT, task_id TEXT, parent_request_id TEXT, parent_task_id TEXT, parent_native_sid TEXT, role TEXT, started_at REAL NOT NULL, ended_at REAL, status TEXT NOT NULL);
      CREATE TABLE request_observations (request_id TEXT PRIMARY KEY, session_id TEXT, native_sid TEXT, role TEXT, slot TEXT, model TEXT, acp_pid INTEGER, acp_boot_id TEXT, idle_seconds REAL, acp_restarted INTEGER, model_or_slot_changed INTEGER, prefix_hash TEXT, agents_hash TEXT, skills_hash TEXT, prefix_changed INTEGER, input_uncached INTEGER, cache_read INTEGER, output INTEGER, observed_at REAL NOT NULL);
    `);
    odb.prepare('INSERT INTO quota_snapshots VALUES (?, ?, ?)').run('slot-3', now, '[{"group":"Gemini","label":"5h","pct":92}]');
    odb.close();

    const overview = buildCollectedOverview({ geminiRoot, relayDir, rangeDays: 0, nowSec: now + 60 });
    assert.equal(overview.diagnostics.available, true);
    assert.equal(overview.diagnostics.quotaSnapshots[0].groups[0].pct, 92);
    assert.equal(overview.latestContextChannels.available, true);
    assert.equal(overview.latestContextChannels.channels.length, 10);
    assert.ok(overview.contextDecay.length >= 1);
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});
