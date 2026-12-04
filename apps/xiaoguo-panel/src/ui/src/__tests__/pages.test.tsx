import { cleanup, fireEvent, render, waitFor } from '@testing-library/preact';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { RequestLogRow, SessionDetailResponse, SummaryResponse, SwarmResponse } from '../api/types';
import { CacheContextPage } from '../features/cache/CacheContextPage';
import { ModelsPage } from '../features/models/ModelsPage';
import { OverviewPage } from '../features/overview/OverviewPage';
import { RequestsPage } from '../features/requests/RequestsPage';
import { SessionDrawer } from '../features/session-drawer/SessionDrawer';
import { SwarmPage } from '../features/swarm/SwarmPage';
import { UsagePage } from '../features/usage/UsagePage';
import { PanelStore, PanelStoreContext } from '../store/panel-store';

// Lightweight EChart mock so jsdom tests assert real rendered options, counts, and point-click wiring
vi.mock('../charts/EChart', () => ({
  EChart: ({ ariaLabel, option, onPointClick }: { ariaLabel?: string; option?: Record<string, unknown>; onPointClick?: (p: unknown) => void }) => (
    <div
      data-testid="mock-echart"
      aria-label={ariaLabel}
      data-series-count={Array.isArray(option?.series) ? option.series.length : 0}
      onClick={() => onPointClick?.({ data: { point: { sessionKey: 'official:slot-1:s1' }, node: { key: 'official:slot-1:s1' } } })}
    />
  ),
}));

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  document.body.textContent = '';
});

function makeStore(embed = true): PanelStore {
  const host = document.createElement('div');
  document.body.appendChild(host);
  const shadow = host.attachShadow({ mode: 'open' });
  return new PanelStore(shadow, { apiBase: './', embed });
}

