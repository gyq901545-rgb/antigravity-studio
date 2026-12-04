import { useMemo, useState } from 'preact/hooks';
import type { SummaryResponse } from '../../api/types';
import type { EChartsCoreOption } from '../../charts/echarts-core';
import { EChart } from '../../charts/EChart';
import { getChartTheme, SERIES_PALETTE } from '../../charts/themes';
import { buildTooltipHtml } from '../../charts/tooltip';
import { EmptyState, SectionHeader, SegmentedControl, StatusTag } from '../../components/Primitives';
import { fmtCompact, fmtInt, fmtTps, fmtUsd } from '../../lib/format';
import { usePanelStore } from '../../store/panel-store';

type RankBasis = 'all' | 'measured' | 'aggregated';

export function UsagePage({ data }: { data: SummaryResponse }) {
  const store = usePanelStore();
  const theme = store.resolvedTheme.value;
  const th = getChartTheme(theme);
  const [rankBasis, setRankBasis] = useState<RankBasis>('all');

  const trend = data.usageTrend || [];
  const models = data.models || [];
  const heatmap = data.heatmap || [];
  const slots = data.slots || [];

  const trendOption = useMemo<EChartsCoreOption>(() => {
    return {
      animationDuration: 240,
      grid: { top: 36, right: 56, bottom: 42, left: 56 },
      legend: { top: 0, left: 0, textStyle: { color: th.fgMuted, fontSize: 12 } },
      tooltip: {
        trigger: 'axis',
        backgroundColor: th.tooltipBg,
        borderColor: th.tooltipBorder,
        textStyle: { color: th.tooltipText },
        formatter: (raw: unknown) => {
          const items = Array.isArray(raw) ? raw : [raw];
          const idx = (items[0] as { dataIndex?: number })?.dataIndex ?? -1;
          const b = trend[idx];
          if (!b) return '';
          return buildTooltipHtml(b.label, [
            { label: '缓存读取', value: fmtCompact(b.cacheRead), color: th.accent },
            { label: '新增输入', value: fmtCompact(b.inputUncached), color: th.official },
            { label: '输出 Token', value: fmtCompact(b.output), color: th.relay },
            { label: '公开单价估算', value: fmtUsd(b.costUsd), color: '#f43f5e' },
            { label: '调用次数 / 命中', value: `${fmtInt(b.calls)} 次 · ${b.cacheHitPct}%` },
          ]);
        },
      },
      xAxis: {
        type: 'category',
        data: trend.map((b) => b.label),
        axisLine: { lineStyle: { color: th.axis } },
        axisLabel: { color: th.fgMuted, fontSize: 11, hideOverlap: true },
      },
      yAxis: [
        {
          type: 'value',
          splitLine: { lineStyle: { color: th.grid } },
          axisLabel: { color: th.fgMuted, fontSize: 11, formatter: (v: number) => fmtCompact(v) },
        },
        {
          type: 'value',
          splitLine: { show: false },
          axisLabel: { color: th.fgMuted, fontSize: 11, formatter: (v: number) => `$${v}` },
        },
      ],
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
          showDetail: false,
        },
      ],
      series: [
        {
          name: '缓存读取',
          type: 'line',
          stack: 'tok',
          smooth: 0.2,
          showSymbol: false,
          areaStyle: { opacity: 0.32, color: th.accent },
          lineStyle: { width: 1.6, color: th.accent },
          itemStyle: { color: th.accent },
          data: trend.map((b) => b.cacheRead),
        },
        {
          name: '新增输入',
          type: 'line',
          stack: 'tok',
          smooth: 0.2,
          showSymbol: false,
          areaStyle: { opacity: 0.34, color: th.official },
          lineStyle: { width: 1.6, color: th.official },
          itemStyle: { color: th.official },
          data: trend.map((b) => b.inputUncached),
        },
        {
          name: '输出 Token',
          type: 'line',
          stack: 'tok',
          smooth: 0.2,
          showSymbol: false,
          areaStyle: { opacity: 0.42, color: th.relay },
          lineStyle: { width: 1.6, color: th.relay },
          itemStyle: { color: th.relay },
          data: trend.map((b) => b.output),
        },
        {
          name: '单价估算 ($)',
          type: 'line',
          yAxisIndex: 1,
          smooth: 0.2,
          showSymbol: false,
          lineStyle: { width: 2, type: 'dashed', color: '#f43f5e' },
          itemStyle: { color: '#f43f5e' },
          data: trend.map((b) => b.costUsd),
        },
      ],
    };
  }, [trend, th]);

  const scopedRankModels = useMemo(() => {
    return models.filter((m) => {
      const isMeasured = m.timedCalls > 0 && (m.medianDecodeTps !== null || m.medianE2eTps !== null || m.p50TtftSec !== null);
      if (rankBasis === 'measured') return isMeasured;
      if (rankBasis === 'aggregated') return !isMeasured;
      return true;
    });
  }, [models, rankBasis]);

  const modelRankOption = useMemo<EChartsCoreOption>(() => {
    const total = scopedRankModels.reduce((s, m) => s + m.totalTokens, 0) || 1;
    const top = scopedRankModels.slice(0, 7).map((m) => {
      const aggregatedOnly = m.timedCalls === 0 && (m.hasAggregatedFallback || m.medianDecodeTps === null);
      return {
        name: `${m.label}${m.source === 'relay' ? (aggregatedOnly ? ' (中转·聚合)' : ' (中转)') : ''}`,
        tokens: m.totalTokens,
        costUsd: m.costUsd,
        pct: (m.totalTokens / total) * 100,
        aggregatedOnly,
      };
    });
    const rest = scopedRankModels.slice(7);
    if (rest.length > 0) {
      const restTok = rest.reduce((s, m) => s + m.totalTokens, 0);
      top.push({
        name: `其他 ${rest.length} 个模型`,
        tokens: restTok,
        costUsd: rest.reduce((s, m) => s + m.costUsd, 0),
        pct: (restTok / total) * 100,
        aggregatedOnly: false,
      });
    }
    return {
      animationDuration: 220,
      grid: { top: 12, right: 64, bottom: 20, left: 162 },
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'shadow' },
        backgroundColor: th.tooltipBg,
        borderColor: th.tooltipBorder,
        textStyle: { color: th.tooltipText },
        formatter: (raw: unknown) => {
          const idx = ((Array.isArray(raw) ? raw[0] : raw) as { dataIndex?: number })?.dataIndex ?? 0;
          const row = top[idx];
          if (!row) return '';
          return buildTooltipHtml(
            row.name,
            [
              { label: '统计口径', value: row.aggregatedOnly ? '会话级聚合（无逐次测速）' : '逐次实测', color: row.aggregatedOnly ? th.warn : th.accent },
              { label: 'Token 总量', value: fmtCompact(row.tokens) },
              { label: '当前口径占比', value: `${row.pct.toFixed(1)}%` },
              { label: '公开单价估算', value: fmtUsd(row.costUsd) },
            ],
            row.aggregatedOnly ? '来自 Relay usage_json 会话汇总，不可与逐次实测 TPS 直接混比' : undefined,
          );
        },
      },
      xAxis: {
        type: 'value',
        splitLine: { lineStyle: { color: th.grid } },
        axisLabel: { color: th.fgMuted, fontSize: 11, formatter: (v: number) => fmtCompact(v) },
      },
      yAxis: {
        type: 'category',
        inverse: true,
        data: top.map((t) => t.name),
        axisLine: { lineStyle: { color: th.axis } },
        axisLabel: { color: th.fg, fontSize: 11.5, width: 152, overflow: 'truncate' },
      },
      series: [
        {
          type: 'bar',
          barMaxWidth: 18,
          label: {
            show: true,
            position: 'right',
            color: th.fgMuted,
            fontSize: 11,
            formatter: (p: { dataIndex: number }) => `${top[p.dataIndex]?.pct.toFixed(1)}%`,
          },
          data: top.map((t, idx) => {
            const base = idx === 7 ? th.fgMuted : SERIES_PALETTE[idx % SERIES_PALETTE.length];
            return {
              value: t.tokens,
              itemStyle: t.aggregatedOnly
                ? {
                    color: `${base}66`,
                    borderColor: base,
                    borderWidth: 1.5,
                    borderType: 'dashed',
                    borderRadius: [0, 4, 4, 0],
                  }
                : {
                    color: base,
                    borderRadius: [0, 4, 4, 0],
                  },
            };
          }),
        },
      ],
    };
  }, [scopedRankModels, th]);

  const calendarOption = useMemo<EChartsCoreOption>(() => {
    const today = new Date();
    const start = new Date(today.getTime() - 180 * 86400 * 1000);
    const fmtDate = (d: Date) =>
      `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
    const byDate = new Map(heatmap.map((d) => [d.date, d]));
    const maxTok = Math.max(1000, ...heatmap.map((d) => d.tokens));
    const seriesData: Array<[string, number]> = [];
    for (let t = start.getTime(); t <= today.getTime(); t += 86400 * 1000) {
      const k = fmtDate(new Date(t));
      seriesData.push([k, byDate.get(k)?.tokens || 0]);
    }
    return {
      animationDuration: 200,
      tooltip: {
        backgroundColor: th.tooltipBg,
        borderColor: th.tooltipBorder,
        textStyle: { color: th.tooltipText },
        formatter: (raw: unknown) => {
          const val = (raw as { value?: [string, number] })?.value;
          if (!val) return '';
          const rec = byDate.get(val[0]);
          return buildTooltipHtml(val[0], [
            { label: '总 Token', value: fmtCompact(rec?.tokens || 0), color: th.accent },
            { label: '输出 Token', value: fmtCompact(rec?.output || 0) },
            { label: '调用次数', value: fmtInt(rec?.calls || 0) },
            { label: '单价估算', value: fmtUsd(rec?.costUsd || 0) },
          ]);
        },
      },
      visualMap: {
        type: 'piecewise',
        orient: 'horizontal',
        right: 12,
        top: 0,
        textStyle: { color: th.fgMuted, fontSize: 11 },
        itemWidth: 11,
        itemHeight: 11,
        pieces: [
          { value: 0, label: '0', color: th.heatmapStops[0] },
          { gt: 0, lte: maxTok * 0.2, label: '低', color: th.heatmapStops[1] },
          { gt: maxTok * 0.2, lte: maxTok * 0.5, label: '中', color: th.heatmapStops[2] },
          { gt: maxTok * 0.5, lte: maxTok * 0.8, label: '高', color: th.heatmapStops[3] },
          { gt: maxTok * 0.8, label: '峰值', color: th.heatmapStops[4] },
        ],
      },
      calendar: {
        top: 38,
        left: 34,
        right: 16,
        bottom: 12,
        cellSize: ['auto', 15],
        range: [fmtDate(start), fmtDate(today)],
        splitLine: { show: false },
        itemStyle: { borderColor: theme === 'dark' ? '#0b0e13' : '#f6f8fa', borderWidth: 3 },
        yearLabel: { show: false },
        monthLabel: { color: th.fgMuted, fontSize: 11, nameMap: 'ZH' },
        dayLabel: { firstDay: 1, color: th.fgMuted, fontSize: 10.5, nameMap: 'ZH' },
      },
      series: [
        {
          type: 'heatmap',
          coordinateSystem: 'calendar',
          data: seriesData,
        },
      ],
    };
  }, [heatmap, th, theme]);

  return (
    <div class="flex flex-col" style={{ gap: 'var(--xg-gap-grid)' }}>
      <section class="xg-surface" style={{ padding: 'var(--xg-pad-card)' }}>
        <SectionHeader
          title="Token 构成与费用趋势"
          subtitle="缓存读取、新增输入、输出堆叠面积 + 公开 API 单价估算虚线（非实付账单）"
        />
        {trend.length === 0 ? (
          <EmptyState title="当前窗口暂无用量趋势" hint="调整上方时间窗口后即可查看按小时或按日的 Token 消耗趋势。" />
        ) : (
          <EChart option={trendOption} height={275} ariaLabel="Token 与费用堆叠趋势图" />
        )}
      </section>

      <div class="grid" style={{ gap: 'var(--xg-gap-grid)', gridTemplateColumns: 'repeat(auto-fit, minmax(360px, 1fr))' }}>
        <section class="xg-surface" style={{ padding: 'var(--xg-pad-card)' }}>
          <SectionHeader
            title="模型用量占比"
            subtitle="实心柱 = 逐次实测，虚线框半透明柱 = 会话级聚合兜底；Top 7 之外自动归入「其他」"
            actions={
              <SegmentedControl<RankBasis>
                value={rankBasis}
                options={[
                  { value: 'all', label: '全部' },
                  { value: 'measured', label: '仅实测' },
                  { value: 'aggregated', label: '仅聚合' },
                ]}
                onChange={setRankBasis}
                ariaLabel="模型用量统计口径"
              />
            }
          />
          {scopedRankModels.length > 0 ? (
            <EChart option={modelRankOption} height={265} ariaLabel="模型用量排序条形图" />
          ) : (
            <EmptyState title="当前口径暂无模型用量" hint="切换到「全部」或调整顶部筛选条件。" />
          )}
        </section>

        <section class="xg-surface" style={{ padding: 'var(--xg-pad-card)' }}>
          <SectionHeader title="槽位用量分摊" subtitle="官方多槽位与 Relay 中转站调用量与吞吐对比" />
          {slots.length === 0 ? (
            <EmptyState title="暂无槽位数据" hint="调整来源筛选即可查看各槽位分摊。" />
          ) : (
            <div class="xg-scroll overflow-x-auto">
              <table class="xg-table">
                <thead>
                  <tr>
                    <th>槽位</th>
                    <th style={{ textAlign: 'right' }}>调用</th>
                    <th style={{ textAlign: 'right' }}>中位 Decode</th>
                    <th style={{ textAlign: 'right' }}>总 Token</th>
                    <th style={{ textAlign: 'right' }}>单价估算</th>
                  </tr>
                </thead>
                <tbody>
                  {slots.map((s) => (
                    <tr
                      key={s.slot}
                      data-clickable="true"
                      tabIndex={0}
                      onClick={() => store.setFilters({ slot: s.slot })}
                      onKeyDown={(ev) => {
                        if (ev.key === 'Enter' || ev.key === ' ') {
                          ev.preventDefault();
                          store.setFilters({ slot: s.slot });
                        }
                      }}
                    >
                      <td>
                        <StatusTag tone={s.source === 'relay' ? 'relay' : 'official'}>{s.slot}</StatusTag>
                      </td>
                      <td style={{ textAlign: 'right' }}>{fmtInt(s.calls)}</td>
                      <td style={{ textAlign: 'right' }}>{fmtTps(s.medianDecodeTps)}</td>
                      <td style={{ textAlign: 'right' }}>{fmtCompact(s.totalTokens)}</td>
                      <td style={{ textAlign: 'right' }}>{fmtUsd(s.costUsd)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </div>

      {/* Local-timezone Monday-aligned Calendar Heatmap */}
      <section class="xg-surface" style={{ padding: 'var(--xg-pad-card)' }}>
        <SectionHeader
          title="近 180 天活跃热力图"
          subtitle="严格按浏览器本地时区切日，周一对齐，反映全量槽位历史活跃度"
        />
        <EChart option={calendarOption} height={185} ariaLabel="近180天本地时区活跃日历热力图" />
      </section>
    </div>
  );
}
