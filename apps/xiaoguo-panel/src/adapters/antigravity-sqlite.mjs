/**
 * Read-only Antigravity SQLite (`conversation_summaries.db`, `conversations/*.db`)
 * and `brain/<id>/.system_generated/logs/transcript.jsonl` reader.
 * - Cache invalidation uses a hybrid fingerprint: kernel-owned stat fields (dev/ino/size/mtimeNs/ctimeNs; ctime cannot be
 *   forged by utimes) for cold files, plus a full SHA-256 content digest only while a file is "hot" (ctime/mtime within
 *   HOT_WINDOW_MS) where coarse kernel timestamp ticks could otherwise hide a same-size rewrite.
 * - The snapshot-copy fallback always compares full content digests (`getSqliteContentSignature`).
 * - Streams `transcript.jsonl` in 64 KiB chunks so full message/thinking bodies are never loaded into one giant string.
 * - Emits explicit `warnings` for unreadable DBs, truncated Protobuf blobs, and malformed JSONL records.
 */

import { createHash } from 'node:crypto';
import {
  closeSync,
  copyFileSync,
  existsSync,
  fstatSync,
  mkdtempSync,
  openSync,
  readdirSync,
  readSync,
  realpathSync,
  rmSync,
  statSync,
} from 'node:fs';
import { tmpdir } from 'node:os';
import { basename, join, resolve } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { parseCompactStepPayload, parseGenMetadataBlob, parseStepMetadata } from '../core/protobuf.mjs';

const dbRecordCache = new Map();
let dbRecordCachedTurns = 0;
export const DB_CACHE_MAX_ENTRIES = 4096;
export const DB_CACHE_MAX_TURNS = 150_000;

function touchDbCache(key, entry) {
  dbRecordCache.delete(key);
  dbRecordCache.set(key, entry);
}

function setDbCache(key, sig, result) {
  const prev = dbRecordCache.get(key);
  if (prev) {
    dbRecordCachedTurns -= prev.turnCount;
    dbRecordCache.delete(key);
  }
  const turnCount = result.turns?.length || 0;
  // Don't cache a single monster DB that alone exceeds the entire turn budget.
  if (turnCount > DB_CACHE_MAX_TURNS) return;
  dbRecordCache.set(key, { sig, result, turnCount });
  dbRecordCachedTurns += turnCount;
  while (dbRecordCache.size > DB_CACHE_MAX_ENTRIES || dbRecordCachedTurns > DB_CACHE_MAX_TURNS) {
    const oldestKey = dbRecordCache.keys().next().value;
    if (oldestKey === undefined || oldestKey === key) break;
    const evicted = dbRecordCache.get(oldestKey);
    dbRecordCache.delete(oldestKey);
    dbRecordCachedTurns = Math.max(0, dbRecordCachedTurns - (evicted?.turnCount || 0));
  }
}

/** Files touched within this window are content-hashed (kernel timestamps are tick-coarse, typically 1–10 ms). */
export const HOT_WINDOW_MS = 3000;

/**
 * Cheap change-detection signature for cache invalidation (hot files fall back to full content digests).
 * @param {string} dbPath
 * @param {{ nowMs?: number }} [opts]
 */
export function getSqliteSignature(dbPath, opts = {}) {
  try {
    const canonical = safeRealPath(dbPath);
    const nowMs = Number(opts.nowMs) || Date.now();
    const main = statFingerprint(canonical, false, nowMs);
    if (!main) return '';
    const wal = statFingerprint(`${canonical}-wal`, true, nowMs) || 'absent';
    return `${canonical}|db:${main}|wal:${wal}`;
  } catch {
    return '';
  }
}

/** Full-content signature (SHA-256 of DB + WAL); used where byte-level equality must be proven (snapshot copies). */
export function getSqliteContentSignature(dbPath) {
  try {
    const canonical = safeRealPath(dbPath);
    const main = hashFileFingerprint(canonical, false);
    if (!main) return '';
    const wal = hashFileFingerprint(`${canonical}-wal`, true) || 'absent';
    return `${canonical}|db:${main}|wal:${wal}`;
  } catch {
    return '';
  }
}

