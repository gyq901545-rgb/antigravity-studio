import { useMemo, useState } from 'preact/hooks';
import { AlertTriangle, Clock, Flame, Radio } from 'lucide-preact';
import type { EChartsCoreOption } from '../../charts/echarts-core';
import { EChart } from '../../charts/EChart';
import { getChartTheme, SERIES_PALETTE } from '../../charts/themes';
import { buildTooltipHtml } from '../../charts/tooltip';
import {
  EmptyState,
  SectionHeader,
  SegmentedControl,
  Sparkline,
  StatusTag,
} from '../../components/Primitives';
import { fmtCompact, fmtDelta, fmtInt, fmtPct, fmtSec, fmtTps, fmtUsd } from '../../lib/format';
import { computeLiveWarmth, fmtCountdown, fmtLocalTime } from '../../lib/time';
import { usePanelStore } from '../../store/panel-store';
import type { SummaryResponse, TimelinePoint } from '../../api/types';

type SplitMode = 'all' | 'model' | 'slot';

const ALERT_CAUSE_LABELS: Record<string, string> = {
  cold_start: '会话冷启动',
  acp_restarted: 'ACP 进程重启',
  model_or_slot_changed: '模型/槽位切换',
  prefix_changed: '前缀哈希变更',
  skills_changed: 'Skills 变更',
  agents_changed: '规则文件变更',
  skills_and_agents_changed: 'Skills/规则变更',
  ttl_expired: 'TTL 过期',
  unexpected_drop: '异常掉缓存',
};

