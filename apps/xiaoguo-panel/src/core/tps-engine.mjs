/**
 * Unified TPS, TTFT, Cache Warmth, Swarm & Heatmap aggregation engine.
 * Enforces strict thinking/visible token split consistency (never defaults missing thinking to 0).
 */

import { applyMadOutlierFilter, evaluateStepTiming, median } from './outlier-filter.mjs';
import { computeTokenCost, loadPricingCatalog, resolveModelPricing } from './model-normalizer.mjs';

const DEFAULT_CACHE_WARM_WINDOW_SEC = 300;

/**
 * Validate and resolve thinking vs visible output token split.
 * Rejects inconsistent splits (e.g. `thinking > output`, `text > output`, or missing fields when `hasThinkingSplit=true`).
 */
export function resolveThinkingSplit(turn, outputTokens) {
  const hasRawThink = turn.thinkingTokens !== null && turn.thinkingTokens !== undefined && Number.isFinite(Number(turn.thinkingTokens));
  const hasRawText = turn.textTokens !== null && turn.textTokens !== undefined && Number.isFinite(Number(turn.textTokens));

  if (!hasRawThink && !hasRawText) {
    return {
      hasThinkingSplit: false,
      thinkingTokens: null,
      visibleTokens: null,
      splitInconsistent: Boolean(turn.hasThinkingSplit || turn.splitInconsistent),
    };
  }

  let thinking = hasRawThink ? Math.trunc(Number(turn.thinkingTokens)) : null;
  let visible = hasRawText ? Math.trunc(Number(turn.textTokens)) : null;

  if ((thinking !== null && (thinking < 0 || thinking > outputTokens)) ||
      (visible !== null && (visible < 0 || visible > outputTokens)) ||
      (thinking !== null && visible !== null && thinking + visible > outputTokens)) {
    return {
      hasThinkingSplit: false,
      thinkingTokens: null,
      visibleTokens: null,
      splitInconsistent: true,
    };
  }

  if (thinking !== null && visible === null) visible = outputTokens - thinking;
  else if (visible !== null && thinking === null) thinking = outputTokens - visible;

  return {
    hasThinkingSplit: true,
    thinkingTokens: thinking,
    visibleTokens: visible,
    splitInconsistent: Boolean(turn.splitInconsistent),
  };
}

export function enrichTurns(rawTurns, catalog = loadPricingCatalog()) {
  const preEvaluated = rawTurns.map((t) => {
    const pricing = resolveModelPricing(t.rawModel || t.model, t.displayName || '', catalog);
    const inputUncached = Math.max(0, Number(t.inputUncached) || 0);
    const cacheRead = Math.max(0, Number(t.cacheRead) || 0);
    const outputTokens = Math.max(0, Number(t.outputTokens) || 0);

    const mainSplit = resolveThinkingSplit(t, outputTokens);
    const speedOut = Math.max(0, Number(t.speedOutputTokens ?? outputTokens) || 0);
    const speedSplit = t.speedOutputTokens !== undefined
      ? resolveThinkingSplit({
          thinkingTokens: t.speedThinkingTokens !== undefined ? t.speedThinkingTokens : t.thinkingTokens,
          textTokens: t.speedVisibleTokens ?? t.textTokens,
          hasThinkingSplit: mainSplit.hasThinkingSplit,
        }, speedOut)
      : mainSplit;

    const timing = evaluateStepTiming({
      outputTokens: speedOut,
      visibleTokens: speedSplit.visibleTokens,
      hasThinkingSplit: speedSplit.hasThinkingSplit,
      ttftSec: t.ttftSec,
      streamSec: t.streamSec,
      toolsCount: t.toolsCount || 0,
      hasToolCalls: Boolean(t.hasToolCalls),
      isInterrupted: Boolean(t.isInterrupted),
      reportedTps: t.reportedTps,
      tpsKind: t.tpsKind,
    });

    const cost = computeTokenCost({ inputUncached, cacheRead, output: outputTokens }, pricing);
    const totalInput = inputUncached + cacheRead;
    const cacheHitPct = totalInput > 0 ? (cacheRead / totalInput) * 100 : 0;

    return {
      ...t,
      canonicalModel: pricing.canonicalId,
      modelLabel: pricing.label,
      modelFamily: pricing.family,
      provider: pricing.provider || t.provider || '',
      inputUncached,
      cacheRead,
      outputTokens,
      thinkingTokens: mainSplit.thinkingTokens,
      visibleTokens: mainSplit.visibleTokens,
      hasThinkingSplit: mainSplit.hasThinkingSplit,
      splitInconsistent: mainSplit.splitInconsistent || speedSplit.splitInconsistent,
      totalInput,
      totalTokens: totalInput + outputTokens,
      cacheHitPct: round1(cacheHitPct),
      costUsd: cost.totalUsd,
      savedUsd: cost.savedUsd,
      compactionLimit: t.compactionLimit > 0 ? t.compactionLimit : pricing.defaultCompactionLimit,
      ...timing,
    };
  });

  return applyMadOutlierFilter(preEvaluated);
}

