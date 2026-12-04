import type { ApiClient } from './client';

export type ConnectionMode = 'connecting' | 'sse' | 'polling' | 'offline';

export interface StreamCallbacks {
  onMode: (mode: ConnectionMode) => void;
  onRevision: (revision: string) => void;
  onPollTick: () => void;
  isVisible: () => boolean;
}

/**
 * Fetch-based SSE subscription with automatic fallback to visibility-gated ETag polling.
 * Uses `fetch` instead of `EventSource` so custom auth headers from `getHeaders()` are forwarded cleanly.
 */
export class TelemetryStream {
  private readonly client: ApiClient;
  private readonly cb: StreamCallbacks;
  private stopped = false;
  private abortCtrl: AbortController | null = null;
  private pollTimer: ReturnType<typeof setInterval> | null = null;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private lastRevision = '';

  constructor(client: ApiClient, cb: StreamCallbacks) {
    this.client = client;
    this.cb = cb;
  }

  start(): void {
    this.stopped = false;
    this.cb.onMode('connecting');
    void this.connectSse();
  }

  stop(): void {
    this.stopped = true;
    this.abortCtrl?.abort();
    this.abortCtrl = null;
    this.stopPolling();
    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
  }

  private startPolling(): void {
    if (this.stopped || this.pollTimer) return;
    this.cb.onMode('polling');
    this.pollTimer = setInterval(() => {
      if (this.stopped || !this.cb.isVisible()) return;
      this.cb.onPollTick();
    }, 10_000);
  }

  private stopPolling(): void {
    if (this.pollTimer) {
      clearInterval(this.pollTimer);
      this.pollTimer = null;
    }
  }

  private scheduleReconnect(delayMs: number): void {
    if (this.stopped || this.reconnectTimer) return;
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      if (!this.stopped) void this.connectSse();
    }, delayMs);
  }

  private async connectSse(): Promise<void> {
    if (this.stopped) return;
    if (typeof ReadableStream === 'undefined') {
      this.startPolling();
      return;
    }

    this.abortCtrl?.abort();
    const ctrl = new AbortController();
    this.abortCtrl = ctrl;

    let gotHello = false;
    const helloTimer = setTimeout(() => {
      if (!gotHello && !this.stopped) {
        ctrl.abort();
        this.startPolling();
        this.scheduleReconnect(30_000);
      }
    }, 3500);

    try {
      const res = await fetch(this.client.url('api/stream'), {
        method: 'GET',
        headers: this.client.buildHeaders({ Accept: 'text/event-stream' }),
        credentials: 'same-origin',
        signal: ctrl.signal,
      });

      if (!res.ok || !res.body) {
        clearTimeout(helloTimer);
        if (res.status === 401) {
          this.cb.onMode('offline');
          return;
        }
        this.startPolling();
        this.scheduleReconnect(20_000);
        return;
      }

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buf = '';

      while (!this.stopped) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });

        let sep: number;
        while ((sep = buf.indexOf('\n\n')) !== -1) {
          const frame = buf.slice(0, sep);
          buf = buf.slice(sep + 2);
          this.handleFrame(frame, () => {
            if (!gotHello) {
              gotHello = true;
              clearTimeout(helloTimer);
              this.stopPolling();
              this.cb.onMode('sse');
            }
          });
        }
      }
    } catch {
      // Aborted or network disconnect: fall back to polling cleanly
    } finally {
      clearTimeout(helloTimer);
    }

    if (!this.stopped) {
      this.startPolling();
      this.scheduleReconnect(15_000);
    }
  }

  private handleFrame(frame: string, onHello: () => void): void {
    let event = 'message';
    const dataLines: string[] = [];
    for (const line of frame.split('\n')) {
      if (!line || line.startsWith(':')) continue;
      if (line.startsWith('event:')) event = line.slice(6).trim();
      else if (line.startsWith('data:')) dataLines.push(line.slice(5).trim());
    }
    if (!dataLines.length) return;
    let payload: { revision?: string } | null = null;
    try {
      payload = JSON.parse(dataLines.join('\n'));
    } catch {
      return;
    }
    if (event === 'hello') {
      onHello();
      if (payload?.revision && this.lastRevision && payload.revision !== this.lastRevision) {
        this.lastRevision = payload.revision;
        this.cb.onRevision(payload.revision);
      } else if (payload?.revision) {
        this.lastRevision = payload.revision;
      }
      return;
    }
    if (event === 'revision' && payload?.revision) {
      if (payload.revision !== this.lastRevision) {
        this.lastRevision = payload.revision;
        this.cb.onRevision(payload.revision);
      }
    }
  }
}
