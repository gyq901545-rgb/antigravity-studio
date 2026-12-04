import { useMemo, useState } from 'preact/hooks';
import { ArrowDown, ArrowUp } from 'lucide-preact';
import type { ModelRow, SummaryResponse } from '../../api/types';
import type { EChartsCoreOption } from '../../charts/echarts-core';
import { EChart } from '../../charts/EChart';
import { getChartTheme, SERIES_PALETTE } from '../../charts/themes';
import { buildTooltipHtml } from '../../charts/tooltip';
import { EmptyState, SectionHeader, SegmentedControl, StatusTag } from '../../components/Primitives';
import { fmtCompact, fmtInt, fmtPct, fmtSec, fmtTps, fmtUsd } from '../../lib/format';
import { usePanelStore } from '../../store/panel-store';

type DecayMetric = 'decode' | 'ttft';
type SortKey = 'totalTokens' | 'calls' | 'medianDecodeTps' | 'weightedDecodeTps' | 'medianE2eTps' | 'p50TtftSec' | 'cacheHitPct' | 'costUsd';

export function ModelsPage({ data }: { data: SummaryResponse }) {
  const store = usePanelStore();
  const theme = store.resolvedTheme.value;
  const th = getChartTheme(theme);
  const [decayMetric, setDecayMetric] = useState<DecayMetric>('decode');
  const [sortKey, setSortKey] = useState<SortKey>('totalTokens');
  const [sortDir, setSortDir] = useState<'asc' | 'desc'>('desc');

  const models = data.models || [];
  const decay = data.contextDecay || [];

  const { measuredModels, aggregatedModels } = useMemo(() => {
    const dir = sortDir === 'asc' ? 1 : -1;
    const cmp = (a: ModelRow, b: ModelRow) => {
      const av = a[sortKey];
      const bv = b[sortKey];
      if (av === null || av === undefined) return bv === null || bv === undefined ? 0 : 1;
      if (bv === null || bv === undefined) return -1;
      return (av - bv) * dir;
    };
    const measured: ModelRow[] = [];
    const aggregated: ModelRow[] = [];
    for (const m of models) {
      const hasTiming = m.timedCalls > 0 && (m.medianDecodeTps !== null || m.medianE2eTps !== null || m.p50TtftSec !== null);
      if (hasTiming) measured.push(m);
      else aggregated.push(m);
    }
    measured.sort(cmp);
    aggregated.sort((a, b) => b.totalTokens - a.totalTokens);
    return { measuredModels: measured, aggregatedModels: aggregated };
  }, [models, sortKey, sortDir]);

  const maxDecode = Math.max(1, ...measuredModels.map((m) => m.medianDecodeTps || 0));
  const maxCache = 100;

  const bubbleOption = useMemo<EChartsCoreOption>(() => {
    const timed = models.filter((m) => m.medianDecodeTps !== null && m.p50TtftSec !== null);
    const official = timed.filter((m) => m.source === 'official');
    const relay = timed.filter((m) => m.source === 'relay');
    const toData = (list: ModelRow[]) =>
      list.map((m) => ({
        name: m.label,
        value: [m.p50TtftSec, m.medianDecodeTps, m.calls],
        row: m,
      }));
    return {
      animationDuration: 240,
      grid: { top: 48, right: 20, bottom: 38, left: 52 },
      legend: { top: 0, right: 8, textStyle: { color: th.fgMuted, fontSize: 12 } },
      tooltip: {
        backgroundColor: th.tooltipBg,
        borderColor: th.tooltipBorder,
        textStyle: { color: th.tooltipText },
        formatter: (raw: unknown) => {
          const m = (raw as { data?: { row?: ModelRow } })?.data?.row;
          if (!m) return '';
          return buildTooltipHtml(`${m.label} (${m.provider})`, [
            { label: 'Decode TPS (中位)', value: fmtTps(m.medianDecodeTps), color: th.accent },
            { label: 'E2E TPS (中位)', value: fmtTps(m.medianE2eTps), color: th.official },
            { label: 'P50 TTFT', value: fmtSec(m.p50TtftSec), color: th.warn },
            { label: '缓存命中', value: fmtPct(m.cacheHitPct, m.inputUncached + m.cacheRead > 0), color: th.good },
            { label: '调用次数 / Token', value: `${fmtInt(m.calls)} / ${fmtCompact(m.totalTokens)}` },
          ]);
        },
      },
      xAxis: {
        type: 'value',
        name: 'P50 TTFT (s) ← 越左越快',
        nameLocation: 'middle',
        nameGap: 24,
        nameTextStyle: { color: th.fgMuted, fontSize: 11 },
        axisLine: { lineStyle: { color: th.axis } },
        splitLine: { lineStyle: { color: th.grid } },
        axisLabel: { color: th.fgMuted, fontSize: 11, formatter: '{value}s' },
      },
      yAxis: {
        type: 'value',
        name: 'Decode t/s ↑',
        nameTextStyle: { color: th.fgMuted, fontSize: 11 },
        splitLine: { lineStyle: { color: th.grid } },
        axisLabel: { color: th.fgMuted, fontSize: 11 },
      },
      series: [
        {
          name: '官方槽位',
          type: 'scatter',
          itemStyle: { color: th.official, opacity: 0.85 },
          symbolSize: (val: number[]) => Math.max(10, Math.min(40, Math.sqrt(val[2] || 1) * 3.5)),
          label: { show: true, position: 'top', formatter: '{b}', fontSize: 10.5, color: th.fgMuted },
          data: toData(official),
        },
        {
          name: 'Relay 中转',
          type: 'scatter',
          itemStyle: { color: th.relay, opacity: 0.85 },
          symbolSize: (val: number[]) => Math.max(10, Math.min(40, Math.sqrt(val[2] || 1) * 3.5)),
          label: { show: true, position: 'top', formatter: '{b}', fontSize: 10.5, color: th.fgMuted },
          data: toData(relay),
        },
      ],
    };
  }, [models, th]);

  const decayOption = useMemo<EChartsCoreOption>(() => {
    const bucketLabels = decay[0]?.buckets.map((b) => b.label) || ['0–32k', '32k–96k', '96k–192k', '192k+'];
    return {
      animationDuration: 240,
      grid: { top: 40, right: 20, bottom: 28, left: 52 },
      legend: {
        top: 0,
        left: 0,
        type: 'scroll',
        textStyle: { color: th.fgMuted, fontSize: 11.5 },
      },
      tooltip: {
        trigger: 'axis',
        backgroundColor: th.tooltipBg,
        borderColor: th.tooltipBorder,
        textStyle: { color: th.tooltipText },
        formatter: (raw: unknown) => {
          const items = (Array.isArray(raw) ? raw : [raw]) as Array<{
            seriesName?: string;
            color?: string;
            dataIndex?: number;
            value?: number | null;
          }>;
          const bIdx = items[0]?.dataIndex ?? 0;
          const lines = items
            .filter((it) => it.value !== null && it.value !== undefined)
            .map((it) => {
              const s = decay.find((d) => `${d.label} (${d.source === 'relay' ? '中转' : '官方'})` === it.seriesName);
              const n = s?.buckets[bIdx]?.samples ?? 0;
              const valStr = decayMetric === 'decode' ? `${it.value} t/s` : `${it.value}s`;
              return {
                label: it.seriesName || '',
                value: `${valStr} (n=${n})`,
                color: it.color,
              };
            });
          return buildTooltipHtml(
            `上下文区间：${bucketLabels[bIdx] || ''}`,
            lines.length ? lines : [{ label: '样本', value: '该桶暂无有效计时样本' }],
            '空桶不连线；低样本桶 (<5) 点位透明度降低',
          );
        },
      },
      xAxis: {
        type: 'category',
        data: bucketLabels,
        axisLine: { lineStyle: { color: th.axis } },
        axisLabel: { color: th.fg, fontSize: 12 },
      },
      yAxis: {
        type: 'value',
        splitLine: { lineStyle: { color: th.grid } },
        axisLabel: { color: th.fgMuted, fontSize: 11, formatter: decayMetric === 'decode' ? '{value}' : '{value}s' },
      },
      series: decay.map((g, idx) => {
        const color = SERIES_PALETTE[idx % SERIES_PALETTE.length];
        return {
          name: `${g.label} (${g.source === 'relay' ? '中转' : '官方'})`,
          type: 'line',
          connectNulls: false,
          symbolSize: 8,
          lineStyle: { width: 2.2, color },
          itemStyle: { color },
          data: g.buckets.map((b) => {
            const v = decayMetric === 'decode' ? b.medianDecodeTps : b.medianTtftSec;
            return {
              value: v,
              itemStyle: { opacity: b.samples < 5 ? 0.45 : 1 },
            };
          }),
        };
      }),
    };
  }, [decay, decayMetric, th]);

  const toggleSort = (k: SortKey) => {
    if (sortKey === k) setSortDir((d) => (d === 'desc' ? 'asc' : 'desc'));
    else {
      setSortKey(k);
      setSortDir('desc');
    }
  };

  const thCell = (label: string, key: SortKey, right = true) => (
    <th
      onClick={() => toggleSort(key)}
      style={{ textAlign: right ? 'right' : 'left', cursor: 'pointer', color: sortKey === key ? 'var(--xg-accent)' : undefined }}
    >
      <span class="inline-flex items-center gap-1">
        {label}
        {sortKey === key && (sortDir === 'desc' ? <ArrowDown size={12} /> : <ArrowUp size={12} />)}
      </span>
    </th>
  );

  if (models.length === 0) {
    return (
      <EmptyState
        title="当前范围暂无模型对比数据"
        hint="请放宽时间窗口或切换来源筛选，即可查看多模型 Decode TPS、TTFT 与上下文衰减曲线。"
      />
    );
  }

  return (
    <div class="flex flex-col" style={{ gap: 'var(--xg-gap-grid)' }}>
      <div class="grid" style={{ gap: 'var(--xg-gap-grid)', gridTemplateColumns: 'repeat(auto-fit, minmax(380px, 1fr))' }}>
        <section class="xg-surface" style={{ padding: 'var(--xg-pad-card)' }}>
          <SectionHeader
            title="速度 × 首字延迟分布"
            subtitle="气泡面积 = 调用量，越靠左上角代表吐字快且首字延迟低"
          />
          <EChart option={bubbleOption} height={270} ariaLabel="模型速度与首字延迟气泡图" />
        </section>

        <section class="xg-surface" style={{ padding: 'var(--xg-pad-card)' }}>
          <SectionHeader
            title="上下文长度衰减对比"
            subtitle="按 Prompt 上下文分桶；空桶自动断线，点图例可单独显隐"
            actions={
              <SegmentedControl<DecayMetric>
                value={decayMetric}
                options={[
                  { value: 'decode', label: 'Decode TPS' },
                  { value: 'ttft', label: 'P50 TTFT' },
                ]}
                onChange={setDecayMetric}
                ariaLabel="衰减指标切换"
              />
            }
          />
          {decay.length > 0 ? (
            <EChart option={decayOption} height={270} ariaLabel="上下文衰减曲线" />
          ) : (
            <EmptyState title="暂无上下文衰减样本" hint="需要包含上下文长度与有效计时的数据点。" />
          )}
        </section>
      </div>

      {/* Measured Model Comparison Matrix */}
      <section class="xg-surface overflow-hidden" style={{ padding: 'var(--xg-pad-card)' }}>
        <SectionHeader
          title={`实测模型性能矩阵 (${measuredModels.length})`}
          subtitle="仅包含具备逐次测速样本的模型（点击表头排序）；无逐次测速的会话级聚合兜底行已单独隔离在下方"
        />
        {measuredModels.length === 0 ? (
          <EmptyState title="当前范围暂无逐次测速模型" hint="当前筛选范围内的记录均为无逐次时序的会话聚合数据，请查看下方聚合汇总表或切换时间窗口。" />
        ) : (
          <div class="xg-scroll overflow-x-auto">
            <table class="xg-table">
              <thead>
                <tr>
                  <th>来源</th>
                  <th>模型 / 供应商</th>
                  {thCell('调用', 'calls')}
                  {thCell('Decode 中位', 'medianDecodeTps')}
                  {thCell('加权 Decode', 'weightedDecodeTps')}
                  {thCell('E2E 中位', 'medianE2eTps')}
                  {thCell('P50 TTFT', 'p50TtftSec')}
                  {thCell('缓存命中', 'cacheHitPct')}
                  {thCell('总 Token', 'totalTokens')}
                  {thCell('单价估算', 'costUsd')}
                </tr>
              </thead>
              <tbody>
                {measuredModels.map((m) => {
                  const decodeRatio = m.medianDecodeTps ? Math.min(1, m.medianDecodeTps / maxDecode) : 0;
                  const hasIn = m.inputUncached + m.cacheRead > 0;
                  const cacheRatio = hasIn ? Math.min(1, m.cacheHitPct / maxCache) : 0;
                  return (
                    <tr key={`${m.source}:${m.provider}:${m.canonicalModel}`}>
                      <td>
                        <StatusTag tone={m.source === 'relay' ? 'relay' : 'official'}>
                          {m.source === 'relay' ? '中转' : '官方'}
                        </StatusTag>
                      </td>
                      <td>
                        <div style={{ fontWeight: 600 }}>{m.label}</div>
                        <div style={{ fontSize: '11.5px', color: 'var(--xg-fg-muted)' }}>
                          {m.provider}
                          {m.hasAggregatedFallback ? ' · 含部分聚合补录' : ''}
                        </div>
                      </td>
                      <td style={{ textAlign: 'right' }}>{fmtInt(m.calls)}</td>
                      <td
                        style={{
                          textAlign: 'right',
                          fontWeight: 600,
                          background: decodeRatio > 0 ? `rgba(20, 184, 166, ${(decodeRatio * 0.18).toFixed(2)})` : undefined,
                        }}
                      >
                        {fmtTps(m.medianDecodeTps)}
                      </td>
                      <td style={{ textAlign: 'right' }}>{fmtTps(m.weightedDecodeTps)}</td>
                      <td style={{ textAlign: 'right' }}>{fmtTps(m.medianE2eTps)}</td>
                      <td style={{ textAlign: 'right' }}>{fmtSec(m.p50TtftSec)}</td>
                      <td
                        style={{
                          textAlign: 'right',
                          background: cacheRatio > 0 ? `rgba(34, 197, 94, ${(cacheRatio * 0.16).toFixed(2)})` : undefined,
                        }}
                      >
                        {fmtPct(m.cacheHitPct, hasIn)}
                      </td>
                      <td style={{ textAlign: 'right' }}>{fmtCompact(m.totalTokens)}</td>
                      <td style={{ textAlign: 'right' }}>{fmtUsd(m.costUsd)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* Isolated Session-Aggregated Fallback Models (No Per-Call Timing) */}
      {aggregatedModels.length > 0 && (
        <section class="xg-surface overflow-hidden" style={{ padding: 'var(--xg-pad-card)' }}>
          <SectionHeader
            title={`会话级用量聚合（无逐次测速 · ${aggregatedModels.length}）`}
            subtitle="以下条目仅来自 Relay 会话级 usage_json 汇总，缺少逐次 TPS/TTFT 时序，不参与上方测速排行"
          />
          <div class="xg-scroll overflow-x-auto">
            <table class="xg-table">
              <thead>
                <tr>
                  <th>口径</th>
                  <th>模型 / 供应商</th>
                  <th style={{ textAlign: 'right' }}>估算轮次</th>
                  <th style={{ textAlign: 'right' }}>缓存命中</th>
                  <th style={{ textAlign: 'right' }}>新增输入</th>
                  <th style={{ textAlign: 'right' }}>缓存读取</th>
                  <th style={{ textAlign: 'right' }}>输出 Token</th>
                  <th style={{ textAlign: 'right' }}>总 Token</th>
                  <th style={{ textAlign: 'right' }}>单价估算</th>
                </tr>
              </thead>
              <tbody>
                {aggregatedModels.map((m) => {
                  const hasIn = m.inputUncached + m.cacheRead > 0;
                  return (
                    <tr key={`agg:${m.source}:${m.provider}:${m.canonicalModel}`}>
                      <td>
                        <StatusTag tone="neutral">会话聚合</StatusTag>
                      </td>
                      <td>
                        <div style={{ fontWeight: 600 }}>{m.label}</div>
                        <div style={{ fontSize: '11.5px', color: 'var(--xg-fg-muted)' }}>{m.provider}</div>
                      </td>
                      <td style={{ textAlign: 'right' }}>{fmtInt(m.calls)}</td>
                      <td style={{ textAlign: 'right' }}>{fmtPct(m.cacheHitPct, hasIn)}</td>
                      <td style={{ textAlign: 'right' }}>{fmtCompact(m.inputUncached)}</td>
                      <td style={{ textAlign: 'right' }}>{fmtCompact(m.cacheRead)}</td>
                      <td style={{ textAlign: 'right' }}>{fmtCompact(m.output)}</td>
                      <td style={{ textAlign: 'right', fontWeight: 600 }}>{fmtCompact(m.totalTokens)}</td>
                      <td style={{ textAlign: 'right' }}>{fmtUsd(m.costUsd)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}
