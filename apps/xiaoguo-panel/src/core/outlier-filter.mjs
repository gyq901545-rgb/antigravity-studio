/**
 * Anti-spike & timing quality diagnostics for TPS estimation.
 * Fixes audit rounds 1 & 2:
 * - Separates Total Generation Decode TPS, Visible Text Decode TPS, and E2E TPS.
 * - Handles `tpsKind: "turn_average"` cleanly as E2E TPS (never Decode TPS).
 * - Cold-start short (<1s) streams without >=5 >=1s baseline samples are marked `uncalibrated`.
 * - Short (<1s) streams from unknown Relay providers (no identified provider) are marked `uncalibrated`.
 * - MAD baselines are strictly isolated by `source:slot:provider:canonicalModel`.
 */

export const MIN_DECODE_STREAM_SEC = 0.15;
export const MIN_E2E_DURATION_SEC = 0.05;
export const MAD_MIN_BASELINE_SAMPLES = 5;

export function median(values) {
  if (!values || values.length === 0) return 0;
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  if (sorted.length % 2 === 1) return sorted[mid];
  return (sorted[mid - 1] + sorted[mid]) / 2;
}

export function mad(values, med = median(values)) {
  if (!values || values.length === 0) return 0;
  return median(values.map((v) => Math.abs(v - med)));
}

export function evaluateStepTiming(step) {
  const outputTokens = Math.max(0, Number(step.outputTokens) || 0);
  const visibleTokens = step.hasThinkingSplit && step.visibleTokens !== null && step.visibleTokens !== undefined
    ? Math.max(0, Number(step.visibleTokens) || 0)
    : null;
  const ttftSec = Math.max(0, Number(step.ttftSec) || 0);
  const streamSec = Math.max(0, Number(step.streamSec) || 0);
  const totalSec = ttftSec + streamSec;
  const reportedTps = Number(step.reportedTps) || 0;
  const tpsKind = String(step.tpsKind || '').toLowerCase();

  if (step.isInterrupted) {
    return {
      decodeTps: 0,
      visibleDecodeTps: null,
      e2eTps: 0,
      eligibleDecode: false,
      eligibleE2e: false,
      timingUncertain: true,
      uncalibrated: false,
      reason: 'interrupted_turn',
    };
  }

  if (outputTokens <= 0) {
    return {
      decodeTps: 0,
      visibleDecodeTps: null,
      e2eTps: 0,
      eligibleDecode: false,
      eligibleE2e: false,
      timingUncertain: false,
      uncalibrated: false,
      reason: 'zero_output',
    };
  }

  if (step.hasToolCalls && streamSec > 0 && streamSec < 1.0 && ttftSec >= 2.0 && ttftSec >= 20 * streamSec) {
    const e2eTps = totalSec >= MIN_E2E_DURATION_SEC ? outputTokens / totalSec : 0;
    return {
      decodeTps: 0,
      visibleDecodeTps: null,
      e2eTps,
      eligibleDecode: false,
      eligibleE2e: e2eTps > 0,
      timingUncertain: true,
      uncalibrated: false,
      reason: 'tool_only_buffered_stream',
    };
  }

  if (reportedTps > 0 && streamSec <= 0) {
    if (tpsKind === 'turn_average' || tpsKind === 'e2e') {
      if ((step.toolsCount || 0) > 0) {
        return {
          decodeTps: 0,
          visibleDecodeTps: null,
          e2eTps: reportedTps,
          eligibleDecode: false,
          eligibleE2e: false,
          timingUncertain: true,
          uncalibrated: false,
          reason: 'multi_tool_turn_average',
        };
      }
      return {
        decodeTps: 0,
        visibleDecodeTps: null,
        e2eTps: reportedTps,
        eligibleDecode: false,
        eligibleE2e: true,
        timingUncertain: false,
        uncalibrated: false,
        reason: 'upstream_turn_average',
      };
    }
    const e2eTps = totalSec >= MIN_E2E_DURATION_SEC ? outputTokens / totalSec : 0;
    return {
      decodeTps: reportedTps,
      visibleDecodeTps: null,
      e2eTps,
      eligibleDecode: true,
      eligibleE2e: e2eTps > 0,
      timingUncertain: false,
      uncalibrated: false,
      reason: 'upstream_reported',
    };
  }

  const eligibleDecode = streamSec >= MIN_DECODE_STREAM_SEC && Number.isFinite(outputTokens / streamSec);
  const decodeTps = eligibleDecode ? outputTokens / streamSec : 0;
  const visibleDecodeTps = eligibleDecode && visibleTokens !== null ? visibleTokens / streamSec : null;
  const eligibleE2e = totalSec >= MIN_E2E_DURATION_SEC && Number.isFinite(outputTokens / totalSec);
  const e2eTps = eligibleE2e ? outputTokens / totalSec : 0;

  return {
    decodeTps,
    visibleDecodeTps,
    e2eTps,
    eligibleDecode,
    eligibleE2e,
    timingUncertain: !eligibleDecode && !eligibleE2e,
    uncalibrated: false,
    reason: eligibleDecode ? 'ok' : 'buffered_short_stream',
  };
}

