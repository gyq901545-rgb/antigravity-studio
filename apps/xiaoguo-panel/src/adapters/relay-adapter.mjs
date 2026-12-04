/**
 * Read-only adapter for Relay Gateway (`~/.antigravity-web/transcripts.db`).
 * - Uses `stmt.iterate()` to stream rows one by one without holding all `payload_json` strings in RAM at once.
 * - Reports malformed `payload_json` rows and inconsistent thinking/output splits in `warnings`.
 * - Supports `antigravity-web` `usageRecord`, OpenAI `usage`, and Anthropic `usage` (including `cache_creation_input_tokens`).
 */

import { existsSync, realpathSync } from 'node:fs';
import { resolve } from 'node:path';
import { getSqliteSignature, withReadOnlySqlite } from './antigravity-sqlite.mjs';

const relayCacheByPath = new Map();

function safeRealPath(p) {
  try {
    return realpathSync(p);
  } catch {
    return resolve(p);
  }
}

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function cleanModelHint(value) {
  const s = String(value || '').trim();
  if (!s || s === 'Relay' || s === 'relay-model' || UUID_RE.test(s)) return '';
  return s;
}

function resolveCallModel(callModel, parentRawModel) {
  const cleaned = cleanModelHint(callModel);
  if (!cleaned) return parentRawModel;
  if (cleaned.includes('·') || cleaned.includes('/')) return cleaned;
  const dotIdx = parentRawModel.indexOf('·');
  if (dotIdx !== -1) {
    const prefix = parentRawModel.slice(0, dotIdx).trim();
    if (prefix) return `${prefix} · ${cleaned}`;
  }
  return cleaned;
}

function validateThinkingSplit(rawThink, outputTokens) {
  if (rawThink === undefined || rawThink === null || !Number.isFinite(Number(rawThink))) {
    return { hasThinkingSplit: false, thinkingTokens: null, textTokens: null, splitInconsistent: false };
  }
  const tVal = Math.trunc(Number(rawThink));
  if (tVal < 0 || tVal > outputTokens) {
    return { hasThinkingSplit: false, thinkingTokens: null, textTokens: null, splitInconsistent: true };
  }
  return { hasThinkingSplit: true, thinkingTokens: tVal, textTokens: outputTokens - tVal, splitInconsistent: false };
}