export function estimateCacheWarmthByModel(turns, nowSec = Date.now() / 1000) {
  const grouped = new Map();
  for (const t of turns) {
    if (!t.ts) continue;
    const key = t.canonicalModel || 'unknown';
    if (!grouped.has(key)) grouped.set(key, []);
    grouped.get(key).push(t);
  }

  const out = {};
  for (const [modelKey, items] of grouped.entries()) {
    const sorted = [...items].sort((a, b) => a.ts - b.ts);
    const warmGaps = [];
    for (let i = 1; i < sorted.length; i++) {
      const prev = sorted[i - 1];
      const curr = sorted[i];
      if (curr.sessionId !== prev.sessionId) continue;
      const gap = curr.ts - prev.ts;
      if (gap > 10 && gap <= 3600 && curr.cacheHitPct >= 50) {
        warmGaps.push(gap);
      }
    }

    const estimatedWindowSec = warmGaps.length >= 2
      ? Math.max(180, Math.min(1800, Math.round(Math.max(...warmGaps) * 1.1)))
      : DEFAULT_CACHE_WARM_WINDOW_SEC;

    const latest = sorted[sorted.length - 1];
    const ageSec = Math.max(0, nowSec - latest.ts);
    const remainingSec = Math.max(0, Math.round(estimatedWindowSec - ageSec));
    const status = remainingSec <= 0 ? 'cold' : remainingSec <= 60 ? 'expiring' : 'warm';

    out[modelKey] = {
      modelLabel: latest.modelLabel,
      // Clients count down locally from `lastActivityTs + estimatedWindowSec` (keeps ETags time-independent).
      lastActivityTs: latest.ts,
      estimatedWindowSec,
      lastHitPct: latest.cacheHitPct,
      remainingSec,
      status,
    };
  }
  return out;
}