function statFingerprint(filePath, missingOk, nowMs) {
  let st;
  try {
    st = statSync(filePath, { bigint: true });
  } catch (err) {
    if (missingOk && err?.code === 'ENOENT') return null;
    throw err;
  }
  // An empty WAL carries no database state; SQLite (even read-only openers, incl. ours) recreates/truncates it,
  // which bumps its timestamps without any content change, so it must not invalidate caches.
  if (missingOk && st.size === 0n) return 'empty';
  // A non-empty WAL is always content-hashed: SQLite running as root fchown()s the WAL on every open (ctime bump),
  // so ctime is useless here, and same-size WAL frame rewrites can keep a coarse mtime. WALs are small (MBs).
  if (missingOk) return hashFileFingerprint(filePath, missingOk);
  const base = `${st.dev}:${st.ino}:${st.size}:${st.mtimeNs}:${st.ctimeNs}`;
  const touchedMs = Number((st.ctimeNs > st.mtimeNs ? st.ctimeNs : st.mtimeNs) / 1000000n);
  // Future timestamps (clock skew) are treated as hot too.
  if (nowMs - touchedMs < HOT_WINDOW_MS) {
    const digest = hashFileFingerprint(filePath, missingOk);
    return digest ? `${base}:hot:${digest.slice(digest.lastIndexOf(':') + 1)}` : null;
  }
  return base;
}

/** Hash the complete file through one fd and reject metadata changes during the read. */
function hashFileFingerprint(filePath, missingOk) {
  let fd;
  try {
    fd = openSync(filePath, 'r');
    const before = fstatSync(fd, { bigint: true });
    const hash = createHash('sha256');
    const chunk = Buffer.allocUnsafe(1024 * 1024);
    let position = 0;
    while (true) {
      const bytesRead = readSync(fd, chunk, 0, chunk.length, position);
      if (bytesRead === 0) break;
      hash.update(chunk.subarray(0, bytesRead));
      position += bytesRead;
    }
    const after = fstatSync(fd, { bigint: true });
    if (before.dev !== after.dev || before.ino !== after.ino || before.size !== after.size
      || before.mtimeNs !== after.mtimeNs || before.ctimeNs !== after.ctimeNs
      || BigInt(position) !== after.size) {
      throw new Error(`File changed while fingerprinting ${basename(filePath)}`);
    }
    return `${after.dev}:${after.ino}:${after.size}:${after.mtimeNs}:${hash.digest('hex')}`;
  } catch (err) {
    if (missingOk && err?.code === 'ENOENT') return null;
    throw err;
  } finally {
    if (fd !== undefined) {
      try { closeSync(fd); } catch {}
    }
  }
}

function signatureContentDigests(signature) {
  const dbAt = signature.indexOf('|db:');
  const walAt = signature.indexOf('|wal:');
  if (dbAt < 0 || walAt < 0) return '';
  const componentDigest = (part) => part.slice(part.lastIndexOf(':') + 1);
  return `${componentDigest(signature.slice(dbAt + 4, walAt))}|${componentDigest(signature.slice(walAt + 5))}`;
}

function safeRealPath(p) {
  try {
    return realpathSync(p);
  } catch {
    return resolve(p);
  }
}

/**
 * Open an SQLite database read-only directly (SQLite's native atomic read snapshot).
 * Falls back to consistency-checked snapshot copy only when direct readOnly open throws.
 */
export function withReadOnlySqlite(dbPath, fn, testHooks = {}) {
  if (typeof fn !== 'function') throw new TypeError('withReadOnlySqlite requires a callback');
  const openDatabase = testHooks.openDatabase || ((path, options) => new DatabaseSync(path, options));
  let db;
  let directOpenError;

  try {
    db = openDatabase(dbPath, { readOnly: true, timeout: 1500 });
  } catch (err) {
    directOpenError = err;
  }

  if (db) {
    try {
      return fn(db);
    } finally {
      try { db.close(); } catch {}
    }
  }

  let lastErr = directOpenError || new Error(`Failed to open SQLite database ${basename(dbPath)}`);
  for (let attempt = 0; attempt < 2; attempt++) {
    const sigBefore = getSqliteContentSignature(dbPath);
    if (!sigBefore) {
      lastErr = new Error(`Could not fingerprint SQLite source before snapshot: ${basename(dbPath)}`);
      continue;
    }

    const tempDir = mkdtempSync(join(tmpdir(), 'xiaoguo-ro-'));
    const tmpDb = join(tempDir, basename(dbPath));
    let snapshotDb = null;
    let retry = false;
    try {
      copyFileSync(dbPath, tmpDb);
      // The WAL is part of the database state; -shm is a rebuildable transient index and is not copied.
      const walPath = `${dbPath}-wal`;
      if (existsSync(walPath)) copyFileSync(walPath, `${tmpDb}-wal`);
      testHooks.afterSnapshotCopy?.({ attempt, sourcePath: dbPath, snapshotPath: tmpDb });

      const sigAfter = getSqliteContentSignature(dbPath);
      const snapshotSig = getSqliteContentSignature(tmpDb);
      if (!sigAfter || sigBefore !== sigAfter
        || !snapshotSig
        || signatureContentDigests(sigBefore) !== signatureContentDigests(snapshotSig)) {
        lastErr = new Error(`Concurrent modification or inconsistent snapshot of ${basename(dbPath)}`);
        retry = true;
      } else {
        try {
          snapshotDb = openDatabase(tmpDb, { readOnly: true, timeout: 1500 });
        } catch (err) {
          lastErr = err;
          retry = true;
        }
      }
    } catch (err) {
      lastErr = err;
      retry = true;
    }

    if (retry || !snapshotDb) {
      if (snapshotDb) {
        try { snapshotDb.close(); } catch {}
      }
      rmSync(tempDir, { recursive: true, force: true });
      continue;
    }

    // Keep callback execution outside the retry/copy catch: application errors must propagate once.
    try {
      return fn(snapshotDb);
    } finally {
      try { snapshotDb.close(); } catch {}
      rmSync(tempDir, { recursive: true, force: true });
    }
  }
  throw lastErr;
}

