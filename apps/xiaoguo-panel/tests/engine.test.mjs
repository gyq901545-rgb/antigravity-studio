import assert from 'node:assert/strict';
import test from 'node:test';
import { normalizeModel } from '../src/core/model-normalizer.mjs';
import { applyMadOutlierFilter, evaluateStepTiming } from '../src/core/outlier-filter.mjs';
import {
  decodeVarint,
  parseCompactStepPayload,
  parseGenMetadataBlob,
  parseProto,
  parseStepMetadata,
  ProtobufTruncatedError,
} from '../src/core/protobuf.mjs';
import { buildOverview, enrichTurns, summarizeSession } from '../src/core/tps-engine.mjs';
import { exportOverviewToCsv, exportOverviewToMarkdown } from '../src/server/exporter.mjs';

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

function encodeDuration(sec, nanos = 0) {
  return Buffer.concat([fieldVarint(1, sec), fieldVarint(2, nanos)]);
}

test('normalizeModel strips A/B suffixes and parses relay provider prefix', () => {
  const a = normalizeModel('gemini-4-hydrogen-tiered-high', 'Gemini 4 Hydrogen (XHigh)');
  assert.equal(a.canonicalId, 'gemini-4-hydrogen');
  assert.equal(a.family, 'Gemini');
  assert.equal(a.effort, 'XHigh');

  const b = normalizeModel('wanjia · gpt-6.1-sol');
  assert.equal(b.provider, 'wanjia');
  assert.equal(b.canonicalId, 'gpt-6.1-sol');
  assert.equal(b.family, 'GPT');
});

test('protobuf decoder rejects truncated fields, >64-bit / >MAX_SAFE_INTEGER varints, and invalid slice ranges', () => {
  const truncatedLen = Uint8Array.from([0x0a, 0x05, 0x41]);
  assert.throws(() => parseProto(truncatedLen), ProtobufTruncatedError);
  assert.equal(parseGenMetadataBlob(truncatedLen).truncated, true);

  // Unterminated varint
  assert.equal(parseStepMetadata(Uint8Array.from([0x08, 0x80])).truncated, true);

  // 11-byte varint (>64 bits) must throw, never saturate
  const over10Bytes = Uint8Array.from([0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x01]);
  assert.throws(() => decodeVarint(over10Bytes, 0), ProtobufTruncatedError);

  // 10th byte with bits > 0x01 (>64-bit unsigned) must throw
  const bad10thByte = Uint8Array.from([0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0x02]);
  assert.throws(() => decodeVarint(bad10thByte, 0), ProtobufTruncatedError);

  // Exceeds Number.MAX_SAFE_INTEGER (2^54) must throw instead of clamping to 9007199254740991
  const overSafeInt = encodeVarint(1n << 54n);
  assert.throws(() => decodeVarint(overSafeInt, 0), ProtobufTruncatedError);

  // Invalid slice bounds [4, 1) must throw
  assert.throws(() => parseProto(Uint8Array.from([0x08, 0x01, 0x10, 0x02]), 4, 1), ProtobufTruncatedError);
  assert.throws(() => parseProto(Uint8Array.from([0x08, 0x01]), -1, 2), ProtobufTruncatedError);

  // A field number above protobuf's 29-bit maximum must not wrap through JS bitwise coercion.
  const illegalTag = encodeVarint((1n << 32n) | 0n);
  assert.throws(() => parseProto(illegalTag), ProtobufTruncatedError);
  assert.throws(() => decodeVarint(Uint8Array.from([0x08]), 0.5), ProtobufTruncatedError);
  assert.throws(() => decodeVarint(Uint8Array.from([0x08]), 0, 0.5), ProtobufTruncatedError);
});