/**
 * Build isolated baseline key per source, slot, provider, and canonical model.
 * Prevents cross-slot (slot-1 vs slot-3) and cross-channel contamination.
 */
export function buildCalibrationKey(record) {
  const src = String(record.source || 'official').trim().toLowerCase();
  const slot = String(record.slot || 'default').trim().toLowerCase();
  const prov = String(record.provider || (src === 'official' ? 'antigravity' : 'relay-unknown')).trim().toLowerCase();
  const model = String(record.canonicalModel || 'unknown').trim().toLowerCase();
  return `${src}:${slot}:${prov}:${model}`;
}

function hasUnknownRelayProvider(record) {
  return String(record.source || '').toLowerCase() === 'relay' && !String(record.provider || '').trim();
}

/**
 * Apply isolated MAD outlier protection AND cold-start / unknown-provider short-stream guards.
 */
export function applyMadOutlierFilter(records) {
  const byGroup = new Map();
  for (const r of records) {
    if (!r.eligibleDecode || r.decodeTps <= 0) continue;
    if (hasUnknownRelayProvider(r)) continue;
    if ((r.streamSec || 0) >= 1.0) {
      const key = buildCalibrationKey(r);
      if (!byGroup.has(key)) byGroup.set(key, []);
      byGroup.get(key).push(r.decodeTps);
    }
  }

  const thresholds = new Map();
  for (const [key, samples] of byGroup.entries()) {
    if (samples.length < MAD_MIN_BASELINE_SAMPLES) continue;
    const med = median(samples);
    const dev = mad(samples, med);
    thresholds.set(key, Math.max(3.5 * med, med + 8 * dev));
  }

  return records.map((r) => {
    if (!r.eligibleDecode) return r;
    const streamSec = r.streamSec || 0;
    if (streamSec >= 1.0 || r.reason === 'upstream_reported') return r;

    if (hasUnknownRelayProvider(r)) {
      return {
        ...r,
        eligibleDecode: false,
        timingUncertain: true,
        uncalibrated: true,
        outlierReason: 'unknown_provider_short_stream',
      };
    }

    const key = buildCalibrationKey(r);
    const limit = thresholds.get(key);
    if (limit === undefined) {
      return {
        ...r,
        eligibleDecode: false,
        timingUncertain: true,
        uncalibrated: true,
        outlierReason: 'cold_start_uncalibrated_short_stream',
      };
    }

    if (r.decodeTps > limit || (streamSec < 0.5 && r.decodeTps > 1000)) {
      return {
        ...r,
        eligibleDecode: false,
        timingUncertain: true,
        uncalibrated: false,
        outlierReason: 'mad_short_spike',
      };
    }
    return r;
  });
}