export function readSlotSummaries(slotDir, warnings = []) {
  const out = new Map();
  const sumDbPath = join(slotDir, 'conversation_summaries.db');
  if (!existsSync(sumDbPath)) return out;

  try {
    withReadOnlySqlite(sumDbPath, (db) => {
      const stmt = db.prepare(`
        SELECT conversation_id, title, step_count, last_modified_time, workspace_uris,
               status, agent_name, parent_conversation_id, nesting_depth
        FROM conversation_summaries
      `);

      for (const r of stmt.iterate()) {
        const tsMs = r.last_modified_time ? Date.parse(String(r.last_modified_time)) : 0;
        out.set(String(r.conversation_id), {
          sessionId: String(r.conversation_id),
          title: String(r.title || '').trim(),
          stepCount: Number(r.step_count) || 0,
          updatedAt: Number.isFinite(tsMs) && tsMs > 0 ? Math.floor(tsMs / 1000) : 0,
          workspaceUris: String(r.workspace_uris || ''),
          status: normalizeStatus(r.status),
          agentName: String(r.agent_name || '').trim(),
          parentSessionId: String(r.parent_conversation_id || '').trim(),
          nestingDepth: Number(r.nesting_depth) || 0,
        });
      }

      try {
        for (const pr of db.prepare('SELECT conversation_id, parent_id FROM conversation_parents').iterate()) {
          const existing = out.get(String(pr.conversation_id));
          if (existing && !existing.parentSessionId) {
            existing.parentSessionId = String(pr.parent_id || '').trim();
          }
        }
      } catch {
        // Optional table in older builds
      }
    });
  } catch (err) {
    warnings.push({
      source: 'official',
      file: sumDbPath,
      error: `Failed to read conversation_summaries.db: ${err instanceof Error ? err.message : String(err)}`,
    });
  }

  return out;
}

function normalizeStatus(rawStatus) {
  const s = String(rawStatus || '').toUpperCase();
  if (s.includes('RUNNING') || s.includes('ACTIVE')) return 'running';
  if (s.includes('WAITING')) return 'waiting';
  if (s.includes('ERROR') || s.includes('FAILED')) return 'error';
  return 'idle';
}