export function extractRelayTurns(payload, fallbackModel = 'relay-model', opts = {}) {
  if (!payload || typeof payload !== 'object') return [];
  const ur = payload.usageRecord && typeof payload.usageRecord === 'object' ? payload.usageRecord : null;
  const rawCalls = Array.isArray(ur?.llmCalls) ? ur.llmCalls : null;

  if (rawCalls && rawCalls.length > 0) {
    const parentRawModel = cleanModelHint(ur?.model)
      || cleanModelHint(payload.model)
      || cleanModelHint(fallbackModel)
      || 'relay-model';
    const baseTs = Number(opts.baseTs) || 0;
    const baseStepIndex = Number(opts.baseStepIndex) || 0;
    const outTurns = [];

    for (let idx = 0; idx < rawCalls.length; idx++) {
      const c = rawCalls[idx];
      if (!c || typeof c !== 'object') continue;

      const outputTokens = numOrZero(c.out ?? c.outputTokens ?? c.completion_tokens);
      const cacheRead = numOrZero(c.cacheRead ?? c.cacheReadTokens ?? c.cached_tokens);
      const cacheWrite = numOrZero(c.cacheWrite ?? c.cacheWriteTokens ?? c.cacheCreationTokens);
      let inputUncached = 0;
      if (c.inUncached !== undefined && c.inUncached !== null && Number.isFinite(Number(c.inUncached))) {
        inputUncached = numOrZero(c.inUncached) + cacheWrite;
      } else {
        const rawIn = numOrZero(c.in ?? c.inputTokens ?? c.prompt_tokens);
        const api = String(c.api || '').toLowerCase();
        inputUncached = api === 'anthropic'
          ? rawIn + cacheWrite
          : (rawIn >= cacheRead ? rawIn - cacheRead : rawIn) + cacheWrite;
      }

      const split = validateThinkingSplit(c.think ?? c.thinkingTokens ?? c.reasoningTokens, outputTokens);
      const rawTtft = numOrZero(c.ttftSec);
      const rawStream = numOrZero(c.streamSec);
      const rawElapsed = numOrZero(c.elapsedSec);

      let streamSec = 0;
      let ttftSec = 0;
      let tpsKind = '';

      if (rawStream > 0) {
        streamSec = rawStream;
        ttftSec = rawTtft > 0 ? rawTtft : (rawElapsed > rawStream ? rawElapsed - rawStream : 0);
        tpsKind = 'stream_generation';
      } else if (rawElapsed > 0) {
        // Pure single-HTTP-call duration (zero local tool execution contamination); no token stream split.
        streamSec = 0;
        ttftSec = rawTtft > 0 ? rawTtft : rawElapsed;
        tpsKind = 'single_call_e2e';
      }

      if (inputUncached <= 0 && cacheRead <= 0 && outputTokens <= 0) {
        continue;
      }

      const toolsCount = Math.max(0, Math.trunc(Number(c.toolsCount) || 0));
      const hasToolCalls = Boolean(c.hasTools || toolsCount > 0);
      const callTs = Number(c.ts) > 0 ? Math.trunc(Number(c.ts)) : baseTs;
      const callModel = resolveCallModel(c.model, parentRawModel);

      outTurns.push({
        rawModel: callModel,
        displayName: callModel,
        stepIndex: baseStepIndex * 1000 + idx,
        ts: callTs,
        inputUncached,
        cacheRead,
        outputTokens,
        thinkingTokens: split.thinkingTokens,
        textTokens: split.textTokens,
        hasThinkingSplit: split.hasThinkingSplit,
        splitInconsistent: split.splitInconsistent,
        ttftSec,
        streamSec,
        reportedTps: 0,
        tpsKind,
        toolsCount,
        hasToolCalls,
        isInterrupted: Boolean(c.incomplete || (payload.aborted && idx === rawCalls.length - 1)),
        compacted: idx === 0 && Boolean(payload.checkpoint),
        callIndex: idx + 1,
        turnCallsTotal: rawCalls.length,
        apiProtocol: String(c.api || ''),
      });
    }

    if (outTurns.length > 0) return outTurns;
  }

  const single = extractRelayTelemetry(payload, fallbackModel);
  if (!single) return [];
  return [{
    ...single,
    displayName: single.rawModel,
    stepIndex: Number(opts.baseStepIndex) || 0,
    ts: Number(opts.baseTs) || 0,
  }];
}

