/**
 * Derived API views built from a TelemetryHub snapshot.
 * Legacy `/api/overview` keeps its exact payload shape; `/api/v2/*` endpoints are slimmer, paginated slices.
 */

import {
  buildOverviewFromCollected,
  buildSwarmTree,
  filterDiagnostics,
  filterSessionSummaries,
  listAvailableSlots,
} from '../adapters/collector.mjs';
import { buildOverview, buildRequestLogs, buildTimeline, computeWindowKpis, selectScope } from '../core/tps-engine.mjs';

const SLOT_RE = /^[A-Za-z0-9._:-]{1,64}$/;

export function parseRangeDays(raw) {
  const s = String(raw || '7d').trim().toLowerCase();
  if (s === 'all' || s === '0') return 0;
  if (s === 'today' || s === '24h' || s === '1d') return 1;
  const m = s.match(/^(\d{1,4})d?$/);
  return m ? Math.min(3650, Math.max(0, Number(m[1]))) : 7;
}

/** Normalize scope filters from query params (unknown values collapse to safe defaults). */
export function parseScope(params) {
  const slotRaw = String(params.get('slot') || 'all');
  const sourceRaw = String(params.get('source') || 'all');
  const tzRaw = Number.parseInt(String(params.get('tz') ?? '0'), 10);
  return {
    slot: slotRaw === 'all' || SLOT_RE.test(slotRaw) ? slotRaw : 'all',
    source: ['all', 'official', 'relay'].includes(sourceRaw) ? sourceRaw : 'all',
    rangeDays: parseRangeDays(params.get('range') || '7d'),
    tzOffsetMin: Number.isFinite(tzRaw) && Math.abs(tzRaw) <= 840 ? tzRaw : 0,
  };
}

export function scopeKey(scope) {
  return `${scope.slot}|${scope.source}|${scope.rangeDays}|${scope.tzOffsetMin}`;
}

/** Snapshot view with request-time `nowSec` (range cutoffs slide even when telemetry is unchanged). */
function withNow(snapshot, nowSec) {
  return { ...snapshot, nowSec };
}

function pickTargetSession(snapshot, scope) {
  const filtered = filterSessionSummaries(snapshot, scope);
  return filtered.find((s) => s.source === 'official' && s.contextUsed > 0) || filtered[0] || null;
}

export async function buildLegacyOverview(hub, snapshot, scope, nowSec) {
  const target = pickTargetSession(snapshot, scope);
  const targetChannels = target ? await hub.contextChannels(snapshot, target.key) : null;
  return buildOverviewFromCollected(withNow(snapshot, nowSec), {
    ...scope,
    contextChannelsFor: (key) => (target && key === target.key && targetChannels
      ? targetChannels
      : { available: false, totalContext: 0, compactionLimit: 256000, channels: [] }),
  });
}

/** Slim session row (drops the 24-step history; detail drawer fetches it on demand). */
export function slimSession(s) {
  const { recentSteps, ...rest } = s;
  return rest;
}