test('evaluateStepTiming and enrichTurns protect against missing or inconsistent thinking splits', () => {
  // Missing thinking/text even if hasThinkingSplit=true -> must NOT fake visible TPS by assuming thinking=0
  const inconsistentMissing = enrichTurns([{
    sessionKey: 's',
    sessionId: 's',
    slot: 'slot-1',
    source: 'official',
    rawModel: 'gemini-4-hydrogen',
    outputTokens: 120,
    hasThinkingSplit: true,
    thinkingTokens: null,
    textTokens: null,
    streamSec: 2.0,
    ttftSec: 1.0,
  }])[0];
  assert.equal(inconsistentMissing.hasThinkingSplit, false);
  assert.equal(inconsistentMissing.visibleDecodeTps, null);
  assert.equal(inconsistentMissing.thinkingTokens, null);
  assert.equal(inconsistentMissing.splitInconsistent, true);

  // thinking > output -> rejected as inconsistent split
  const inconsistentOverflow = enrichTurns([{
    sessionKey: 's',
    sessionId: 's',
    slot: 'slot-1',
    source: 'relay',
    rawModel: 'wanjia · gpt-6.1-sol',
    outputTokens: 100,
    hasThinkingSplit: true,
    thinkingTokens: 150,
    streamSec: 2.0,
    ttftSec: 1.0,
  }])[0];
  assert.equal(inconsistentOverflow.hasThinkingSplit, false);
  assert.equal(inconsistentOverflow.visibleDecodeTps, null);
  assert.equal(inconsistentOverflow.splitInconsistent, true);

  // Valid split: total 120, thinking 80, visible 40 over 2s -> 60 total, 20 visible
  const validSplit = evaluateStepTiming({
    outputTokens: 120,
    visibleTokens: 40,
    hasThinkingSplit: true,
    ttftSec: 1.0,
    streamSec: 2.0,
  });
  assert.equal(validSplit.decodeTps, 60);
  assert.equal(validSplit.visibleDecodeTps, 20);
});

test('MAD isolates official slots (slot-1 vs slot-3), cross-source providers, and unknown relay providers', () => {
  // 1. Cold start short spike -> uncalibrated
  const coldStart = applyMadOutlierFilter([{
    source: 'official',
    slot: 'slot-1',
    provider: 'antigravity',
    canonicalModel: 'gemini-4-hydrogen',
    decodeTps: 5000,
    streamSec: 0.2,
    eligibleDecode: true,
    timingUncertain: false,
  }]);
  assert.equal(coldStart[0].eligibleDecode, false);
  assert.equal(coldStart[0].uncalibrated, true);

  // 2. slot-1 slow baseline (20 tok/s) must NOT mark slot-3 fast short stream (250 tok/s) as spike when slot-3 has its own baseline
  const slot1Slow = Array.from({ length: 6 }, () => ({
    source: 'official',
    slot: 'slot-1',
    provider: 'antigravity',
    canonicalModel: 'gemini-4-hydrogen',
    decodeTps: 20,
    streamSec: 2.0,
    eligibleDecode: true,
    timingUncertain: false,
  }));
  const slot3FastBaseline = Array.from({ length: 5 }, () => ({
    source: 'official',
    slot: 'slot-3',
    provider: 'antigravity',
    canonicalModel: 'gemini-4-hydrogen',
    decodeTps: 250,
    streamSec: 2.0,
    eligibleDecode: true,
    timingUncertain: false,
  }));
  const slot3ShortValid = {
    source: 'official',
    slot: 'slot-3',
    provider: 'antigravity',
    canonicalModel: 'gemini-4-hydrogen',
    decodeTps: 260,
    streamSec: 0.5,
    eligibleDecode: true,
    timingUncertain: false,
  };
  const slot1ShortSpike = {
    source: 'official',
    slot: 'slot-1',
    provider: 'antigravity',
    canonicalModel: 'gemini-4-hydrogen',
    decodeTps: 500,
    streamSec: 0.3,
    eligibleDecode: true,
    timingUncertain: false,
  };

  // 3. Unknown relay provider short stream stays uncalibrated even with >=5 long samples
  const relayUnknownLong = Array.from({ length: 6 }, () => ({
    source: 'relay',
    slot: 'relay',
    provider: '',
    canonicalModel: 'gpt-6.1-sol',
    decodeTps: 200,
    streamSec: 2.0,
    eligibleDecode: true,
    timingUncertain: false,
  }));
  const relayUnknownShort = {
    source: 'relay',
    slot: 'relay',
    provider: '',
    canonicalModel: 'gpt-6.1-sol',
    decodeTps: 210,
    streamSec: 0.4,
    eligibleDecode: true,
    timingUncertain: false,
  };

  const res = applyMadOutlierFilter([
    ...slot1Slow,
    ...slot3FastBaseline,
    slot3ShortValid,
    slot1ShortSpike,
    ...relayUnknownLong,
    relayUnknownShort,
  ]);

  assert.equal(res[11].eligibleDecode, true); // slot3ShortValid
  assert.equal(res[12].eligibleDecode, false); // slot1ShortSpike
  assert.equal(res[12].outlierReason, 'mad_short_spike');
  assert.equal(res[res.length - 1].eligibleDecode, false); // relayUnknownShort
  assert.equal(res[res.length - 1].outlierReason, 'unknown_provider_short_stream');
});