export function extractRelayTelemetry(payload, fallbackModel = 'relay-model') {
  if (!payload || typeof payload !== 'object') return null;

  const ur = payload.usageRecord && typeof payload.usageRecord === 'object' ? payload.usageRecord : null;
  const nestedUsage = payload.usage && typeof payload.usage === 'object' ? payload.usage : null;
  const rawModel = cleanModelHint(ur?.model)
    || cleanModelHint(payload.model)
    || cleanModelHint(fallbackModel)
    || 'relay-model';

  let inputUncached = 0;
  let cacheRead = 0;
  let outputTokens = 0;
  let thinkingTokens = null;
  let textTokens = null;
  let hasThinkingSplit = false;
  let splitInconsistent = false;
  let streamSec = 0;
  let approxTtft = 0;
  let reportedTps = 0;
  let tpsKind = '';

  const applyThinking = (rawThink) => {
    if (rawThink === undefined || rawThink === null || !Number.isFinite(Number(rawThink))) return;
    const tVal = Math.trunc(Number(rawThink));
    if (tVal < 0 || tVal > outputTokens) {
      splitInconsistent = true;
      hasThinkingSplit = false;
      thinkingTokens = null;
      textTokens = null;
    } else {
      hasThinkingSplit = true;
      thinkingTokens = tVal;
      textTokens = outputTokens - tVal;
    }
  };

  if (ur) {
    outputTokens = numOrZero(ur.outputTokens ?? ur.output ?? ur.completion_tokens);
    const cacheWrite = numOrZero(ur.cacheWriteTokens ?? ur.cacheCreationTokens ?? ur.cache_creation_input_tokens);
    if (ur.inputUncached !== undefined) {
      inputUncached = numOrZero(ur.inputUncached) + cacheWrite;
      cacheRead = numOrZero(ur.cacheRead ?? ur.cacheReadTokens ?? ur.cached_tokens);
    } else if (ur.prompt_tokens !== undefined) {
      const promptTok = numOrZero(ur.prompt_tokens);
      const cachedTok = numOrZero(ur.cacheRead ?? ur.cached_tokens ?? ur.prompt_tokens_details?.cached_tokens);
      cacheRead = cachedTok;
      inputUncached = Math.max(0, promptTok - cachedTok);
    } else {
      inputUncached = numOrZero(ur.inputTokens ?? ur.input_tokens) + cacheWrite;
      const explicitCache = ur.cacheRead ?? ur.cacheReadTokens ?? ur.cache_read_input_tokens;
      if (explicitCache !== undefined) {
        cacheRead = numOrZero(explicitCache);
      } else {
        const totalTok = numOrZero(ur.totalTokens);
        cacheRead = totalTok > inputUncached + outputTokens ? totalTok - inputUncached - outputTokens : 0;
      }
    }

    applyThinking(ur.thinkingTokens ?? ur.reasoningTokens ?? ur.reasoning_tokens ?? ur.completion_tokens_details?.reasoning_tokens);

    const genSec = numOrZero(ur.generationSec);
    const llmStreamSec = numOrZero(ur.llmStreamSec);
    const llmElapsedSec = numOrZero(ur.llmElapsedSec);
    const elapsedSec = numOrZero(ur.elapsedSec ?? payload.elapsedSec);
    const firstContentSec = numOrZero(ur.firstContentSec);
    const thinkSec = numOrZero(payload.thinkSec);
    reportedTps = numOrZero(ur.outputTps);
    tpsKind = String(ur.tpsKind || '');

    if (genSec > 0) {
      streamSec = genSec;
      approxTtft = firstContentSec > 0 ? firstContentSec : (elapsedSec > genSec ? elapsedSec - genSec : thinkSec);
    } else if (llmStreamSec > 0) {
      streamSec = llmStreamSec;
      approxTtft = firstContentSec > 0 ? firstContentSec : (llmElapsedSec > llmStreamSec ? llmElapsedSec - llmStreamSec : thinkSec);
      tpsKind = 'stream_generation';
      reportedTps = 0;
    } else if (tpsKind === 'turn_average' || tpsKind === 'e2e') {
      streamSec = 0;
      approxTtft = firstContentSec > 0 ? firstContentSec : thinkSec;
    } else if (reportedTps > 0 && outputTokens > 0) {
      streamSec = outputTokens / reportedTps;
      approxTtft = firstContentSec > 0 ? firstContentSec : (elapsedSec > streamSec ? elapsedSec - streamSec : thinkSec);
    }
  } else if (nestedUsage) {
    outputTokens = numOrZero(nestedUsage.output_tokens ?? nestedUsage.completion_tokens ?? nestedUsage.outputTokens);

    if (nestedUsage.prompt_tokens !== undefined) {
      const promptTok = numOrZero(nestedUsage.prompt_tokens);
      const cachedTok = numOrZero(nestedUsage.prompt_tokens_details?.cached_tokens ?? nestedUsage.cached_tokens);
      cacheRead = cachedTok;
      inputUncached = Math.max(0, promptTok - cachedTok);
    } else {
      // Anthropic format: input_tokens & cache_creation_input_tokens are uncached input; cache_read_input_tokens is cached read
      inputUncached = numOrZero(nestedUsage.input_tokens ?? nestedUsage.inputUncached ?? nestedUsage.inputTokens)
        + numOrZero(nestedUsage.cache_creation_input_tokens ?? nestedUsage.cacheCreationTokens);
      cacheRead = numOrZero(nestedUsage.cache_read_input_tokens ?? nestedUsage.cacheRead ?? nestedUsage.cache_read_tokens);
    }

    applyThinking(
      nestedUsage.completion_tokens_details?.reasoning_tokens
      ?? nestedUsage.reasoning_tokens
      ?? nestedUsage.thinking_tokens
      ?? nestedUsage.thinkingTokens,
    );

    const genSec = numOrZero(payload.generationSec);
    const elapsedSec = numOrZero(payload.elapsedSec);
    if (genSec > 0) {
      streamSec = genSec;
      approxTtft = elapsedSec > genSec ? elapsedSec - genSec : numOrZero(payload.thinkSec);
    }
  } else {
    return null;
  }

  if (inputUncached <= 0 && cacheRead <= 0 && outputTokens <= 0 && reportedTps <= 0) {
    return null;
  }

  return {
    rawModel,
    inputUncached,
    cacheRead,
    outputTokens,
    thinkingTokens,
    textTokens,
    hasThinkingSplit,
    splitInconsistent,
    ttftSec: approxTtft,
    streamSec,
    reportedTps,
    tpsKind,
    toolsCount: Array.isArray(payload.tools) ? payload.tools.length : 0,
    hasToolCalls: Array.isArray(payload.tools) && payload.tools.length > 0,
    isInterrupted: Boolean(payload.aborted),
    compacted: Boolean(payload.checkpoint),
  };
}