export async function buildSummaryView(hub, snapshot, scope, nowSec) {
  const ov = buildOverview({
    sessions: snapshot.sessions,
    turns: snapshot.turns,
    rangeDays: scope.rangeDays,
    slotFilter: scope.slot,
    sourceFilter: scope.source,
    nowSec,
    tzOffsetMin: scope.tzOffsetMin,
    requestLogLimit: 0,
    timelineLimit: 0,
    trendHourlyMaxDays: 3,
    trendMaxBuckets: 400,
  });
  const { filteredTurns } = selectScope({
    sessions: snapshot.sessions,
    turns: snapshot.turns,
    rangeDays: scope.rangeDays,
    slotFilter: scope.slot,
    sourceFilter: scope.source,
    nowSec,
  });
  const previousKpis = scope.rangeDays > 0
    ? computeWindowKpis({
      sessions: snapshot.sessions,
      turns: snapshot.turns,
      rangeDays: scope.rangeDays,
      slotFilter: scope.slot,
      sourceFilter: scope.source,
      nowSec: nowSec - scope.rangeDays * 86400,
      untilSec: nowSec - scope.rangeDays * 86400,
    })
    : null;

  const sessions = filterSessionSummaries(snapshot, scope);
  const hotSessions = sessions
    .filter((s) => s.cacheWarmth && s.updatedAt > 0 && nowSec - s.updatedAt < (s.cacheWarmth.estimatedWindowSec || 0) + 600)
    .slice(0, 8)
    .map((s) => ({
      key: s.key,
      title: s.title,
      slot: s.slot,
      source: s.source,
      status: s.status,
      latestModel: s.latestModel,
      updatedAt: s.updatedAt,
      sessionCacheHitPct: s.sessionCacheHitPct,
      contextPercent: s.contextPercent,
      cacheWarmth: s.cacheWarmth,
    }));

  const target = pickTargetSession(snapshot, scope);
  const latestContextChannels = target
    ? { sessionKey: target.key, sessionTitle: target.title, ...(await hub.contextChannels(snapshot, target.key)) }
    : { available: false, totalContext: 0, compactionLimit: 256000, channels: [] };

  const diagnostics = filterDiagnostics(snapshot, scope);
  return {
    generatedAt: Math.round(nowSec),
    revision: hub.revision,
    filters: { ...scope },
    kpis: ov.kpis,
    previousKpis,
    models: ov.models,
    slots: ov.slots,
    heatmap: ov.heatmap,
    contextDecay: ov.contextDecay,
    usageTrend: ov.usageTrend,
    timeline: buildTimeline(filteredTurns, 600),
    availableSlots: listAvailableSlots(snapshot),
    diagnostics,
    hotSessions,
    latestContextChannels,
    sessionsCount: sessions.length,
    warnings: (snapshot.warnings || []).slice(0, 50),
    warningsCount: (snapshot.warnings || []).length,
  };
}

const REQUEST_SORT_FIELDS = new Set([
  'ts', 'totalSec', 'ttftSec', 'decodeTps', 'e2eTps', 'outputTokens', 'inputUncached', 'cacheRead', 'cacheHitPct', 'costUsd',
]);

/** All request rows for a scope (memoized by the caller), newest first. */
export function buildAllRequestRows(snapshot, scope, nowSec) {
  const { filteredTurns, sessionMap } = selectScope({
    sessions: snapshot.sessions,
    turns: snapshot.turns,
    rangeDays: scope.rangeDays,
    slotFilter: scope.slot,
    sourceFilter: scope.source,
    nowSec,
  });
  return buildRequestLogs(filteredTurns, sessionMap, Number.POSITIVE_INFINITY);
}

function facetCounts(rows, field, limit = 40) {
  const m = new Map();
  for (const r of rows) {
    const v = r[field] || '';
    m.set(v, (m.get(v) || 0) + 1);
  }
  return [...m.entries()].map(([value, count]) => ({ value, count })).sort((a, b) => b.count - a.count).slice(0, limit);
}

