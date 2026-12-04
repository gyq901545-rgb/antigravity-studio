import { useMemo } from 'preact/hooks';
import type { EChartsCoreOption } from '../../charts/echarts-core';
import { EChart } from '../../charts/EChart';
import { getChartTheme } from '../../charts/themes';
import { buildTooltipHtml } from '../../charts/tooltip';
import { Drawer } from '../../components/Drawer';
import { EmptyState, ErrorState, SegmentedControl, StatusTag } from '../../components/Primitives';
import { fmtCompact, fmtInt, fmtPct, fmtSec, fmtTps, fmtUsd } from '../../lib/format';
import { fmtLocalTime } from '../../lib/time';
import { usePanelStore } from '../../store/panel-store';

export function SessionDrawer() {
  const store = usePanelStore();
  const key = store.drawerKey.value;
  const data = store.drawerData.value;
  const loading = store.drawerLoading.value;
  const error = store.drawerError.value;
  const tab = store.drawerTab.value;
  const theme = store.resolvedTheme.value;
  const th = getChartTheme(theme);

  const turns = data?.turns || [];
  const summary = data?.summary;
  const ch = data?.contextChannels;

  const turnsChartOption = useMemo<EChartsCoreOption>(() => {
    const labels = turns.map((t, i) => `#${t.stepIndex || i + 1}`);
    const compactMarks = turns
      .map((t, i) => (t.compacted ? { xAxis: i, name: '压缩' } : null))
      .filter((x): x is { xAxis: number; name: string } => x !== null);

    return {
      animationDuration: 220,
      grid: { top: 52, right: 56, bottom: 32, left: 48 },
      legend: { top: 0, left: 0, textStyle: { color: th.fgMuted, fontSize: 11.5 } },
      tooltip: {
        trigger: 'axis',
        backgroundColor: th.tooltipBg,
        borderColor: th.tooltipBorder,
        textStyle: { color: th.tooltipText },
        formatter: (raw: unknown) => {
          const idx = ((Array.isArray(raw) ? raw[0] : raw) as { dataIndex?: number })?.dataIndex ?? -1;
          const t = turns[idx];
          if (!t) return '';
          const ctx = (t.ctxInputUncached ?? t.inputUncached) + (t.ctxCacheRead ?? t.cacheRead);
          return buildTooltipHtml(`步 #${t.stepIndex || idx + 1} · ${fmtLocalTime(t.ts)}`, [
            { label: '模型', value: t.modelLabel },
            { label: 'Decode TPS', value: t.eligibleDecode && !t.timingUncertain ? fmtTps(t.decodeTps) : '已隔离', color: th.accent },
            { label: 'TTFT', value: t.ttftSec > 0 ? fmtSec(t.ttftSec) : '—', color: th.warn },
            { label: '上下文体积', value: fmtCompact(ctx), color: th.official },
            { label: '缓存命中', value: fmtPct(t.cacheHitPct, t.inputUncached + t.cacheRead > 0), color: th.good },
            { label: '输出 Token', value: fmtInt(t.outputTokens) },
          ], t.compacted ? '本步发生上下文压缩 (Compaction)' : t.timingUncertain ? `计时异常：${t.outlierReason || t.reason || 'uncertain'}` : undefined);
        },
      },
      xAxis: {
        type: 'category',
        data: labels,
        axisLine: { lineStyle: { color: th.axis } },
        axisLabel: { color: th.fgMuted, fontSize: 11 },
      },
      yAxis: [
        {
          type: 'value',
          name: 'TPS / s',
          nameTextStyle: { color: th.fgMuted, fontSize: 11 },
          splitLine: { lineStyle: { color: th.grid } },
          axisLabel: { color: th.fgMuted, fontSize: 11 },
        },
        {
          type: 'value',
          name: '上下文',
          nameTextStyle: { color: th.fgMuted, fontSize: 11 },
          splitLine: { show: false },
          axisLabel: { color: th.fgMuted, fontSize: 11, formatter: (v: number) => fmtCompact(v) },
        },
      ],
      series: [
        {
          name: 'Decode TPS',
          type: 'line',
          connectNulls: false,
          smooth: 0.2,
          lineStyle: { width: 2, color: th.accent },
          itemStyle: { color: th.accent },
          data: turns.map((t) => (t.eligibleDecode && !t.timingUncertain && t.decodeTps > 0 ? Math.round(t.decodeTps * 10) / 10 : null)),
          markLine: compactMarks.length
            ? {
                silent: true,
                symbol: 'none',
                lineStyle: { type: 'dashed', color: th.danger },
                label: { color: th.danger, fontSize: 10.5, formatter: '压缩' },
                data: compactMarks,
              }
            : undefined,
        },
        {
          name: 'TTFT (s)',
          type: 'line',
          connectNulls: false,
          smooth: 0.2,
          lineStyle: { width: 1.8, color: th.warn },
          itemStyle: { color: th.warn },
          data: turns.map((t) => (t.ttftSec > 0 ? Math.round(t.ttftSec * 100) / 100 : null)),
        },
        {
          name: '上下文 Token',
          type: 'line',
          yAxisIndex: 1,
          smooth: 0.2,
          showSymbol: false,
          areaStyle: { opacity: 0.14, color: th.official },
          lineStyle: { width: 1.6, color: th.official },
          itemStyle: { color: th.official },
          data: turns.map((t) => (t.ctxInputUncached ?? t.inputUncached) + (t.ctxCacheRead ?? t.cacheRead)),
        },
      ],
    };
  }, [turns, th]);

  const title = loading && !summary ? '正在加载会话…' : summary?.title || key || '会话详情';
  const subtitle = summary
    ? `${summary.slot} · ${summary.latestModel} · ${summary.turnsCount} 轮 · 更新于 ${fmtLocalTime(summary.updatedAt)}`
    : key || undefined;

  return (
    <Drawer
      open={Boolean(key)}
      title={title}
      subtitle={subtitle}
      onClose={() => store.closeSession()}
    >
      {loading ? (
        <div class="flex flex-col gap-3">
          <div class="grid grid-cols-3 gap-3">
            {Array.from({ length: 6 }).map((_, i) => (
              <div key={i} class="xg-skel" style={{ height: '66px' }} />
            ))}
          </div>
          <div class="xg-skel" style={{ height: '240px' }} />
        </div>
      ) : error ? (
        <ErrorState status={0} message={error} onRetry={() => key && void store.openSession(key, false)} />
      ) : !summary ? (
        <EmptyState title="未找到该会话" hint="该会话可能已被归档或清理。" />
      ) : (
        <div class="flex flex-col gap-4">
          <SegmentedControl
            value={tab}
            options={[
              { value: 'overview', label: '概览' },
              { value: 'turns', label: `逐轮曲线 (${turns.length})` },
              { value: 'context', label: '10 通道上下文' },
              { value: 'cache', label: '逐轮明细' },
            ]}
            onChange={(v) => { store.drawerTab.value = v; }}
            ariaLabel="会话详情标签"
          />

          {tab === 'overview' && (
            <div class="flex flex-col gap-4">
              <div class="grid gap-2.5" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))' }}>
                {[
                  { label: '加权 Decode TPS', val: fmtTps(summary.weightedDecodeTps) },
                  { label: '中位 E2E TPS', val: fmtTps(summary.medianE2eTps) },
                  { label: '中位 TTFT', val: fmtSec(summary.medianTtftSec) },
                  { label: '会话缓存命中', val: fmtPct(summary.sessionCacheHitPct, summary.totals.inputUncached + summary.totals.cacheRead > 0) },
                  { label: '当前上下文', val: summary.contextUsed > 0 ? `${fmtCompact(summary.contextUsed)} (${summary.contextPercent}%)` : '—' },
                  { label: '单价估算 / 缓存节省', val: `${fmtUsd(summary.totals.costUsd)} · 省 ${fmtUsd(summary.totals.savedUsd)}` },
                ].map((m) => (
                  <div key={m.label} style={{ padding: '10px 12px', borderRadius: '8px', background: 'var(--xg-surface-2)' }}>
                    <div style={{ fontSize: '12px', color: 'var(--xg-fg-muted)' }}>{m.label}</div>
                    <div class="xg-num" style={{ marginTop: '4px', fontSize: '16px', fontWeight: 650, color: 'var(--xg-fg)' }}>
                      {m.val}
                    </div>
                  </div>
                ))}
              </div>

              <div class="xg-surface" style={{ padding: '12px' }}>
                <div style={{ fontSize: 'var(--xg-text-meta)', fontWeight: 600, marginBottom: '6px' }}>
                  逐轮速度与上下文演进
                </div>
                {turns.length > 0 ? (
                  <EChart option={turnsChartOption} height={240} ariaLabel="会话逐轮趋势图" />
                ) : (
                  <EmptyState title="暂无逐轮明细" hint="该会话没有记录逐轮指标。" />
                )}
              </div>
            </div>
          )}

          {tab === 'turns' && (
            <div class="xg-surface" style={{ padding: '12px' }}>
              {turns.length > 0 ? (
                <EChart option={turnsChartOption} height={320} ariaLabel="会话逐轮趋势详图" />
              ) : (
                <EmptyState title="暂无逐轮数据" hint="没有可绘制的逐轮样本。" />
              )}
            </div>
          )}

          {tab === 'context' && (
            <div>
              {!ch || !ch.available ? (
                <EmptyState title="该会话暂无上下文拆解" hint="仅包含有效上下文计数的官方会话支持 10 通道拆解。" />
              ) : (
                <div class="flex flex-col gap-3">
                  <div class="xg-num" style={{ fontSize: 'var(--xg-text-meta)', color: 'var(--xg-fg-secondary)' }}>
                    总计 {fmtInt(ch.totalContext)} / 压缩阈值 {fmtInt(ch.compactionLimit)}（压缩次数：{summary.compactionCount}）
                  </div>
                  <table class="xg-table">
                    <thead>
                      <tr>
                        <th>通道</th>
                        <th>状态</th>
                        <th style={{ textAlign: 'right' }}>Token</th>
                        <th style={{ textAlign: 'right' }}>占已用</th>
                      </tr>
                    </thead>
                    <tbody>
                      {ch.channels.map((c) => (
                        <tr key={c.key}>
                          <td>
                            <span class="flex items-center gap-2">
                              <span style={{ width: '8px', height: '8px', borderRadius: '2px', background: c.color }} />
                              {c.label}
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
                          <td style={{ textAlign: 'right' }}>{c.kind === 'unavailable' ? '—' : fmtInt(c.tokens)}</td>
                          <td style={{ textAlign: 'right' }}>{c.kind === 'unavailable' ? '—' : `${c.pctOfUsed}%`}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          )}

          {tab === 'cache' && (
            <div class="xg-scroll overflow-x-auto">
              <table class="xg-table">
                <thead>
                  <tr>
                    <th>步</th>
                    <th>时间</th>
                    <th>模型</th>
                    <th style={{ textAlign: 'right' }}>Decode</th>
                    <th style={{ textAlign: 'right' }}>TTFT</th>
                    <th style={{ textAlign: 'right' }}>缓存命中</th>
                    <th style={{ textAlign: 'right' }}>输出</th>
                    <th>事件</th>
                  </tr>
                </thead>
                <tbody>
                  {[...turns].reverse().map((t, i) => (
                    <tr key={`${t.stepIndex}-${i}`}>
                      <td>#{t.stepIndex || turns.length - i}</td>
                      <td>{fmtLocalTime(t.ts)}</td>
                      <td style={{ maxWidth: '150px', overflow: 'hidden', textOverflow: 'ellipsis' }}>{t.modelLabel}</td>
                      <td style={{ textAlign: 'right' }}>
                        {t.outlierReason === 'multi_tool_turn_average' || t.reason === 'multi_tool_turn_average'
                          ? <StatusTag tone="neutral">多工具均速</StatusTag>
                          : t.timingUncertain
                            ? <StatusTag tone="warn">异常</StatusTag>
                            : fmtTps(t.eligibleDecode ? t.decodeTps : null)}
                      </td>
                      <td style={{ textAlign: 'right' }}>{fmtSec(t.ttftSec > 0 ? t.ttftSec : null)}</td>
                      <td style={{ textAlign: 'right' }}>
                        {fmtPct(t.cacheHitPct, t.inputUncached + t.cacheRead > 0)}
                      </td>
                      <td style={{ textAlign: 'right' }}>{fmtInt(t.outputTokens)}</td>
                      <td>
                        <span class="flex items-center gap-1">
                          {t.compacted && <StatusTag tone="danger">压缩</StatusTag>}
                          {t.uncalibrated && <StatusTag tone="info">未校准</StatusTag>}
                          {!t.compacted && !t.uncalibrated && !t.timingUncertain && '—'}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </Drawer>
  );
}