export function parseConversationDb(dbPath, sessionId, opts = {}) {
  const useCache = opts.useCache !== false;
  const canonical = safeRealPath(dbPath);
  const sig = useCache ? getSqliteSignature(canonical) : '';
  const cached = useCache ? dbRecordCache.get(canonical) : null;
  if (cached && sig && cached.sig === sig) {
    touchDbCache(canonical, cached);
    return cached.result;
  }

  let fallbackTs = 0;
  try {
    const wal = `${canonical}-wal`;
    const target = existsSync(wal) && statSync(wal).size > 0 ? wal : canonical;
    fallbackTs = Math.floor(statSync(target).mtimeMs / 1000);
  } catch {
    fallbackTs = 0;
  }

  const turns = [];
  const dbWarnings = [];
  let trailingCompacts = 0;
  let truncatedBlobs = 0;
  let splitInconsistentCount = 0;
  let fatalReadError = false;

  try {
    withReadOnlySqlite(canonical, (db) => {
      const stepTimes = new Map();
      const stepDetails = new Map();
      const compactSteps = [];

      try {
        for (const row of db.prepare('SELECT idx, metadata FROM steps WHERE metadata IS NOT NULL').iterate()) {
          const meta = parseStepMetadata(row.metadata);
          if (meta.truncated) {
            truncatedBlobs += 1;
            continue;
          }
          const idx = Number(row.idx);
          if (meta.tStart > 0) stepTimes.set(idx, Math.floor(meta.tStart));
          if (meta.usage || meta.tStart > 0) stepDetails.set(idx, meta);
        }

        for (const row of db.prepare('SELECT idx, step_payload FROM steps WHERE step_type = 23 AND status = 3 ORDER BY idx ASC').iterate()) {
          const cp = parseCompactStepPayload(row.step_payload);
          if (cp.truncated) {
            truncatedBlobs += 1;
            continue;
          }
          if (cp.isCollapse && cp.summaryBytes > 0) {
            const det = stepDetails.get(Number(row.idx));
            const u = det?.usage;
            const sumTok = (u?.text || u?.output) || Math.max(500, Math.round(cp.summaryBytes / 3.2));
            compactSteps.push({ idx: Number(row.idx), sumTok });
          }
        }
      } catch (stepErr) {
        dbWarnings.push(`steps query failed: ${stepErr instanceof Error ? stepErr.message : String(stepErr)}`);
      }

      let maxGmStep = -1;
      for (const row of db.prepare('SELECT idx, data FROM gen_metadata ORDER BY idx ASC').iterate()) {
        const gmIdx = Number(row.idx);
        const decoded = parseGenMetadataBlob(row.data);
        if (decoded.truncated) {
          truncatedBlobs += 1;
          continue;
        }

        const stepIndices = decoded.stepIndices;
        if (stepIndices.length > 0) {
          const maxS = Math.max(...stepIndices);
          if (maxS > maxGmStep) maxGmStep = maxS;
        }

        let ts = 0;
        const stepAttempts = [];
        for (const sIdx of stepIndices) {
          const stVal = stepTimes.get(sIdx) || 0;
          if (stVal > ts) ts = stVal;
          const det = stepDetails.get(sIdx);
          if (det?.usage) stepAttempts.push(det);
        }
        if (ts <= 0) ts = stepTimes.get(gmIdx) || fallbackTs;

        for (const entry of decoded.entries) {
          const totalUsage = entry.cumulativeUsage || entry.attemptUsages[entry.attemptUsages.length - 1] || stepAttempts[stepAttempts.length - 1]?.usage;
          if (!totalUsage) continue;

          let lastAttemptUsage = entry.attemptUsages[entry.attemptUsages.length - 1] || totalUsage;
          let realTtft = entry.ttftSec;
          let realStream = entry.streamSec;

          if (stepAttempts.length > 0) {
            const lastAtt = stepAttempts[stepAttempts.length - 1];
            lastAttemptUsage = lastAtt.usage;
            const stepTtft = lastAtt.tFirstToken > 0 && lastAtt.tStart > 0 && lastAtt.tFirstToken >= lastAtt.tStart
              ? lastAtt.tFirstToken - lastAtt.tStart
              : entry.ttftSec;
            const stepStream = lastAtt.tEnd > 0 && lastAtt.tFirstToken > 0 && lastAtt.tEnd >= lastAtt.tFirstToken
              ? lastAtt.tEnd - lastAtt.tFirstToken
              : entry.streamSec;
            if (stepTtft + stepStream > 0.05) {
              realTtft = stepTtft;
              realStream = stepStream;
            }
          } else if (entry.retryCount > 0 && entry.attemptUsages.length > 1 && entry.ttftSec > 0) {
            realTtft = entry.ttftSec * entry.attemptUsages.length;
          }

          if (totalUsage.splitInconsistent || lastAttemptUsage.splitInconsistent) {
            splitInconsistentCount += 1;
          }

          turns.push({
            sessionId,
            stepIndex: gmIdx,
            minStepIndex: stepIndices.length ? Math.min(...stepIndices) : gmIdx,
            ts,
            rawModel: entry.modelName,
            displayName: entry.modelDisplay,
            inputUncached: totalUsage.inputUncached,
            cacheRead: totalUsage.cacheRead,
            outputTokens: totalUsage.output,
            thinkingTokens: totalUsage.thinking,
            textTokens: totalUsage.text,
            hasThinkingSplit: totalUsage.hasThinkingSplit,
            splitInconsistent: Boolean(totalUsage.splitInconsistent || lastAttemptUsage.splitInconsistent),
            ctxInputUncached: lastAttemptUsage.inputUncached,
            ctxCacheRead: lastAttemptUsage.cacheRead,
            speedOutputTokens: lastAttemptUsage.output,
            speedThinkingTokens: lastAttemptUsage.thinking,
            speedVisibleTokens: lastAttemptUsage.text,
            ttftSec: realTtft,
            streamSec: realStream,
            compactionLimit: entry.compactLimit,
            estCtx: entry.estCtx,
            compacted: entry.compactedFlag === 2,
          });
        }
      }

      if (turns.length > 0 && compactSteps.length > 0) {
        const trailing = compactSteps.filter((cs) => cs.idx > maxGmStep);
        if (trailing.length > 0) {
          trailingCompacts = trailing.length;
          turns[turns.length - 1].postCompactContext = 13000 + trailing[trailing.length - 1].sumTok;
        }
      }
    });
  } catch (err) {
    fatalReadError = true;
    dbWarnings.push(err instanceof Error ? err.message : String(err));
  }

  if (truncatedBlobs > 0) {
    dbWarnings.push(`Skipped ${truncatedBlobs} truncated Protobuf blob(s)`);
  }
  if (splitInconsistentCount > 0) {
    dbWarnings.push(`Ignored ${splitInconsistentCount} inconsistent thinking/visible token split(s)`);
  }

  const result = { turns, trailingCompacts, warnings: dbWarnings };
  if (useCache && sig && !fatalReadError) {
    setDbCache(canonical, sig, result);
  }
  return result;
}

