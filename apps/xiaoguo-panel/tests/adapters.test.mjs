import assert from 'node:assert/strict';
import { mkdirSync, mkdtempSync, readFileSync, rmSync, statSync, utimesSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import test from 'node:test';
import { parseConversationDb, getSqliteSignature, withReadOnlySqlite } from '../src/adapters/antigravity-sqlite.mjs';
import { buildCollectedOverview } from '../src/adapters/collector.mjs';
import { extractRelayTelemetry, extractRelayTurns, readRelaySource } from '../src/adapters/relay-adapter.mjs';
import { discoverSources } from '../src/adapters/slot-discovery.mjs';
import { installIntoAntigravityWeb } from '../src/adapters/web-installer.mjs';
import { enrichTurns } from '../src/core/tps-engine.mjs';

function encodeVarint(n) {
  let v = BigInt(n);
  const bytes = [];
  while (v >= 0x80n) {
    bytes.push(Number((v & 0x7fn) | 0x80n));
    v >>= 7n;
  }
  bytes.push(Number(v));
  return Buffer.from(bytes);
}

function fieldVarint(fn, val) {
  return Buffer.concat([encodeVarint((fn << 3) | 0), encodeVarint(val)]);
}

function fieldBytes(fn, buf) {
  return Buffer.concat([encodeVarint((fn << 3) | 2), encodeVarint(buf.length), buf]);
}

function buildGenMetadataBlob(modelName, outputTokens) {
  const usage = Buffer.concat([fieldVarint(2, 1000), fieldVarint(3, outputTokens), fieldVarint(4, 2000)]);
  const dur = Buffer.concat([fieldVarint(1, 2), fieldVarint(2, 0)]);
  const inner = Buffer.concat([
    fieldBytes(19, Buffer.from(modelName)),
    fieldBytes(11, dur),
    fieldBytes(12, dur),
    fieldBytes(4, usage),
  ]);
  return Buffer.concat([fieldVarint(2, 1), fieldBytes(1, inner)]);
}

test('multi-slot discovery + transcript fallback + relay usageRecord integration', () => {
  const root = mkdtempSync(join(tmpdir(), 'xiaoguo-test-'));
  try {
    const geminiRoot = join(root, 'gemini');
    const slot1Brain = join(geminiRoot, 'antigravity-cli', 'brain', 'sess-1', '.system_generated', 'logs');
    const slot3Brain = join(geminiRoot, 'antigravity-cli-slot3', 'brain', 'sess-3', '.system_generated', 'logs');
    mkdirSync(slot1Brain, { recursive: true });
    mkdirSync(slot3Brain, { recursive: true });

    const t1 = [
      JSON.stringify({ type: 'USER_INPUT', step_index: 0, created_at: '2026-12-03T05:00:00.000Z' }),
      JSON.stringify({
        type: 'PLANNER_RESPONSE',
        step_index: 1,
        created_at: '2026-12-03T05:00:01.000Z',
        model: 'gemini-4-hydrogen-high',
        input_tokens: 1200,
        cache_read_tokens: 8800,
        output_tokens: 300,
      }),
      JSON.stringify({ type: 'GENERIC', step_index: 2, created_at: '2026-12-03T05:00:04.000Z' }),
    ].join('\n');
    writeFileSync(join(slot1Brain, 'transcript.jsonl'), t1, 'utf8');

    const t3 = [
      JSON.stringify({ type: 'USER_INPUT', step_index: 0, created_at: '2026-12-03T05:10:00.000Z' }),
      JSON.stringify({
        type: 'PLANNER_RESPONSE',
        step_index: 1,
        created_at: '2026-12-03T05:10:02.000Z',
        model: 'gemini-4-neon-high',
        input_tokens: 2000,
        cache_read_tokens: 8000,
        output_tokens: 500,
      }),
      JSON.stringify({ type: 'GENERIC', step_index: 2, created_at: '2026-12-03T05:10:07.000Z' }),
    ].join('\n');
    writeFileSync(join(slot3Brain, 'transcript.jsonl'), t3, 'utf8');

    const relayDir = join(root, 'antigravity-web');
    mkdirSync(relayDir, { recursive: true });
    const relayDb = new DatabaseSync(join(relayDir, 'transcripts.db'));
    relayDb.exec(`
      CREATE TABLE sessions (sid TEXT PRIMARY KEY, updated_at INTEGER, title TEXT, relay INTEGER, alias_acp TEXT, usage_json TEXT);
      CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, sid TEXT, seq INTEGER, role TEXT, ts INTEGER, payload_json TEXT);
    `);
    relayDb.prepare('INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?)').run(
      'relay-s1',
      1796274600,
      'Relay Code Review',
      1,
      'gpt-6.1-sol',
      '{}',
    );
    relayDb.prepare('INSERT INTO messages (sid, seq, role, ts, payload_json) VALUES (?, ?, ?, ?, ?)').run(
      'relay-s1',
      1,
      'assistant',
      1796274610,
      JSON.stringify({
        role: 'assistant',
        model: 'wanjia · gpt-6.1-sol',
        usageRecord: {
          model: 'wanjia · gpt-6.1-sol',
          inputTokens: 4000,
          outputTokens: 800,
          generationSec: 4.0,
          elapsedSec: 5.5,
          outputTps: 200,
        },
      }),
    );
    relayDb.close();

    const discovered = discoverSources({ geminiRoot, relayDir });
    assert.equal(discovered.slots.length, 2);
    assert.deepEqual(discovered.slots.map((s) => s.id), ['slot-1', 'slot-3']);
    assert.ok(discovered.relay);

    const overview = buildCollectedOverview({
      geminiRoot,
      relayDir,
      rangeDays: 0,
      nowSec: Date.parse('2026-12-03T06:00:00.000Z') / 1000,
    });

    assert.equal(overview.availableSlots.length, 3);
    assert.equal(overview.models.length, 3);
    assert.equal(overview.kpis.totalCalls, 3);
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});

test('SQLite cache invalidates on frozen mtime AND on WAL-only updates, for both Relay and official conversations DB', () => {
  const root = mkdtempSync(join(tmpdir(), 'xiaoguo-cache-'));
  try {
    // 1. Relay DB with frozen size & nanosecond mtime
    const dbPath = join(root, 'transcripts.db');
    const db = new DatabaseSync(dbPath);
    db.exec(`
      CREATE TABLE sessions (sid TEXT PRIMARY KEY, updated_at INTEGER, title TEXT, relay INTEGER, alias_acp TEXT, usage_json TEXT);
      CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, sid TEXT, seq INTEGER, role TEXT, ts INTEGER, payload_json TEXT);
    `);
    db.prepare('INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?)').run('s1', 1796274600, 'T', 1, 'model-A', '{}');
    db.prepare('INSERT INTO messages (sid, seq, role, ts, payload_json) VALUES (?, ?, ?, ?, ?)').run(
      's1', 1, 'assistant', 1796274601,
      JSON.stringify({ usageRecord: { model: 'wanjia · model-A', inputTokens: 100, outputTokens: 200, generationSec: 2.0 } }),
    );
    db.close();

    const fixedTime = new Date('2026-12-03T05:00:00.000Z');
    utimesSync(dbPath, fixedTime, fixedTime);
    const stBefore = statSync(dbPath, { bigint: true });

    const first = readRelaySource({ id: 'relay', transcriptsDb: dbPath });
    assert.equal(first.turns[0].rawModel, 'wanjia · model-A');

    const db2 = new DatabaseSync(dbPath);
    db2.prepare('UPDATE sessions SET alias_acp = ?').run('model-B');
    db2.prepare('UPDATE messages SET payload_json = ?').run(
      JSON.stringify({ usageRecord: { model: 'wanjia · model-B', inputTokens: 100, outputTokens: 200, generationSec: 2.0 } }),
    );
    db2.close();
    utimesSync(dbPath, fixedTime, fixedTime);

    const stAfter = statSync(dbPath, { bigint: true });
    assert.equal(stBefore.size, stAfter.size);
    assert.equal(stBefore.mtimeNs, stAfter.mtimeNs);

    const second = readRelaySource({ id: 'relay', transcriptsDb: dbPath });
    assert.equal(second.turns[0].rawModel, 'wanjia · model-B');

    // 2. Official conversations DB with active WAL mode (write goes to -wal while main .db mtime/size stay fixed)
    const convDbPath = join(root, 'conv-1.db');
    const cdb = new DatabaseSync(convDbPath);
    cdb.exec('PRAGMA journal_mode=WAL; CREATE TABLE steps (idx INT PRIMARY KEY, step_type INT, status INT, metadata BLOB, step_payload BLOB); CREATE TABLE gen_metadata (idx INT PRIMARY KEY, data BLOB);');
    cdb.prepare('INSERT INTO gen_metadata VALUES (?, ?)').run(0, buildGenMetadataBlob('gemini-4-hydrogen', 200));
    cdb.close();

    const p1 = parseConversationDb(convDbPath, 'conv-1');
    assert.equal(p1.turns.length, 1);
    assert.equal(p1.turns[0].rawModel, 'gemini-4-hydrogen');

    // Keep open WAL writer & append a second step into WAL
    const cdbWal = new DatabaseSync(convDbPath);
    cdbWal.prepare('INSERT INTO gen_metadata VALUES (?, ?)').run(1, buildGenMetadataBlob('gemini-4-neon', 300));
    const p2 = parseConversationDb(convDbPath, 'conv-1');
    assert.equal(p2.turns.length, 2);
    assert.equal(p2.turns[1].rawModel, 'gemini-4-neon');
    cdbWal.close();
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});

test('SQLite signature hashes complete WAL content even when size and mtime are unchanged', () => {
  const root = mkdtempSync(join(tmpdir(), 'xiaoguo-signature-'));
  try {
    const dbPath = join(root, 'opaque.db');
    const walPath = `${dbPath}-wal`;
    writeFileSync(dbPath, Buffer.alloc(128, 0x31));
    const firstWal = Buffer.alloc(256, 0x42);
    writeFileSync(walPath, firstWal);
    const fixedTime = new Date('2026-12-03T05:00:00.000Z');
    utimesSync(walPath, fixedTime, fixedTime);
    const before = statSync(walPath, { bigint: true });
    const sigBefore = getSqliteSignature(dbPath);

    const secondWal = Buffer.from(firstWal);
    secondWal[200] ^= 0xff; // Change only a byte beyond the old 32-byte prefix fingerprint.
    writeFileSync(walPath, secondWal);
    utimesSync(walPath, fixedTime, fixedTime);
    const after = statSync(walPath, { bigint: true });

    assert.equal(before.size, after.size);
    assert.equal(before.mtimeNs, after.mtimeNs);
    assert.notEqual(sigBefore, getSqliteSignature(dbPath));
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});

test('SQLite callback errors propagate once; fallback snapshot retries on concurrent WAL mutation', () => {
  const root = mkdtempSync(join(tmpdir(), 'xiaoguo-snapshot-'));
  let writer;
  try {
    const dbPath = join(root, 'snapshot.db');
    const setup = new DatabaseSync(dbPath);
    setup.exec('PRAGMA journal_mode=WAL; CREATE TABLE records (value TEXT NOT NULL); INSERT INTO records VALUES (\'initial\');');
    setup.close();

    const callbackError = new Error('callback sentinel');
    let callbackCalls = 0;
    assert.throws(() => withReadOnlySqlite(dbPath, () => {
      callbackCalls += 1;
      throw callbackError;
    }), (err) => err === callbackError);
    assert.equal(callbackCalls, 1, 'callback failure must never trigger a snapshot retry');

    writer = new DatabaseSync(dbPath);
    let openCalls = 0;
    let copies = 0;
    const values = withReadOnlySqlite(dbPath, (db) => [...db.prepare('SELECT value FROM records ORDER BY rowid').iterate()].map((r) => r.value), {
      openDatabase(path, options) {
        openCalls += 1;
        if (openCalls === 1) throw new Error('force direct read-only open fallback');
        return new DatabaseSync(path, options);
      },
      afterSnapshotCopy() {
        if (copies++ === 0) writer.prepare('INSERT INTO records VALUES (?)').run('committed-during-copy');
      },
    });
    assert.equal(copies, 2, 'changed source snapshot must be discarded and recopied');
    assert.deepEqual(values, ['initial', 'committed-during-copy']);

    let fallbackOpenCalls = 0;
    let fallbackCallbackCalls = 0;
    const fallbackError = new Error('fallback callback sentinel');
    assert.throws(() => withReadOnlySqlite(dbPath, () => {
      fallbackCallbackCalls += 1;
      throw fallbackError;
    }, {
      openDatabase(path, options) {
        fallbackOpenCalls += 1;
        if (fallbackOpenCalls === 1) throw new Error('force fallback');
        return new DatabaseSync(path, options);
      },
    }), (err) => err === fallbackError);
    assert.equal(fallbackCallbackCalls, 1, 'fallback callback errors must propagate without retry');

    let tamperedCopies = 0;
    let tamperOpenCalls = 0;
    const recovered = withReadOnlySqlite(dbPath, (db) => [...db.prepare('SELECT value FROM records ORDER BY rowid').iterate()].map((r) => r.value), {
      openDatabase(path, options) {
        tamperOpenCalls += 1;
        if (tamperOpenCalls === 1) throw new Error('force fallback');
        return new DatabaseSync(path, options);
      },
      afterSnapshotCopy({ snapshotPath }) {
        if (tamperedCopies++ === 0) writeFileSync(snapshotPath, Buffer.from('not-the-source-database'));
      },
    });
    assert.equal(tamperedCopies, 2, 'snapshot differing from source content must be discarded');
    assert.deepEqual(recovered, ['initial', 'committed-during-copy']);
  } finally {
    if (writer) writer.close();
    rmSync(root, { recursive: true, force: true });
  }
});

test('warnings surface end-to-end for truncated Protobuf blobs, malformed relay JSON, and inconsistent thinking splits', () => {
  const root = mkdtempSync(join(tmpdir(), 'xiaoguo-warn-'));
  try {
    const geminiRoot = join(root, 'gemini');
    const convDir = join(geminiRoot, 'antigravity-cli-slot3', 'conversations');
    mkdirSync(convDir, { recursive: true });

    const cdb = new DatabaseSync(join(convDir, 'bad-cid.db'));
    cdb.exec('CREATE TABLE steps (idx INT PRIMARY KEY, step_type INT, status INT, metadata BLOB, step_payload BLOB); CREATE TABLE gen_metadata (idx INT PRIMARY KEY, data BLOB);');
    cdb.prepare('INSERT INTO gen_metadata VALUES (?, ?)').run(0, buildGenMetadataBlob('gemini-4-hydrogen', 200));
    // Truncated protobuf blob (0a 05 41)
    cdb.prepare('INSERT INTO gen_metadata VALUES (?, ?)').run(1, Buffer.from([0x0a, 0x05, 0x41]));
    cdb.close();

    const relayDir = join(root, 'antigravity-web');
    mkdirSync(relayDir, { recursive: true });
    const rdb = new DatabaseSync(join(relayDir, 'transcripts.db'));
    rdb.exec(`
      CREATE TABLE sessions (sid TEXT PRIMARY KEY, updated_at INTEGER, title TEXT, relay INTEGER, alias_acp TEXT, usage_json TEXT);
      CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, sid TEXT, seq INTEGER, role TEXT, ts INTEGER, payload_json TEXT);
    `);
    rdb.prepare('INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?)').run('r1', 1796274600, 'RelayWarn', 1, 'gpt', '{}');
    rdb.prepare('INSERT INTO messages (sid, seq, role, ts, payload_json) VALUES (?, ?, ?, ?, ?)').run(
      'r1', 1, 'assistant', 1796274610, '{not valid json',
    );
    rdb.prepare('INSERT INTO messages (sid, seq, role, ts, payload_json) VALUES (?, ?, ?, ?, ?)').run(
      'r1', 2, 'assistant', 1796274620,
      JSON.stringify({
        usageRecord: {
          model: 'wanjia · gpt-6.1-sol',
          inputTokens: 500,
          outputTokens: 100,
          thinkingTokens: 250, // Inconsistent: thinking > output
          generationSec: 2.0,
        },
      }),
    );
    rdb.close();

    const overview = buildCollectedOverview({
      geminiRoot,
      relayDir,
      rangeDays: 0,
      nowSec: 1796300000,
    });

    const warnText = overview.warnings.map((w) => w.error).join(' | ');
    assert.match(warnText, /truncated Protobuf/i);
    assert.match(warnText, /malformed JSON/i);
    assert.match(warnText, /inconsistent thinking\/output/i);

    const relayModel = overview.models.find((m) => m.source === 'relay');
    assert.equal(relayModel.medianVisibleDecodeTps, null);
    assert.equal(relayModel.thinking, null);
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});

test('extractRelayTelemetry supports OpenAI, Anthropic (including cache_creation_input_tokens), and antigravity-web schemaVersion 2', () => {
  const oai = extractRelayTelemetry({
    model: 'wanjia · gpt-6.1-sol',
    generationSec: 4.0,
    elapsedSec: 5.0,
    usage: {
      prompt_tokens: 10000,
      completion_tokens: 600,
      prompt_tokens_details: { cached_tokens: 8000 },
      completion_tokens_details: { reasoning_tokens: 200 },
    },
  });
  assert.equal(oai.inputUncached, 2000);
  assert.equal(oai.cacheRead, 8000);
  assert.equal(oai.thinkingTokens, 200);
  assert.equal(oai.textTokens, 400);
  assert.equal(oai.hasThinkingSplit, true);

  const ant = extractRelayTelemetry({
    model: 'claude-sonnet-4-6',
    generationSec: 2.0,
    usage: {
      input_tokens: 1500,
      cache_creation_input_tokens: 500,
      cache_read_input_tokens: 6500,
      output_tokens: 300,
    },
  });
  assert.equal(ant.inputUncached, 2000);
  assert.equal(ant.cacheRead, 6500);
  assert.equal(ant.hasThinkingSplit, false);
  assert.equal(ant.thinkingTokens, null);

  const agyV2 = extractRelayTelemetry({
    usageRecord: {
      schemaVersion: 2,
      model: 'gemini-4-hydrogen-high',
      inputTokens: 6473,
      outputTokens: 3720,
      totalTokens: 410366,
      generationSec: null,
      elapsedSec: 30.299,
      firstContentSec: 10.154,
      outputTps: 122.8,
      tpsKind: 'turn_average',
    },
  });
  assert.equal(agyV2.inputUncached, 6473);
  assert.equal(agyV2.cacheRead, 400173);
  assert.equal(agyV2.streamSec, 0);
  assert.equal(agyV2.tpsKind, 'turn_average');
});

test('readRelaySource ignores UUID alias_acp and attributes fallback usage_json to assistant payload.model with turn count', () => {
  const root = mkdtempSync(join(tmpdir(), 'xiaoguo-relay-uuid-'));
  try {
    const dbPath = join(root, 'transcripts.db');
    const db = new DatabaseSync(dbPath);
    db.exec(`
      CREATE TABLE sessions (sid TEXT PRIMARY KEY, updated_at INTEGER, title TEXT, relay INTEGER, alias_acp TEXT, usage_json TEXT);
      CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, sid TEXT, seq INTEGER, role TEXT, ts INTEGER, payload_json TEXT);
    `);
    db.prepare('INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?)').run(
      'sess-1',
      1796300000,
      'UUID alias test',
      1,
      '2454071e-21f0-4c63-a9ca-d467611a7550',
      JSON.stringify({ in: 10000, out: 1200, think: 400, cacheRead: 80000, turns: 12 }),
    );
    db.prepare('INSERT INTO messages (sid, seq, role, ts, payload_json) VALUES (?, ?, ?, ?, ?)').run(
      'sess-1',
      1,
      'assistant',
      1796300000,
      JSON.stringify({ role: 'assistant', text: 'hi', model: '新上游 · gpt-6.1-sol' }),
    );
    db.close();

    const res = readRelaySource({ transcriptsDb: dbPath }, { useCache: false });
    assert.equal(res.turns.length, 1);
    assert.equal(res.turns[0].rawModel, '新上游 · gpt-6.1-sol');
    assert.equal(res.turns[0].callCount, 12);

    // Session with usageRecord v2 (omitting cacheRead) should backfill session-level cacheRead from usage_json
    const db2 = new DatabaseSync(dbPath);
    db2.prepare('INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?)').run(
      'sess-ds',
      1796300100,
      'DeepSeek v2 cache',
      1,
      '',
      JSON.stringify({ in: 551419, out: 12711, cacheRead: 451456, cacheReported: true, turns: 2 }),
    );
    db2.prepare('INSERT INTO messages (sid, seq, role, ts, payload_json) VALUES (?, ?, ?, ?, ?)').run(
      'sess-ds',
      1,
      'assistant',
      1796300100,
      JSON.stringify({
        role: 'assistant',
        model: 'Surplus DeepSeek · deepseek-v4.1-flash-1017',
        tools: [{ name: 'bash' }, { name: 'read_file' }],
        usageRecord: { schemaVersion: 2, inputTokens: 540108, outputTokens: 11805, totalTokens: 551913, generationSec: null, elapsedSec: 502.5, firstContentSec: 5.3, outputTps: 23.5, tpsKind: 'turn_average' },
      }),
    );
    db2.prepare('INSERT INTO messages (sid, seq, role, ts, payload_json) VALUES (?, ?, ?, ?, ?)').run(
      'sess-ds',
      3,
      'assistant',
      1796300200,
      JSON.stringify({
        role: 'assistant',
        model: 'Surplus DeepSeek · deepseek-v4.1-flash-1017',
        usageRecord: { schemaVersion: 2, inputTokens: 11311, outputTokens: 906, totalTokens: 12217, generationSec: null, elapsedSec: 36.7, firstContentSec: 7.88, outputTps: 24.7, tpsKind: 'turn_average' },
      }),
    );
    db2.close();

    const res2 = readRelaySource({ transcriptsDb: dbPath }, { useCache: false });
    const dsTurns = res2.turns.filter((t) => t.sessionId === 'sess-ds');
    assert.equal(dsTurns.length, 2);
    assert.equal(dsTurns.reduce((s, t) => s + t.cacheRead, 0), 451456);
    assert.equal(dsTurns[0].cacheAttributed, true);
    assert.equal(dsTurns[0].toolsCount, 2);
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});

test('readRelaySource expands usageRecord.llmCalls into per-call measured Decode/E2E TPS turns excluding tool time', () => {
  const root = mkdtempSync(join(tmpdir(), 'xiaoguo-relay-llmcalls-'));
  try {
    const dbPath = join(root, 'transcripts.db');
    const db = new DatabaseSync(dbPath);
    db.exec(`
      CREATE TABLE sessions (sid TEXT PRIMARY KEY, updated_at INTEGER, title TEXT, relay INTEGER, alias_acp TEXT, usage_json TEXT);
      CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, sid TEXT, seq INTEGER, role TEXT, ts INTEGER, payload_json TEXT);
    `);
    db.prepare('INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?)').run(
      'sess-calls',
      1796300500,
      'Multi-tool relay llmCalls',
      1,
      '',
      JSON.stringify({ in: 15000, out: 650, cacheRead: 11000, turns: 1 }),
    );
    db.prepare('INSERT INTO messages (sid, seq, role, ts, payload_json) VALUES (?, ?, ?, ?, ?)').run(
      'sess-calls',
      2,
      'assistant',
      1796300500,
      JSON.stringify({
        role: 'assistant',
        model: 'wanjia · gpt-6.1-sol',
        tools: [{ id: 't1', title: 'read_file', status: 'done' }],
        usageRecord: {
          schemaVersion: 2,
          route: 'relay',
          model: 'wanjia · gpt-6.1-sol',
          inputTokens: 15000,
          outputTokens: 650,
          totalTokens: 15650,
          cacheReadTokens: 11000,
          thinkingTokens: 120,
          generationSec: null,
          elapsedSec: 33.5,
          firstContentSec: 1.2,
          outputTps: 19.4,
          tpsKind: 'turn_average',
          llmCallsCount: 4,
          llmStreamSec: 6.5,
          llmElapsedSec: 12.5,
          llmCalls: [
            {
              ts: 1796300470,
              round: 1,
              api: 'chat',
              model: 'gpt-6.1-sol',
              in: 5000,
              inUncached: 2000,
              cacheRead: 3000,
              cacheWrite: 0,
              out: 250,
              ttftSec: 1.2,
              streamSec: 2.5,
              elapsedSec: 3.7,
              hasTools: true,
              toolsCount: 1,
            },
            {
              ts: 1796300499,
              round: 2,
              api: 'chat',
              model: 'gpt-6.1-sol',
              in: 10000,
              inUncached: 2000,
              cacheRead: 8000,
              cacheWrite: 0,
              out: 400,
              think: 120,
              ttftSec: 0.8,
              streamSec: 4.0,
              elapsedSec: 4.8,
              hasTools: false,
              toolsCount: 0,
            },
            {
              // Buffered single-chunk tool call (no stream split, pure single-call elapsedSec=4.0)
              ts: 1796300501,
              round: 3,
              api: 'chat',
              model: 'gpt-6.1-sol',
              in: 3000,
              inUncached: 1000,
              cacheRead: 2000,
              cacheWrite: 0,
              out: 100,
              ttftSec: null,
              streamSec: null,
              elapsedSec: 4.0,
              hasTools: true,
              toolsCount: 1,
            },
            {
              // Mid-stream incomplete retry must stay isolated as interrupted
              ts: 1796300502,
              round: 4,
              api: 'chat',
              model: 'gpt-6.1-sol',
              in: 3000,
              inUncached: 1000,
              cacheRead: 2000,
              cacheWrite: 0,
              out: 50,
              ttftSec: 0.5,
              streamSec: 0.4,
              elapsedSec: 0.9,
              hasTools: false,
              toolsCount: 0,
              incomplete: true,
            },
          ],
        },
      }),
    );
    db.close();

    const raw = readRelaySource({ transcriptsDb: dbPath }, { useCache: false });
    assert.equal(raw.turns.length, 4);
    assert.equal(raw.turns[0].rawModel, 'wanjia · gpt-6.1-sol');
    assert.equal(raw.turns[0].stepIndex, 2000);
    assert.equal(raw.turns[1].stepIndex, 2001);

    const enriched = enrichTurns(raw.turns);
    // Call 1: tool-calling step with true stream timing -> 250 / 2.5 = 100 tok/s Decode, 250 / 3.7 = 67.57 E2E
    assert.equal(enriched[0].provider, 'wanjia');
    assert.equal(enriched[0].eligibleDecode, true);
    assert.equal(enriched[0].eligibleE2e, true);
    assert.ok(Math.abs(enriched[0].decodeTps - 100.0) < 0.01);
    assert.ok(Math.abs(enriched[0].e2eTps - (250 / 3.7)) < 0.05);
    assert.equal(enriched[0].ttftSec, 1.2);
    assert.equal(enriched[0].cacheHitPct, 60.0);

    // Call 2: final answer with thinking split -> 400 / 4.0 = 100 tok/s Decode, visible 280 / 4.0 = 70 tok/s
    assert.equal(enriched[1].eligibleDecode, true);
    assert.ok(Math.abs(enriched[1].decodeTps - 100.0) < 0.01);
    assert.ok(Math.abs(enriched[1].visibleDecodeTps - 70.0) < 0.01);
    assert.equal(enriched[1].cacheHitPct, 80.0);

    // Call 3: buffered single call with tools -> Decode ineligible, E2E = 100 / 4.0 = 25 tok/s, NOT multi_tool_turn_average
    assert.equal(enriched[2].eligibleDecode, false);
    assert.equal(enriched[2].eligibleE2e, true);
    assert.ok(Math.abs(enriched[2].e2eTps - 25.0) < 0.01);
    assert.notEqual(enriched[2].reason, 'multi_tool_turn_average');

    // Call 4: incomplete stream isolated as interrupted
    assert.equal(enriched[3].eligibleDecode, false);
    assert.equal(enriched[3].reason, 'interrupted_turn');

    // Direct extractRelayTurns helper also handles Anthropic cacheWrite cleanly
    const antTurns = extractRelayTurns({
      model: 'ant · claude-opus-4.6',
      usageRecord: {
        schemaVersion: 2,
        model: 'ant · claude-opus-4.6',
        llmCalls: [{
          ts: 1796300600,
          round: 1,
          api: 'anthropic',
          model: 'claude-opus-4.6',
          in: 150,
          inUncached: 150,
          cacheRead: 5000,
          cacheWrite: 350,
          out: 240,
          ttftSec: 1.5,
          streamSec: 3.0,
          elapsedSec: 4.5,
          hasTools: false,
          toolsCount: 0,
        }],
      },
    });
    assert.equal(antTurns.length, 1);
    assert.equal(antTurns[0].rawModel, 'ant · claude-opus-4.6');
    assert.equal(antTurns[0].inputUncached, 500); // 150 uncached + 350 cacheWrite
    assert.equal(antTurns[0].cacheRead, 5000);
    assert.equal(antTurns[0].streamSec, 3.0);
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});

test('installIntoAntigravityWeb patches cleanly in dry-run/apply modes, upgrades legacy hook, and stays idempotent', () => {
  const root = mkdtempSync(join(tmpdir(), 'xiaoguo-web-inst-'));
  try {
    writeFileSync(join(root, 'server.py'), [
      'import hashlib',
      'import json',
      'class H:',
      '    def _prefix(self):',
      '        raw = (self.headers.get("X-Forwarded-Prefix") or "").strip().rstrip("/")',
      '        if raw and re.fullmatch(r"(?:/[A-Za-z0-9_-]+)+", raw):',
      '            return raw',
      '        return ""',
      '    def do_GET(self):',
      '        if not self._auth():',
      '            return self._json(401, {"error": "token 无效"})',
      '        return self._json(200, {})',
      '',
    ].join('\n'));
    writeFileSync(join(root, 'index.html'), [
      '<button class="btn ghost sm" id="accountQuotaBtn">Q</button>',
      '<button class="iconbtn" id="wbTopBtn">W</button>',
      '<!-- 用量面板 -->',
      '<div class="panel" id="usagePanel"></div>',
      '<script>',
      "  $('usageBtn').onclick = openUsage;",
      '</script>',
      '',
    ].join('\n'));

    const dry = installIntoAntigravityWeb({ webDir: root, port: 9876, apply: false });
    assert.equal(dry.found, true);
    assert.ok(dry.results.every((r) => r.status === 'would-update'));

    const applied = installIntoAntigravityWeb({ webDir: root, port: 9876, apply: true });
    assert.ok(applied.results.every((r) => r.status === 'updated'));
    const srvText = readFileSync(join(root, 'server.py'), 'utf8');
    const htmlText = readFileSync(join(root, 'index.html'), 'utf8');
    assert.ok(srvText.includes('HTTPConnection("127.0.0.1", 9876'));
    assert.ok(srvText.includes('# xiaoguo-proxy-v2.1'));
    assert.ok(srvText.includes('text/event-stream'));
    assert.ok(srvText.includes('"content-encoding"'));
    assert.ok(srvText.includes('xg_prefix = self._prefix() + "/xiaoguo"'));
    assert.ok(srvText.includes('"x-frame-options", "SAMEORIGIN"'));
    assert.ok(htmlText.includes('id="tpsPanel"'));
    assert.ok(htmlText.includes('id="tpsHost"'));
    assert.ok(htmlText.includes('mountXiaoguoPanel'));

    const second = installIntoAntigravityWeb({ webDir: root, port: 9876, apply: true });
    assert.ok(second.results.every((r) => r.status === 'unchanged'));
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});

test('vscode-xiaoguo-panel extension manifest declares sidebar view, statusbar command, and valid JSON', () => {
  const pkgPath = join(process.cwd(), 'extensions', 'vscode-xiaoguo-panel', 'package.json');
  const pkg = JSON.parse(readFileSync(pkgPath, 'utf8'));
  assert.equal(pkg.name, 'xiaoguo-tps-panel');
  assert.ok(pkg.contributes.commands.some((c) => c.command === 'xiaoguo-panel.openPanel'));
  assert.ok(pkg.contributes.views['xiaoguo-panel'].some((v) => v.id === 'xiaoguo-panel.sidebarView'));
});
