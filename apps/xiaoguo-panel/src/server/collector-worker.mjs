/** Background collector thread: synchronous SQLite/JSONL parsing never blocks the HTTP event loop. */

import '../core/quiet-sqlite-warning.mjs';
import { parentPort, workerData } from 'node:worker_threads';
import { createCollectorRuntime } from './collector-runtime.mjs';

const runtime = createCollectorRuntime(workerData?.collectorOpts || {});

parentPort.on('message', (msg) => {
  try {
    parentPort.postMessage({ id: msg.id, ok: true, result: runtime.handle(msg) });
  } catch (err) {
    parentPort.postMessage({ id: msg.id, ok: false, error: err instanceof Error ? err.message : String(err) });
  }
});