/**
 * Stream `<slotDir>/brain/<cid>/.system_generated/logs/transcript.jsonl` in 64 KiB chunks.
 * Minimizes peak memory by discarding message `content` and `thinking` text per line.
 */
export function parseTranscriptFallback(transcriptPath, sessionId, warnings = []) {
  const turns = [];
  if (!existsSync(transcriptPath)) return turns;

  const records = [];
  let malformedLines = 0;
  let fd;
  try {
    fd = openSync(transcriptPath, 'r');
    const buf = Buffer.allocUnsafe(65536);
    const decoder = new TextDecoder('utf-8', { fatal: false });
    let leftover = '';

    const processLine = (line, isLast) => {
      const trimmed = line.trim();
      if (!trimmed) return;
      try {
        const obj = JSON.parse(trimmed);
        records.push({
          type: obj.type,
          step_index: obj.step_index,
          created_at: obj.created_at,
          model: obj.model,
          input_tokens: obj.input_tokens,
          cache_read_tokens: obj.cache_read_tokens,
          output_tokens: obj.output_tokens,
          hasToolCalls: Array.isArray(obj.tool_calls) && obj.tool_calls.length > 0,
        });
      } catch {
        if (!isLast) malformedLines += 1;
      }
    };

    while (true) {
      const bytesRead = readSync(fd, buf, 0, buf.length, null);
      if (bytesRead <= 0) break;
      leftover += decoder.decode(buf.subarray(0, bytesRead), { stream: true });
      let nl = leftover.indexOf('\n');
      let start = 0;
      while (nl !== -1) {
        processLine(leftover.slice(start, nl), false);
        start = nl + 1;
        nl = leftover.indexOf('\n', start);
      }
      if (start > 0) leftover = leftover.slice(start);
    }
    leftover += decoder.decode();
    if (leftover) processLine(leftover, true);
  } catch (err) {
    warnings.push({
      source: 'official',
      file: transcriptPath,
      error: `Failed to read transcript: ${err instanceof Error ? err.message : String(err)}`,
    });
    return turns;
  } finally {
    if (fd !== undefined) {
      try { closeSync(fd); } catch {}
    }
  }

  if (malformedLines > 0) {
    warnings.push({
      source: 'official',
      file: transcriptPath,
      error: `Skipped ${malformedLines} malformed JSONL line(s)`,
    });
  }

  let lastUserTs = 0;
  for (let i = 0; i < records.length; i++) {
    const rec = records[i];
    const recTs = parseIsoTs(rec.created_at);
    if (rec.type === 'USER_INPUT') {
      lastUserTs = recTs;
      continue;
    }
    if (rec.type !== 'PLANNER_RESPONSE') continue;

    const next = records[i + 1];
    const nextTs = next ? parseIsoTs(next.created_at) : 0;
    const isStoppedForUser = next && (next.type === 'USER_INPUT' || next.type === 'SYSTEM_MESSAGE' || next.type === 'ERROR_MESSAGE');
    const isInterrupted = Boolean(next && next.type === 'ERROR_MESSAGE');

    let estStream = 0;
    if (!isStoppedForUser && nextTs > recTs && nextTs - recTs <= 600) {
      estStream = nextTs - recTs;
    }
    const approxTtft = lastUserTs > 0 && recTs >= lastUserTs && recTs - lastUserTs <= 120 ? recTs - lastUserTs : 0;
    lastUserTs = 0;

    turns.push({
      sessionId,
      stepIndex: Number(rec.step_index) || i,
      ts: Math.floor(recTs),
      rawModel: String(rec.model || ''),
      displayName: String(rec.model || ''),
      inputUncached: Number(rec.input_tokens) || 0,
      cacheRead: Number(rec.cache_read_tokens) || 0,
      outputTokens: Number(rec.output_tokens) || 0,
      thinkingTokens: null,
      textTokens: null,
      hasThinkingSplit: false,
      ttftSec: approxTtft,
      streamSec: estStream,
      hasToolCalls: rec.hasToolCalls,
      isInterrupted,
      compactionLimit: 0,
      compacted: false,
    });
  }

  return turns;
}

