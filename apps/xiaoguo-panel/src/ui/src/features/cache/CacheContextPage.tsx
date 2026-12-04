import { useMemo } from 'preact/hooks';
import type { SummaryResponse } from '../../api/types';
import type { EChartsCoreOption } from '../../charts/echarts-core';
import { EChart } from '../../charts/EChart';
import { getChartTheme, SERIES_PALETTE } from '../../charts/themes';
import { buildTooltipHtml } from '../../charts/tooltip';
import { EmptyState, SectionHeader, StatusTag } from '../../components/Primitives';
import { fmtCompact, fmtInt, fmtPct } from '../../lib/format';
import { fmtLocalTime } from '../../lib/time';
import { usePanelStore } from '../../store/panel-store';

const CAUSE_LABELS: Record<string, string> = {
  healthy: '健康命中',
  ttl_expired: 'TTL 过期',
  cold_start: '会话冷启动',
  acp_restarted: 'ACP 进程重启',
  model_or_slot_changed: '模型/槽位切换',
  prefix_changed: '前缀哈希变更',
  skills_changed: 'Skills 变更',
  agents_changed: 'AGENTS 规则变更',
  skills_and_agents_changed: 'Skills 与规则变更',
  unexpected_drop: '短间隔异常掉缓存',
  compaction: '上下文压缩',
  unknown: '未分类掉缓存',
};

function causeLabel(code: string): string {
  return CAUSE_LABELS[code] || code;
}

