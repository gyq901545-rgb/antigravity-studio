import { useEffect, useRef, useState } from 'preact/hooks';
import {
  Activity,
  ArrowLeft,
  ChevronLeft,
  ChevronRight,
  Cpu,
  Download,
  GitBranch,
  Layers,
  ListFilter,
  Monitor,
  Moon,
  PieChart,
  RefreshCw,
  Rows3,
  Search,
  Sun,
} from 'lucide-preact';
import type { RangeKey, RouteId, SourceFilter } from '../api/types';
import { SegmentedControl } from '../components/Primitives';
import { fmtRelativeAge } from '../lib/time';
import { usePanelStore } from '../store/panel-store';

export const NAV_ITEMS: Array<{ id: RouteId; label: string; short: string; icon: typeof Activity }> = [
  { id: 'overview', label: '总览', short: '总览', icon: Activity },
  { id: 'requests', label: '请求流水', short: '流水', icon: ListFilter },
  { id: 'cache', label: '缓存与上下文', short: '缓存', icon: Layers },
  { id: 'models', label: '模型对比', short: '模型', icon: Cpu },
  { id: 'usage', label: '用量', short: '用量', icon: PieChart },
  { id: 'swarm', label: 'Swarm', short: 'Swarm', icon: GitBranch },
];

const SOURCE_OPTIONS: Array<{ value: SourceFilter; label: string }> = [
  { value: 'all', label: '全部' },
  { value: 'official', label: '官方' },
  { value: 'relay', label: '中转' },
];

const RANGE_OPTIONS: Array<{ value: RangeKey; label: string }> = [
  { value: '1d', label: '24h' },
  { value: '7d', label: '7天' },
  { value: '30d', label: '30天' },
  { value: 'all', label: '全部' },
];

function StatusBeacon() {
  const store = usePanelStore();
  const mode = store.connectionMode.value;
  const updated = store.lastUpdatedAt.value;
  const refreshing = store.summaryRefreshing.value;
  const nowMs = store.clockMs.value;

  const dotColor =
    mode === 'sse'
      ? 'var(--xg-good)'
      : mode === 'polling'
        ? 'var(--xg-info)'
        : mode === 'offline'
          ? 'var(--xg-danger)'
          : 'var(--xg-warn)';
  const label =
    mode === 'sse'
      ? '实时'
      : mode === 'polling'
        ? '轮询'
        : mode === 'offline'
          ? '离线'
          : '连接中';

  return (
    <div
      class="flex items-center gap-1.5 xg-num"
      title={updated ? `最近更新于 ${new Date(updated * 1000).toLocaleTimeString()}` : '等待首次加载'}
      style={{
        height: '32px',
        padding: '0 9px',
        borderRadius: '7px',
        background: 'var(--xg-surface-2)',
        border: '1px solid var(--xg-border)',
        fontSize: 'var(--xg-text-meta)',
        color: 'var(--xg-fg-secondary)',
        whiteSpace: 'nowrap',
      }}
    >
      <span
        style={{
          width: '7px',
          height: '7px',
          borderRadius: '50%',
          background: dotColor,
          flexShrink: 0,
        }}
      />
      <span style={{ color: 'var(--xg-fg)', fontWeight: 500 }}>{label}</span>
      {updated > 0 && (
        <span style={{ color: 'var(--xg-fg-muted)' }}>· {refreshing ? '更新中' : fmtRelativeAge(updated, nowMs)}</span>
      )}
    </div>
  );
}