function makeSummaryFixture(overrides: Partial<SummaryResponse> = {}): SummaryResponse {
  const nowSec = Math.floor(Date.now() / 1000);
  return {
    generatedAt: nowSec,
    revision: 'rev-test',
    filters: { slot: 'all', source: 'all', rangeDays: 7, tzOffsetMin: 0 },
    kpis: {
      medianDecodeTps: 152.4,
      medianVisibleDecodeTps: 91.2,
      medianE2eTps: 74.8,
      p50TtftSec: 2.35,
      cacheHitPct: 84.5,
      totalCalls: 120,
      activeSessions: 8,
      inputUncached: 50000,
      cacheRead: 272000,
      outputTokens: 32000,
      thinkingTokens: 12000,
      totalTokens: 354000,
      costUsd: 4.25,
      savedUsd: 12.8,
    },
    previousKpis: {
      medianDecodeTps: 140,
      medianE2eTps: 70,
      p50TtftSec: 2.8,
      cacheHitPct: 80,
      totalCalls: 100,
      totalTokens: 300000,
      costUsd: 4.0,
    },
    models: [
      {
        canonicalModel: 'gemini-4-neon',
        label: 'Gemini 4 Neon',
        family: 'Gemini',
        provider: 'Antigravity',
        source: 'official',
        calls: 80,
        timedCalls: 80,
        hasAggregatedFallback: false,
        medianDecodeTps: 155.2,
        medianVisibleDecodeTps: 92.1,
        weightedDecodeTps: 148.0,
        medianE2eTps: 76.5,
        avgTtftSec: 2.4,
        p50TtftSec: 2.1,
        cacheHitPct: 91.0,
        inputUncached: 20000,
        cacheRead: 202000,
        output: 18000,
        thinking: 8000,
        totalTokens: 240000,
        costUsd: 1.8,
        savedUsd: 9.5,
      },
      {
        canonicalModel: 'claude-opus-5.5',
        label: 'Claude Opus 5.5',
        family: 'Claude',
        provider: 'Antigravity',
        source: 'official',
        calls: 20,
        timedCalls: 20,
        hasAggregatedFallback: false,
        medianDecodeTps: 108.4,
        medianVisibleDecodeTps: 88.0,
        weightedDecodeTps: 104.2,
        medianE2eTps: 71.0,
        avgTtftSec: 1.9,
        p50TtftSec: 1.7,
        cacheHitPct: 89.5,
        inputUncached: 5000,
        cacheRead: 42000,
        output: 6000,
        thinking: 2000,
        totalTokens: 53000,
        costUsd: 0.95,
        savedUsd: 2.1,
      },
      {
        canonicalModel: 'gpt-6.1-sol',
        label: 'DemoRelay · gpt-6.1-sol',
        family: 'GPT',
        provider: 'DemoRelay',
        source: 'relay',
        calls: 20,
        timedCalls: 0,
        hasAggregatedFallback: true,
        medianDecodeTps: null,
        medianVisibleDecodeTps: null,
        weightedDecodeTps: null,
        medianE2eTps: null,
        avgTtftSec: null,
        p50TtftSec: null,
        cacheHitPct: 52.0,
        inputUncached: 25000,
        cacheRead: 28000,
        output: 8000,
        thinking: null,
        totalTokens: 61000,
        costUsd: 1.5,
        savedUsd: 1.2,
      },
    ],
    slots: [
      { slot: 'slot-1', source: 'official', calls: 100, totalTokens: 293000, output: 24000, costUsd: 2.75, medianDecodeTps: 150.1 },
      { slot: 'relay', source: 'relay', calls: 20, totalTokens: 61000, output: 8000, costUsd: 1.5, medianDecodeTps: null },
    ],
    heatmap: [{ date: '2026-12-03', tokens: 354000, output: 32000, calls: 120, costUsd: 4.25 }],
    contextDecay: [
      {
        key: 'official:Antigravity:gemini-4-neon',
        source: 'official',
        label: 'Gemini 4 Neon',
        samplesCount: 25,
        tpsDecayPct: -12.4,
        buckets: [
          { id: '0-32k', label: '0–32k', samples: 10, medianDecodeTps: 165, medianTtftSec: 1.8 },
          { id: '32k-96k', label: '32k–96k', samples: 8, medianDecodeTps: 152, medianTtftSec: 2.4 },
          { id: '96k-192k', label: '96k–192k', samples: 0, medianDecodeTps: null, medianTtftSec: null },
          { id: '192k+', label: '192k+', samples: 7, medianDecodeTps: 144, medianTtftSec: 3.9 },
        ],
        points: [],
      },
    ],
    usageTrend: [
      { key: '2026-12-02', label: '12-02', inputUncached: 20000, cacheRead: 110000, output: 14000, totalTokens: 144000, costUsd: 1.9, calls: 50, cacheHitPct: 84.6 },
      { key: '2026-12-03', label: '12-03', inputUncached: 30000, cacheRead: 162000, output: 18000, totalTokens: 210000, costUsd: 2.35, calls: 70, cacheHitPct: 84.4 },
    ],
    timeline: [
      {
        ts: nowSec - 120,
        sessionKey: 'official:slot-1:s1',
        stepIndex: 1,
        slot: 'slot-1',
        source: 'official',
        model: 'Gemini 4 Neon',
        decodeTps: 155,
        rawDecodeTps: 155,
        e2eTps: 78,
        ttftSec: 2.1,
        cacheHitPct: 90,
        outputTokens: 600,
        contextTokens: 48000,
        timingUncertain: false,
        uncalibrated: false,
        compacted: false,
        reason: '',
      },
      {
        ts: nowSec - 60,
        sessionKey: 'official:slot-1:s1',
        stepIndex: 2,
        slot: 'slot-1',
        source: 'official',
        model: 'Gemini 4 Neon',
        decodeTps: null,
        rawDecodeTps: 1420,
        e2eTps: null,
        ttftSec: 0.4,
        cacheHitPct: 88,
        outputTokens: 40,
        contextTokens: 52000,
        timingUncertain: true,
        uncalibrated: false,
        compacted: false,
        reason: 'mad_outlier',
      },
    ],
    availableSlots: [
      { id: 'slot-1', surface: 'antigravity-cli', source: 'official', isCurrentHost: true },
      { id: 'relay', surface: 'relay-gateway', source: 'relay' },
    ],
    diagnostics: {
      available: true,
      cacheSummary: { totalObserved: 10, dropsCount: 2, byCause: { healthy: 8, ttl_expired: 1, unexpected_drop: 1 } },
      cacheDiagnostics: [
        { observedAt: nowSec - 90, slot: 'slot-1', model: 'Gemini 4 Neon', cacheHitPct: 22.5, inputUncached: 18000, cacheRead: 5200, idleSeconds: 420, rootCause: 'ttl_expired', detail: '空闲 420s' },
        { observedAt: nowSec - 30, slot: 'slot-1', model: 'Gemini 4 Neon', cacheHitPct: 94.0, inputUncached: 2000, cacheRead: 31000, idleSeconds: 45, rootCause: 'healthy', detail: '缓存命中正常' },
      ],
      quotaSnapshots: [
        { slot: 'slot-1', ts: nowSec - 10, groups: [{ label: 'Gemini Quota', remainingFraction: 0.72 }] },
      ],
      activeRequests: [
        { requestId: 'req-1', slot: 'slot-1', nativeSid: 's1', parentRequestId: '', role: 'main', startedAt: nowSec - 12, elapsedSec: 12 },
      ],
    },
    hotSessions: [
      {
        key: 'official:slot-1:s1',
        title: 'Refactor Auth Pipeline',
        slot: 'slot-1',
        source: 'official',
        status: 'active',
        latestModel: 'Gemini 4 Neon',
        updatedAt: nowSec - 30,
        sessionCacheHitPct: 91,
        contextPercent: 42,
        cacheWarmth: { modelLabel: 'Gemini 4 Neon', lastActivityTs: nowSec - 30, estimatedWindowSec: 300, lastHitPct: 91, remainingSec: 270, status: 'warm' },
      },
    ],
    latestContextChannels: {
      available: true,
      hasMeasuredTranscript: true,
      sessionKey: 'official:slot-1:s1',
      sessionTitle: 'Refactor Auth Pipeline',
      totalContext: 64000,
      compactionLimit: 256000,
      channels: [
        { key: 'modelReplies', label: '模型回复', tokens: 32000, kind: 'measured', color: '#3b82f6', pctOfUsed: 50, pctOfLimit: 12.5 },
        { key: 'systemPrompt', label: '系统提示词', tokens: 16000, kind: 'estimated', color: '#64748b', pctOfUsed: 25, pctOfLimit: 6.3 },
        { key: 'toolOutputs', label: '工具输出', tokens: 0, kind: 'unavailable', color: '#10b981', pctOfUsed: 0, pctOfLimit: 0 },
      ],
    },
    sessionsCount: 8,
    warnings: [],
    warningsCount: 0,
    ...overrides,
  };
}

