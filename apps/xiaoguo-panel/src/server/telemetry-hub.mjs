/**
 * TelemetryHub: owns the single collected snapshot for the server process.
 * - Collection runs in a `worker_threads` worker (falls back to in-process when workers are unavailable).
 * - Single-flight refreshes; stale-while-revalidate with a short freshness wait on requests.
 * - Content-addressed `revision` + LRU of derived (filtered) views, so ETags are stable across polls.
 * - Emits `revision` events while watchers (SSE clients) are connected.
 */

import { EventEmitter } from 'node:events';
import { Worker } from 'node:worker_threads';
import { createCollectorRuntime } from './collector-runtime.mjs';

const WORKER_URL = new URL('./collector-worker.mjs', import.meta.url);

export class TelemetryHub extends EventEmitter {
  /**
   * @param {{ collectorOpts?: object, inline?: boolean, minCheckIntervalMs?: number, freshWaitMs?: number,
   *           safetyRefreshMs?: number, watchIntervalMs?: number, derivedCacheSize?: number }} [opts]
   */
  constructor(opts = {}) {
    super();
    this.setMaxListeners(0);
    this.collectorOpts = opts.collectorOpts || {};
    this.minCheckIntervalMs = opts.minCheckIntervalMs ?? 1500;
    this.freshWaitMs = opts.freshWaitMs ?? 300;
    this.safetyRefreshMs = opts.safetyRefreshMs ?? 60000;
    this.watchIntervalMs = opts.watchIntervalMs ?? 2000;
    this.derivedCacheSize = opts.derivedCacheSize ?? 96;
    this.inline = Boolean(opts.inline);

    this.snapshot = null;
    this.revision = '';
    this.lastCheckAt = 0;
    this.lastFullAt = 0;
    this.lastCollectMs = 0;
    this.lastError = '';
    this.inflight = null;
    this.derived = new Map();
    this.watchers = 0;
    this.watchTimer = null;
    this.closed = false;

    this.worker = null;
    this.pending = new Map();
    this.nextId = 1;
    this.runtime = null;
  }

  get mode() {
    return this.worker ? 'worker' : 'inline';
  }

  ensureBackend() {
    if (this.worker || this.runtime) return;
    if (!this.inline) {
      try {
        const worker = new Worker(WORKER_URL, { workerData: { collectorOpts: this.collectorOpts } });
        worker.unref();
        worker.on('message', (msg) => {
          const p = this.pending.get(msg.id);
          if (!p) return;
          this.pending.delete(msg.id);
          if (msg.ok) p.resolve(msg.result);
          else p.reject(new Error(msg.error));
        });
        const fail = (err) => {
          if (this.worker !== worker) return;
          this.worker = null;
          const e = err instanceof Error ? err : new Error(`collector worker exited (${err})`);
          for (const p of this.pending.values()) p.reject(e);
          this.pending.clear();
          if (!this.closed) this.runtime = createCollectorRuntime(this.collectorOpts);
        };
        worker.on('error', fail);
        worker.on('exit', (code) => fail(code));
        this.worker = worker;
        return;
      } catch {
        // Fall through to in-process runtime.
      }
    }
    this.runtime = createCollectorRuntime(this.collectorOpts);
  }

  call(msg) {
    if (this.closed) return Promise.reject(new Error('TelemetryHub closed'));
    this.ensureBackend();
    if (this.worker) {
      const id = this.nextId++;
      return new Promise((resolve, reject) => {
        this.pending.set(id, { resolve, reject });
        this.worker.postMessage({ ...msg, id });
      });
    }
    return new Promise((resolve) => setImmediate(resolve)).then(() => this.runtime.handle(msg));
  }