export function summarizeSession(sessionMeta, turns, nowSec = Date.now() / 1000) {
  const sorted = [...turns].sort((a, b) => (a.ts || 0) - (b.ts || 0) || (a.stepIndex || 0) - (b.stepIndex || 0));
  const validDecode = sorted.filter((t) => t.eligibleDecode && t.decodeTps > 0);
  const validVisibleDecode = validDecode.filter((t) => t.visibleDecodeTps !== null && t.visibleDecodeTps >= 0);
  const validE2e = sorted.filter((t) => t.eligibleE2e && t.e2eTps > 0);

  const decodeValues = validDecode.map((t) => t.decodeTps);
  const visibleDecodeValues = validVisibleDecode.map((t) => t.visibleDecodeTps);
  const ttftValues = sorted.filter((t) => t.ttftSec > 0).map((t) => t.ttftSec);

  const sumDecodeOut = validDecode.reduce((s, t) => s + (t.speedOutputTokens ?? t.outputTokens), 0);
  const sumDecodeSec = validDecode.reduce((s, t) => s + (t.streamSec > 0 ? t.streamSec : (t.outputTokens / t.decodeTps)), 0);
  const weightedDecodeTps = sumDecodeSec > 0.05 ? round1(sumDecodeOut / sumDecodeSec) : null;
  const medianDecodeTps = decodeValues.length > 0 ? round1(median(decodeValues)) : null;
  const medianVisibleDecodeTps = visibleDecodeValues.length > 0 ? round1(median(visibleDecodeValues)) : null;

  const sumE2eOut = validE2e.reduce((s, t) => s + (t.speedOutputTokens ?? t.outputTokens), 0);
  const sumE2eSec = validE2e.reduce((s, t) => {
    if (t.streamSec > 0) return s + (t.ttftSec || 0) + t.streamSec;
    return s + (t.e2eTps > 0 ? (t.speedOutputTokens ?? t.outputTokens) / t.e2eTps : (t.ttftSec || 0));
  }, 0);
  const weightedE2eTps = sumE2eSec > 0.05 ? round1(sumE2eOut / sumE2eSec) : null;
  const e2eValues = validE2e.map((t) => t.e2eTps);
  const medianE2eTps = e2eValues.length > 0 ? round1(median(e2eValues)) : null;

  const latestTurn = sorted[sorted.length - 1] || null;
  const latestValidDecode = validDecode[validDecode.length - 1] || null;
  const latestValidE2e = validE2e[validE2e.length - 1] || null;

  const sumInputUncached = sorted.reduce((s, t) => s + t.inputUncached, 0);
  const sumCacheRead = sorted.reduce((s, t) => s + t.cacheRead, 0);
  const sumOutput = sorted.reduce((s, t) => s + t.outputTokens, 0);
  const splitTurns = sorted.filter((t) => t.hasThinkingSplit);
  const sumThinking = splitTurns.length > 0 ? splitTurns.reduce((s, t) => s + (t.thinkingTokens || 0), 0) : null;
  const sumVisible = splitTurns.length > 0 ? splitTurns.reduce((s, t) => s + (t.visibleTokens || 0), 0) : null;

  const sumCostUsd = sorted.reduce((s, t) => s + t.costUsd, 0);
  const sumSavedUsd = sorted.reduce((s, t) => s + t.savedUsd, 0);
  const totalIn = sumInputUncached + sumCacheRead;
  const sessionCacheHitPct = totalIn > 0 ? round1((sumCacheRead / totalIn) * 100) : 0;

  const contextUsed = latestTurn
    ? (latestTurn.postCompactContext > 0 ? latestTurn.postCompactContext : (latestTurn.ctxInputUncached ?? latestTurn.inputUncached) + (latestTurn.ctxCacheRead ?? latestTurn.cacheRead))
    : 0;
  const compactionLimit = latestTurn?.compactionLimit || 256000;
  const contextPercent = compactionLimit > 0 ? round1((contextUsed / compactionLimit) * 100) : 0;
  const compactionCount = sorted.reduce((s, t) => s + (t.compacted ? 1 : 0), 0) + (sessionMeta.trailingCompacts || 0);

  const warmthMap = estimateCacheWarmthByModel(sorted, nowSec);
  const latestWarmth = latestTurn ? warmthMap[latestTurn.canonicalModel] || null : null;

  return {
    sessionId: sessionMeta.sessionId,
    title: sessionMeta.title || sessionMeta.sessionId,
    slot: sessionMeta.slot || 'default',
    source: sessionMeta.source || 'official',
    agentName: sessionMeta.agentName || '',
    parentSessionId: sessionMeta.parentSessionId || '',
    nestingDepth: Number(sessionMeta.nestingDepth) || 0,
    status: sessionMeta.status || 'idle',
    startedAt: sorted.find((t) => t.ts > 0)?.ts || sessionMeta.createdAt || 0,
    updatedAt: latestTurn?.ts || sessionMeta.updatedAt || 0,
    latestModel: latestTurn?.modelLabel || 'Unknown',
    latestCanonicalModel: latestTurn?.canonicalModel || 'unknown',
    latestDecodeTps: latestTurn?.eligibleDecode ? round1(latestTurn.decodeTps) : (latestValidDecode ? round1(latestValidDecode.decodeTps) : null),
    latestVisibleDecodeTps: latestTurn?.eligibleDecode && latestTurn?.visibleDecodeTps !== null ? round1(latestTurn.visibleDecodeTps) : null,
    latestE2eTps: latestTurn?.eligibleE2e ? round1(latestTurn.e2eTps) : (latestValidE2e ? round1(latestValidE2e.e2eTps) : null),
    latestTimingUncertain: Boolean(latestTurn?.timingUncertain),
    latestUncalibrated: Boolean(latestTurn?.uncalibrated),
    latestTimingReason: latestTurn?.outlierReason || latestTurn?.reason || '',
    aggregatedFallback: sorted.length > 0 && sorted.every((t) => Boolean(t.aggregatedFallback)),
    medianDecodeTps,
    medianVisibleDecodeTps,
    weightedDecodeTps,
    medianE2eTps,
    weightedE2eTps,
    peakDecodeTps: decodeValues.length > 0 ? round1(Math.max(...decodeValues)) : null,
    latestTtftSec: latestTurn?.ttftSec > 0 ? round2(latestTurn.ttftSec) : null,
    medianTtftSec: ttftValues.length > 0 ? round2(median(ttftValues)) : null,
    latestCacheHitPct: latestTurn?.cacheHitPct || 0,
    sessionCacheHitPct,
    contextUsed,
    compactionLimit,
    contextPercent,
    compactionCount,
    cacheWarmth: latestWarmth,
    turnsCount: sorted.reduce((s, t) => s + (t.callCount || 1), 0),
    totals: {
      inputUncached: sumInputUncached,
      cacheRead: sumCacheRead,
      output: sumOutput,
      thinking: sumThinking,
      visible: sumVisible,
      totalTokens: totalIn + sumOutput,
      costUsd: round4(sumCostUsd),
      savedUsd: round4(sumSavedUsd),
    },
    recentSteps: sorted.slice(-24).map((t) => ({
      ts: t.ts,
      model: t.modelLabel,
      decodeTps: round1(t.decodeTps),
      visibleDecodeTps: t.visibleDecodeTps !== null ? round1(t.visibleDecodeTps) : null,
      e2eTps: round1(t.e2eTps),
      ttftSec: round2(t.ttftSec),
      streamSec: round2(t.streamSec),
      cacheHitPct: t.cacheHitPct,
      outputTokens: t.outputTokens,
      thinkingTokens: t.thinkingTokens,
      visibleTokens: t.visibleTokens,
      hasThinkingSplit: t.hasThinkingSplit,
      inputUncached: t.inputUncached,
      cacheRead: t.cacheRead,
      costUsd: round4(t.costUsd),
      timingUncertain: Boolean(t.timingUncertain),
      uncalibrated: Boolean(t.uncalibrated),
      compacted: Boolean(t.compacted),
    })),
  };
}