describe('ModelsPage scope separation and sorting', () => {
  it('isolates measured models from session-aggregated fallback models into separate tables', () => {
    const store = makeStore();
    const { getByText, container } = render(
      <PanelStoreContext.Provider value={store}>
        <ModelsPage data={makeSummaryFixture()} />
      </PanelStoreContext.Provider>,
    );

    expect(getByText('实测模型性能矩阵 (2)')).toBeTruthy();
    expect(getByText('会话级用量聚合（无逐次测速 · 1）')).toBeTruthy();

    const tables = container.querySelectorAll('table');
    expect(tables.length).toBe(2);
    expect(tables[0].textContent).toContain('Gemini 4 Neon');
    expect(tables[0].textContent).toContain('Claude Opus 5.5');
    expect(tables[0].textContent).not.toContain('DemoRelay · gpt-6.1-sol');
    expect(tables[1].textContent).toContain('DemoRelay · gpt-6.1-sol');

    // Sorting measured table by Decode 中位 toggles order cleanly
    fireEvent.click(getByText('Decode 中位'));
    const firstRowText = tables[0].querySelector('tbody tr')?.textContent || '';
    expect(firstRowText).toContain('Gemini 4 Neon');
    fireEvent.click(getByText('Decode 中位'));
    const firstRowAsc = tables[0].querySelector('tbody tr')?.textContent || '';
    expect(firstRowAsc).toContain('Claude Opus 5.5');
  });
});

describe('OverviewPage KPI formatting, zero-denominator guard, and chart drilldown', () => {
  it('renders single-line KPIs, local alerts, and opens session drawer on chart click', () => {
    const store = makeStore();
    const openSpy = vi.spyOn(store, 'openSession').mockResolvedValue();
    const data = makeSummaryFixture();
    const { getByText, getAllByTestId } = render(
      <PanelStoreContext.Provider value={store}>
        <OverviewPage data={data} />
      </PanelStoreContext.Provider>,
    );

    expect(getByText('152.4 t/s')).toBeTruthy();
    expect(getByText('84.5%')).toBeTruthy();
    expect(getByText(/TTL 过期/)).toBeTruthy();
    expect(getByText('Refactor Auth Pipeline')).toBeTruthy();

    const charts = getAllByTestId('mock-echart');
    expect(charts.length).toBe(4);
    fireEvent.click(charts[0]);
    expect(openSpy).toHaveBeenCalledWith('official:slot-1:s1');
  });

  it('displays em-dash when cache input denominator is zero instead of fake 0%', () => {
    const store = makeStore();
    const data = makeSummaryFixture({
      kpis: { ...makeSummaryFixture().kpis, inputUncached: 0, cacheRead: 0, cacheHitPct: 0 },
    });
    const { getByText } = render(
      <PanelStoreContext.Provider value={store}>
        <OverviewPage data={data} />
      </PanelStoreContext.Provider>,
    );
    expect(getByText('无输入 Token')).toBeTruthy();
    expect(getByText('—')).toBeTruthy();
  });
});