  /** Single-flight refresh. Forces a full re-collect when no snapshot exists or the safety interval elapsed. */
  refresh({ force = false } = {}) {
    if (this.inflight) return this.inflight;
    const now = Date.now();
    const needFull = force || !this.snapshot || now - this.lastFullAt >= this.safetyRefreshMs;
    this.inflight = this.call({ type: 'collect', force: needFull })
      .then((res) => {
        this.lastCheckAt = Date.now();
        this.lastError = '';
        if (res.snapshot) {
          this.snapshot = res.snapshot;
          this.lastFullAt = this.lastCheckAt;
          this.lastCollectMs = res.collectMs || 0;
        }
        if (res.revision && res.revision !== this.revision) {
          const previous = this.revision;
          this.revision = res.revision;
          this.derived.clear();
          if (previous) this.emit('revision', this.revisionInfo());
        }
        return this.snapshot;
      })
      .catch((err) => {
        this.lastCheckAt = Date.now();
        this.lastError = err instanceof Error ? err.message : String(err);
        if (!this.snapshot) throw err;
        return this.snapshot;
      })
      .finally(() => {
        this.inflight = null;
      });
    return this.inflight;
  }

  /** Snapshot for a request: awaits the first collection; afterwards revalidates with a bounded wait. */
  async getSnapshot() {
    if (!this.snapshot) return this.refresh();
    if (Date.now() - this.lastCheckAt >= this.minCheckIntervalMs) {
      const pending = this.refresh();
      if (this.freshWaitMs > 0) {
        let timer;
        await Promise.race([pending, new Promise((r) => { timer = setTimeout(r, this.freshWaitMs); })]);
        clearTimeout(timer);
      }
    }
    return this.snapshot;
  }

  revisionInfo() {
    const active = this.snapshot?.diagnostics?.activeRequests || [];
    return {
      revision: this.revision,
      collectedAt: Math.round(this.lastFullAt / 1000),
      checkedAt: Math.round(this.lastCheckAt / 1000),
      collectMs: this.lastCollectMs,
      activeRequests: active.length,
      mode: this.mode,
    };
  }

  /** Context channels computed off-thread with an mtime-aware cache. */
  async contextChannels(snapshot, sessionKey) {
    const sess = snapshot.sessionSummaries.find((s) => s.key === sessionKey || s.sessionId === sessionKey);
    if (!sess) return { available: false, totalContext: 0, compactionLimit: 256000, channels: [] };
    try {
      return await this.call({
        type: 'channels',
        transcriptPath: snapshot.transcriptPathByKey.get(sess.key) || '',
        contextUsed: sess.contextUsed,
        compactionLimit: sess.compactionLimit,
      });
    } catch {
      return { available: false, totalContext: 0, compactionLimit: sess.compactionLimit || 256000, channels: [] };
    }
  }

  /** LRU memo keyed by revision + caller key (callers include filters and time bucket in `key`). */
  async derive(key, build) {
    const fullKey = `${this.revision}|${key}`;
    const hit = this.derived.get(fullKey);
    if (hit) {
      this.derived.delete(fullKey);
      this.derived.set(fullKey, hit);
      return hit;
    }
    const value = await build();
    this.derived.set(fullKey, value);
    while (this.derived.size > this.derivedCacheSize) this.derived.delete(this.derived.keys().next().value);
    return value;
  }

  addWatcher() {
    this.watchers += 1;
    if (!this.watchTimer && !this.closed) {
      this.watchTimer = setInterval(() => {
        this.refresh().catch(() => {});
      }, this.watchIntervalMs);
      this.watchTimer.unref?.();
    }
    return () => {
      this.watchers = Math.max(0, this.watchers - 1);
      if (this.watchers === 0 && this.watchTimer) {
        clearInterval(this.watchTimer);
        this.watchTimer = null;
      }
    };
  }

  close() {
    this.closed = true;
    if (this.watchTimer) clearInterval(this.watchTimer);
    this.watchTimer = null;
    const w = this.worker;
    this.worker = null;
    for (const p of this.pending.values()) p.reject(new Error('TelemetryHub closed'));
    this.pending.clear();
    if (w) w.terminate().catch(() => {});
    this.removeAllListeners();
  }
}