export function readAntigravitySlot(slot, opts = {}) {
  const warnings = [];
  const summaries = readSlotSummaries(slot.dir, warnings);
  const convDir = join(slot.dir, 'conversations');
  const brainDir = join(slot.dir, 'brain');
  const useCache = opts.useCache !== false;

  const sessionIds = new Set(summaries.keys());
  if (existsSync(convDir)) {
    for (const file of readdirSync(convDir)) {
      if (file.endsWith('.db')) sessionIds.add(file.slice(0, -3));
    }
  }
  if (existsSync(brainDir)) {
    for (const ent of readdirSync(brainDir, { withFileTypes: true })) {
      if (ent.isDirectory()) sessionIds.add(ent.name);
    }
  }

  let targetIds = Array.from(sessionIds);
  if (opts.maxRecentSessions > 0) {
    targetIds.sort((a, b) => (summaries.get(b)?.updatedAt || 0) - (summaries.get(a)?.updatedAt || 0));
    targetIds = targetIds.slice(0, opts.maxRecentSessions);
  }

  const sessions = [];
  const allTurns = [];

  for (const cid of targetIds) {
    const dbPath = join(convDir, `${cid}.db`);
    const transcriptPath = join(brainDir, cid, '.system_generated', 'logs', 'transcript.jsonl');

    let parsed = { turns: [], trailingCompacts: 0, warnings: [] };
    if (existsSync(dbPath)) {
      parsed = parseConversationDb(dbPath, cid, { useCache });
      for (const msg of parsed.warnings || []) {
        warnings.push({ source: 'official', slot: slot.id, file: dbPath, error: msg });
      }
    }
    if (parsed.turns.length === 0 && existsSync(transcriptPath)) {
      parsed = { turns: parseTranscriptFallback(transcriptPath, cid, warnings), trailingCompacts: 0, warnings: [] };
    }
    if (parsed.turns.length === 0) continue;

    const meta = summaries.get(cid) || {};
    const sessionKey = `official:${slot.id}:${cid}`;

    sessions.push({
      key: sessionKey,
      sessionId: cid,
      slot: slot.id,
      source: 'official',
      title: meta.title || cid.slice(0, 8),
      status: meta.status || 'idle',
      agentName: meta.agentName || '',
      parentSessionId: meta.parentSessionId ? `official:${slot.id}:${meta.parentSessionId}` : '',
      nestingDepth: meta.nestingDepth || 0,
      updatedAt: meta.updatedAt || parsed.turns[parsed.turns.length - 1]?.ts || 0,
      trailingCompacts: parsed.trailingCompacts,
      transcriptPath: existsSync(transcriptPath) ? transcriptPath : '',
    });

    for (const t of parsed.turns) {
      allTurns.push({
        ...t,
        sessionKey,
        slot: slot.id,
        source: 'official',
      });
    }
  }

  return { sessions, turns: allTurns, warnings };
}

function parseIsoTs(str) {
  if (!str) return 0;
  const ms = Date.parse(String(str));
  return Number.isFinite(ms) ? ms / 1000 : 0;
}