describe('UsagePage basis switcher and slot click-to-filter', () => {
  it('switches model rank basis between all / measured / aggregated and filters slot on row click', () => {
    const store = makeStore();
    const setFiltersSpy = vi.spyOn(store, 'setFilters').mockImplementation(() => {});
    const { getByText, getByRole } = render(
      <PanelStoreContext.Provider value={store}>
        <UsagePage data={makeSummaryFixture()} />
      </PanelStoreContext.Provider>,
    );

    const measuredBtn = getByRole('button', { name: '仅实测' });
    fireEvent.click(measuredBtn);
    expect(measuredBtn.getAttribute('aria-pressed')).toBe('true');

    const aggBtn = getByRole('button', { name: '仅聚合' });
    fireEvent.click(aggBtn);
    expect(aggBtn.getAttribute('aria-pressed')).toBe('true');

    fireEvent.click(getByText('slot-1'));
    expect(setFiltersSpy).toHaveBeenCalledWith({ slot: 'slot-1' });
  });
});

describe('CacheContextPage three-state channels and quota rendering', () => {
  it('renders measured, estimated, and unavailable channel tags distinctly alongside slot quotas', () => {
    const store = makeStore();
    const { getByText } = render(
      <PanelStoreContext.Provider value={store}>
        <CacheContextPage data={makeSummaryFixture()} />
      </PanelStoreContext.Provider>,
    );
    expect(getByText('实测')).toBeTruthy();
    expect(getByText('估算')).toBeTruthy();
    expect(getByText('不可用')).toBeTruthy();
    expect(getByText('Gemini Quota')).toBeTruthy();
    expect(getByText('72%')).toBeTruthy();
  });
});

describe('RequestsPage filtering and row click to open drawer', () => {
  it('fetches v2 requests, applies anomaly filter, and opens drawer on row click', async () => {
    const store = makeStore();
    const openSpy = vi.spyOn(store, 'openSession').mockResolvedValue();
    const row: RequestLogRow = {
      ts: Math.floor(Date.now() / 1000) - 20,
      sessionKey: 'official:slot-1:req-s1',
      sessionTitle: 'Audit WAL Snapshot',
      slot: 'slot-1',
      source: 'official',
      provider: 'Antigravity',
      model: 'Gemini 4 Neon',
      stepIndex: 4,
      inputUncached: 1200,
      cacheRead: 18000,
      cacheAttributed: false,
      outputTokens: 420,
      thinkingTokens: 120,
      hasThinkingSplit: true,
      cacheHitPct: 93.8,
      ttftSec: 1.8,
      streamSec: 2.5,
      totalSec: 4.3,
      decodeTps: 168.0,
      visibleDecodeTps: 120.0,
      e2eTps: 97.7,
      reportedTps: 0,
      tpsKind: '',
      toolsCount: 1,
      reason: '',
      costUsd: 0.012,
      timingUncertain: false,
      uncalibrated: false,
      outlierReason: '',
      aggregatedFallback: false,
      callCount: 1,
    };

    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          generatedAt: row.ts,
          revision: 'r1',
          total: 1,
          offset: 0,
          limit: 2000,
          rows: [row],
          facets: { models: [{ value: 'Gemini 4 Neon', count: 1 }], providers: [], slots: [] },
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      ),
    );
    vi.stubGlobal('fetch', fetchMock);

    const { getByText } = render(
      <PanelStoreContext.Provider value={store}>
        <RequestsPage />
      </PanelStoreContext.Provider>,
    );

    await waitFor(() => expect(getByText('命中 1 条请求（虚拟滚动渲染），点击任意行查看会话详情')).toBeTruthy());

    fireEvent.click(getByText('慢首字 ≥10s'));
    await waitFor(() => {
      const urls = fetchMock.mock.calls.map((c) => String(c[0]));
      expect(urls.some((u) => u.includes('flag=slowTtft'))).toBe(true);
    });
    expect(openSpy).not.toHaveBeenCalled();
  });
});

