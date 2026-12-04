import { useEffect, useRef, useState } from 'preact/hooks';
import { ArrowDown, ArrowUp, Columns3, Download, Search } from 'lucide-preact';
import type { RequestLogRow, RequestsResponse } from '../../api/types';
import { EmptyState, ErrorState, SectionHeader, SegmentedControl, StatusTag } from '../../components/Primitives';
import { useVirtualRows } from '../../components/useVirtualizer';
import { fmtCompact, fmtInt, fmtPct, fmtSec, fmtTps, fmtUsd } from '../../lib/format';
import { fmtLocalTime } from '../../lib/time';
import { usePanelStore } from '../../store/panel-store';

type FlagFilter = '' | 'cacheMiss' | 'slowTtft' | 'uncertain' | 'uncalibrated';

interface ColumnDef {
  id: string;
  label: string;
  width: number;
  sortKey?: string;
  align?: 'left' | 'right';
  defaultVisible: boolean;
  render: (r: RequestLogRow) => preact.JSX.Element | string;
}

function isMultiToolTurnAvg(r: RequestLogRow): boolean {
  return r.outlierReason === 'multi_tool_turn_average' || r.reason === 'multi_tool_turn_average';
}

const COLUMNS: ColumnDef[] = [
  {
    id: 'ts',
    label: '时间',
    width: 112,
    sortKey: 'ts',
    defaultVisible: true,
    render: (r) => fmtLocalTime(r.ts),
  },
  {
    id: 'source',
    label: '槽位',
    width: 78,
    defaultVisible: true,
    render: (r) => (
      <span class="flex items-center gap-1">
        <StatusTag tone={r.source === 'relay' ? 'relay' : 'official'}>{r.slot}</StatusTag>
      </span>
    ),
  },
  {
    id: 'model',
    label: '模型',
    width: 162,
    defaultVisible: true,
    render: (r) => <span class="truncate block" title={`${r.provider} · ${r.model}`}>{r.model}</span>,
  },
  {
    id: 'session',
    label: '会话',
    width: 174,
    defaultVisible: true,
    render: (r) => <span class="truncate block" title={r.sessionTitle}>{r.sessionTitle || r.sessionKey}</span>,
  },
  {
    id: 'decodeTps',
    label: 'Decode',
    width: 82,
    sortKey: 'decodeTps',
    align: 'right',
    defaultVisible: true,
    render: (r) => {
      if (isMultiToolTurnAvg(r)) {
        return <span style={{ color: 'var(--xg-fg-muted)' }} title="该轮含多次工具调用，中转站仅上报整轮均速，不计入纯模型 Decode">—</span>;
      }
      if (r.timingUncertain) {
        return <StatusTag tone="warn">异常</StatusTag>;
      }
      return fmtTps(r.decodeTps);
    },
  },
  {
    id: 'e2eTps',
    label: 'E2E',
    width: 86,
    sortKey: 'e2eTps',
    align: 'right',
    defaultVisible: true,
    render: (r) => {
      if (r.e2eTps !== null) return fmtTps(r.e2eTps);
      if (isMultiToolTurnAvg(r) && r.reportedTps > 0) {
        return (
          <span style={{ color: 'var(--xg-fg-muted)' }} title={`含多次工具等待时间的整轮平均速率 (${r.reportedTps} t/s，仅供参考)`}>
            均 {r.reportedTps.toFixed(1)}
          </span>
        );
      }
      return '—';
    },
  },
  {
    id: 'ttftSec',
    label: 'TTFT',
    width: 68,
    sortKey: 'ttftSec',
    align: 'right',
    defaultVisible: true,
    render: (r) => (
      <span style={{ color: r.ttftSec !== null && r.ttftSec >= 10 ? 'var(--xg-warn)' : undefined }}>
        {fmtSec(r.ttftSec)}
      </span>
    ),
  },
  {
    id: 'totalSec',
    label: '总耗时',
    width: 74,
    sortKey: 'totalSec',
    align: 'right',
    defaultVisible: false,
    render: (r) => fmtSec(r.totalSec),
  },
  {
    id: 'cacheHitPct',
    label: '缓存命中',
    width: 76,
    sortKey: 'cacheHitPct',
    align: 'right',
    defaultVisible: true,
    render: (r) => {
      const hasDen = r.inputUncached + r.cacheRead > 0;
      if (!hasDen) return '—';
      const tone = r.cacheHitPct >= 75 ? 'good' : r.cacheHitPct >= 40 ? 'warn' : 'danger';
      return <StatusTag tone={tone}>{fmtPct(r.cacheHitPct)}</StatusTag>;
    },
  },
  {
    id: 'tokens',
    label: '输入 / 缓存 / 输出',
    width: 142,
    sortKey: 'outputTokens',
    align: 'right',
    defaultVisible: true,
    render: (r) => `${fmtCompact(r.inputUncached)} / ${fmtCompact(r.cacheRead)} / ${fmtCompact(r.outputTokens)}`,
  },
  {
    id: 'costUsd',
    label: '估算费用',
    width: 76,
    sortKey: 'costUsd',
    align: 'right',
    defaultVisible: true,
    render: (r) => fmtUsd(r.costUsd),
  },
  {
    id: 'flags',
    label: '标记',
    width: 96,
    defaultVisible: true,
    render: (r) => {
      const multiTool = isMultiToolTurnAvg(r);
      const realUncertain = r.timingUncertain && !multiTool;
      return (
        <span class="flex items-center gap-1">
          {multiTool && <StatusTag tone="neutral">多工具均速</StatusTag>}
          {realUncertain && <StatusTag tone="warn">计时异常</StatusTag>}
          {r.uncalibrated && <StatusTag tone="info">未校准</StatusTag>}
          {r.aggregatedFallback && <StatusTag tone="neutral">聚合×{r.callCount}</StatusTag>}
          {!multiTool && !realUncertain && !r.uncalibrated && !r.aggregatedFallback && (
            <span style={{ color: 'var(--xg-fg-muted)' }}>—</span>
          )}
        </span>
      );
    },
  },
];