/** Shift a unix timestamp (sec) into the caller's local wall-clock ISO string (tzOffsetMin = Date#getTimezoneOffset()). */
export function localIsoKey(ts, tzOffsetMin = 0) {
  return new Date((Number(ts) - (Number(tzOffsetMin) || 0) * 60) * 1000).toISOString();
}

/** Apply slot/source/range filters once so overview, request logs and timelines share identical scopes. */
export function selectScope({ sessions, turns, rangeDays = 7, slotFilter = 'all', sourceFilter = 'all', nowSec = Date.now() / 1000, untilSec = 0 }) {
  const filteredSessions = sessions.filter((s) => {
    if (slotFilter !== 'all' && s.slot !== slotFilter) return false;
    if (sourceFilter !== 'all' && s.source !== sourceFilter) return false;
    return true;
  });
  const sessionMap = new Map(filteredSessions.map((s) => [s.key, s]));
  const cutoffSec = rangeDays > 0 ? nowSec - rangeDays * 86400 : 0;
  const filteredTurns = turns.filter((t) => {
    if (!sessionMap.has(t.sessionKey)) return false;
    if (cutoffSec > 0 && t.ts > 0 && t.ts < cutoffSec) return false;
    if (untilSec > 0 && t.ts > 0 && t.ts >= untilSec) return false;
    return true;
  });
  return { filteredSessions, sessionMap, filteredTurns };
}