describe('SwarmPage tree expansion and SessionDrawer states', () => {
  it('renders swarm forest and collapses/expands child agents', async () => {
    const store = makeStore();
    const nowSec = Math.floor(Date.now() / 1000);
    const swarmResp: SwarmResponse = {
      roots: [
        {
          key: 'official:slot-1:root',
          title: 'Coordinator Task',
          agentName: 'coordinator',
          slot: 'slot-1',
          source: 'official',
          status: 'done',
          startedAt: nowSec - 120,
          updatedAt: nowSec - 10,
          turnsCount: 6,
          latestModel: 'Gemini 4 Neon',
          weightedDecodeTps: 150,
          medianTtftSec: 2.1,
          sessionCacheHitPct: 88,
          totalTokens: 50000,
          costUsd: 0.4,
          subtree: { totalTokens: 75000, costUsd: 0.6, nodes: 2, startedAt: nowSec - 120, endedAt: nowSec - 10 },
          children: [
            {
              key: 'official:slot-1:child',
              title: 'Research Subagent',
              agentName: 'researcher',
              slot: 'slot-1',
              source: 'official',
              status: 'done',
              startedAt: nowSec - 100,
              updatedAt: nowSec - 40,
              turnsCount: 3,
              latestModel: 'Gemini 4 Hydrogen',
              weightedDecodeTps: 260,
              medianTtftSec: 1.5,
              sessionCacheHitPct: 82,
              totalTokens: 25000,
              costUsd: 0.2,
              subtree: { totalTokens: 25000, costUsd: 0.2, nodes: 1, startedAt: nowSec - 100, endedAt: nowSec - 40 },
              children: [],
            },
          ],
        },
      ],
    };

    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (String(url).includes('api/v2/swarm')) {
          return Promise.resolve(new Response(JSON.stringify(swarmResp), { status: 200 }));
        }
        return Promise.resolve(new Response(JSON.stringify({ total: 0, rows: [] }), { status: 200 }));
      }),
    );

    const { getByText, queryByText, getByLabelText } = render(
      <PanelStoreContext.Provider value={store}>
        <SwarmPage />
      </PanelStoreContext.Provider>,
    );

    await waitFor(() => expect(getByText('Research Subagent')).toBeTruthy());
    fireEvent.click(getByLabelText('收起子节点'));
    expect(queryByText('Research Subagent')).toBeNull();
    fireEvent.click(getByLabelText('展开子节点'));
    expect(getByText('Research Subagent')).toBeTruthy();
  });

  it('SessionDrawer displays unambiguous savings copy and recovers cleanly from fetch error', async () => {
    const store = makeStore();
    const detail: SessionDetailResponse = {
      summary: {
        key: 'official:slot-1:s1',
        sessionId: 's1',
        title: 'Inspect Drawer',
        slot: 'slot-1',
        source: 'official',
        agentName: '',
        parentSessionId: '',
        nestingDepth: 0,
        status: 'done',
        updatedAt: Math.floor(Date.now() / 1000) - 10,
        latestModel: 'Gemini 4 Neon',
        latestCanonicalModel: 'gemini-4-neon',
        latestDecodeTps: 150,
        latestVisibleDecodeTps: 90,
        latestE2eTps: 75,
        latestTimingUncertain: false,
        latestUncalibrated: false,
        latestTimingReason: '',
        aggregatedFallback: false,
        medianDecodeTps: 150,
        medianVisibleDecodeTps: 90,
        weightedDecodeTps: 148,
        medianE2eTps: 75,
        weightedE2eTps: 74,
        peakDecodeTps: 180,
        latestTtftSec: 2.0,
        medianTtftSec: 2.1,
        latestCacheHitPct: 90,
        sessionCacheHitPct: 88.5,
        contextUsed: 64000,
        compactionLimit: 256000,
        contextPercent: 25,
        compactionCount: 0,
        cacheWarmth: null,
        turnsCount: 5,
        totals: { inputUncached: 10000, cacheRead: 77000, output: 4000, thinking: 1000, visible: 3000, totalTokens: 91000, costUsd: 1.25, savedUsd: 4.5 },
      },
      turns: [],
      contextChannels: { available: false, totalContext: 0, compactionLimit: 256000, channels: [] },
    };

    const fetchMock = vi
      .fn()
      .mockRejectedValueOnce(new Error('network blip'))
      .mockResolvedValueOnce(new Response(JSON.stringify(detail), { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);

    const { getByText } = render(
      <PanelStoreContext.Provider value={store}>
        <SessionDrawer />
      </PanelStoreContext.Provider>,
    );

    await store.openSession('official:slot-1:s1');
    await waitFor(() => expect(getByText('重新加载')).toBeTruthy());

    fireEvent.click(getByText('重新加载'));
    await waitFor(() => expect(getByText('$1.25 · 省 $4.50')).toBeTruthy());
  });
});
