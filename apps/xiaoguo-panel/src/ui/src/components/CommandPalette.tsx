import { useEffect, useRef, useState } from 'preact/hooks';
import {
  Activity,
  Cpu,
  GitBranch,
  Layers,
  ListFilter,
  PieChart,
  Search,
  Server,
  X,
} from 'lucide-preact';
import type { RouteId, SessionSummary, SessionsResponse } from '../api/types';
import { fmtCompact, fmtTps } from '../lib/format';
import { fmtRelativeAge } from '../lib/time';
import { usePanelStore } from '../store/panel-store';

const NAV_COMMANDS: Array<{ id: RouteId; label: string; desc: string; icon: typeof Activity }> = [
  { id: 'overview', label: '总览仪表舱', desc: 'KPI、此刻状态与四图联动', icon: Activity },
  { id: 'requests', label: '请求流水', desc: '虚拟滚动全量请求与异常筛选', icon: ListFilter },
  { id: 'cache', label: '缓存与上下文', desc: '掉缓存归因、槽位配额、10 通道拆解', icon: Layers },
  { id: 'models', label: '模型对比与衰减', desc: 'TPS×TTFT 气泡图与上下文衰减曲线', icon: Cpu },
  { id: 'usage', label: '用量与热力图', desc: 'Token 趋势、模型排行与本地时区日历', icon: PieChart },
  { id: 'swarm', label: 'Swarm 链路追踪', desc: '父子代理树与并发甘特时间线', icon: GitBranch },
];

