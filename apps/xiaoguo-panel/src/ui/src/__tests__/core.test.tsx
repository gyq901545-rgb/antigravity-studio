import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiClient } from '../api/client';
import { downloadAuthenticatedExport } from '../api/download';
import { buildTooltipHtml } from '../charts/tooltip';
import { escapeHtml, safeReturnPath } from '../lib/escape';
import { fmtPct } from '../lib/format';
import { mountXiaoguoPanel, splitPropertyRules } from '../mount';

afterEach(() => {
  vi.restoreAllMocks();
  document.body.textContent = '';
});

describe('Security & formatting invariants', () => {
  it('neutralizes HTML and color injection in tooltip builder', () => {
    const html = buildTooltipHtml(
      '<img src=x onerror=alert(1)>',
      [{ label: '<b>Model</b>', value: 'x" onclick="evil()', color: 'red;background:url(javascript:1)' }],
      '<script>alert(2)</script>',
    );
    expect(html).not.toContain('<script>');
    expect(html).not.toContain('<img');
    expect(html).not.toContain('javascript:');
    expect(html).toContain('&lt;img src=x onerror=alert(1)&gt;');
    expect(html).toContain('background:#14b8a6');
  });

  it('blocks open redirects in ?return= parameter', () => {
    expect(safeReturnPath('//evil.com/phish')).toBeNull();
    expect(safeReturnPath('https://evil.com')).toBeNull();
    expect(safeReturnPath('javascript:alert(1)')).toBeNull();
    expect(safeReturnPath('/\\evil.com')).toBeNull();
    expect(safeReturnPath('/chat?sid=123#bottom')).toBe('/chat?sid=123#bottom');
    expect(escapeHtml('a&b<c>"\'')).toBe('a&amp;b&lt;c&gt;&quot;&#39;');
  });

  it('displays em-dash when percentage denominator is zero', () => {
    expect(fmtPct(0, false)).toBe('—');
    expect(fmtPct(87.4, true)).toBe('87.4%');
  });
});

describe('ApiClient race protection, ETag 304, and authenticated export', () => {
  it('aborts stale requests on the same channel so older slow responses never overwrite newer filters', async () => {
    let calls = 0;
    const resolvers: Array<(res: Response) => void> = [];
    const aborted: boolean[] = [];

    vi.stubGlobal(
      'fetch',
      vi.fn((_url: string, init?: RequestInit) => {
        const idx = calls++;
        aborted[idx] = false;
        init?.signal?.addEventListener('abort', () => {
          aborted[idx] = true;
        });
        return new Promise<Response>((resolve, reject) => {
          init?.signal?.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')));
          resolvers[idx] = resolve;
        });
      }),
    );

    const client = new ApiClient({ apiBase: '/xiaoguo/' });
    const p1 = client.getJson<{ slot: string }>('summary', 'api/v2/summary', { slot: 'slot-1' });
    const p2 = client.getJson<{ slot: string }>('summary', 'api/v2/summary', { slot: 'slot-2' });

    expect(aborted[0]).toBe(true);
    expect(aborted[1]).toBe(false);

    resolvers[1](new Response(JSON.stringify({ slot: 'slot-2' }), { status: 200, headers: { etag: '"e2"' } }));

    const [r1, r2] = await Promise.all([p1, p2]);
    expect(r1).toBeNull();
    expect(r2?.data.slot).toBe('slot-2');
  });

  it('returns cached payload transparently on HTTP 304 Not Modified', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ rev: 1 }), { status: 200, headers: { etag: '"abc"' } }))
      .mockResolvedValueOnce(new Response(null, { status: 304, headers: { etag: '"abc"' } }));
    vi.stubGlobal('fetch', fetchMock);

    const client = new ApiClient({ apiBase: './' });
    const first = await client.getJson<{ rev: number }>('s', 'api/v2/summary', { range: '7d' });
    const second = await client.getJson<{ rev: number }>('s', 'api/v2/summary', { range: '7d' });

    expect(first?.data.rev).toBe(1);
    expect(second?.notModified).toBe(true);
    expect(second?.data.rev).toBe(1);
    const secondHeaders = fetchMock.mock.calls[1][1]?.headers as Record<string, string>;
    expect(secondHeaders['If-None-Match']).toBe('"abc"');
  });

  it('forwards custom getHeaders() auth token during export downloads', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response('col1,col2\n1,2\n', {
        status: 200,
        headers: { 'content-disposition': 'attachment; filename="report.csv"' },
      }),
    );
    vi.stubGlobal('fetch', fetchMock);
    const createUrl = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:mock');
    vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});

    const client = new ApiClient({
      apiBase: '/xiaoguo/',
      getHeaders: () => ({ Authorization: 'Bearer secret-embed-token' }),
    });
    const filename = await downloadAuthenticatedExport(client, { format: 'csv' }, 'fallback.csv');
    expect(filename).toBe('report.csv');
    expect(createUrl).toHaveBeenCalledTimes(1);
    const callInit = fetchMock.mock.calls[0][1] as RequestInit;
    expect((callInit.headers as Record<string, string>).Authorization).toBe('Bearer secret-embed-token');
  });
});