test('protobuf decoder isolates retry cumulative usage vs single-attempt usage and compaction metadata', () => {
  const s4Usage = Buffer.concat([fieldVarint(2, 2000), fieldVarint(3, 600), fieldVarint(4, 10000)]);
  const s17AttemptUsage = Buffer.concat([fieldVarint(2, 1000), fieldVarint(3, 300), fieldVarint(4, 5000), fieldVarint(9, 100), fieldVarint(10, 200)]);
  const s17Msg = fieldBytes(2, s17AttemptUsage);
  const ctxMeta = Buffer.concat([fieldVarint(1, 6000), fieldVarint(2, 2), fieldVarint(4, 512000)]);
  const chatStart = fieldBytes(10, ctxMeta);

  const innerEntry = Buffer.concat([
    fieldBytes(19, Buffer.from('gemini-4-argon')),
    fieldBytes(21, Buffer.from('Gemini 4 Argon (High)')),
    fieldVarint(14, 1),
    fieldBytes(11, encodeDuration(1, 500_000_000)),
    fieldBytes(12, encodeDuration(3, 0)),
    fieldBytes(9, chatStart),
    fieldBytes(4, s4Usage),
    fieldBytes(17, s17Msg),
  ]);

  const blob = Buffer.concat([fieldVarint(2, 5), fieldBytes(1, innerEntry)]);
  const decoded = parseGenMetadataBlob(blob);
  assert.equal(decoded.ok, true);
  assert.deepEqual(decoded.stepIndices, [5]);
  assert.equal(decoded.entries[0].cumulativeUsage.output, 600);
  assert.equal(decoded.entries[0].attemptUsages[0].output, 300);
  assert.equal(decoded.entries[0].attemptUsages[0].thinking, 100);
  assert.equal(decoded.entries[0].attemptUsages[0].text, 200);

  const stepMeta = parseStepMetadata(Buffer.concat([
    fieldBytes(1, encodeDuration(100, 0)),
    fieldBytes(6, encodeDuration(101, 200_000_000)),
    fieldBytes(7, encodeDuration(104, 200_000_000)),
    fieldBytes(9, s17AttemptUsage),
  ]));
  assert.equal(stepMeta.ok, true);
  assert.equal(stepMeta.tStart, 100);

  const compactPayload = parseCompactStepPayload(fieldBytes(30, Buffer.concat([
    fieldVarint(24, 1),
    fieldBytes(5, Buffer.from('compacted summary text')),
  ])));
  assert.equal(compactPayload.ok, true);
  assert.equal(compactPayload.isCollapse, true);
});