export function buildOverview({
  sessions,
  turns,
  rangeDays = 7,
  slotFilter = 'all',
  sourceFilter = 'all',
  nowSec = Date.now() / 1000,
  tzOffsetMin = 0,
  requestLogLimit = 150,
  timelineLimit = 24,
  trendHourlyMaxDays = 7,
  trendMaxBuckets = 48,
}) {
  const { filteredSessions, sessionMap, filteredTurns } = selectScope({ sessions, turns, rangeDays, slotFilter, sourceFilter, nowSec });

  const modelMap = new Map();
  for (const t of filteredTurns) {
    const key = `${t.source}:${t.provider || ''}:${t.canonicalModel}`;
    if (!modelMap.has(key)) {
      modelMap.set(key, {
        canonicalModel: t.canonicalModel,
        label: t.modelLabel,
        family: t.modelFamily,
        provider: t.provider || (t.source === 'relay' ? 'Relay' : 'Antigravity'),
        source: t.source,
        calls: 0,
        timedCalls: 0,
        hasAggregatedFallback: false,
        decodeSamples: [],
        visibleDecodeSamples: [],
        e2eSamples: [],
        ttftSamples: [],
        decodeOutSum: 0,
        decodeSecSum: 0,
        inputUncached: 0,
        cacheRead: 0,
        output: 0,
        thinking: 0,
        hasThinkingCount: 0,
        costUsd: 0,
        savedUsd: 0,
      });
    }
    const m = modelMap.get(key);
    const turnCalls = t.callCount || 1;
    m.calls += turnCalls;
    if (t.aggregatedFallback) m.hasAggregatedFallback = true;
    if (t.eligibleDecode || t.eligibleE2e || t.ttftSec > 0) m.timedCalls += turnCalls;
    m.inputUncached += t.inputUncached;
    m.cacheRead += t.cacheRead;
    m.output += t.outputTokens;
    if (t.hasThinkingSplit) {
      m.thinking += t.thinkingTokens || 0;
      m.hasThinkingCount += 1;
    }
    m.costUsd += t.costUsd;
    m.savedUsd += t.savedUsd;
    if (t.ttftSec > 0) m.ttftSamples.push(t.ttftSec);
    if (t.eligibleDecode && t.decodeTps > 0) {
      m.decodeSamples.push(t.decodeTps);
      if (t.visibleDecodeTps !== null) m.visibleDecodeSamples.push(t.visibleDecodeTps);
      m.decodeOutSum += (t.speedOutputTokens ?? t.outputTokens);
      m.decodeSecSum += (t.streamSec > 0 ? t.streamSec : (t.outputTokens / t.decodeTps));
    }
    if (t.eligibleE2e && t.e2eTps > 0) {
      m.e2eSamples.push(t.e2eTps);
    }
  }

  const models = Array.from(modelMap.values())
    .map((m) => {
      const totalIn = m.inputUncached + m.cacheRead;
      return {
        canonicalModel: m.canonicalModel,
        label: m.label,
        family: m.family,
        provider: m.provider,
        source: m.source,
        calls: m.calls,
        timedCalls: m.timedCalls,
        hasAggregatedFallback: m.hasAggregatedFallback,
        medianDecodeTps: m.decodeSamples.length > 0 ? round1(median(m.decodeSamples)) : null,
        medianVisibleDecodeTps: m.visibleDecodeSamples.length > 0 ? round1(median(m.visibleDecodeSamples)) : null,
        weightedDecodeTps: m.decodeSecSum > 0.05 ? round1(m.decodeOutSum / m.decodeSecSum) : null,
        medianE2eTps: m.e2eSamples.length > 0 ? round1(median(m.e2eSamples)) : null,
        avgTtftSec: m.ttftSamples.length > 0 ? round2(m.ttftSamples.reduce((a, b) => a + b, 0) / m.ttftSamples.length) : null,
        p50TtftSec: m.ttftSamples.length > 0 ? round2(median(m.ttftSamples)) : null,
        cacheHitPct: totalIn > 0 ? round1((m.cacheRead / totalIn) * 100) : 0,
        inputUncached: m.inputUncached,
        cacheRead: m.cacheRead,
        output: m.output,
        thinking: m.hasThinkingCount > 0 ? m.thinking : null,
        totalTokens: totalIn + m.output,
        costUsd: round4(m.costUsd),
        savedUsd: round4(m.savedUsd),
      };
    })
    .sort((a, b) => b.totalTokens - a.totalTokens);

  const heatmapStartSec = nowSec - 182 * 86400;
  const dailyBuckets = new Map();
  for (const t of turns) {
    if (!sessionMap.has(t.sessionKey)) continue;
    if (!t.ts || t.ts < heatmapStartSec) continue;
    const dayKey = localIsoKey(t.ts, tzOffsetMin).slice(0, 10);
    if (!dailyBuckets.has(dayKey)) {
      dailyBuckets.set(dayKey, { date: dayKey, tokens: 0, output: 0, calls: 0, costUsd: 0 });
    }
    const b = dailyBuckets.get(dayKey);
    b.tokens += t.totalTokens;
    b.output += t.outputTokens;
    b.calls += (t.callCount || 1);
    b.costUsd += t.costUsd;
  }

  const validDecode = filteredTurns.filter((t) => t.eligibleDecode && t.decodeTps > 0);
  const validVisibleDecode = validDecode.filter((t) => t.visibleDecodeTps !== null);
  const validE2e = filteredTurns.filter((t) => t.eligibleE2e && t.e2eTps > 0);
  const validTtft = filteredTurns.filter((t) => t.ttftSec > 0);
  const sumInUncached = filteredTurns.reduce((s, t) => s + t.inputUncached, 0);
  const sumCache = filteredTurns.reduce((s, t) => s + t.cacheRead, 0);
  const sumOut = filteredTurns.reduce((s, t) => s + t.outputTokens, 0);
  const splitTurns = filteredTurns.filter((t) => t.hasThinkingSplit);
  const sumThink = splitTurns.length > 0 ? splitTurns.reduce((s, t) => s + (t.thinkingTokens || 0), 0) : null;
  const sumCost = filteredTurns.reduce((s, t) => s + t.costUsd, 0);
  const sumSaved = filteredTurns.reduce((s, t) => s + t.savedUsd, 0);
  const totalIn = sumInUncached + sumCache;

  const slotStats = new Map();
  for (const t of filteredTurns) {
    const key = t.slot || 'default';
    if (!slotStats.has(key)) {
      slotStats.set(key, { slot: key, source: t.source, calls: 0, totalTokens: 0, output: 0, costUsd: 0, decodeValues: [] });
    }
    const ss = slotStats.get(key);
    ss.calls += (t.callCount || 1);
    ss.totalTokens += t.totalTokens;
    ss.output += t.outputTokens;
    ss.costUsd += t.costUsd;
    if (t.eligibleDecode && t.decodeTps > 0) ss.decodeValues.push(t.decodeTps);
  }

  return {
    generatedAt: Math.round(nowSec),
    filters: { slot: slotFilter, source: sourceFilter, rangeDays },
    kpis: {
      medianDecodeTps: validDecode.length > 0 ? round1(median(validDecode.map((t) => t.decodeTps))) : null,
      medianVisibleDecodeTps: validVisibleDecode.length > 0 ? round1(median(validVisibleDecode.map((t) => t.visibleDecodeTps))) : null,
      medianE2eTps: validE2e.length > 0 ? round1(median(validE2e.map((t) => t.e2eTps))) : null,
      p50TtftSec: validTtft.length > 0 ? round2(median(validTtft.map((t) => t.ttftSec))) : null,
      cacheHitPct: totalIn > 0 ? round1((sumCache / totalIn) * 100) : 0,
      totalCalls: filteredTurns.reduce((s, t) => s + (t.callCount || 1), 0),
      activeSessions: filteredSessions.length,
      inputUncached: sumInUncached,
      cacheRead: sumCache,
      outputTokens: sumOut,
      thinkingTokens: sumThink,
      totalTokens: totalIn + sumOut,
      costUsd: round4(sumCost),
      savedUsd: round4(sumSaved),
      costBasis: 'estimated_api_list_price',
    },
    models,
    slots: Array.from(slotStats.values())
      .map((s) => ({
        slot: s.slot,
        source: s.source,
        calls: s.calls,
        totalTokens: s.totalTokens,
        output: s.output,
        costUsd: round4(s.costUsd),
        medianDecodeTps: s.decodeValues.length > 0 ? round1(median(s.decodeValues)) : null,
      }))
      .sort((a, b) => b.totalTokens - a.totalTokens),
    heatmap: Array.from(dailyBuckets.values()).sort((a, b) => a.date.localeCompare(b.date)),
    contextDecay: buildContextDecayCurves(filteredTurns),
    recent24Steps: [...filteredTurns]
      .sort((a, b) => (a.ts || 0) - (b.ts || 0))
      .slice(timelineLimit > 0 ? -timelineLimit : filteredTurns.length)
      .map((t) => ({
        ts: t.ts,
        slot: t.slot,
        source: t.source,
        model: t.modelLabel,
        decodeTps: round1(t.decodeTps),
        visibleDecodeTps: t.visibleDecodeTps !== null ? round1(t.visibleDecodeTps) : null,
        e2eTps: round1(t.e2eTps),
        ttftSec: round2(t.ttftSec),
        cacheHitPct: t.cacheHitPct,
        outputTokens: t.outputTokens,
        contextTokens: (t.ctxInputUncached ?? t.inputUncached) + (t.ctxCacheRead ?? t.cacheRead),
        timingUncertain: Boolean(t.timingUncertain),
        uncalibrated: Boolean(t.uncalibrated),
        compacted: Boolean(t.compacted),
      })),
    requestLogs: buildRequestLogs(filteredTurns, sessionMap, requestLogLimit),
    usageTrend: buildUsageTrend(filteredTurns, rangeDays, { tzOffsetMin, hourlyMaxDays: trendHourlyMaxDays, maxBuckets: trendMaxBuckets }),
  };
}