export function CacheContextPage({ data }: { data: SummaryResponse }) {
  const store = usePanelStore();
  const theme = store.resolvedTheme.value;
  const th = getChartTheme(theme);

  const diag = data.diagnostics;
  const drops = (diag.cacheDiagnostics || []).filter((d) => d.rootCause !== 'healthy');
  const allObs = diag.cacheDiagnostics || [];
  const ch = data.latestContextChannels;

  const paretoOption = useMemo<EChartsCoreOption>(() => {
    const entries = Object.entries(diag.cacheSummary?.byCause || {})
      .filter(([k]) => k !== 'healthy')
      .sort((a, b) => b[1] - a[1]);
    return {
      animationDuration: 220,
      grid: { top: 18, right: 20, bottom: 32, left: 110 },
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'shadow' },
        backgroundColor: th.tooltipBg,
        borderColor: th.tooltipBorder,
        textStyle: { color: th.tooltipText },
        formatter: (raw: unknown) => {
          const item = (Array.isArray(raw) ? raw[0] : raw) as { name?: string; value?: number };
          return buildTooltipHtml(item?.name || '', [{ label: '掉缓存次数', value: String(item?.value ?? 0), color: th.warn }]);
        },
      },
      xAxis: { type: 'value', splitLine: { lineStyle: { color: th.grid } }, axisLabel: { color: th.fgMuted, fontSize: 11 } },
      yAxis: {
        type: 'category',
        inverse: true,
        data: entries.map(([k]) => causeLabel(k)),
        axisLine: { lineStyle: { color: th.axis } },
        axisLabel: { color: th.fg, fontSize: 12 },
      },
      series: [
        {
          type: 'bar',
          barMaxWidth: 20,
          data: entries.map(([, v], i) => ({
            value: v,
            itemStyle: { color: SERIES_PALETTE[(i + 2) % SERIES_PALETTE.length], borderRadius: [0, 4, 4, 0] },
          })),
        },
      ],
    };
  }, [diag.cacheSummary, th]);

  const timeScatterOption = useMemo<EChartsCoreOption>(() => {
    const byCause = new Map<string, typeof allObs>();
    for (const row of allObs) {
      const k = row.rootCause || 'unknown';
      if (!byCause.has(k)) byCause.set(k, []);
      byCause.get(k)!.push(row);
    }
    const causes = [...byCause.keys()];
    return {
      animationDuration: 220,
      grid: { top: 34, right: 16, bottom: 28, left: 46 },
      legend: { top: 0, left: 0, type: 'scroll', textStyle: { color: th.fgMuted, fontSize: 11.5 } },
      tooltip: {
        backgroundColor: th.tooltipBg,
        borderColor: th.tooltipBorder,
        textStyle: { color: th.tooltipText },
        formatter: (raw: unknown) => {
          const d = (raw as { data?: { row?: (typeof allObs)[number] } })?.data?.row;
          if (!d) return '';
          return buildTooltipHtml(
            `${causeLabel(d.rootCause)} · ${fmtLocalTime(d.observedAt)}`,
            [
              { label: '槽位 / 模型', value: `${d.slot} · ${d.model}` },
              { label: '缓存命中率', value: fmtPct(d.cacheHitPct, d.inputUncached + d.cacheRead > 0), color: d.cacheHitPct >= 70 ? th.good : th.danger },
              { label: '未缓存新增', value: fmtCompact(d.inputUncached) },
              { label: '缓存读取', value: fmtCompact(d.cacheRead) },
            ],
            d.detail || undefined,
          );
        },
      },
      xAxis: {
        type: 'time',
        splitNumber: 4,
        axisLine: { lineStyle: { color: th.axis } },
        axisLabel: { color: th.fgMuted, fontSize: 11, hideOverlap: true },
      },
      yAxis: {
        type: 'value',
        min: 0,
        max: 100,
        splitLine: { lineStyle: { color: th.grid } },
        axisLabel: { color: th.fgMuted, fontSize: 11, formatter: '{value}%' },
      },
      series: causes.map((cause, idx) => ({
        name: causeLabel(cause),
        type: 'scatter',
        itemStyle: { color: cause === 'healthy' ? th.good : SERIES_PALETTE[(idx + 2) % SERIES_PALETTE.length], opacity: 0.85 },
        symbolSize: (val: number[]) => Math.max(7, Math.min(22, Math.sqrt((val[2] || 500) / 260))),
        data: (byCause.get(cause) || [])
          .filter((row) => row.observedAt > 0)
          .map((row) => ({
            value: [row.observedAt * 1000, row.cacheHitPct, row.inputUncached],
            row,
          })),
      })),
    };
  }, [allObs, th]);

  const gapScatterOption = useMemo<EChartsCoreOption>(() => {
    const pts = allObs.filter((r) => typeof r.idleSeconds === 'number' && r.idleSeconds > 0 && r.idleSeconds <= 3600);
    return {
      animationDuration: 220,
      grid: { top: 20, right: 18, bottom: 34, left: 46 },
      tooltip: {
        backgroundColor: th.tooltipBg,
        borderColor: th.tooltipBorder,
        textStyle: { color: th.tooltipText },
        formatter: (raw: unknown) => {
          const d = (raw as { data?: { row?: (typeof allObs)[number] } })?.data?.row;
          if (!d) return '';
          return buildTooltipHtml(`${d.slot} · 空闲 ${Math.round(d.idleSeconds || 0)}s`, [
            { label: '命中率', value: fmtPct(d.cacheHitPct, d.inputUncached + d.cacheRead > 0), color: d.cacheHitPct >= 70 ? th.good : th.danger },
            { label: '根因', value: causeLabel(d.rootCause) },
            { label: '模型', value: d.model },
          ], d.detail || undefined);
        },
      },
      xAxis: {
        type: 'value',
        name: '空闲间隔 (s)',
        nameLocation: 'middle',
        nameGap: 20,
        nameTextStyle: { color: th.fgMuted, fontSize: 11 },
        axisLine: { lineStyle: { color: th.axis } },
        splitLine: { lineStyle: { color: th.grid } },
        axisLabel: { color: th.fgMuted, fontSize: 11 },
      },
      yAxis: {
        type: 'value',
        min: 0,
        max: 100,
        splitLine: { lineStyle: { color: th.grid } },
        axisLabel: { color: th.fgMuted, fontSize: 11, formatter: '{value}%' },
      },
      series: [
        {
          type: 'scatter',
          symbolSize: 8,
          data: pts.map((row) => ({
            value: [Math.round(row.idleSeconds || 0), row.cacheHitPct],
            itemStyle: { color: row.rootCause === 'healthy' ? th.good : th.danger, opacity: 0.85 },
            row,
          })),
          markLine: {
            silent: true,
            symbol: 'none',
            lineStyle: { type: 'dashed', color: th.warn, width: 1.5 },
            label: { color: th.warn, fontSize: 11, formatter: '{b}' },
            data: [
              { xAxis: 300, name: '5m TTL' },
              { xAxis: 600, name: '10m TTL' },
            ],
          },
        },
      ],
    };
  }, [allObs, th]);

  const treemapOption = useMemo<EChartsCoreOption>(() => {
    const items = (ch.channels || []).filter((c) => c.tokens > 0);
    return {
      animationDuration: 220,
      tooltip: {
        backgroundColor: th.tooltipBg,
        borderColor: th.tooltipBorder,
        textStyle: { color: th.tooltipText },
        formatter: (raw: unknown) => {
          const item = (raw as { data?: { channel?: (typeof items)[number] } })?.data?.channel;
          if (!item) return '';
          const kindLabel = item.kind === 'measured' ? '实测' : item.kind === 'estimated' ? '估算' : '不可用';
          return buildTooltipHtml(item.label, [
            { label: 'Token 体积', value: fmtInt(item.tokens), color: item.color },
            { label: '占已用上下文', value: `${item.pctOfUsed}%` },
            { label: '占压缩上限', value: `${item.pctOfLimit}%` },
            { label: '数据来源', value: kindLabel },
          ]);
        },
      },
      series: [
        {
          type: 'treemap',
          roam: false,
          nodeClick: false,
          breadcrumb: { show: false },
          left: 0,
          right: 0,
          top: 0,
          bottom: 0,
          itemStyle: { borderColor: theme === 'dark' ? '#0b0e13' : '#ffffff', borderWidth: 2, gapWidth: 2 },
          label: { show: true, formatter: '{b}\n{c}', fontSize: 11.5, color: '#ffffff' },
          data: items.map((c) => ({
            name: c.label,
            value: c.tokens,
            itemStyle: { color: c.color },
            channel: c,
          })),
        },
      ],
    };
  }, [ch.channels, th, theme]);

  const usedPct = ch.compactionLimit > 0 ? Math.min(100, (ch.totalContext / ch.compactionLimit) * 100) : 0;

  return (
    <div class="flex flex-col" style={{ gap: 'var(--xg-gap-grid)' }}>
      {/* Context 10-channel breakdown */}
      <section class="xg-surface" style={{ padding: 'var(--xg-pad-card)' }}>
        <SectionHeader
          title="10 通道上下文拆解"
          subtitle={
            ch.available
              ? `当前焦点会话：${ch.sessionTitle || ch.sessionKey} · 已用 ${fmtCompact(ch.totalContext)} / 压缩上限 ${fmtCompact(ch.compactionLimit)} (${usedPct.toFixed(1)}%)`
              : '暂无可用上下文样本'
          }
          actions={
            ch.sessionKey && (
              <button type="button" class="xg-btn" onClick={() => void store.openSession(ch.sessionKey!)}>
                打开该会话详情
              </button>
            )
          }
        />

        {!ch.available ? (
          <EmptyState title="暂无上下文通道数据" hint="选择包含官方 CLI 会话的槽位后，此处展示 5 路实测运行时通道 + 5 路静态前缀通道拆解。" />
        ) : (
          <div class="flex flex-col gap-4">
            {/* Compaction threshold progress bar */}
            <div>
              <div class="flex items-center justify-between xg-num mb-1.5" style={{ fontSize: 'var(--xg-text-meta)' }}>
                <span style={{ color: 'var(--xg-fg-secondary)' }}>上下文占用与自动压缩阈值</span>
                <span style={{ fontWeight: 600, color: usedPct >= 85 ? 'var(--xg-danger)' : usedPct >= 65 ? 'var(--xg-warn)' : 'var(--xg-fg)' }}>
                  {fmtInt(ch.totalContext)} / {fmtInt(ch.compactionLimit)} ({usedPct.toFixed(1)}%)
                </span>
              </div>
              <div style={{ height: '10px', borderRadius: '5px', background: 'var(--xg-surface-2)', overflow: 'hidden', display: 'flex' }}>
                {ch.channels.map((c) => (
                  <div
                    key={c.key}
                    title={`${c.label}: ${fmtInt(c.tokens)} (${c.pctOfLimit}%)`}
                    style={{
                      width: `${Math.max(0, c.pctOfLimit)}%`,
                      background: c.color,
                    }}
                  />
                ))}
              </div>
            </div>

            <div class="grid gap-4" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(320px, 1fr))' }}>
              <EChart option={treemapOption} height={240} ariaLabel="10通道上下文矩形树图" />

              <div class="overflow-x-auto">
                <table class="xg-table">
                  <thead>
                    <tr>
                      <th>通道</th>
                      <th>来源态</th>
                      <th style={{ textAlign: 'right' }}>Token</th>
                      <th style={{ textAlign: 'right' }}>占比</th>
                    </tr>
                  </thead>
                  <tbody>
                    {ch.channels.map((c) => (
                      <tr key={c.key}>
                        <td>
                          <span class="flex items-center gap-2">
                            <span style={{ width: '8px', height: '8px', borderRadius: '2px', background: c.color, flexShrink: 0 }} />
                            <span>{c.label}</span>
                          </span>
                        </td>
                        <td>
                          {c.kind === 'measured' ? (
                            <StatusTag tone="good">实测</StatusTag>
                          ) : c.kind === 'estimated' ? (
                            <StatusTag tone="neutral">估算</StatusTag>
                          ) : (
                            <StatusTag tone="warn">不可用</StatusTag>
                          )}
                        </td>
                        <td style={{ textAlign: 'right' }}>{c.kind === 'unavailable' ? '—' : fmtCompact(c.tokens)}</td>
                        <td style={{ textAlign: 'right' }}>{c.kind === 'unavailable' ? '—' : `${c.pctOfUsed}%`}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        )}
      </section>

      {/* Cache Drop Diagnostics */}
      <section class="xg-surface" style={{ padding: 'var(--xg-pad-card)' }}>
        <SectionHeader
          title="Prompt Cache 掉缓存归因诊断"
          subtitle={
            diag.available
              ? `观测 ${fmtInt(diag.cacheSummary.totalObserved)} 次请求，检出 ${fmtInt(diag.cacheSummary.dropsCount)} 次掉缓存事件`
              : '未检测到 official_usage.db 诊断库'
          }
        />

        {!diag.available || allObs.length === 0 ? (
          <EmptyState
            title="暂无掉缓存观测样本"
            hint="当 official_usage.db 记录到官方槽位调用时，此处自动绘制根因 Pareto 柱图与 TTL 间隔散点图。"
          />
        ) : (
          <div class="grid gap-4" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(320px, 1fr))' }}>
            <div>
              <div style={{ fontSize: 'var(--xg-text-meta)', fontWeight: 600, color: 'var(--xg-fg-secondary)', marginBottom: '6px' }}>
                掉缓存根因分布 ({drops.length})
              </div>
              {drops.length > 0 ? (
                <EChart option={paretoOption} height={220} ariaLabel="掉缓存根因柱图" />
              ) : (
                <EmptyState title="零掉缓存事件" hint="当前观测窗口内缓存全部健康命中。" />
              )}
            </div>
            <div>
              <div style={{ fontSize: 'var(--xg-text-meta)', fontWeight: 600, color: 'var(--xg-fg-secondary)', marginBottom: '6px' }}>
                时间 × 命中率（气泡 = 未缓存输入量）
              </div>
              <EChart option={timeScatterOption} height={220} ariaLabel="时间与命中率散点图" />
            </div>
            <div>
              <div style={{ fontSize: 'var(--xg-text-meta)', fontWeight: 600, color: 'var(--xg-fg-secondary)', marginBottom: '6px' }}>
                空闲间隔 × 命中率（含 5m / 10m TTL 参考线）
              </div>
              <EChart option={gapScatterOption} height={220} ariaLabel="空闲间隔与命中率散点图" />
            </div>
          </div>
        )}
      </section>

      {/* Slot Quota Snapshots */}
      {diag.quotaSnapshots && diag.quotaSnapshots.length > 0 && (
        <section class="xg-surface" style={{ padding: 'var(--xg-pad-card)' }}>
          <SectionHeader title="槽位配额状态" subtitle="来自 official_usage.db 的最新配额快照" />
          <div class="grid gap-3" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(240px, 1fr))' }}>
            {diag.quotaSnapshots.map((q, idx) => {
              const groups = q.groups && q.groups.length > 0
                ? q.groups
                : [{ label: q.model || q.label || '全局配额', remainingPct: q.remainingPct }];
              return (
                <div key={`${q.slot}-${idx}`} style={{ padding: '10px 12px', borderRadius: '8px', background: 'var(--xg-surface-2)' }}>
                  <div class="flex items-center justify-between gap-2 mb-2 xg-num" style={{ fontSize: 'var(--xg-text-meta)' }}>
                    <strong style={{ color: 'var(--xg-fg)' }}>{q.slot}</strong>
                    {q.ts ? <span style={{ fontSize: '12px', color: 'var(--xg-fg-muted)' }}>{fmtLocalTime(q.ts, false)}</span> : null}
                  </div>
                  <div class="flex flex-col gap-2">
                    {groups.slice(0, 4).map((g, gi) => {
                      const pct = typeof g.remainingPct === 'number'
                        ? Math.max(0, Math.min(100, g.remainingPct))
                        : typeof g.remainingFraction === 'number'
                          ? Math.max(0, Math.min(100, g.remainingFraction * 100))
                          : null;
                      const barColor = pct === null ? 'var(--xg-fg-muted)' : pct < 20 ? 'var(--xg-danger)' : pct < 50 ? 'var(--xg-warn)' : 'var(--xg-good)';
                      return (
                        <div key={gi}>
                          <div class="flex items-center justify-between gap-2 xg-num" style={{ fontSize: '12px', marginBottom: '3px' }}>
                            <span class="truncate" style={{ color: 'var(--xg-fg-secondary)' }}>{g.label || g.name || g.model || '配额组'}</span>
                            <span style={{ color: barColor, fontWeight: 600 }}>{pct !== null ? `${pct.toFixed(0)}%` : '—'}</span>
                          </div>
                          {pct !== null && (
                            <div style={{ height: '5px', borderRadius: '3px', background: 'var(--xg-surface-3)', overflow: 'hidden' }}>
                              <div style={{ width: `${pct}%`, height: '100%', background: barColor }} />
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                </div>
              );
            })}
          </div>
        </section>
      )}
    </div>
  );
}