test('tps-engine separates total vs visible decode TPS and CSV exporter neutralizes formulas', () => {
  const now = 1_796_300_000;
  const rawTurns = [
    {
      sessionKey: 'official:slot-3:s1',
      sessionId: 's1',
      slot: 'slot-3',
      source: 'official',
      stepIndex: 1,
      ts: now - 120,
      rawModel: 'gemini-4-hydrogen-high',
      inputUncached: 1000,
      cacheRead: 9000,
      outputTokens: 400,
      thinkingTokens: 100,
      textTokens: 300,
      hasThinkingSplit: true,
      ttftSec: 1.0,
      streamSec: 4.0,
    },
    {
      sessionKey: 'relay:relay:r1',
      sessionId: 'r1',
      slot: 'relay',
      source: 'relay',
      stepIndex: 1,
      ts: now - 60,
      rawModel: 'wanjia · gpt-6.1-sol',
      inputUncached: 2000,
      cacheRead: 0,
      outputTokens: 600,
      thinkingTokens: null,
      hasThinkingSplit: false,
      ttftSec: 1.5,
      streamSec: 3.0,
    },
  ];

  const turns = enrichTurns(rawTurns);
  const sessOfficial = summarizeSession({ sessionId: 's1', slot: 'slot-3', source: 'official' }, [turns[0]], now);
  assert.equal(sessOfficial.medianDecodeTps, 100);
  assert.equal(sessOfficial.medianVisibleDecodeTps, 75);

  const sessRelay = summarizeSession({ sessionId: 'r1', slot: 'relay', source: 'relay' }, [turns[1]], now);
  assert.equal(sessRelay.medianDecodeTps, 200);
  assert.equal(sessRelay.latestE2eTps, 133.3);
  assert.equal(sessRelay.medianE2eTps, 133.3);
  assert.equal(sessRelay.medianVisibleDecodeTps, null);

  // Verify multi-turn session strictly aligns latest-* vs session-* scopes (Decode >= E2E within each scope)
  const multiTurns = enrichTurns([
    {
      sessionKey: 'official:slot-3:s-multi',
      sessionId: 's-multi',
      slot: 'slot-3',
      source: 'official',
      stepIndex: 1,
      ts: now - 120,
      rawModel: 'gemini-4-hydrogen-high',
      inputUncached: 1000,
      cacheRead: 9000,
      outputTokens: 600,
      ttftSec: 1.0,
      streamSec: 2.0, // Decode = 300, E2E = 200
    },
    {
      sessionKey: 'official:slot-3:s-multi',
      sessionId: 's-multi',
      slot: 'slot-3',
      source: 'official',
      stepIndex: 2,
      ts: now - 60,
      rawModel: 'gemini-4-hydrogen-high',
      inputUncached: 5000,
      cacheRead: 5000,
      outputTokens: 200,
      ttftSec: 2.0,
      streamSec: 2.0, // Decode = 100, E2E = 50
    },
  ]);
  const multiSess = summarizeSession({ sessionId: 's-multi', slot: 'slot-3', source: 'official' }, multiTurns, now);
  assert.equal(multiSess.latestDecodeTps, 100);
  assert.equal(multiSess.latestE2eTps, 50);
  assert.ok(multiSess.latestDecodeTps >= multiSess.latestE2eTps);
  assert.ok(multiSess.weightedDecodeTps >= multiSess.weightedE2eTps);

  const overview = buildOverview({
    sessions: [
      { key: 'official:slot-3:s1', slot: 'slot-3', source: 'official' },
      { key: 'relay:relay:r1', slot: 'relay', source: 'relay' },
    ],
    turns,
    rangeDays: 7,
    nowSec: now,
  });

  assert.equal(overview.models.length, 2);

  const aggModel = {
    source: 'relay',
    label: 'agg-only-model',
    family: 'GPT',
    provider: 'upstream',
    calls: 50,
    timedCalls: 0,
    hasAggregatedFallback: true,
    medianDecodeTps: null,
    medianVisibleDecodeTps: null,
    weightedDecodeTps: null,
    medianE2eTps: null,
    avgTtftSec: null,
    p50TtftSec: null,
    cacheHitPct: 50,
    inputUncached: 50000,
    cacheRead: 50000,
    output: 10000,
    thinking: null,
    totalTokens: 110000,
    costUsd: 1.5,
    savedUsd: 0.5,
  };
  const csv = exportOverviewToCsv({
    models: [{
      source: 'relay',
      label: '=CMD|calc',
      family: 'GPT',
      provider: 'wanjia',
      calls: 1,
      timedCalls: 1,
      medianDecodeTps: 200,
      medianVisibleDecodeTps: null,
      weightedDecodeTps: 200,
      medianE2eTps: 133.3,
      avgTtftSec: 1.5,
      p50TtftSec: 1.5,
      cacheHitPct: 0,
      inputUncached: 2000,
      cacheRead: 0,
      output: 600,
      thinking: null,
      totalTokens: 2600,
      costUsd: 0.01,
      savedUsd: 0,
    }, aggModel],
  });
  assert.ok(csv.includes("'=CMD|calc"));
  assert.ok(csv.includes('relay,measured,'));
  assert.ok(csv.includes('relay,session_aggregated,agg-only-model'));

  const md = exportOverviewToMarkdown({
    filters: { slot: 'all', source: 'all', rangeDays: 7 },
    kpis: overview.kpis,
    models: [aggModel],
  });
  assert.ok(md.includes('## Model Comparison (Measured Per-Call Timing)'));
  assert.ok(md.includes('## Session-Aggregated Fallback (No Per-Call Timing)'));
  assert.ok(md.includes('agg-only-model'));
});