/**
 * Headline KPIs for an arbitrary window (used for "previous window" deltas).
 * @param {{ sessions: object[], turns: object[], rangeDays: number, slotFilter?: string, sourceFilter?: string, nowSec: number, untilSec?: number }} p
 */
export function computeWindowKpis({ sessions, turns, rangeDays, slotFilter = 'all', sourceFilter = 'all', nowSec, untilSec = 0 }) {
  const { filteredTurns } = selectScope({ sessions, turns, rangeDays, slotFilter, sourceFilter, nowSec, untilSec });
  const decode = filteredTurns.filter((t) => t.eligibleDecode && t.decodeTps > 0).map((t) => t.decodeTps);
  const e2e = filteredTurns.filter((t) => t.eligibleE2e && t.e2eTps > 0).map((t) => t.e2eTps);
  const ttft = filteredTurns.filter((t) => t.ttftSec > 0).map((t) => t.ttftSec);
  const sumIn = filteredTurns.reduce((s, t) => s + t.inputUncached, 0);
  const sumCache = filteredTurns.reduce((s, t) => s + t.cacheRead, 0);
  const sumOut = filteredTurns.reduce((s, t) => s + t.outputTokens, 0);
  return {
    medianDecodeTps: decode.length ? round1(median(decode)) : null,
    medianE2eTps: e2e.length ? round1(median(e2e)) : null,
    p50TtftSec: ttft.length ? round2(median(ttft)) : null,
    cacheHitPct: sumIn + sumCache > 0 ? round1((sumCache / (sumIn + sumCache)) * 100) : null,
    totalCalls: filteredTurns.reduce((s, t) => s + (t.callCount || 1), 0),
    totalTokens: sumIn + sumCache + sumOut,
    costUsd: round4(filteredTurns.reduce((s, t) => s + t.costUsd, 0)),
  };
}

