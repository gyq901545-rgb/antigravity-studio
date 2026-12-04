export class ApiError extends Error {
  status: number;
  isOffline: boolean;

  constructor(message: string, status: number, isOffline = false) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.isOffline = isOffline;
  }
}

export interface ApiClientConfig {
  apiBase: string;
  getHeaders?: () => Record<string, string>;
}

interface CacheEntry {
  etag: string;
  data: unknown;
}

export class ApiClient {
  private readonly base: string;
  private readonly getHeaders?: () => Record<string, string>;
  private readonly controllers = new Map<string, AbortController>();
  private readonly seqs = new Map<string, number>();
  private readonly etagCache = new Map<string, CacheEntry>();

  constructor(cfg: ApiClientConfig) {
    this.base = normalizeBase(cfg.apiBase);
    this.getHeaders = cfg.getHeaders;
  }

  url(path: string, params?: Record<string, string | number | undefined | null>): string {
    const clean = path.replace(/^\/+/, '');
    const sp = new URLSearchParams();
    if (params) {
      for (const [k, v] of Object.entries(params)) {
        if (v !== undefined && v !== null && v !== '') sp.set(k, String(v));
      }
    }
    const qs = sp.toString();
    return `${this.base}${clean}${qs ? `?${qs}` : ''}`;
  }

  buildHeaders(extra: Record<string, string> = {}): Record<string, string> {
    let base: Record<string, string> = {};
    if (typeof this.getHeaders === 'function') {
      try {
        base = { ...(this.getHeaders() || {}) };
      } catch {
        base = {};
      }
    }
    return { ...base, ...extra };
  }

  /**
   * Race-safe JSON fetch with per-channel AbortController, monotonic sequence guard, and ETag 304 cache.
   * Returns `null` when superseded by a newer request on the same channel or aborted.
   */
  async getJson<T>(
    channel: string,
    path: string,
    params?: Record<string, string | number | undefined | null>,
  ): Promise<{ data: T; notModified: boolean; revision: string } | null> {
    const prev = this.controllers.get(channel);
    if (prev) prev.abort();

    const controller = new AbortController();
    this.controllers.set(channel, controller);
    const seq = (this.seqs.get(channel) || 0) + 1;
    this.seqs.set(channel, seq);

    const reqUrl = this.url(path, params);
    const cached = this.etagCache.get(reqUrl);
    const headers = this.buildHeaders({
      Accept: 'application/json',
      ...(cached?.etag ? { 'If-None-Match': cached.etag } : {}),
    });

    let res: Response;
    try {
      res = await fetch(reqUrl, {
        method: 'GET',
        headers,
        credentials: 'same-origin',
        signal: controller.signal,
      });
    } catch (err) {
      if (controller.signal.aborted || this.seqs.get(channel) !== seq) return null;
      throw new ApiError(err instanceof Error ? err.message : '网络连接失败', 0, true);
    }

    if (controller.signal.aborted || this.seqs.get(channel) !== seq) return null;

    if (res.status === 304 && cached) {
      return {
        data: cached.data as T,
        notModified: true,
        revision: res.headers.get('x-xiaoguo-revision') || '',
      };
    }

    if (!res.ok) {
      let msg = `HTTP ${res.status}`;
      try {
        const j = await res.json();
        if (j && typeof j.error === 'string') msg = j.error;
      } catch {
        // ignore body parse failure
      }
      throw new ApiError(msg, res.status, false);
    }

    const data = (await res.json()) as T;
    if (controller.signal.aborted || this.seqs.get(channel) !== seq) return null;

    const etag = res.headers.get('etag') || '';
    if (etag) {
      if (this.etagCache.size > 64) {
        const first = this.etagCache.keys().next().value;
        if (first) this.etagCache.delete(first);
      }
      this.etagCache.set(reqUrl, { etag, data });
    }

    return {
      data,
      notModified: false,
      revision: res.headers.get('x-xiaoguo-revision') || '',
    };
  }

  abortChannel(channel: string): void {
    const c = this.controllers.get(channel);
    if (c) {
      c.abort();
      this.controllers.delete(channel);
    }
    this.seqs.set(channel, (this.seqs.get(channel) || 0) + 1);
  }

  abortAll(): void {
    for (const c of this.controllers.values()) c.abort();
    this.controllers.clear();
  }
}

export function normalizeBase(raw: string | undefined): string {
  if (!raw) return './';
  const trimmed = raw.trim();
  if (!trimmed) return './';
  return trimmed.endsWith('/') ? trimmed : `${trimmed}/`;
}
