/**
 * Read-only adapter for `~/.antigravity-web/official_usage.db`.
 * Extracts:
 * 1) Cache-Drop Root-Cause Diagnostics (`request_observations`: `prefix_changed`,
 *    `skills_hash`, `agents_hash`, `acp_restarted`, `model_or_slot_changed`, `idle_seconds`).
 * 2) Per-Slot Quota Snapshots (`quota_snapshots`).
 * 3) Currently Running Requests (`requests` where status = 'running').
 */

import { existsSync, realpathSync } from 'node:fs';
import { resolve } from 'node:path';
import { getSqliteSignature, withReadOnlySqlite } from './antigravity-sqlite.mjs';

const officialUsageCache = new Map();

function safeRealPath(p) {
  try {
    return realpathSync(p);
  } catch {
    return resolve(p);
  }
}

/**
 * Classify root cause of a cache miss or cache-hit drop using observation telemetry.
 */
export function classifyCacheDrop(obs, prevObs = null) {
  const inputUncached = Number(obs.input_uncached) || 0;
  const cacheRead = Number(obs.cache_read) || 0;
  const totalIn = inputUncached + cacheRead;
  const cacheHitPct = totalIn > 0 ? Math.round((cacheRead / totalIn) * 1000) / 10 : 0;

  const isColdStart = obs.idle_seconds === null && cacheRead === 0;
  const acpRestarted = Number(obs.acp_restarted) === 1;
  const modelOrSlotChanged = Number(obs.model_or_slot_changed) === 1;
  const prefixChanged = Number(obs.prefix_changed) === 1;
  const idleSec = obs.idle_seconds !== null && obs.idle_seconds !== undefined ? Number(obs.idle_seconds) : null;

  const skillsChanged = Boolean(prevObs && obs.skills_hash && prevObs.skills_hash && obs.skills_hash !== prevObs.skills_hash);
  const agentsChanged = Boolean(prevObs && obs.agents_hash && prevObs.agents_hash && obs.agents_hash !== prevObs.agents_hash);

  let rootCause = 'healthy';
  let severity = 'ok';
  let detail = '缓存命中正常';

  if (isColdStart) {
    rootCause = 'cold_start';
    severity = 'info';
    detail = '会话冷启动首轮（无历史前缀缓存）';
  } else if (acpRestarted) {
    rootCause = 'acp_restarted';
    severity = 'warn';
    detail = 'ACP 进程重启导致会话前缀缓存重置';
  } else if (modelOrSlotChanged) {
    rootCause = 'model_or_slot_changed';
    severity = 'warn';
    detail = '切换模型或槽位导致前缀缓存失效';
  } else if (prefixChanged || skillsChanged || agentsChanged) {
    if (skillsChanged && agentsChanged) {
      rootCause = 'skills_and_agents_changed';
      detail = 'Skills 与 AGENTS/Rules 哈希变更触发前缀重算';
    } else if (skillsChanged) {
      rootCause = 'skills_changed';
      detail = 'Skills 列表哈希变更（skills_hash 改变）';
    } else if (agentsChanged) {
      rootCause = 'agents_changed';
      detail = 'AGENTS/规则哈希变更（agents_hash 改变）';
    } else {
      rootCause = 'prefix_changed';
      detail = '系统提示词前缀哈希变更（prefix_changed=1）';
    }
    severity = 'warn';
  } else if (cacheHitPct < 50 && idleSec !== null && idleSec >= 300) {
    rootCause = 'ttl_expired';
    severity = 'warn';
    detail = `空闲 ${Math.round(idleSec)}s 超出缓存保鲜窗口`;
  } else if (cacheHitPct < 50 && totalIn > 1000) {
    rootCause = 'unexpected_drop';
    severity = 'error';
    detail = `短间隔 (${idleSec !== null ? `${Math.round(idleSec)}s` : '未知'}) 无明显前缀变更但命中率骤降至 ${cacheHitPct}%`;
  }

  return {
    requestId: String(obs.request_id || ''),
    slot: normalizeSlotName(obs.slot),
    model: String(obs.model || ''),
    role: String(obs.role || ''),
    nativeSid: String(obs.native_sid || ''),
    observedAt: Number(obs.observed_at) || 0,
    idleSeconds: idleSec !== null ? Math.round(idleSec * 10) / 10 : null,
    inputUncached,
    cacheRead,
    output: Number(obs.output) || 0,
    cacheHitPct,
    acpRestarted,
    modelOrSlotChanged,
    prefixChanged,
    skillsChanged,
    agentsChanged,
    rootCause,
    severity,
    detail,
  };
}

function normalizeSlotName(slot) {
  const s = String(slot || '').trim();
  if (!s) return 'default';
  return s;
}

/**
 * Read diagnostics, latest per-slot quota snapshots, and running requests from `official_usage.db`.
 * @param {string} dbPath
 * @param {number} [nowSec]
 */