/** Gateway-style chronological request log rows (newest first, capped per source). */
export function buildRequestLogs(filteredTurns, sessionMap, perSourceLimit = 150) {
  const sortNewest = (a, b) => (b.ts || 0) - (a.ts || 0) || (b.stepIndex || 0) - (a.stepIndex || 0);
  const offTop = filteredTurns.filter((t) => t.source === 'official').sort(sortNewest).slice(0, perSourceLimit);
  const relTop = filteredTurns.filter((t) => t.source === 'relay').sort(sortNewest).slice(0, perSourceLimit);
  return [...offTop, ...relTop].sort(sortNewest).map((t) => {
        const sess = sessionMap.get(t.sessionKey);
        const rawTtft = Number(t.ttftSec) || 0;
        const rawStream = Number(t.streamSec) || 0;
        const totalSec = rawStream > 0
          ? round2(rawTtft + rawStream)
          : (t.e2eTps > 0 && t.outputTokens > 0 ? round2(t.outputTokens / t.e2eTps) : (rawTtft > 0 ? round2(rawTtft) : null));
        return {
          ts: t.ts || 0,
          sessionKey: t.sessionKey,
          sessionTitle: sess?.title || t.sessionId || '',
          slot: t.slot,
          source: t.source,
          provider: t.provider || (t.source === 'relay' ? 'Relay' : 'Antigravity'),
          model: t.modelLabel,
          stepIndex: t.stepIndex || 0,
          inputUncached: t.inputUncached,
          cacheRead: t.cacheRead,
          cacheAttributed: Boolean(t.cacheAttributed),
          outputTokens: t.outputTokens,
          thinkingTokens: t.thinkingTokens,
          hasThinkingSplit: Boolean(t.hasThinkingSplit),
          cacheHitPct: t.cacheHitPct,
          ttftSec: rawTtft > 0 ? round2(rawTtft) : null,
          streamSec: rawStream > 0 ? round2(rawStream) : null,
          totalSec,
          decodeTps: t.eligibleDecode && t.decodeTps > 0 ? round1(t.decodeTps) : null,
          visibleDecodeTps: t.eligibleDecode && t.visibleDecodeTps !== null ? round1(t.visibleDecodeTps) : null,
          e2eTps: t.eligibleE2e && t.e2eTps > 0 ? round1(t.e2eTps) : null,
          reportedTps: Number(t.reportedTps) || 0,
          tpsKind: t.tpsKind || '',
          toolsCount: t.toolsCount || 0,
          reason: t.reason || '',
          costUsd: round4(t.costUsd),
          timingUncertain: Boolean(t.timingUncertain),
          uncalibrated: Boolean(t.uncalibrated),
          outlierReason: t.outlierReason || t.reason || '',
          aggregatedFallback: Boolean(t.aggregatedFallback),
          callCount: t.callCount || 1,
        };
  });
}

/**
 * Chronological per-step timeline for linked interactive charts.
 * Ineligible / uncertain timings are emitted as `null` metrics (never plotted as real values) plus flags.
 */
export function buildTimeline(filteredTurns, limit = 400) {
  return [...filteredTurns]
    .filter((t) => t.ts > 0)
    .sort((a, b) => (a.ts || 0) - (b.ts || 0) || (a.stepIndex || 0) - (b.stepIndex || 0))
    .slice(-limit)
    .map((t) => ({
      ts: t.ts,
      sessionKey: t.sessionKey,
      stepIndex: t.stepIndex || 0,
      slot: t.slot,
      source: t.source,
      model: t.modelLabel,
      decodeTps: t.eligibleDecode && t.decodeTps > 0 && !t.timingUncertain ? round1(t.decodeTps) : null,
      rawDecodeTps: t.decodeTps > 0 ? round1(t.decodeTps) : null,
      e2eTps: t.eligibleE2e && t.e2eTps > 0 ? round1(t.e2eTps) : null,
      ttftSec: t.ttftSec > 0 ? round2(t.ttftSec) : null,
      cacheHitPct: (t.inputUncached + t.cacheRead) > 0 ? round1(t.cacheHitPct) : null,
      outputTokens: t.outputTokens,
      contextTokens: (t.ctxInputUncached ?? t.inputUncached) + (t.ctxCacheRead ?? t.cacheRead),
      timingUncertain: Boolean(t.timingUncertain),
      uncalibrated: Boolean(t.uncalibrated),
      compacted: Boolean(t.compacted),
      reason: t.outlierReason || t.reason || '',
    }));
}

