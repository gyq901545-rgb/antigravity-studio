/**
 * Unified data collector across all Antigravity CLI slots, Relay gateway (`transcripts.db`),
 * and `official_usage.db` diagnostics (cache drop root causes, slot quota snapshots, active requests).
 */

import { createHash } from 'node:crypto';
import { readdirSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { discoverSources } from './slot-discovery.mjs';
import { readAntigravitySlot } from './antigravity-sqlite.mjs';
import { readRelaySource } from './relay-adapter.mjs';
import { readOfficialUsageDiagnostics } from './official-usage-adapter.mjs';
import { computeContextChannels } from '../core/context-channels.mjs';
import { loadPricingCatalog } from '../core/model-normalizer.mjs';
import { buildOverview, enrichTurns, summarizeSession } from '../core/tps-engine.mjs';

function appendAll(dst, src) {
  if (!src?.length) return;
  for (let i = 0; i < src.length; i++) dst.push(src[i]);
}

export function collectTelemetry(opts = {}) {
  const discovered = discoverSources(opts);
  const catalog = loadPricingCatalog(opts.catalogPath);
  const nowSec = opts.nowSec || Date.now() / 1000;
  const useCache = opts.useCache !== false;

  const rawSessions = [];
  const rawTurns = [];
  const warnings = [];

  for (const slot of discovered.slots) {
    if (opts.onlySlot && opts.onlySlot !== slot.id) continue;
    const data = readAntigravitySlot(slot, {
      useCache,
      maxRecentSessions: opts.maxRecentSessions || 0,
    });
    appendAll(rawSessions, data.sessions);
    appendAll(rawTurns, data.turns);
    appendAll(warnings, data.warnings);
  }

  let diagnostics = {
    available: false,
    cacheDiagnostics: [],
    cacheSummary: { totalObserved: 0, dropsCount: 0, byCause: {} },
    quotaSnapshots: [],
    activeRequests: [],
    warnings: [],
  };

  if (discovered.relay && !opts.skipRelay) {
    if (discovered.relay.hasTranscriptsDb && (!opts.onlySlot || opts.onlySlot === 'relay')) {
      const relayData = readRelaySource(discovered.relay, { useCache });
      appendAll(rawSessions, relayData.sessions);
      appendAll(rawTurns, relayData.turns);
      appendAll(warnings, relayData.warnings);
    }
    if (discovered.relay.hasOfficialUsageDb && !opts.skipDiagnostics) {
      diagnostics = readOfficialUsageDiagnostics(discovered.relay.officialUsageDb, nowSec);
      appendAll(warnings, diagnostics.warnings);
    }
  }

  const enrichedTurns = enrichTurns(rawTurns, catalog);

  const turnsBySession = new Map();
  for (const t of enrichedTurns) {
    if (!turnsBySession.has(t.sessionKey)) turnsBySession.set(t.sessionKey, []);
    turnsBySession.get(t.sessionKey).push(t);
  }

  const transcriptPathByKey = new Map();
  for (const s of rawSessions) {
    if (s.transcriptPath) transcriptPathByKey.set(s.key, s.transcriptPath);
  }

  const sessionSummaries = rawSessions
    .map((s) => {
      const sTurns = turnsBySession.get(s.key) || [];
      return {
        key: s.key,
        ...summarizeSession(s, sTurns, nowSec),
      };
    })
    .sort((a, b) => (b.updatedAt || 0) - (a.updatedAt || 0));

  return {
    discovered,
    sessions: rawSessions,
    sessionSummaries,
    turns: enrichedTurns,
    turnsBySession,
    transcriptPathByKey,
    diagnostics,
    warnings,
    nowSec,
  };
}

/**
 * Cheap change detector for the background hub: stats (size + mtimeNs, no content reads) every file the collector
 * would read. Equal fingerprints mean nothing appended/rewritten (the hub still re-collects periodically as a
 * safety net for same-tick rewrites and time-dependent fields).
 */
export function computeSourceFingerprint(opts = {}) {
  const discovered = discoverSources(opts);
  const parts = [];
  const statPart = (p) => {
    try {
      const st = statSync(p, { bigint: true });
      parts.push(`${p}:${st.size}:${st.mtimeNs}`);
    } catch {
      parts.push(`${p}:-`);
    }
  };
  for (const slot of discovered.slots) {
    if (opts.onlySlot && opts.onlySlot !== slot.id) continue;
    statPart(join(slot.dir, 'conversation_summaries.db'));
    statPart(join(slot.dir, 'conversation_summaries.db-wal'));
    const convDir = join(slot.dir, 'conversations');
    let dbIds = new Set();
    try {
      const files = readdirSync(convDir).filter((f) => f.endsWith('.db') || f.endsWith('.db-wal')).sort();
      for (const f of files) {
        if (f.endsWith('.db')) dbIds.add(f.slice(0, -3));
        statPart(join(convDir, f));
      }
    } catch {
      dbIds = new Set();
    }
    const brainDir = join(slot.dir, 'brain');
    try {
      for (const ent of readdirSync(brainDir, { withFileTypes: true })) {
        if (!ent.isDirectory()) continue;
        // Transcripts are only parsed for sessions without a conversations DB (and for context channels of
        // the latest sessions, which the periodic refresh covers).
        if (!dbIds.has(ent.name)) statPart(join(brainDir, ent.name, '.system_generated', 'logs', 'transcript.jsonl'));
        else parts.push(ent.name);
      }
    } catch {
      parts.push(`${brainDir}:-`);
    }
  }
  if (discovered.relay && !opts.disableRelay) {
    for (const p of [discovered.relay.transcriptsDb, discovered.relay.officialUsageDb]) {
      if (!p) continue;
      statPart(p);
      statPart(`${p}-wal`);
    }
  }
  if (opts.catalogPath) statPart(opts.catalogPath);
  return createHash('sha1').update(parts.join('|')).digest('hex');
}

/** Fast one-shot snapshot for CLI statusline: reads only the target slot & top 5 recent sessions without hashing DBs. */
export function collectStatuslineSnapshot(opts = {}) {
  const discovered = discoverSources(opts);
  const targetSlot = typeof opts.slot === 'string' && opts.slot ? opts.slot : '';
  let onlySlot = targetSlot;
  if (!onlySlot) {
    const hostSlot = discovered.slots.find((s) => s.isCurrentHost);
    if (hostSlot) onlySlot = hostSlot.id;
  }

  const collected = collectTelemetry({
    ...opts,
    onlySlot: onlySlot || undefined,
    useCache: false,
    maxRecentSessions: onlySlot && onlySlot !== 'relay' ? 5 : 0,
    skipRelay: Boolean(onlySlot && onlySlot !== 'relay') || Boolean(opts.disableRelay),
    skipDiagnostics: true,
  });

  if (collected.sessionSummaries.length > 0 || onlySlot) {
    return collected;
  }
  return collectTelemetry({
    ...opts,
    useCache: false,
    maxRecentSessions: 5,
    skipDiagnostics: true,
  });
}

export function getSessionContextChannels(collected, sessionKey) {
  const sess = collected.sessionSummaries.find((s) => s.key === sessionKey || s.sessionId === sessionKey);
  if (!sess) return { available: false, totalContext: 0, compactionLimit: 256000, channels: [] };
  const transcriptPath = collected.transcriptPathByKey.get(sess.key) || '';
  return computeContextChannels({
    contextUsed: sess.contextUsed,
    compactionLimit: sess.compactionLimit,
    transcriptPath,
  });
}

export function buildCollectedOverview(opts = {}) {
  return buildOverviewFromCollected(collectTelemetry(opts), opts);
}

/** Slot picker entries (official CLI/desktop slots + relay gateway). */
export function listAvailableSlots(collected) {
  return [
    ...collected.discovered.slots.map((s) => ({
      id: s.id,
      surface: s.surface,
      source: 'official',
      isCurrentHost: s.isCurrentHost,
    })),
    ...(collected.discovered.relay?.hasTranscriptsDb ? [{
      id: 'relay',
      surface: 'antigravity-web',
      source: 'relay',
      isCurrentHost: false,
    }] : []),
  ];
}

/** Session summaries matching slot/source filters (sorted newest first). */
export function filterSessionSummaries(collected, opts = {}) {
  return collected.sessionSummaries.filter((s) => {
    if (opts.slot && opts.slot !== 'all' && s.slot !== opts.slot) return false;
    if (opts.source && opts.source !== 'all' && s.source !== opts.source) return false;
    return true;
  });
}

/** Diagnostics narrowed to a slot filter. */
export function filterDiagnostics(collected, opts = {}) {
  const slotFilter = opts.slot && opts.slot !== 'all' ? opts.slot : '';
  const pick = (arr) => (slotFilter ? (arr || []).filter((d) => d.slot === slotFilter) : (arr || []));
  return {
    available: collected.diagnostics.available,
    cacheSummary: collected.diagnostics.cacheSummary,
    cacheDiagnostics: pick(collected.diagnostics.cacheDiagnostics),
    quotaSnapshots: pick(collected.diagnostics.quotaSnapshots),
    activeRequests: pick(collected.diagnostics.activeRequests),
  };
}

/** Build the legacy `/api/overview` payload from an already-collected snapshot (no re-collection). */
export function buildOverviewFromCollected(collected, opts = {}) {
  const contextChannelsFor = typeof opts.contextChannelsFor === 'function'
    ? opts.contextChannelsFor
    : (key) => getSessionContextChannels(collected, key);
  const overview = buildOverview({
    sessions: collected.sessions,
    turns: collected.turns,
    rangeDays: opts.rangeDays ?? 7,
    slotFilter: opts.slot ?? 'all',
    sourceFilter: opts.source ?? 'all',
    nowSec: collected.nowSec,
    tzOffsetMin: opts.tzOffsetMin ?? 0,
  });

  const availableSlots = [
    ...listAvailableSlots(collected),
  ];

  const filteredSummaries = filterSessionSummaries(collected, opts);

  const targetSession = filteredSummaries.find((s) => s.source === 'official' && s.contextUsed > 0) || filteredSummaries[0];
  const latestContextChannels = targetSession
    ? {
        sessionKey: targetSession.key,
        sessionTitle: targetSession.title,
        ...contextChannelsFor(targetSession.key),
      }
    : { available: false, totalContext: 0, compactionLimit: 256000, channels: [] };

  const diagnostics = filterDiagnostics(collected, opts);

  return {
    ...overview,
    warnings: collected.warnings,
    availableSlots,
    latestContextChannels,
    diagnostics,
    sessions: filteredSummaries.slice(0, opts.sessionLimit ?? 60),
    swarmTree: buildSwarmTree(filteredSummaries),
  };
}

export const SWARM_MAX_DEPTH = 32;

/**
 * Resolve parent links safely: self-references, cycles and over-deep chains are cut (the node becomes a root),
 * so the result is always a finite, acyclic forest that `JSON.stringify` and recursive renderers can handle.
 * @returns {Map<string, string>} child key -> accepted parent key
 */
export function resolveSwarmParents(summaries) {
  const known = new Map(summaries.map((s) => [s.key, s]));
  const accepted = new Map();
  for (const s of summaries) {
    const parent = s.parentSessionId;
    if (!parent || parent === s.key || !known.has(parent)) continue;
    // Walk up from the proposed parent through already-accepted links; reaching `s` would close a cycle.
    let cur = parent;
    let depth = 1;
    let ok = true;
    while (cur) {
      if (cur === s.key || depth > SWARM_MAX_DEPTH) { ok = false; break; }
      cur = accepted.get(cur);
      depth += 1;
    }
    if (ok) accepted.set(s.key, parent);
  }
  return accepted;
}

export function buildSwarmTree(summaries, mapNode = (s) => ({ ...s })) {
  const parents = resolveSwarmParents(summaries);
  const byKey = new Map(summaries.map((s) => [s.key, { ...mapNode(s), children: [] }]));
  const roots = [];

  for (const s of summaries) {
    const node = byKey.get(s.key);
    const parentKey = parents.get(s.key);
    if (parentKey) {
      byKey.get(parentKey).children.push(node);
    } else {
      roots.push(node);
    }
  }

  return roots
    .filter((r) => r.children.length > 0 || r.agentName)
    .slice(0, 30);
}
