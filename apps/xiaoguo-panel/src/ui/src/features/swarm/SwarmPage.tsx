import { useEffect, useMemo, useState } from 'preact/hooks';
import { ChevronDown, ChevronRight, Search } from 'lucide-preact';
import type { SessionSummary, SessionsResponse, SwarmNode, SwarmResponse } from '../../api/types';
import type { EChartsCoreOption } from '../../charts/echarts-core';
import { EChart } from '../../charts/EChart';
import { getChartTheme } from '../../charts/themes';
import { buildTooltipHtml } from '../../charts/tooltip';
import { EmptyState, ErrorState, SectionHeader, StatusTag } from '../../components/Primitives';
import { fmtCompact, fmtInt, fmtPct, fmtSec, fmtTps, fmtUsd } from '../../lib/format';
import { fmtLocalTime, fmtRelativeAge } from '../../lib/time';
import { usePanelStore } from '../../store/panel-store';

function flattenSwarm(node: SwarmNode, depth = 0, out: Array<{ node: SwarmNode; depth: number }> = []) {
  out.push({ node, depth });
  for (const child of node.children || []) flattenSwarm(child, depth + 1, out);
  return out;
}

function SwarmTreeItem({
  node,
  depth,
  selectedKey,
  onSelectRoot,
  onOpenSession,
}: {
  node: SwarmNode;
  depth: number;
  selectedKey: string | null;
  onSelectRoot?: (root: SwarmNode) => void;
  onOpenSession: (key: string) => void;
}) {
  const [expanded, setExpanded] = useState(depth < 2);
  const hasChildren = node.children.length > 0;
  const isSelected = depth === 0 && selectedKey === node.key;

  return (
    <div>
      <div
        class="flex items-center justify-between gap-2 xg-num"
        style={{
          padding: '7px 10px',
          paddingLeft: `${10 + depth * 18}px`,
          borderRadius: '7px',
          background: isSelected ? 'var(--xg-accent-soft)' : 'transparent',
          border: isSelected ? '1px solid var(--xg-accent-border)' : '1px solid transparent',
        }}
      >
        <div class="flex items-center gap-1.5 min-w-0 flex-1">
          {hasChildren ? (
            <button
              type="button"
              class="xg-btn xg-btn-ghost"
              style={{ width: '22px', height: '22px', padding: 0 }}
              onClick={() => setExpanded((v) => !v)}
              aria-label={expanded ? '收起子节点' : '展开子节点'}
            >
              {expanded ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
            </button>
          ) : (
            <span style={{ width: '22px', display: 'inline-block', flexShrink: 0 }} />
          )}

          <button
            type="button"
            onClick={() => (depth === 0 && onSelectRoot ? onSelectRoot(node) : onOpenSession(node.key))}
            onDblClick={() => onOpenSession(node.key)}
            class="min-w-0 flex-1 text-left"
            style={{
              border: 0,
              background: 'transparent',
              padding: 0,
              cursor: 'pointer',
              color: 'var(--xg-fg)',
              fontFamily: 'inherit',
            }}
          >
            <div class="flex items-center gap-2 min-w-0">
              <StatusTag tone={node.source === 'relay' ? 'relay' : 'official'}>{node.agentName || node.slot}</StatusTag>
              <span class="truncate" style={{ fontSize: 'var(--xg-text-meta)', fontWeight: 550 }} title={node.title}>
                {node.title}
              </span>
            </div>
          </button>
        </div>

        <div class="flex items-center gap-3 shrink-0" style={{ fontSize: '12px', color: 'var(--xg-fg-secondary)' }}>
          {hasChildren && (
            <span title="含子代理汇总 Token">
              子树 {node.subtree.nodes} 节点 · {fmtCompact(node.subtree.totalTokens)}
            </span>
          )}
          <span>{fmtTps(node.weightedDecodeTps)}</span>
          <span>{fmtCompact(node.totalTokens)}</span>
          <button
            type="button"
            class="xg-btn xg-btn-ghost"
            style={{ height: '24px', padding: '0 7px' }}
            onClick={() => onOpenSession(node.key)}
          >
            详情
          </button>
        </div>
      </div>

      {hasChildren && expanded && (
        <div>
          {node.children.map((child) => (
            <SwarmTreeItem
              key={child.key}
              node={child}
              depth={depth + 1}
              selectedKey={selectedKey}
              onOpenSession={onOpenSession}
            />
          ))}
        </div>
      )}
    </div>
  );
}

export function SwarmPage() {
  const store = usePanelStore();
  const theme = store.resolvedTheme.value;
  const th = getChartTheme(theme);
  const [swarm, setSwarm] = useState<SwarmResponse | null>(null);
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [selectedRootKey, setSelectedRootKey] = useState<string | null>(null);
  const [q, setQ] = useState('');
  const [err, setErr] = useState<string | null>(null);

  const source = store.source.value;
  const slot = store.slot.value;
  const range = store.range.value;
  const version = store.dataVersion.value;

  useEffect(() => {
    void store.client
      .getJson<SwarmResponse>('swarm-tree', 'api/v2/swarm', store.scopeParams())
      .then((res) => {
        if (!res) return;
        setSwarm(res.data);
        setErr(null);
        setSelectedRootKey((prev) =>
          prev && res.data.roots.some((r) => r.key === prev) ? prev : res.data.roots[0]?.key || null,
        );
      })
      .catch((e) => setErr(e instanceof Error ? e.message : '加载 Swarm 失败'));
  }, [source, slot, range, version]);

  useEffect(() => {
    const timer = setTimeout(() => {
      void store.client
        .getJson<SessionsResponse>('sessions-list', 'api/v2/sessions', {
          ...store.scopeParams(),
          q: q.trim(),
          limit: 120,
        })
        .then((res) => {
          if (res) setSessions(res.data.rows);
        })
        .catch(() => {});
    }, q ? 120 : 0);
    return () => clearTimeout(timer);
  }, [source, slot, range, version, q]);

  const selectedRoot = useMemo(
    () => swarm?.roots.find((r) => r.key === selectedRootKey) || swarm?.roots[0] || null,
    [swarm, selectedRootKey],
  );

  const ganttOption = useMemo<EChartsCoreOption | null>(() => {
    if (!selectedRoot) return null;
    const flat = flattenSwarm(selectedRoot);
    const validTimes = flat
      .flatMap(({ node }) => [node.startedAt, node.updatedAt])
      .filter((t) => t > 0);
    if (validTimes.length === 0) return null;
    const minTs = Math.min(...validTimes);
    const maxTs = Math.max(minTs + 10, ...validTimes);

    return {
      animationDuration: 220,
      grid: { top: 18, right: 20, bottom: 28, left: 165 },
      tooltip: {
        backgroundColor: th.tooltipBg,
        borderColor: th.tooltipBorder,
        textStyle: { color: th.tooltipText },
        formatter: (raw: unknown) => {
          const item = (raw as { data?: { node?: SwarmNode } })?.data?.node;
          if (!item) return '';
          const dur = item.startedAt > 0 && item.updatedAt >= item.startedAt ? item.updatedAt - item.startedAt : 0;
          return buildTooltipHtml(item.title, [
            { label: '角色 / 槽位', value: `${item.agentName || '主代理'} · ${item.slot}`, color: th.accent },
            { label: '起止时间', value: `${fmtLocalTime(item.startedAt || item.updatedAt, false)} → ${fmtLocalTime(item.updatedAt, false)}` },
            { label: '跨度 / 轮数', value: `${fmtSec(dur)} · ${item.turnsCount} 轮` },
            { label: 'Decode / Token', value: `${fmtTps(item.weightedDecodeTps)} · ${fmtCompact(item.totalTokens)}` },
          ]);
        },
      },
      xAxis: {
        type: 'time',
        min: minTs * 1000,
        max: maxTs * 1000,
        splitNumber: 4,
        axisLine: { lineStyle: { color: th.axis } },
        splitLine: { lineStyle: { color: th.grid } },
        axisLabel: { color: th.fgMuted, fontSize: 11, hideOverlap: true },
      },
      yAxis: {
        type: 'category',
        inverse: true,
        data: flat.map(({ node, depth }) => `${'  '.repeat(depth)}${node.agentName || node.title.slice(0, 18)}`),
        axisLine: { lineStyle: { color: th.axis } },
        axisLabel: { color: th.fg, fontSize: 11.5, width: 150, overflow: 'truncate' },
      },
      series: [
        {
          type: 'custom',
          renderItem: (_params: unknown, api: {
            value: (idx: number) => number;
            coord: (pt: [number, number]) => [number, number];
            size: (pt: [number, number]) => [number, number];
          }) => {
            const idx = api.value(0);
            const start = api.coord([api.value(1), idx]);
            const end = api.coord([api.value(2), idx]);
            const h = Math.min(18, api.size([0, 1])[1] * 0.58);
            const width = Math.max(6, end[0] - start[0]);
            const depth = api.value(3);
            return {
              type: 'rect',
              shape: { x: start[0], y: start[1] - h / 2, width, height: h, r: 4 },
              style: { fill: depth === 0 ? th.accent : th.official, opacity: 0.9 },
            };
          },
          encode: { x: [1, 2], y: 0 },
          data: flat.map(({ node, depth }, idx) => {
            const s = (node.startedAt || node.updatedAt || minTs) * 1000;
            const e = Math.max(s + 1000, (node.updatedAt || node.startedAt || minTs) * 1000);
            return { value: [idx, s, e, depth], node };
          }),
        },
      ],
    };
  }, [selectedRoot, th]);

  if (err) return <ErrorState status={500} message={err} onRetry={() => store.refreshSummary(false)} />;

  const roots = swarm?.roots || [];

  return (
    <div class="flex flex-col" style={{ gap: 'var(--xg-gap-grid)' }}>
      {/* Swarm Forest + Gantt */}
      <div class="grid" style={{ gap: 'var(--xg-gap-grid)', gridTemplateColumns: 'repeat(auto-fit, minmax(380px, 1fr))' }}>
        <section class="xg-surface" style={{ padding: 'var(--xg-pad-card)' }}>
          <SectionHeader
            title={`Swarm 编排树 (${roots.length})`}
            subtitle="已启用环保护与深度上限；点击根节点查看右侧并发甘特时间线"
          />
          {roots.length === 0 ? (
            <EmptyState title="暂无 Swarm 多代理树" hint="当会话包含子代理或 agentName 标记时，会自动在此归组为父子链路树。" />
          ) : (
            <div class="xg-scroll flex flex-col gap-1 overflow-y-auto" style={{ maxHeight: '360px' }}>
              {roots.map((r) => (
                <SwarmTreeItem
                  key={r.key}
                  node={r}
                  depth={0}
                  selectedKey={selectedRoot?.key || null}
                  onSelectRoot={(root) => setSelectedRootKey(root.key)}
                  onOpenSession={(k) => void store.openSession(k)}
                />
              ))}
            </div>
          )}
        </section>

        <section class="xg-surface" style={{ padding: 'var(--xg-pad-card)' }}>
          <SectionHeader
            title="子代理并发甘特时间线"
            subtitle={selectedRoot ? `${selectedRoot.title} · 共 ${selectedRoot.subtree.nodes} 个节点` : '选择左侧 Swarm 根节点查看时间线'}
          />
          {ganttOption ? (
            <EChart
              option={ganttOption}
              height={Math.max(220, Math.min(380, flattenSwarm(selectedRoot!).length * 32 + 56))}
              onPointClick={(params: unknown) => {
                const n = (params as { data?: { node?: SwarmNode } })?.data?.node;
                if (n?.key) void store.openSession(n.key);
              }}
              ariaLabel="Swarm 子代理甘特时间线"
            />
          ) : (
            <EmptyState title="暂无可绘制时间线" hint="当前 Swarm 节点缺少有效时间戳。" />
          )}
        </section>
      </div>

      {/* Full Sessions Directory */}
      <section class="xg-surface" style={{ padding: 'var(--xg-pad-card)' }}>
        <SectionHeader
          title={`会话目录 (${sessions.length})`}
          subtitle="点击任意会话行打开右侧详情抽屉"
          actions={
            <div class="flex items-center gap-1.5 xg-input" style={{ width: '250px' }}>
              <Search size={14} style={{ color: 'var(--xg-fg-muted)' }} />
              <input
                type="text"
                value={q}
                onInput={(ev) => setQ((ev.target as HTMLInputElement).value)}
                placeholder="筛选会话标题、模型或 ID…"
                aria-label="筛选会话"
                style={{
                  width: '100%',
                  border: 0,
                  outline: 'none',
                  background: 'transparent',
                  color: 'var(--xg-fg)',
                  fontSize: 'var(--xg-text-meta)',
                  fontFamily: 'inherit',
                }}
              />
            </div>
          }
        />

        {sessions.length === 0 ? (
          <EmptyState title="暂无匹配会话" hint="清空搜索词或调整顶部筛选条件。" />
        ) : (
          <div class="xg-scroll overflow-x-auto" style={{ maxHeight: '420px' }}>
            <table class="xg-table">
              <thead>
                <tr>
                  <th>槽位</th>
                  <th>会话标题</th>
                  <th>最近模型</th>
                  <th style={{ textAlign: 'right' }}>轮次</th>
                  <th style={{ textAlign: 'right' }}>加权 Decode</th>
                  <th style={{ textAlign: 'right' }}>P50 TTFT</th>
                  <th style={{ textAlign: 'right' }}>缓存命中</th>
                  <th style={{ textAlign: 'right' }}>上下文</th>
                  <th style={{ textAlign: 'right' }}>总 Token</th>
                  <th style={{ textAlign: 'right' }}>单价估算</th>
                  <th style={{ textAlign: 'right' }}>活跃</th>
                </tr>
              </thead>
              <tbody>
                {sessions.map((s) => (
                  <tr
                    key={s.key}
                    data-clickable="true"
                    tabIndex={0}
                    onClick={() => void store.openSession(s.key)}
                    onKeyDown={(ev) => {
                      if (ev.key === 'Enter' || ev.key === ' ') {
                        ev.preventDefault();
                        void store.openSession(s.key);
                      }
                    }}
                  >
                    <td>
                      <StatusTag tone={s.source === 'relay' ? 'relay' : 'official'}>{s.slot}</StatusTag>
                    </td>
                    <td style={{ maxWidth: '280px', overflow: 'hidden', textOverflow: 'ellipsis' }} title={s.title}>
                      {s.title}
                    </td>
                    <td style={{ maxWidth: '175px', overflow: 'hidden', textOverflow: 'ellipsis' }}>{s.latestModel}</td>
                    <td style={{ textAlign: 'right' }}>{fmtInt(s.turnsCount)}</td>
                    <td style={{ textAlign: 'right', fontWeight: 600 }}>{fmtTps(s.weightedDecodeTps)}</td>
                    <td style={{ textAlign: 'right' }}>{fmtSec(s.medianTtftSec)}</td>
                    <td style={{ textAlign: 'right' }}>
                      {fmtPct(s.sessionCacheHitPct, s.totals.inputUncached + s.totals.cacheRead > 0)}
                    </td>
                    <td style={{ textAlign: 'right' }}>
                      {s.contextUsed > 0 ? `${s.contextPercent.toFixed(0)}%` : '—'}
                    </td>
                    <td style={{ textAlign: 'right' }}>{fmtCompact(s.totals.totalTokens)}</td>
                    <td style={{ textAlign: 'right' }}>{fmtUsd(s.totals.costUsd)}</td>
                    <td style={{ textAlign: 'right', color: 'var(--xg-fg-muted)' }}>{fmtRelativeAge(s.updatedAt)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