export function readOfficialUsageDiagnostics(dbPath, nowSec = Date.now() / 1000) {
  if (!dbPath || !existsSync(dbPath)) {
    return {
      available: false,
      cacheDiagnostics: [],
      cacheSummary: { totalObserved: 0, dropsCount: 0, byCause: {} },
      quotaSnapshots: [],
      activeRequests: [],
      warnings: [],
    };
  }

  const canonical = safeRealPath(dbPath);
  const sig = getSqliteSignature(canonical);
  const cached = officialUsageCache.get(canonical);
  if (cached && sig && cached.sig === sig) {
    return cached.result;
  }

  const warnings = [];
  const observations = [];
  const quotaSnapshots = [];
  const activeRequests = [];
  let fatalReadError = false;

  try {
    withReadOnlySqlite(canonical, (db) => {
      // 1. Recent observations ordered oldest -> newest for per-slot/session hash diffing
      try {
        const obsStmt = db.prepare(`
          SELECT request_id, session_id, native_sid, role, slot, model,
                 idle_seconds, acp_restarted, model_or_slot_changed,
                 prefix_hash, agents_hash, skills_hash, prefix_changed,
                 input_uncached, cache_read, output, observed_at
          FROM request_observations
          ORDER BY observed_at DESC
          LIMIT 200
        `);
        const rawObs = [];
        for (const row of obsStmt.iterate()) rawObs.push(row);
        rawObs.reverse();

        const prevBySession = new Map();
        for (const row of rawObs) {
          const sessKey = `${row.slot || ''}:${row.native_sid || row.session_id || ''}`;
          const prev = prevBySession.get(sessKey) || null;
          observations.push(classifyCacheDrop(row, prev));
          prevBySession.set(sessKey, row);
        }
        observations.reverse();
      } catch (obsErr) {
        warnings.push({
          source: 'official_usage',
          file: canonical,
          error: `Failed to read request_observations: ${obsErr instanceof Error ? obsErr.message : String(obsErr)}`,
        });
      }

      // 2. Latest quota snapshot per slot
      try {
        const quotaStmt = db.prepare(`
          SELECT q.slot, q.ts, q.groups_json
          FROM quota_snapshots q
          INNER JOIN (
            SELECT slot, MAX(ts) AS max_ts FROM quota_snapshots GROUP BY slot
          ) latest ON q.slot = latest.slot AND q.ts = latest.max_ts
          ORDER BY q.slot ASC
        `);
        for (const row of quotaStmt.iterate()) {
          let groups = [];
          try {
            groups = JSON.parse(String(row.groups_json || '[]'));
          } catch {
            warnings.push({
              source: 'official_usage',
              file: canonical,
              error: `Malformed quota_snapshots groups_json for slot ${row.slot}`,
            });
          }
          quotaSnapshots.push({
            slot: normalizeSlotName(row.slot),
            ts: Number(row.ts) || 0,
            groups: Array.isArray(groups) ? groups : [],
          });
        }
      } catch (qErr) {
        warnings.push({
          source: 'official_usage',
          file: canonical,
          error: `Failed to read quota_snapshots: ${qErr instanceof Error ? qErr.message : String(qErr)}`,
        });
      }

      // 3. Running requests (ignoring stale > 30m orphan rows)
      try {
        const reqStmt = db.prepare(`
          SELECT request_id, slot, native_sid, parent_request_id, role, started_at, status
          FROM requests
          WHERE status = 'running' AND ended_at IS NULL
          ORDER BY started_at DESC
          LIMIT 30
        `);
        for (const row of reqStmt.iterate()) {
          const startedAt = Number(row.started_at) || 0;
          const elapsedSec = startedAt > 0 ? Math.max(0, Math.round((nowSec - startedAt) * 10) / 10) : 0;
          if (elapsedSec > 1800) continue;
          activeRequests.push({
            requestId: String(row.request_id || ''),
            slot: normalizeSlotName(row.slot),
            nativeSid: String(row.native_sid || ''),
            parentRequestId: String(row.parent_request_id || ''),
            role: String(row.role || 'main'),
            startedAt,
            elapsedSec,
          });
        }
      } catch (rErr) {
        warnings.push({
          source: 'official_usage',
          file: canonical,
          error: `Failed to read requests: ${rErr instanceof Error ? rErr.message : String(rErr)}`,
        });
      }
    });
  } catch (err) {
    fatalReadError = true;
    warnings.push({
      source: 'official_usage',
      file: canonical,
      error: `Failed to open official_usage.db: ${err instanceof Error ? err.message : String(err)}`,
    });
  }

  const byCause = {};
  let dropsCount = 0;
  for (const o of observations) {
    byCause[o.rootCause] = (byCause[o.rootCause] || 0) + 1;
    if (o.rootCause !== 'healthy') dropsCount += 1;
  }

  const result = {
    available: !fatalReadError,
    cacheDiagnostics: observations.slice(0, 60),
    cacheSummary: {
      totalObserved: observations.length,
      dropsCount,
      byCause,
    },
    quotaSnapshots,
    activeRequests,
    warnings,
  };

  if (sig && !fatalReadError && activeRequests.length === 0) {
    if (officialUsageCache.size > 8) {
      const oldest = officialUsageCache.keys().next().value;
      officialUsageCache.delete(oldest);
    }
    officialUsageCache.set(canonical, { sig, result });
  }
  return result;
}