export function CommandPalette() {
  const store = usePanelStore();
  const open = store.commandOpen.value;
  const [query, setQuery] = useState('');
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [loading, setLoading] = useState(false);
  const [selectedIdx, setSelectedIdx] = useState(0);
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (!open) {
      setQuery('');
      setSelectedIdx(0);
      return;
    }
    setTimeout(() => inputRef.current?.focus(), 20);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    let alive = true;
    const timer = setTimeout(() => {
      setLoading(true);
      void store.client
        .getJson<SessionsResponse>('cmd-sessions', 'api/v2/sessions', {
          ...store.scopeParams(),
          q: query.trim(),
          limit: 12,
        })
        .then((res) => {
          if (alive && res) setSessions(res.data.rows);
        })
        .catch(() => {})
        .finally(() => {
          if (alive) setLoading(false);
        });
    }, 90);
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [open, query, store]);

  if (!open) return null;

  const q = query.trim().toLowerCase();
  const matchedRoutes = NAV_COMMANDS.filter((c) => !q || c.label.toLowerCase().includes(q) || c.desc.toLowerCase().includes(q));
  const matchedSlots = (store.summary.value?.availableSlots || []).filter(
    (s) => !q || s.id.toLowerCase().includes(q) || s.surface.toLowerCase().includes(q),
  );

  type Entry =
    | { kind: 'route'; id: RouteId; label: string; sub: string; icon: typeof Activity }
    | { kind: 'slot'; id: string; label: string; sub: string }
    | { kind: 'session'; row: SessionSummary };

  const items: Entry[] = [
    ...matchedRoutes.map((r) => ({ kind: 'route' as const, id: r.id, label: r.label, sub: r.desc, icon: r.icon })),
    ...matchedSlots.slice(0, 6).map((s) => ({
      kind: 'slot' as const,
      id: s.id,
      label: `切换槽位：${s.id}`,
      sub: `${s.source === 'relay' ? '中转站' : '官方'} · ${s.surface}`,
    })),
    ...sessions.map((row) => ({ kind: 'session' as const, row })),
  ];

  const runEntry = (entry: Entry) => {
    store.commandOpen.value = false;
    if (entry.kind === 'route') store.setRoute(entry.id);
    else if (entry.kind === 'slot') store.setFilters({ slot: entry.id });
    else void store.openSession(entry.row.key);
  };

  return (
    <div
      style={{
        position: 'absolute',
        inset: 0,
        zIndex: 55,
        background: 'var(--xg-scrim)',
        display: 'flex',
        alignItems: 'flex-start',
        justifyContent: 'center',
        paddingTop: 'min(12vh, 84px)',
      }}
      onClick={(ev) => {
        if (ev.target === ev.currentTarget) store.commandOpen.value = false;
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label="快速跳转命令面板"
        style={{
          width: 'min(580px, 92%)',
          maxHeight: '72vh',
          display: 'flex',
          flexDirection: 'column',
          background: 'var(--xg-surface)',
          border: '1px solid var(--xg-border-strong)',
          borderRadius: '12px',
          boxShadow: 'var(--xg-shadow-lg)',
          overflow: 'hidden',
        }}
        onKeyDown={(ev) => {
          if (ev.key === 'Escape') {
            ev.stopPropagation();
            store.commandOpen.value = false;
          } else if (ev.key === 'ArrowDown') {
            ev.preventDefault();
            setSelectedIdx((i) => Math.min(Math.max(0, items.length - 1), i + 1));
          } else if (ev.key === 'ArrowUp') {
            ev.preventDefault();
            setSelectedIdx((i) => Math.max(0, i - 1));
          } else if (ev.key === 'Enter' && items[selectedIdx]) {
            ev.preventDefault();
            runEntry(items[selectedIdx]);
          }
        }}
      >
        <div class="flex items-center gap-2" style={{ padding: '10px 14px', borderBottom: '1px solid var(--xg-border)' }}>
          <Search size={16} style={{ color: 'var(--xg-fg-muted)', flexShrink: 0 }} />
          <input
            ref={inputRef}
            type="text"
            value={query}
            onInput={(ev) => {
              setQuery((ev.target as HTMLInputElement).value);
              setSelectedIdx(0);
            }}
            placeholder="搜索会话标题、模型、ID，或跳转页面/槽位…"
            style={{
              flex: 1,
              border: 0,
              outline: 'none',
              background: 'transparent',
              color: 'var(--xg-fg)',
              fontSize: 'var(--xg-text-body)',
              fontFamily: 'inherit',
            }}
          />
          <button
            type="button"
            class="xg-btn xg-btn-ghost"
            style={{ height: '26px', padding: '0 6px' }}
            onClick={() => { store.commandOpen.value = false; }}
            aria-label="关闭命令面板"
          >
            <X size={14} />
          </button>
        </div>

        <div class="xg-scroll overflow-y-auto" style={{ padding: '6px' }}>
          {items.length === 0 ? (
            <div style={{ padding: '24px', textAlign: 'center', color: 'var(--xg-fg-muted)', fontSize: 'var(--xg-text-meta)' }}>
              {loading ? '正在检索会话…' : '没有匹配的页面、槽位或会话'}
            </div>
          ) : (
            items.map((entry, idx) => {
              const active = idx === selectedIdx;
              const key = entry.kind === 'session' ? `s:${entry.row.key}` : `${entry.kind}:${entry.id}`;
              return (
                <button
                  key={key}
                  type="button"
                  onMouseEnter={() => setSelectedIdx(idx)}
                  onClick={() => runEntry(entry)}
                  style={{
                    width: '100%',
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    gap: '10px',
                    padding: '8px 10px',
                    borderRadius: '7px',
                    border: 0,
                    background: active ? 'var(--xg-surface-2)' : 'transparent',
                    color: 'var(--xg-fg)',
                    cursor: 'pointer',
                    textAlign: 'left',
                    fontFamily: 'inherit',
                  }}
                >
                  <div class="flex items-center gap-2.5 min-w-0">
                    {entry.kind === 'route' && <entry.icon size={15} style={{ color: 'var(--xg-accent)', flexShrink: 0 }} />}
                    {entry.kind === 'slot' && <Server size={15} style={{ color: 'var(--xg-official)', flexShrink: 0 }} />}
                    {entry.kind === 'session' && (
                      <span
                        style={{
                          width: '7px',
                          height: '7px',
                          borderRadius: '50%',
                          background: entry.row.source === 'relay' ? 'var(--xg-relay)' : 'var(--xg-official)',
                          flexShrink: 0,
                        }}
                      />
                    )}
                    <div class="min-w-0">
                      <div
                        style={{
                          fontSize: 'var(--xg-text-meta)',
                          fontWeight: 550,
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                          whiteSpace: 'nowrap',
                        }}
                      >
                        {entry.kind === 'session' ? entry.row.title : entry.label}
                      </div>
                      <div
                        class="xg-num"
                        style={{
                          fontSize: '12px',
                          color: 'var(--xg-fg-muted)',
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                          whiteSpace: 'nowrap',
                        }}
                      >
                        {entry.kind === 'session'
                          ? `${entry.row.slot} · ${entry.row.latestModel} · ${fmtTps(entry.row.weightedDecodeTps)} · ${fmtCompact(entry.row.totals.totalTokens)} tok`
                          : entry.sub}
                      </div>
                    </div>
                  </div>
                  {entry.kind === 'session' && (
                    <span class="xg-num shrink-0" style={{ fontSize: '12px', color: 'var(--xg-fg-muted)' }}>
                      {fmtRelativeAge(entry.row.updatedAt)}
                    </span>
                  )}
                </button>
              );
            })
          )}
        </div>
      </div>
    </div>
  );
}