export function RequestsPage() {
  const store = usePanelStore();
  const [q, setQ] = useState('');
  const [model, setModel] = useState('');
  const [flag, setFlag] = useState<FlagFilter>('');
  const [sort, setSort] = useState('ts');
  const [dir, setDir] = useState<'asc' | 'desc'>('desc');
  const [visibleCols, setVisibleCols] = useState<Record<string, boolean>>(() =>
    Object.fromEntries(COLUMNS.map((c) => [c.id, c.defaultVisible])),
  );
  const [colMenuOpen, setColMenuOpen] = useState(false);

  const [resp, setResp] = useState<RequestsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState<{ status: number; message: string } | null>(null);

  const scrollRef = useRef<HTMLDivElement | null>(null);
  const source = store.source.value;
  const slot = store.slot.value;
  const range = store.range.value;
  const version = store.dataVersion.value;

  const fetchRows = () => {
    setLoading((prev) => prev || !resp);
    void store.client
      .getJson<RequestsResponse>('requests-table', 'api/v2/requests', {
        ...store.scopeParams(),
        q: q.trim(),
        model,
        flag,
        sort,
        dir,
        limit: 2000,
      })
      .then((res) => {
        if (!res) return;
        setResp(res.data);
        setErr(null);
      })
      .catch((e) => {
        setErr({ status: e?.status || 0, message: e instanceof Error ? e.message : '加载流水失败' });
      })
      .finally(() => setLoading(false));
  };

  useEffect(() => {
    const timer = setTimeout(fetchRows, q ? 140 : 0);
    return () => clearTimeout(timer);
  }, [source, slot, range, version, q, model, flag, sort, dir]);

  const rows = resp?.rows || [];
  const activeColumns = COLUMNS.filter((c) => visibleCols[c.id]);
  const totalWidth = activeColumns.reduce((s, c) => s + c.width, 0);
  const rowHeight = store.density.value === 'compact' ? 32 : 38;

  const { virtualItems, totalSize } = useVirtualRows({
    count: rows.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => rowHeight,
    overscan: 12,
  });

  const toggleSort = (key?: string) => {
    if (!key) return;
    if (sort === key) setDir((d) => (d === 'desc' ? 'asc' : 'desc'));
    else {
      setSort(key);
      setDir('desc');
    }
  };

  return (
    <div class="flex flex-col" style={{ gap: 'var(--xg-gap-grid)', height: '100%' }}>
      <SectionHeader
        title="请求流水"
        subtitle={resp ? `命中 ${fmtInt(resp.total)} 条请求（虚拟滚动渲染），点击任意行查看会话详情` : '正在加载请求流水…'}
        actions={
          <>
            <button
              type="button"
              class="xg-btn"
              onClick={() => void store.exportReport('csv', 'requests', { q: q.trim(), model, flag, sort, dir })}
            >
              <Download size={14} />
              导出当前 CSV
            </button>
            <div style={{ position: 'relative' }}>
              <button type="button" class="xg-btn" onClick={() => setColMenuOpen((v) => !v)}>
                <Columns3 size={14} />
                列显示
              </button>
              {colMenuOpen && (
                <div
                  style={{
                    position: 'absolute',
                    right: 0,
                    top: '36px',
                    zIndex: 30,
                    minWidth: '170px',
                    padding: '8px 10px',
                    borderRadius: '9px',
                    background: 'var(--xg-surface)',
                    border: '1px solid var(--xg-border-strong)',
                    boxShadow: 'var(--xg-shadow-lg)',
                  }}
                >
                  {COLUMNS.map((c) => (
                    <label
                      key={c.id}
                      class="flex items-center gap-2 py-1 cursor-pointer"
                      style={{ fontSize: 'var(--xg-text-meta)', color: 'var(--xg-fg)' }}
                    >
                      <input
                        type="checkbox"
                        checked={Boolean(visibleCols[c.id])}
                        onChange={(ev) =>
                          setVisibleCols((prev) => ({ ...prev, [c.id]: (ev.target as HTMLInputElement).checked }))
                        }
                      />
                      <span>{c.label}</span>
                    </label>
                  ))}
                </div>
              )}
            </div>
          </>
        }
      />

      {/* Filter Toolbar */}
      <div class="xg-surface flex flex-wrap items-center gap-2" style={{ padding: '10px 12px' }}>
        <div class="flex items-center gap-1.5 xg-input" style={{ flex: '1 1 220px', maxWidth: '340px' }}>
          <Search size={14} style={{ color: 'var(--xg-fg-muted)', flexShrink: 0 }} />
          <input
            type="text"
            value={q}
            onInput={(ev) => setQ((ev.target as HTMLInputElement).value)}
            placeholder="搜索会话标题、模型、槽位或 ID…"
            aria-label="搜索请求流水"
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

        <select
          class="xg-select"
          aria-label="按模型筛选"
          value={model}
          onChange={(ev) => setModel((ev.target as HTMLSelectElement).value)}
          style={{ maxWidth: '210px' }}
        >
          <option value="">全部模型 ({resp?.facets.models.length || 0})</option>
          {(resp?.facets.models || []).map((m) => (
            <option key={m.value} value={m.value}>
              {m.value} ({m.count})
            </option>
          ))}
        </select>

        <SegmentedControl<FlagFilter>
          value={flag}
          options={[
            { value: '', label: '全部' },
            { value: 'cacheMiss', label: '低缓存 <50%' },
            { value: 'slowTtft', label: '慢首字 ≥10s' },
            { value: 'uncertain', label: '计时异常' },
            { value: 'uncalibrated', label: '未校准' },
          ]}
          onChange={setFlag}
          ariaLabel="异常标记筛选"
        />
      </div>

      {err ? (
        <ErrorState status={err.status} message={err.message} onRetry={fetchRows} />
      ) : !loading && rows.length === 0 ? (
        <EmptyState
          title="没有符合条件的请求记录"
          hint="尝试清空搜索关键词、切换异常筛选或放宽时间窗口。"
          action={
            <button
              type="button"
              class="xg-btn"
              onClick={() => {
                setQ('');
                setModel('');
                setFlag('');
              }}
            >
              重置本页筛选
            </button>
          }
        />
      ) : (
        <div
          class="xg-surface flex flex-col overflow-hidden"
          style={{ flex: '1 1 460px', minHeight: '420px' }}
        >
          <div ref={scrollRef} class="xg-scroll flex-1 overflow-auto" style={{ position: 'relative' }}>
            <div style={{ minWidth: `${totalWidth}px` }}>
              {/* Sticky header */}
              <div
                role="row"
                style={{
                  position: 'sticky',
                  top: 0,
                  zIndex: 3,
                  display: 'flex',
                  background: 'var(--xg-surface-2)',
                  borderBottom: '1px solid var(--xg-border)',
                  fontSize: 'var(--xg-text-table)',
                  fontWeight: 600,
                  color: 'var(--xg-fg-secondary)',
                }}
              >
                {activeColumns.map((col) => {
                  const sortable = Boolean(col.sortKey);
                  const active = sort === col.sortKey;
                  return (
                    <div
                      key={col.id}
                      role="columnheader"
                      onClick={() => toggleSort(col.sortKey)}
                      style={{
                        width: `${col.width}px`,
                        flexShrink: 0,
                        padding: '9px 10px',
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: col.align === 'right' ? 'flex-end' : 'flex-start',
                        gap: '4px',
                        cursor: sortable ? 'pointer' : 'default',
                        userSelect: 'none',
                        color: active ? 'var(--xg-accent)' : undefined,
                      }}
                    >
                      <span>{col.label}</span>
                      {active && (dir === 'desc' ? <ArrowDown size={12} /> : <ArrowUp size={12} />)}
                    </div>
                  );
                })}
              </div>

              {/* Virtualized body */}
              <div style={{ position: 'relative', height: `${totalSize}px`, width: '100%' }}>
                {virtualItems.map((vItem) => {
                  const r = rows[vItem.index];
                  if (!r) return null;
                  return (
                    <div
                      key={`${r.sessionKey}-${r.stepIndex}-${vItem.index}`}
                      role="row"
                      tabIndex={0}
                      onClick={() => void store.openSession(r.sessionKey)}
                      onKeyDown={(ev) => {
                        if (ev.key === 'Enter' || ev.key === ' ') {
                          ev.preventDefault();
                          void store.openSession(r.sessionKey);
                        }
                      }}
                      class="xg-num"
                      style={{
                        position: 'absolute',
                        top: 0,
                        left: 0,
                        width: '100%',
                        height: `${rowHeight}px`,
                        transform: `translateY(${vItem.start}px)`,
                        display: 'flex',
                        alignItems: 'center',
                        borderBottom: '1px solid var(--xg-divider)',
                        fontSize: 'var(--xg-text-table)',
                        color: 'var(--xg-fg)',
                        cursor: 'pointer',
                      }}
                      onMouseEnter={(e) => { (e.currentTarget as HTMLDivElement).style.background = 'var(--xg-surface-hover)'; }}
                      onMouseLeave={(e) => { (e.currentTarget as HTMLDivElement).style.background = 'transparent'; }}
                    >
                      {activeColumns.map((col) => (
                        <div
                          key={col.id}
                          role="cell"
                          style={{
                            width: `${col.width}px`,
                            flexShrink: 0,
                            padding: '0 10px',
                            overflow: 'hidden',
                            textOverflow: 'ellipsis',
                            whiteSpace: 'nowrap',
                            textAlign: col.align || 'left',
                          }}
                        >
                          {col.render(r)}
                        </div>
                      ))}
                    </div>
                  );
                })}
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