export function buildUsageTrend(turns, rangeDays, { tzOffsetMin = 0, hourlyMaxDays = 7, maxBuckets = 48 } = {}) {
  const byHour = rangeDays > 0 && rangeDays <= hourlyMaxDays;
  const bucketMap = new Map();
  for (const t of turns) {
    if (!t.ts) continue;
    const d = new Date((t.ts - (Number(tzOffsetMin) || 0) * 60) * 1000);
    const key = byHour
      ? `${d.toISOString().slice(0, 13)}:00`
      : d.toISOString().slice(0, 10);
    if (!bucketMap.has(key)) {
      bucketMap.set(key, {
        key,
        label: byHour ? key.slice(5, 16).replace('T', ' ') : key.slice(5),
        inputUncached: 0,
        cacheRead: 0,
        output: 0,
        totalTokens: 0,
        costUsd: 0,
        calls: 0,
      });
    }
    const b = bucketMap.get(key);
    b.inputUncached += t.inputUncached;
    b.cacheRead += t.cacheRead;
    b.output += t.outputTokens;
    b.totalTokens += t.totalTokens;
    b.costUsd += t.costUsd;
    b.calls += (t.callCount || 1);
  }
  return Array.from(bucketMap.values())
    .sort((a, b) => a.key.localeCompare(b.key))
    .slice(-maxBuckets)
    .map((b) => {
      const den = b.inputUncached + b.cacheRead;
      return {
        ...b,
        costUsd: round4(b.costUsd),
        cacheHitPct: den > 0 ? round1((b.cacheRead / den) * 100) : 0,
      };
    });
}

const CONTEXT_BUCKETS = [
  { id: '0-32k', label: '0–32k', min: 0, max: 32000 },
  { id: '32k-96k', label: '32k–96k', min: 32000, max: 96000 },
  { id: '96k-192k', label: '96k–192k', min: 96000, max: 192000 },
  { id: '192k+', label: '192k+', min: 192000, max: Infinity },
];

/**
 * Build per-model "Context Length vs Decode TPS / TTFT" decay curves and scatter samples.
 * Quantifies how generation throughput and prefill TTFT degrade as prompt context grows.
 * @param {Array<object>} turns
 */
export function buildContextDecayCurves(turns) {
  const byModel = new Map();

  for (const t of turns) {
    const ctx = Math.max(0, (t.ctxInputUncached ?? t.inputUncached) + (t.ctxCacheRead ?? t.cacheRead));
    if (ctx <= 0) continue;
    if (!t.eligibleDecode && !(t.ttftSec > 0)) continue;

    const key = `${t.source}:${t.provider || ''}:${t.canonicalModel}`;
    if (!byModel.has(key)) {
      byModel.set(key, {
        key,
        source: t.source,
        label: t.modelLabel,
        points: [],
        buckets: CONTEXT_BUCKETS.map((b) => ({ ...b, decodeValues: [], ttftValues: [] })),
      });
    }
    const group = byModel.get(key);
    const decodeTps = t.eligibleDecode && t.decodeTps > 0 ? round1(t.decodeTps) : null;
    const ttftSec = t.ttftSec > 0 ? round2(t.ttftSec) : null;

    group.points.push({ contextTokens: ctx, decodeTps, ttftSec, ts: t.ts });

    for (const b of group.buckets) {
      if (ctx >= b.min && ctx < b.max) {
        if (decodeTps !== null) b.decodeValues.push(decodeTps);
        if (ttftSec !== null) b.ttftValues.push(ttftSec);
        break;
      }
    }
  }

  return Array.from(byModel.values())
    .filter((g) => g.points.length > 0)
    .map((g) => {
      const buckets = g.buckets.map((b) => ({
        id: b.id,
        label: b.label,
        samples: Math.max(b.decodeValues.length, b.ttftValues.length),
        medianDecodeTps: b.decodeValues.length ? round1(median(b.decodeValues)) : null,
        medianTtftSec: b.ttftValues.length ? round2(median(b.ttftValues)) : null,
      }));

      const firstValid = buckets.find((b) => b.medianDecodeTps !== null);
      const lastValid = [...buckets].reverse().find((b) => b.medianDecodeTps !== null);
      const tpsDecayPct = firstValid && lastValid && firstValid !== lastValid && firstValid.medianDecodeTps > 0
        ? round1(((lastValid.medianDecodeTps - firstValid.medianDecodeTps) / firstValid.medianDecodeTps) * 100)
        : null;

      return {
        key: g.key,
        source: g.source,
        label: g.label,
        samplesCount: g.points.length,
        tpsDecayPct,
        buckets,
        points: g.points.slice(-80),
      };
    })
    .sort((a, b) => b.samplesCount - a.samplesCount)
    .slice(0, 8);
}

function round1(n) {
  return Math.round((Number(n) || 0) * 10) / 10;
}

function round2(n) {
  return Math.round((Number(n) || 0) * 100) / 100;
}

function round4(n) {
  return Math.round((Number(n) || 0) * 10000) / 10000;
}