describe('Unified Shadow DOM mountXiaoguoPanel contract', () => {
  it('mounts isolated concurrent instances with custom headers and tears down cleanly on destroy()', async () => {
    const seenAuth: string[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string, init?: RequestInit) => {
        const hdrs = (init?.headers || {}) as Record<string, string>;
        if (hdrs['X-Test-Inst']) seenAuth.push(hdrs['X-Test-Inst']);
        if (String(url).includes('api/stream')) {
          return Promise.resolve(new Response(null, { status: 404 }));
        }
        return Promise.resolve(
          new Response(
            JSON.stringify({
              generatedAt: 1796317000,
              revision: 'rev1',
              filters: { slot: 'all', source: 'all', rangeDays: 7, tzOffsetMin: 0 },
              kpis: {
                medianDecodeTps: 120,
                medianVisibleDecodeTps: 95,
                medianE2eTps: 85,
                p50TtftSec: 1.2,
                cacheHitPct: 88,
                totalCalls: 42,
                activeSessions: 5,
                inputUncached: 1000,
                cacheRead: 9000,
                outputTokens: 2000,
                thinkingTokens: 500,
                totalTokens: 12000,
                costUsd: 0.12,
                savedUsd: 0.48,
              },
              previousKpis: null,
              models: [],
              slots: [],
              heatmap: [],
              contextDecay: [],
              usageTrend: [],
              timeline: [],
              availableSlots: [],
              diagnostics: {
                available: false,
                cacheSummary: { totalObserved: 0, dropsCount: 0, byCause: {} },
                cacheDiagnostics: [],
                quotaSnapshots: [],
                activeRequests: [],
              },
              hotSessions: [],
              latestContextChannels: { available: false, totalContext: 0, compactionLimit: 256000, channels: [] },
              sessionsCount: 0,
              warnings: [],
              warningsCount: 0,
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }),
    );

    const hostA = document.createElement('div');
    const hostB = document.createElement('div');
    document.body.append(hostA, hostB);

    const hA = mountXiaoguoPanel(hostA, {
      apiBase: '/xiaoguo/',
      embed: true,
      getHeaders: () => ({ 'X-Test-Inst': 'A' }),
    });
    const hB = mountXiaoguoPanel(hostB, {
      apiBase: '/xiaoguo/',
      embed: true,
      getHeaders: () => ({ 'X-Test-Inst': 'B' }),
    });

    await new Promise((r) => setTimeout(r, 30));

    expect(hostA.shadowRoot?.querySelector('.xg-root')).not.toBeNull();
    expect(hostB.shadowRoot?.querySelector('.xg-root')).not.toBeNull();
    expect((hostA as unknown as { __xiaoguoMounted?: boolean }).__xiaoguoMounted).toBe(true);
    expect(seenAuth).toContain('A');
    expect(seenAuth).toContain('B');

    // Embed Cmd/Ctrl+K must NOT open from unrelated host window keydown, and MUST open inside ShadowRoot
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', ctrlKey: true, bubbles: true }));
    await new Promise((r) => setTimeout(r, 10));
    expect(hostA.shadowRoot?.querySelector('[aria-label="快速跳转命令面板"]')).toBeNull();
    hostA.shadowRoot?.querySelector('.xg-root')?.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', ctrlKey: true, bubbles: true }));
    await new Promise((r) => setTimeout(r, 15));
    expect(hostA.shadowRoot?.querySelector('[aria-label="快速跳转命令面板"]')).not.toBeNull();
    expect(hostB.shadowRoot?.querySelector('[aria-label="快速跳转命令面板"]')).toBeNull();

    hA.destroy();
    expect((hostA as unknown as { __xiaoguoMounted?: boolean }).__xiaoguoMounted).toBeUndefined();
    expect(hostB.shadowRoot?.querySelector('.xg-root')).not.toBeNull();
    hB.destroy();
  });

  it('splitPropertyRules cleanly extracts Tailwind v4 @property blocks without touching normal rules', () => {
    const sample = '@property --tw-shadow{syntax:"*";inherits:false;initial-value:0 0 #0000}.a{color:red}@property --tw-ring{syntax:"*";inherits:false}.b{display:flex}';
    const { propertyCss, shadowCss } = splitPropertyRules(sample);
    expect(propertyCss).toContain('@property --tw-shadow');
    expect(propertyCss).toContain('@property --tw-ring');
    expect(shadowCss).toBe('.a{color:red}.b{display:flex}');
  });
});