test('parseGenMetadataBlob accepts valid 64-bit two\'s-complement negative (-1) varints inside submessages', () => {
  const usageBlob = Buffer.concat([fieldVarint(2, 1200), fieldVarint(3, 400), fieldVarint(4, 15000)]);
  // Submessage field 9 with field 2 = -1 (10-byte two's-complement) alongside field 10 compaction metrics
  const compactMetrics = Buffer.concat([fieldVarint(1, 24065), fieldVarint(4, 512000)]);
  const sf9 = Buffer.concat([
    Buffer.from('10ffffffffffffffffff01', 'hex'),
    fieldBytes(10, compactMetrics),
  ]);
  const entry = Buffer.concat([
    fieldBytes(4, usageBlob),
    fieldBytes(9, sf9),
    fieldBytes(11, encodeDuration(1, 0)),
    fieldBytes(12, encodeDuration(2, 0)),
    fieldBytes(19, Buffer.from('gemini-4-neon-high')),
    fieldBytes(21, Buffer.from('Gemini 4 Neon (High)')),
  ]);
  const blob = Buffer.concat([fieldBytes(1, entry), fieldBytes(2, Buffer.from([1]))]);
  const parsed = parseGenMetadataBlob(blob);
  assert.equal(parsed.truncated, false);
  assert.equal(parsed.entries.length, 1);
  assert.equal(parsed.entries[0].estCtx, 24065);
  assert.equal(parsed.entries[0].compactLimit, 512000);
  assert.equal(parsed.entries[0].compactedFlag, 0);
});

test('tps-engine returns null TPS/TTFT when timing is unmeasured instead of fake 0 t/s', () => {
  const now = 1796300000;
  const turns = enrichTurns([{
    sessionKey: 'relay:relay:r-agg',
    sessionId: 'r-agg',
    slot: 'relay',
    source: 'relay',
    stepIndex: 0,
    ts: now - 30,
    rawModel: '新上游 · gpt-6.1-sol',
    inputUncached: 100000,
    cacheRead: 200000,
    outputTokens: 5000,
    callCount: 20,
    aggregatedFallback: true,
    ttftSec: 0,
    streamSec: 0,
  }]);

  const ov = buildOverview({
    sessions: [{ key: 'relay:relay:r-agg', slot: 'relay', source: 'relay', sessionId: 'r-agg' }],
    turns,
    rangeDays: 7,
    nowSec: now,
  });

  assert.equal(ov.kpis.totalCalls, 20);
  assert.equal(ov.kpis.medianDecodeTps, null);
  assert.equal(ov.kpis.medianE2eTps, null);
  assert.equal(ov.kpis.p50TtftSec, null);
  assert.equal(ov.kpis.costBasis, 'estimated_api_list_price');
  assert.equal(ov.models[0].medianDecodeTps, null);
  assert.equal(ov.models[0].medianE2eTps, null);
  assert.equal(ov.models[0].avgTtftSec, null);
  assert.equal(ov.models[0].hasAggregatedFallback, true);
  assert.equal(ov.models[0].timedCalls, 0);
  assert.equal(ov.requestLogs.length, 1);
  assert.equal(ov.requestLogs[0].decodeTps, null);
  assert.equal(ov.requestLogs[0].e2eTps, null);
  assert.equal(ov.requestLogs[0].aggregatedFallback, true);
  assert.equal(ov.requestLogs[0].callCount, 20);
});