export function queryRequestRows(allRows, params) {
  const q = String(params.get('q') || '').trim().toLowerCase().slice(0, 200);
  const model = String(params.get('model') || '');
  const provider = String(params.get('provider') || '');
  const flag = String(params.get('flag') || '');
  const sortField = REQUEST_SORT_FIELDS.has(params.get('sort')) ? params.get('sort') : 'ts';
  const dir = params.get('dir') === 'asc' ? 1 : -1;
  const offset = Math.max(0, Number.parseInt(params.get('offset') || '0', 10) || 0);
  const limit = Math.min(5000, Math.max(1, Number.parseInt(params.get('limit') || '500', 10) || 500));

  const scoped = allRows.filter((r) => {
    if (model && r.model !== model) return false;
    if (provider && r.provider !== provider) return false;
    if (flag === 'uncertain' && !r.timingUncertain) return false;
    if (flag === 'uncalibrated' && !r.uncalibrated) return false;
    if (flag === 'cacheMiss' && !((r.inputUncached + r.cacheRead) > 0 && r.cacheHitPct < 50)) return false;
    if (flag === 'slowTtft' && !(r.ttftSec !== null && r.ttftSec >= 10)) return false;
    if (q) {
      const hay = `${r.sessionTitle}\n${r.model}\n${r.provider}\n${r.slot}\n${r.sessionKey}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
  if (sortField !== 'ts' || dir !== -1) {
    scoped.sort((a, b) => {
      const av = a[sortField];
      const bv = b[sortField];
      if (av === null || av === undefined) return bv === null || bv === undefined ? 0 : 1;
      if (bv === null || bv === undefined) return -1;
      return (av - bv) * dir || (b.ts - a.ts);
    });
  }
  return {
    total: scoped.length,
    offset,
    limit,
    rows: scoped.slice(offset, offset + limit),
    facets: {
      models: facetCounts(allRows, 'model'),
      providers: facetCounts(allRows, 'provider'),
      slots: facetCounts(allRows, 'slot'),
    },
  };
}

const SESSION_SORT_FIELDS = new Set(['updatedAt', 'turnsCount', 'weightedDecodeTps', 'medianTtftSec', 'sessionCacheHitPct', 'contextPercent', 'totalTokens', 'costUsd']);

export function buildSessionsView(snapshot, scope, params) {
  const q = String(params.get('q') || '').trim().toLowerCase().slice(0, 200);
  const sortField = SESSION_SORT_FIELDS.has(params.get('sort')) ? params.get('sort') : 'updatedAt';
  const dir = params.get('dir') === 'asc' ? 1 : -1;
  const limit = Math.min(2000, Math.max(1, Number.parseInt(params.get('limit') || '300', 10) || 300));
  const valueOf = (s) => (sortField === 'totalTokens' ? s.totals?.totalTokens : sortField === 'costUsd' ? s.totals?.costUsd : s[sortField]);
  const rows = filterSessionSummaries(snapshot, scope)
    .filter((s) => !q || `${s.title}\n${s.key}\n${s.latestModel}\n${s.agentName}`.toLowerCase().includes(q))
    .map(slimSession);
  rows.sort((a, b) => {
    const av = valueOf(a);
    const bv = valueOf(b);
    if (av === null || av === undefined) return 1;
    if (bv === null || bv === undefined) return -1;
    return (av - bv) * dir;
  });
  return { total: rows.length, rows: rows.slice(0, limit) };
}

function swarmNode(s) {
  return {
    key: s.key,
    title: s.title,
    agentName: s.agentName,
    slot: s.slot,
    source: s.source,
    status: s.status,
    startedAt: s.startedAt || 0,
    updatedAt: s.updatedAt || 0,
    turnsCount: s.turnsCount,
    latestModel: s.latestModel,
    weightedDecodeTps: s.weightedDecodeTps,
    medianTtftSec: s.medianTtftSec,
    sessionCacheHitPct: s.sessionCacheHitPct,
    totalTokens: s.totals?.totalTokens || 0,
    costUsd: s.totals?.costUsd || 0,
  };
}

function aggregateSubtree(node, depth = 0) {
  let tokens = node.totalTokens;
  let cost = node.costUsd;
  let count = 1;
  let start = node.startedAt || node.updatedAt;
  let end = node.updatedAt;
  if (depth < 64) {
    for (const c of node.children) {
      const agg = aggregateSubtree(c, depth + 1);
      tokens += agg.tokens;
      cost += agg.cost;
      count += agg.count;
      if (agg.start && (!start || agg.start < start)) start = agg.start;
      if (agg.end > end) end = agg.end;
    }
  }
  node.subtree = { totalTokens: tokens, costUsd: Math.round(cost * 10000) / 10000, nodes: count, startedAt: start || 0, endedAt: end || 0 };
  return { tokens, cost, count, start, end };
}

export function buildSwarmView(snapshot, scope) {
  const roots = buildSwarmTree(filterSessionSummaries(snapshot, scope), swarmNode).slice(0, 60);
  for (const r of roots) aggregateSubtree(r);
  return { roots };
}

export async function buildSessionDetail(hub, snapshot, sessionKey) {
  const summary = snapshot.sessionSummaries.find((s) => s.key === sessionKey || s.sessionId === sessionKey);
  if (!summary) return null;
  const turns = snapshot.turnsBySession.get(summary.key) || [];
  const contextChannels = await hub.contextChannels(snapshot, summary.key);
  return { summary, turns, contextChannels };
}
