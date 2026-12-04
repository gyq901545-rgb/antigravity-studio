/**
 * Collector runtime shared by the background worker thread and the in-process fallback.
 * Keeps per-DB parse caches warm across collections; uses a cheap stat fingerprint to skip unchanged rounds.
 * Content-addressed `revision`: identical telemetry -> identical revision (time-derived fields excluded).
 */

import { createHash } from 'node:crypto';
import { statSync } from 'node:fs';
import { collectTelemetry, computeSourceFingerprint } from '../adapters/collector.mjs';
import { computeContextChannels } from '../core/context-channels.mjs';

/** Keys whose values depend only on wall-clock time, never on telemetry content. */
const TIME_DERIVED_KEYS = new Set(['remainingSec', 'elapsedSec', 'status', 'nowSec', 'generatedAt']);

export function digestSnapshot(snap) {
  const h = createHash('sha1');
  for (const t of snap.turns) {
    h.update(`${t.sessionKey}|${t.stepIndex}|${t.ts}|${t.inputUncached}|${t.cacheRead}|${t.outputTokens}|${t.modelLabel}|${t.timingUncertain ? 1 : 0}\n`);
  }
  for (const s of snap.sessions) {
    h.update(`${s.key}|${s.title || ''}|${s.status || ''}|${s.updatedAt || 0}|${s.parentSessionId || ''}\n`);
  }
  h.update(JSON.stringify(snap.diagnostics, (k, v) => (TIME_DERIVED_KEYS.has(k) && typeof v !== 'object' ? undefined : v)));
  h.update(String(snap.warnings?.length || 0));
  return h.digest('hex').slice(0, 16);
}

function toSnapshot(collected) {
  return {
    discovered: collected.discovered,
    sessions: collected.sessions,
    sessionSummaries: collected.sessionSummaries,
    turns: collected.turns,
    turnsBySession: collected.turnsBySession,
    transcriptPathByKey: collected.transcriptPathByKey,
    diagnostics: collected.diagnostics,
    warnings: collected.warnings,
    nowSec: collected.nowSec,
  };
}

export function createCollectorRuntime(collectorOpts = {}) {
  let lastFp = '';
  let lastRevision = '';
  const channelCache = new Map();

  function collect({ force = false, nowSec } = {}) {
    const fp = computeSourceFingerprint(collectorOpts);
    if (!force && lastRevision && fp === lastFp) {
      return { unchanged: true, fp, revision: lastRevision };
    }
    const t0 = performance.now();
    const collected = collectTelemetry({ ...collectorOpts, nowSec: nowSec || Date.now() / 1000 });
    const snapshot = toSnapshot(collected);
    const revision = digestSnapshot(snapshot);
    const changed = revision !== lastRevision;
    lastFp = fp;
    lastRevision = revision;
    return { unchanged: !changed, fp, revision, snapshot, collectMs: Math.round(performance.now() - t0) };
  }

  function channels({ transcriptPath = '', contextUsed = 0, compactionLimit = 256000 } = {}) {
    let statKey = 'none';
    if (transcriptPath) {
      try {
        const st = statSync(transcriptPath);
        statKey = `${st.size}:${st.mtimeMs}`;
      } catch {
        statKey = 'missing';
      }
    }
    const key = `${transcriptPath}|${statKey}|${contextUsed}|${compactionLimit}`;
    const hit = channelCache.get(key);
    if (hit) return hit;
    const result = computeContextChannels({ contextUsed, compactionLimit, transcriptPath });
    if (channelCache.size > 256) channelCache.delete(channelCache.keys().next().value);
    channelCache.set(key, result);
    return result;
  }

  return {
    handle(msg) {
      if (msg.type === 'collect') return collect(msg);
      if (msg.type === 'channels') return channels(msg);
      throw new Error(`Unknown collector message type: ${msg.type}`);
    },
  };
}