export function readRelaySource(relaySource, opts = {}) {
  if (!relaySource || !relaySource.transcriptsDb || !existsSync(relaySource.transcriptsDb)) {
    return { sessions: [], turns: [], warnings: [] };
  }

  const useCache = opts.useCache !== false;
  const canonical = safeRealPath(relaySource.transcriptsDb);
  const sig = useCache ? getSqliteSignature(canonical) : '';
  const cached = useCache ? relayCacheByPath.get(canonical) : null;
  if (cached && sig && cached.sig === sig) {
    return cached.result;
  }

  const sessions = [];
  const turns = [];
  const warnings = [];
  let fatalReadError = false;
  let malformedMessages = 0;
  let splitInconsistentCount = 0;

  try {
    withReadOnlySqlite(canonical, (db) => {
      const sessionMap = new Map();
      const sessionFallbackUsage = new Map();

      const sessStmt = db.prepare(`
        SELECT sid, updated_at, title, relay, alias_acp, usage_json
        FROM sessions
        WHERE relay > 0
        ORDER BY updated_at DESC
      `);

      for (const s of sessStmt.iterate()) {
        const sid = String(s.sid);
        const sessionKey = `relay:relay:${sid}`;
        sessionMap.set(sid, {
          key: sessionKey,
          sessionId: sid,
          slot: 'relay',
          source: 'relay',
          title: String(s.title || sid).trim(),
          status: 'idle',
          agentName: String(s.alias_acp || 'Relay').trim(),
          parentSessionId: '',
          nestingDepth: 0,
          updatedAt: Number(s.updated_at) || 0,
          trailingCompacts: 0,
        });
        if (s.usage_json && s.usage_json !== '{}') {
          sessionFallbackUsage.set(sid, {
            aliasAcp: cleanModelHint(s.alias_acp) || 'relay-model',
            updatedAt: Number(s.updated_at) || 0,
            usageJson: String(s.usage_json),
          });
        }
      }

      const msgStmt = db.prepare(`
        SELECT m.sid, m.seq, m.ts, m.payload_json
        FROM messages m
        JOIN sessions s ON m.sid = s.sid
        WHERE s.relay > 0 AND m.role = 'assistant'
        ORDER BY m.ts ASC, m.seq ASC
      `);

      const sessionsWithMessages = new Set();
      const lastModelBySid = new Map();

      // Stream row by row via iterate() instead of .all() so full JSON text bodies don't accumulate in RAM
      for (const row of msgStmt.iterate()) {
        const sid = String(row.sid);
        const sessObj = sessionMap.get(sid);
        if (!sessObj) continue;

        let payload;
        try {
          payload = JSON.parse(String(row.payload_json || '{}'));
        } catch {
          malformedMessages += 1;
          continue;
        }

        const msgModel = cleanModelHint(payload?.usageRecord?.model) || cleanModelHint(payload?.model);
        if (msgModel) lastModelBySid.set(sid, msgModel);

        const extractedList = extractRelayTurns(payload, lastModelBySid.get(sid) || 'relay-model', {
          baseTs: Number(row.ts) || sessObj.updatedAt || 0,
          baseStepIndex: Number(row.seq) || 0,
        });
        payload = null;
        if (extractedList.length === 0) continue;

        sessionsWithMessages.add(sid);
        for (const extracted of extractedList) {
          if (extracted.splitInconsistent) splitInconsistentCount += 1;
          turns.push({
            sessionKey: sessObj.key,
            sessionId: sid,
            slot: 'relay',
            source: 'relay',
            compactionLimit: 0,
            ...extracted,
          });
        }
      }

      for (const [sid, fb] of sessionFallbackUsage.entries()) {
        if (!sessionsWithMessages.has(sid)) continue;
        let uj;
        try {
          uj = JSON.parse(fb.usageJson || '{}');
        } catch {
          continue;
        }
        const sessCacheRead = numOrZero(uj.cacheRead);
        if (sessCacheRead <= 0) continue;

        const sessTurns = turns.filter((t) => t.sessionId === sid);
        const existingCache = sessTurns.reduce((s, t) => s + (t.cacheRead || 0), 0);
        if (existingCache > 0 || sessTurns.length === 0) continue;

        // Backfill session-level cacheRead dropped by usageRecord schema v2 proportionally across uncached input
        const totalIn = sessTurns.reduce((s, t) => s + (t.inputUncached || 0), 0);
        let assigned = 0;
        for (let i = 0; i < sessTurns.length; i++) {
          const t = sessTurns[i];
          const share = i === sessTurns.length - 1
            ? Math.max(0, sessCacheRead - assigned)
            : (totalIn > 0
              ? Math.round(sessCacheRead * ((t.inputUncached || 0) / totalIn))
              : Math.round(sessCacheRead / sessTurns.length));
          t.cacheRead = share;
          t.cacheAttributed = true;
          assigned += share;
        }
      }

      for (const [sid, fb] of sessionFallbackUsage.entries()) {
        if (sessionsWithMessages.has(sid)) continue;
        let uj;
        try {
          uj = JSON.parse(fb.usageJson || '{}');
        } catch {
          malformedMessages += 1;
          continue;
        }
        const inTok = numOrZero(uj.in);
        const outTok = numOrZero(uj.out);
        const cacheTok = numOrZero(uj.cacheRead);
        if (inTok <= 0 && outTok <= 0 && cacheTok <= 0) continue;

        let hasThinkingSplit = false;
        let thinkingTokens = null;
        let textTokens = null;
        let splitInconsistent = false;

        if (uj.think !== undefined && uj.think !== null && Number.isFinite(Number(uj.think))) {
          const tv = Math.trunc(Number(uj.think));
          if (tv < 0 || tv > outTok) {
            splitInconsistent = true;
            splitInconsistentCount += 1;
          } else {
            hasThinkingSplit = true;
            thinkingTokens = tv;
            textTokens = outTok - tv;
          }
        }

        const sessObj = sessionMap.get(sid);
        const fallbackModel = lastModelBySid.get(sid) || fb.aliasAcp || 'relay-model';
        const fallbackCalls = Math.max(1, Math.trunc(numOrZero(uj.turns) || 1));
        sessionsWithMessages.add(sid);
        turns.push({
          sessionKey: sessObj.key,
          sessionId: sid,
          slot: 'relay',
          source: 'relay',
          stepIndex: 0,
          ts: fb.updatedAt || 0,
          rawModel: fallbackModel,
          displayName: fallbackModel,
          callCount: fallbackCalls,
          aggregatedFallback: true,
          inputUncached: inTok,
          cacheRead: cacheTok,
          outputTokens: outTok,
          thinkingTokens,
          textTokens,
          hasThinkingSplit,
          splitInconsistent,
          ttftSec: 0,
          streamSec: 0,
          reportedTps: 0,
          tpsKind: '',
          compactionLimit: 0,
          compacted: false,
        });
      }

      for (const sid of sessionsWithMessages) {
        sessions.push(sessionMap.get(sid));
      }
    });
  } catch (err) {
    fatalReadError = true;
    warnings.push({
      source: 'relay',
      file: canonical,
      error: `Failed to read relay transcripts.db: ${err instanceof Error ? err.message : String(err)}`,
    });
  }

  if (malformedMessages > 0) {
    warnings.push({
      source: 'relay',
      file: canonical,
      error: `Skipped ${malformedMessages} malformed JSON record(s) in relay transcripts.db`,
    });
  }
  if (splitInconsistentCount > 0) {
    warnings.push({
      source: 'relay',
      file: canonical,
      error: `Ignored ${splitInconsistentCount} inconsistent thinking/output split(s) in relay telemetry`,
    });
  }

  const result = { sessions, turns, warnings };
  if (useCache && sig && !fatalReadError) {
    if (relayCacheByPath.size > 32) {
      const oldest = relayCacheByPath.keys().next().value;
      relayCacheByPath.delete(oldest);
    }
    relayCacheByPath.set(canonical, { sig, result });
  }
  return result;
}

function numOrZero(v) {
  const n = Number(v);
  return Number.isFinite(n) && n > 0 ? n : 0;
}