test('applyMadOutlierFilter catches <0.5s >1000 t/s spikes and summarizeSession computes valid turn_average weightedE2eTps', () => {
  const now = 1796300000;
  const baseline = Array.from({ length: 6 }, (_, i) => ({
    sessionKey: 'official:slot-3:b',
    sessionId: 'b',
    slot: 'slot-3',
    source: 'official',
    stepIndex: i,
    ts: now - 300 + i * 10,
    rawModel: 'gemini-4-hydrogen-high',
    inputUncached: 1000,
    cacheRead: 10000,
    outputTokens: 600,
    ttftSec: 2.0,
    streamSec: 2.0, // 300 tok/s
  }));
  const spike = {
    sessionKey: 'official:slot-3:b',
    sessionId: 'b',
    slot: 'slot-3',
    source: 'official',
    stepIndex: 9,
    ts: now - 10,
    rawModel: 'gemini-4-hydrogen-high',
    inputUncached: 1000,
    cacheRead: 10000,
    outputTokens: 573,
    ttftSec: 6.59,
    streamSec: 0.39, // 1469 t/s buffered short spike
  };
  const checked = enrichTurns([...baseline, spike]);
  assert.equal(checked[6].eligibleDecode, false);
  assert.equal(checked[6].timingUncertain, true);
  assert.equal(checked[6].outlierReason, 'mad_short_spike');

  // turn_average turns with ttftSec > 0 and streamSec = 0 must not ignore generation seconds
  const turnAvg = enrichTurns([
    {
      sessionKey: 'relay:relay:ds',
      sessionId: 'ds',
      slot: 'relay',
      source: 'relay',
      stepIndex: 1,
      ts: now - 60,
      rawModel: 'Surplus · deepseek',
      inputUncached: 10000,
      cacheRead: 0,
      outputTokens: 1000,
      ttftSec: 5.0,
      streamSec: 0,
      reportedTps: 25.0,
      tpsKind: 'turn_average',
    },
    {
      sessionKey: 'relay:relay:ds',
      sessionId: 'ds',
      slot: 'relay',
      source: 'relay',
      stepIndex: 2,
      ts: now - 30,
      rawModel: 'Surplus · deepseek',
      inputUncached: 10000,
      cacheRead: 0,
      outputTokens: 1000,
      ttftSec: 5.0,
      streamSec: 0,
      reportedTps: 25.0,
      tpsKind: 'turn_average',
    },
  ]);
  const dsSess = summarizeSession({ sessionId: 'ds', slot: 'relay', source: 'relay' }, turnAvg, now);
  assert.equal(dsSess.weightedE2eTps, 25);

  // turn_average WITH toolsCount > 0 (agent multi-tool loop) must NOT be treated as single-request E2E speed
  const dsToolLoop = enrichTurns([
    {
      sessionKey: 'relay:relay:ds-tool',
      sessionId: 'ds-tool',
      slot: 'relay',
      source: 'relay',
      stepIndex: 1,
      ts: now - 30,
      rawModel: 'Surplus · deepseek',
      inputUncached: 540108,
      cacheRead: 442195,
      outputTokens: 11805,
      ttftSec: 5.3,
      streamSec: 0,
      toolsCount: 26,
      reportedTps: 23.5,
      tpsKind: 'turn_average',
    },
  ]);
  assert.equal(dsToolLoop[0].eligibleE2e, false);
  assert.equal(dsToolLoop[0].reason, 'multi_tool_turn_average');
});