function RightNowStrip({ data }: { data: SummaryResponse }) {
  const store = usePanelStore();
  const nowMs = store.clockMs.value;
  const active = data.diagnostics.activeRequests || [];
  const hot = data.hotSessions || [];
  const alerts = (data.diagnostics.cacheDiagnostics || []).filter((d) => d.rootCause !== 'healthy').slice(0, 4);
  const uncertainCount = data.timeline.filter((p) => p.timingUncertain || p.uncalibrated).length;

  if (!active.length && !hot.length && !alerts.length && !uncertainCount) return null;

  return (
    <section
      class="xg-surface"
      aria-label="此刻状态"
      style={{
        padding: '12px var(--xg-pad-card)',
        display: 'grid',
        gap: '12px',
        gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))',
      }}
    >
      {/* Active running requests */}
      <div class="min-w-0">
        <div class="flex items-center gap-1.5 mb-2" style={{ fontSize: 'var(--xg-text-meta)', fontWeight: 600, color: 'var(--xg-fg)' }}>
          <Radio size={14} style={{ color: active.length ? 'var(--xg-good)' : 'var(--xg-fg-muted)' }} />
          <span>进行中请求 ({active.length})</span>
        </div>
        {active.length === 0 ? (
          <div style={{ fontSize: 'var(--xg-text-meta)', color: 'var(--xg-fg-muted)' }}>当前无运行中请求</div>
        ) : (
          <div class="flex flex-col gap-1.5">
            {active.slice(0, 4).map((req) => {
              const elapsed = req.startedAt > 0 ? Math.max(0, (nowMs / 1000) - req.startedAt) : req.elapsedSec;
              return (
                <div key={req.requestId} class="flex items-center justify-between gap-2 xg-num" style={{ fontSize: 'var(--xg-text-meta)' }}>
                  <span class="truncate" style={{ color: 'var(--xg-fg-secondary)' }}>
                    <strong style={{ color: 'var(--xg-official)', fontWeight: 600 }}>{req.slot}</strong> · {req.role}
                  </span>
                  <StatusTag tone="good">{fmtSec(elapsed)}</StatusTag>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Hot sessions cache warmth countdown */}
      <div class="min-w-0" style={{ borderLeft: '1px solid var(--xg-divider)', paddingLeft: '12px' }}>
        <div class="flex items-center gap-1.5 mb-2" style={{ fontSize: 'var(--xg-text-meta)', fontWeight: 600, color: 'var(--xg-fg)' }}>
          <Flame size={14} style={{ color: 'var(--xg-warn)' }} />
          <span>热会话缓存保鲜</span>
        </div>
        {hot.length === 0 ? (
          <div style={{ fontSize: 'var(--xg-text-meta)', color: 'var(--xg-fg-muted)' }}>暂无处于缓存保鲜窗的会话</div>
        ) : (
          <div class="flex flex-col gap-1.5">
            {hot.slice(0, 3).map((s) => {
              const live = computeLiveWarmth(s.cacheWarmth, nowMs);
              const tone = live.status === 'warm' ? 'good' : live.status === 'expiring' ? 'warn' : 'neutral';
              return (
                <button
                  key={s.key}
                  type="button"
                  onClick={() => void store.openSession(s.key)}
                  class="flex items-center justify-between gap-2 xg-num text-left"
                  style={{
                    border: 0,
                    background: 'transparent',
                    padding: '2px 0',
                    cursor: 'pointer',
                    color: 'var(--xg-fg)',
                    fontSize: 'var(--xg-text-meta)',
                    fontFamily: 'inherit',
                  }}
                >
                  <span class="truncate" title={s.title}>
                    {s.title}
                  </span>
                  <span class="flex items-center gap-1.5 shrink-0">
                    <Clock size={12} style={{ color: 'var(--xg-fg-muted)' }} />
                    <StatusTag tone={tone}>{fmtCountdown(live.remainingSec)}</StatusTag>
                  </span>
                </button>
              );
            })}
          </div>
        )}
      </div>

      {/* Live alerts stream */}
      <div class="min-w-0" style={{ borderLeft: '1px solid var(--xg-divider)', paddingLeft: '12px' }}>
        <div class="flex items-center justify-between gap-2 mb-2">
          <div class="flex items-center gap-1.5" style={{ fontSize: 'var(--xg-text-meta)', fontWeight: 600, color: 'var(--xg-fg)' }}>
            <AlertTriangle size={14} style={{ color: alerts.length || uncertainCount ? 'var(--xg-warn)' : 'var(--xg-fg-muted)' }} />
            <span>异常与告警</span>
          </div>
          {(alerts.length > 0 || uncertainCount > 0) && (
            <button
              type="button"
              class="xg-btn xg-btn-ghost"
              style={{ height: '24px', padding: '0 6px' }}
              onClick={() => store.setRoute(alerts.length ? 'cache' : 'requests')}
            >
              查看诊断
            </button>
          )}
        </div>
        {alerts.length === 0 && uncertainCount === 0 ? (
          <div style={{ fontSize: 'var(--xg-text-meta)', color: 'var(--xg-fg-muted)' }}>当前窗口未检出显著异常</div>
        ) : (
          <div class="flex flex-col gap-1.5 xg-num" style={{ fontSize: 'var(--xg-text-meta)' }}>
            {alerts.slice(0, 2).map((a, i) => (
              <div key={i} class="flex items-center justify-between gap-2">
                <span class="truncate" style={{ color: 'var(--xg-fg-secondary)' }} title={a.detail}>
                  {a.slot} · {ALERT_CAUSE_LABELS[a.rootCause] || a.rootCause}
                </span>
                <StatusTag tone="danger">{fmtPct(a.cacheHitPct, a.inputUncached + a.cacheRead > 0)}</StatusTag>
              </div>
            ))}
            {uncertainCount > 0 && (
              <div class="flex items-center justify-between gap-2">
                <span style={{ color: 'var(--xg-fg-secondary)' }}>计时异常/未校准步（已从折线隔离）</span>
                <StatusTag tone="warn">{uncertainCount} 步</StatusTag>
              </div>
            )}
          </div>
        )}
      </div>
    </section>
  );
}

function buildLinkedChartOption(
  points: TimelinePoint[],
  metric: 'decodeTps' | 'e2eTps' | 'ttftSec' | 'cacheHitPct',
  unit: string,
  title: string,
  split: SplitMode,
  themeName: 'dark' | 'light',
  baseColor: string,
): EChartsCoreOption {
  const th = getChartTheme(themeName);
  const categories = points.map((p) => fmtLocalTime(p.ts, false));

  const groupKeys =
    split === 'all'
      ? ['__all__']
      : Array.from(
          points.reduce((m, p) => {
            const k = split === 'model' ? p.model : p.slot;
            m.set(k, (m.get(k) || 0) + 1);
            return m;
          }, new Map<string, number>()),
        )
          .sort((a, b) => b[1] - a[1])
          .slice(0, 6)
          .map(([k]) => k);

  const series: EChartsCoreOption[] = groupKeys.map((gk, idx) => {
    const color = split === 'all' ? baseColor : SERIES_PALETTE[idx % SERIES_PALETTE.length];
    const data = points.map((p) => {
      const matches = split === 'all' || (split === 'model' ? p.model === gk : p.slot === gk);
      if (!matches) return null;
      const val = p[metric];
      return { value: val, point: p };
    });
    return {
      name: gk === '__all__' ? title : gk,
      type: 'line',
      smooth: 0.22,
      connectNulls: false,
      showSymbol: points.length <= 45,
      symbolSize: 5,
      lineStyle: { width: 2, color },
      itemStyle: { color },
      areaStyle:
        split === 'all'
          ? {
              color: {
                type: 'linear',
                x: 0,
                y: 0,
                x2: 0,
                y2: 1,
                colorStops: [
                  { offset: 0, color: `${color}38` },
                  { offset: 1, color: `${color}02` },
                ],
              },
            }
          : undefined,
      data,
    };
  });

  // Mark uncertain / compacted points on decode & cache charts without polluting the trend line
  if (metric === 'decodeTps') {
    const anomalies = points
      .map((p, idx) => (p.timingUncertain || p.uncalibrated ? { idx, p } : null))
      .filter((x): x is { idx: number; p: TimelinePoint } => x !== null);
    if (anomalies.length > 0) {
      const validMax = Math.max(10, ...points.map((p) => p.decodeTps || 0));
      series.push({
        name: '计时异常(隔离)',
        type: 'scatter',
        symbol: 'diamond',
        symbolSize: 8,
        itemStyle: { color: th.warn, borderColor: th.tooltipBg, borderWidth: 1 },
        data: anomalies.map(({ idx, p }) => ({
          value: [idx, Math.min(validMax * 1.04, p.rawDecodeTps || validMax * 0.85)],
          point: p,
        })),
      });
    }
  }

  return {
    animationDuration: 240,
    grid: { top: split === 'all' ? 16 : 34, right: 16, bottom: 38, left: 50 },
    legend:
      split === 'all'
        ? { show: false }
        : {
            top: 0,
            left: 0,
            type: 'scroll',
            textStyle: { color: th.fgMuted, fontSize: 11.5 },
            itemWidth: 10,
            itemHeight: 8,
          },
    tooltip: {
      trigger: 'axis',
      backgroundColor: th.tooltipBg,
      borderColor: th.tooltipBorder,
      textStyle: { color: th.tooltipText },
      axisPointer: { type: 'cross', lineStyle: { color: th.axis, type: 'dashed' } },
      formatter: (raw: unknown) => {
        const arr = Array.isArray(raw) ? raw : [raw];
        const first = arr[0] as { dataIndex?: number; data?: { point?: TimelinePoint } } | undefined;
        const idx = first?.dataIndex ?? -1;
        const pt = first?.data?.point || (idx >= 0 ? points[idx] : undefined);
        if (!pt) return '';
        const lines = [
          { label: '模型', value: pt.model, color: pt.source === 'relay' ? th.relay : th.official },
          { label: '槽位', value: `${pt.slot} (#${pt.stepIndex})` },
          { label: 'Decode TPS', value: pt.decodeTps !== null ? `${pt.decodeTps} t/s` : '已隔离', color: th.accent },
          { label: 'E2E TPS', value: pt.e2eTps !== null ? `${pt.e2eTps} t/s` : '—', color: th.official },
          { label: 'TTFT', value: pt.ttftSec !== null ? `${pt.ttftSec}s` : '—', color: th.warn },
          { label: '缓存命中', value: pt.cacheHitPct !== null ? `${pt.cacheHitPct}%` : '—', color: th.good },
          { label: '上下文 / 输出', value: `${fmtCompact(pt.contextTokens)} / ${fmtCompact(pt.outputTokens)}` },
        ];
        const note = pt.timingUncertain || pt.uncalibrated
          ? `异常标注：${pt.reason || '计时不确定'}（点击打开会话详情）`
          : '点击数据点打开会话详情';
        return buildTooltipHtml(fmtLocalTime(pt.ts), lines, note);
      },
    },
    xAxis: {
      type: 'category',
      data: categories,
      boundaryGap: false,
      axisLine: { lineStyle: { color: th.axis } },
      axisLabel: { color: th.fgMuted, fontSize: 11, hideOverlap: true },
    },
    yAxis: {
      type: 'value',
      max: metric === 'cacheHitPct' ? 100 : undefined,
      splitLine: { lineStyle: { color: th.grid } },
      axisLabel: {
        color: th.fgMuted,
        fontSize: 11,
        formatter: (v: number) => `${v}${unit}`,
      },
    },
    dataZoom: [
      { type: 'inside', xAxisIndex: 0 },
      {
        type: 'slider',
        xAxisIndex: 0,
        height: 14,
        bottom: 6,
        borderColor: 'transparent',
        backgroundColor: th.grid,
        fillerColor: `${th.accent}30`,
        handleStyle: { color: th.accent },
        showDetail: false,
      },
    ],
    series,
  };
}

export function OverviewPage({ data }: { data: SummaryResponse }) {
  const store = usePanelStore();
  const theme = store.resolvedTheme.value;
  const th = getChartTheme(theme);
  const [split, setSplit] = useState<SplitMode>('all');

  const k = data.kpis;
  const prev = data.previousKpis;
  const hasCacheInput = k.inputUncached + k.cacheRead > 0;

  const sparkDecode = useMemo(() => data.timeline.slice(-28).map((p) => p.decodeTps), [data.timeline]);
  const sparkE2e = useMemo(() => data.timeline.slice(-28).map((p) => p.e2eTps), [data.timeline]);
  const sparkTtft = useMemo(() => data.timeline.slice(-28).map((p) => p.ttftSec), [data.timeline]);
  const sparkCache = useMemo(() => data.timeline.slice(-28).map((p) => p.cacheHitPct), [data.timeline]);
  const sparkTokens = useMemo(() => data.usageTrend.slice(-24).map((b) => b.totalTokens), [data.usageTrend]);

  const fmtShortUsd = (v: number) => (Math.abs(v) >= 100 ? `$${Math.round(v).toLocaleString('en-US')}` : fmtUsd(v));

  const kpiCards = [
    {
      label: 'Decode 中位',
      value: fmtTps(k.medianDecodeTps),
      sub: k.medianVisibleDecodeTps !== null ? `可见 ${fmtTps(k.medianVisibleDecodeTps)}` : '含思考与正文输出',
      subTitle: k.medianVisibleDecodeTps !== null ? `可见输出中位 ${fmtTps(k.medianVisibleDecodeTps)}` : '含思考与正文输出',
      delta: fmtDelta(k.medianDecodeTps, prev?.medianDecodeTps),
      spark: sparkDecode,
      color: th.accent,
    },
    {
      label: 'E2E 中位',
      value: fmtTps(k.medianE2eTps),
      sub: '含首字与流式输出',
      subTitle: '端到端吐字速度（含首字等待与流式输出）',
      delta: fmtDelta(k.medianE2eTps, prev?.medianE2eTps),
      spark: sparkE2e,
      color: th.official,
    },
    {
      label: 'P50 首字延迟',
      value: fmtSec(k.p50TtftSec),
      sub: '越低响应越快',
      subTitle: '首字延迟 TTFT 中位数，越低响应越快',
      delta: fmtDelta(k.p50TtftSec, prev?.p50TtftSec, { lowerIsBetter: true }),
      spark: sparkTtft,
      color: th.warn,
    },
    {
      label: '缓存命中率',
      value: fmtPct(k.cacheHitPct, hasCacheInput),
      sub: hasCacheInput ? `缓存 ${fmtCompact(k.cacheRead)} · 新 ${fmtCompact(k.inputUncached)}` : '无输入 Token',
      subTitle: hasCacheInput ? `缓存读取 ${fmtCompact(k.cacheRead)} / 新增未缓存 ${fmtCompact(k.inputUncached)}` : '当前窗口无输入 Token',
      delta: hasCacheInput ? fmtDelta(k.cacheHitPct, prev?.cacheHitPct) : null,
      spark: sparkCache,
      color: th.good,
    },
    {
      label: '总 Token',
      value: fmtCompact(k.totalTokens),
      sub: `${fmtInt(k.totalCalls)} 次 · ${fmtInt(k.activeSessions)} 会话`,
      subTitle: `${fmtInt(k.totalCalls)} 次调用 · ${fmtInt(k.activeSessions)} 个会话`,
      delta: fmtDelta(k.totalTokens, prev?.totalTokens),
      spark: sparkTokens,
      color: th.accent,
    },
    {
      label: '单价估算',
      value: fmtUsd(k.costUsd),
      sub: `省 ${fmtShortUsd(k.savedUsd)} · 非实付`,
      subTitle: `按公开 API 单价估算（非实付账单），Prompt Cache 节省 ${fmtUsd(k.savedUsd)}`,
      delta: fmtDelta(k.costUsd, prev?.costUsd, { lowerIsBetter: true }),
      spark: [],
      color: th.relay,
    },
  ];

  const decodeOpt = useMemo(
    () => buildLinkedChartOption(data.timeline, 'decodeTps', '', 'Decode TPS', split, theme, th.accent),
    [data.timeline, split, theme, th.accent],
  );
  const e2eOpt = useMemo(
    () => buildLinkedChartOption(data.timeline, 'e2eTps', '', 'E2E TPS', split, theme, th.official),
    [data.timeline, split, theme, th.official],
  );
  const ttftOpt = useMemo(
    () => buildLinkedChartOption(data.timeline, 'ttftSec', 's', 'TTFT', split, theme, th.warn),
    [data.timeline, split, theme, th.warn],
  );
  const cacheOpt = useMemo(
    () => buildLinkedChartOption(data.timeline, 'cacheHitPct', '%', '缓存命中率', split, theme, th.good),
    [data.timeline, split, theme, th.good],
  );

  const handleChartClick = (params: unknown) => {
    const p = (params as { data?: { point?: TimelinePoint } })?.data?.point;
    if (p?.sessionKey) void store.openSession(p.sessionKey);
  };

  return (
    <div class="flex flex-col" style={{ gap: 'var(--xg-gap-grid)' }}>
      {/* KPI Deck */}
      <section aria-label="核心指标" class="xg-kpi-grid">
        {kpiCards.map((card) => (
          <div
            key={card.label}
            class="xg-surface flex flex-col justify-between"
            style={{ padding: 'var(--xg-pad-card)', minHeight: '104px' }}
          >
            <div class="flex items-center justify-between gap-2">
              <span style={{ fontSize: 'var(--xg-text-meta)', color: 'var(--xg-fg-secondary)', fontWeight: 500, whiteSpace: 'nowrap' }}>
                {card.label}
              </span>
              {card.delta && (
                <span
                  class="xg-num"
                  style={{
                    fontSize: '12px',
                    fontWeight: 600,
                    color:
                      card.delta.tone === 'good'
                        ? 'var(--xg-good)'
                        : card.delta.tone === 'danger'
                          ? 'var(--xg-danger)'
                          : 'var(--xg-fg-muted)',
                  }}
                >
                  {card.delta.text}
                </span>
              )}
            </div>
            <div class="flex items-end justify-between gap-2 my-1">
              <div
                class="xg-num"
                style={{
                  fontSize: '20px',
                  fontWeight: 700,
                  letterSpacing: '-0.02em',
                  color: 'var(--xg-fg)',
                  lineHeight: 1.2,
                  whiteSpace: 'nowrap',
                }}
              >
                {card.value}
              </div>
              {card.spark.length >= 2 && <Sparkline values={card.spark} color={card.color} width={52} height={22} />}
            </div>
            <div class="xg-num truncate" style={{ fontSize: 'var(--xg-text-meta)', color: 'var(--xg-fg-muted)' }} title={card.subTitle}>
              {card.sub}
            </div>
          </div>
        ))}
      </section>

      {/* Right Now Strip */}
      <RightNowStrip data={data} />

      {/* 4-Panel Linked Interactive Charts */}
      <section class="xg-surface" style={{ padding: 'var(--xg-pad-card)' }}>
        <SectionHeader
          title="时序四图联动"
          subtitle="十字准星同步联动、滚轮或底部滑块缩放，点击数据点直达会话详情"
          actions={
            <SegmentedControl
              value={split}
              options={[
                { value: 'all', label: '合并曲线' },
                { value: 'model', label: '按模型拆分' },
                { value: 'slot', label: '按槽位拆分' },
              ]}
              onChange={setSplit}
              ariaLabel="曲线拆分维度"
            />
          }
        />

        {data.timeline.length === 0 ? (
          <EmptyState
            title="当前筛选窗口暂无时序数据"
            hint="扩大时间窗口到 30 天或「全部」，或者切换回「全部来源 / 全部槽位」。"
            action={
              <button type="button" class="xg-btn xg-btn-primary" onClick={() => store.setFilters({ source: 'all', slot: 'all', range: '30d' })}>
                切换到近 30 天全部数据
              </button>
            }
          />
        ) : (
          <div class="xg-quad-grid">
            {[
              { title: 'Decode 吐字速度 (t/s)', opt: decodeOpt },
              { title: 'E2E 端到端速度 (t/s)', opt: e2eOpt },
              { title: '首字延迟 TTFT (s)', opt: ttftOpt },
              { title: 'Prompt Cache 命中率 (%)', opt: cacheOpt },
            ].map((panel) => (
              <div
                key={panel.title}
                style={{
                  borderTop: '1px solid var(--xg-divider)',
                  paddingTop: '10px',
                }}
              >
                <div style={{ fontSize: 'var(--xg-text-meta)', fontWeight: 600, color: 'var(--xg-fg-secondary)', marginBottom: '4px' }}>
                  {panel.title}
                </div>
                <EChart
                  option={panel.opt}
                  height={215}
                  connectGroup="xg-overview-linked"
                  onPointClick={handleChartClick}
                  ariaLabel={panel.title}
                />
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