function ExportMenu() {
  const store = usePanelStore();
  const [open, setOpen] = useState(false);
  const menuRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const onDoc = (ev: MouseEvent) => {
      if (menuRef.current && !ev.composedPath().includes(menuRef.current)) setOpen(false);
    };
    document.addEventListener('mousedown', onDoc);
    return () => document.removeEventListener('mousedown', onDoc);
  }, [open]);

  const run = (format: 'md' | 'csv' | 'json', view: 'overview' | 'requests' = 'overview') => {
    setOpen(false);
    void store.exportReport(format, view);
  };

  return (
    <div ref={menuRef} style={{ position: 'relative' }}>
      <button
        type="button"
        class="xg-btn"
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        title="导出当前筛选范围报告"
      >
        <Download size={14} />
        <span class="hidden sm:inline">导出</span>
      </button>
      {open && (
        <div
          role="menu"
          style={{
            position: 'absolute',
            right: 0,
            top: '36px',
            zIndex: 40,
            minWidth: '176px',
            padding: '5px',
            borderRadius: '9px',
            background: 'var(--xg-surface)',
            border: '1px solid var(--xg-border-strong)',
            boxShadow: 'var(--xg-shadow-lg)',
          }}
        >
          {[
            { label: '模型汇总 (Markdown)', action: () => run('md', 'overview') },
            { label: '模型汇总 (CSV)', action: () => run('csv', 'overview') },
            { label: '请求流水 (CSV)', action: () => run('csv', 'requests') },
            { label: '完整快照 (JSON)', action: () => run('json', 'overview') },
          ].map((item) => (
            <button
              key={item.label}
              type="button"
              role="menuitem"
              onClick={item.action}
              style={{
                width: '100%',
                display: 'block',
                padding: '7px 10px',
                borderRadius: '6px',
                border: 0,
                background: 'transparent',
                color: 'var(--xg-fg)',
                fontSize: 'var(--xg-text-meta)',
                textAlign: 'left',
                cursor: 'pointer',
                fontFamily: 'inherit',
              }}
              onMouseEnter={(e) => { (e.currentTarget as HTMLButtonElement).style.background = 'var(--xg-surface-2)'; }}
              onMouseLeave={(e) => { (e.currentTarget as HTMLButtonElement).style.background = 'transparent'; }}
            >
              {item.label}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

export function TopBar() {
  const store = usePanelStore();
  const slots = store.summary.value?.availableSlots || [];
  const source = store.source.value;
  const visibleSlots = slots.filter((s) => source === 'all' || s.source === source);
  const themeMode = store.themeMode.value;
  const ThemeIcon = themeMode === 'light' ? Sun : themeMode === 'dark' ? Moon : Monitor;
  const themeTitle = themeMode === 'system' ? '主题：跟随系统（点击切换）' : themeMode === 'dark' ? '主题：深色（点击切换）' : '主题：浅色（点击切换）';

  const handleBack = () => {
    if (store.onClose) {
      store.onClose();
    } else if (store.returnUrl) {
      window.location.assign(store.returnUrl);
    }
  };

  return (
    <header
      class="shrink-0 flex flex-wrap items-center justify-between gap-2"
      style={{
        minHeight: '52px',
        padding: '8px 14px',
        borderBottom: '1px solid var(--xg-border)',
        background: 'var(--xg-surface)',
      }}
    >
      <div class="flex items-center gap-2.5 min-w-0">
        {!store.embed && store.returnUrl && (
          <button type="button" class="xg-btn xg-btn-ghost" onClick={handleBack} title="返回原页面">
            <ArrowLeft size={15} />
            <span>返回</span>
          </button>
        )}
        <div class="flex items-center gap-2">
          <span
            aria-hidden="true"
            style={{
              width: '24px',
              height: '24px',
              borderRadius: '6px',
              background: 'var(--xg-accent-soft)',
              border: '1px solid var(--xg-accent-border)',
              display: 'inline-flex',
              alignItems: 'center',
              justifyContent: 'center',
              color: 'var(--xg-accent)',
              flexShrink: 0,
            }}
          >
            <Activity size={14} />
          </span>
          <span style={{ fontWeight: 700, fontSize: '15px', letterSpacing: '-0.02em', color: 'var(--xg-fg)', whiteSpace: 'nowrap' }}>
            小果 TPS
          </span>
        </div>
      </div>

      <div class="flex flex-wrap items-center gap-2">
        <SegmentedControl
          value={source}
          options={SOURCE_OPTIONS}
          onChange={(v) => store.setFilters({ source: v })}
          ariaLabel="来源筛选"
        />

        <select
          class="xg-select"
          aria-label="槽位筛选"
          value={store.slot.value}
          onChange={(ev) => store.setFilters({ slot: (ev.target as HTMLSelectElement).value })}
          style={{ maxWidth: '172px' }}
        >
          <option value="all">全部槽位 ({visibleSlots.length || slots.length})</option>
          {visibleSlots.map((s) => (
            <option key={s.id} value={s.id}>
              {s.id} · {s.surface}{s.isCurrentHost ? ' (本机)' : ''}
            </option>
          ))}
        </select>

        <SegmentedControl
          value={store.range.value}
          options={RANGE_OPTIONS}
          onChange={(v) => store.setFilters({ range: v })}
          ariaLabel="时间窗口"
        />
      </div>

      <div class="flex items-center gap-1.5">
        <StatusBeacon />

        <button
          type="button"
          class="xg-btn"
          onClick={() => { store.commandOpen.value = true; }}
          title="快速跳转与搜索会话 (⌘K / Ctrl+K)"
        >
          <Search size={14} />
          <span class="hidden md:inline" style={{ color: 'var(--xg-fg-muted)' }}>⌘K</span>
        </button>

        <button
          type="button"
          class="xg-btn"
          onClick={() => store.toggleDensity()}
          title={`当前密度：${store.density.value === 'compact' ? '紧凑' : '舒适'}（点击切换）`}
          aria-label="切换信息密度"
        >
          <Rows3 size={14} />
        </button>

        <button type="button" class="xg-btn" onClick={() => store.cycleTheme()} title={themeTitle} aria-label={themeTitle}>
          <ThemeIcon size={14} />
        </button>

        <ExportMenu />

        <button
          type="button"
          class="xg-btn"
          disabled={store.summaryRefreshing.value}
          onClick={() => void store.refreshSummary(false)}
          title="立即刷新遥测数据"
          aria-label="立即刷新"
        >
          <RefreshCw size={14} />
        </button>
      </div>
    </header>
  );
}

export function NavRail() {
  const store = usePanelStore();
  const route = store.route.value;
  const collapsed = store.railCollapsed.value;

  return (
    <aside class="xg-rail flex flex-col justify-between" data-collapsed={collapsed ? 'true' : 'false'}>
      <nav role="tablist" aria-label="主导航" aria-orientation="vertical" class="flex flex-col gap-1" style={{ padding: '10px 8px' }}>
        {NAV_ITEMS.map((item) => {
          const active = route === item.id;
          const Icon = item.icon;
          return (
            <button
              key={item.id}
              type="button"
              role="tab"
              aria-selected={active}
              title={collapsed ? item.label : undefined}
              onClick={() => store.setRoute(item.id)}
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: '10px',
                height: '36px',
                padding: collapsed ? '0' : '0 10px',
                justifyContent: collapsed ? 'center' : 'flex-start',
                borderRadius: '7px',
                border: active ? '1px solid var(--xg-accent-border)' : '1px solid transparent',
                background: active ? 'var(--xg-accent-soft)' : 'transparent',
                color: active ? 'var(--xg-accent-strong)' : 'var(--xg-fg-secondary)',
                fontSize: 'var(--xg-text-body)',
                fontWeight: active ? 600 : 500,
                cursor: 'pointer',
                fontFamily: 'inherit',
                transition: 'background-color var(--xg-dur-fast) var(--xg-ease), color var(--xg-dur-fast) var(--xg-ease)',
              }}
            >
              <Icon size={16} style={{ flexShrink: 0 }} />
              {!collapsed && <span style={{ whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{item.label}</span>}
            </button>
          );
        })}
      </nav>

      <div style={{ padding: '10px 8px', borderTop: '1px solid var(--xg-border)' }}>
        <button
          type="button"
          class="xg-btn xg-btn-ghost w-full"
          style={{ justifyContent: collapsed ? 'center' : 'flex-start' }}
          onClick={() => store.toggleRail()}
          title={collapsed ? '展开导航栏' : '折叠导航栏'}
        >
          {collapsed ? <ChevronRight size={15} /> : <ChevronLeft size={15} />}
          {!collapsed && <span>收起侧栏</span>}
        </button>
      </div>
    </aside>
  );
}

export function BottomTabs() {
  const store = usePanelStore();
  const route = store.route.value;

  return (
    <nav
      role="tablist"
      aria-label="移动端主导航"
      class="xg-bottom-tabs shrink-0 items-center justify-around"
      style={{
        height: '54px',
        paddingBottom: 'env(safe-area-inset-bottom, 0px)',
        borderTop: '1px solid var(--xg-border)',
        background: 'var(--xg-surface)',
      }}
    >
      {NAV_ITEMS.map((item) => {
        const active = route === item.id;
        const Icon = item.icon;
        return (
          <button
            key={item.id}
            type="button"
            role="tab"
            aria-selected={active}
            onClick={() => store.setRoute(item.id)}
            style={{
              flex: 1,
              height: '100%',
              display: 'flex',
              flexDirection: 'column',
              alignItems: 'center',
              justifyContent: 'center',
              gap: '2px',
              border: 0,
              background: 'transparent',
              color: active ? 'var(--xg-accent)' : 'var(--xg-fg-muted)',
              fontSize: '12px',
              fontWeight: active ? 600 : 500,
              cursor: 'pointer',
              fontFamily: 'inherit',
            }}
          >
            <Icon size={17} />
            <span>{item.short}</span>
          </button>
        );
      })}
    </nav>
  );
}
