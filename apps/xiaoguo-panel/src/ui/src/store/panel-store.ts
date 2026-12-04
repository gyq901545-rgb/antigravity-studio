import { computed, signal } from '@preact/signals';
import { createContext } from 'preact';
import { useContext } from 'preact/hooks';
import { ApiClient, ApiError } from '../api/client';
import { downloadAuthenticatedExport } from '../api/download';
import { TelemetryStream, type ConnectionMode } from '../api/stream';
import type {
  DensityMode,
  FilterState,
  MountOptions,
  RangeKey,
  RouteId,
  SessionDetailResponse,
  SourceFilter,
  SummaryResponse,
  ThemeMode,
} from '../api/types';
import { safeReturnPath } from '../lib/escape';
import { getClientTzOffsetMin } from '../lib/time';

const PREFS_KEY = 'xiaoguo:prefs:v2';
const VALID_ROUTES = new Set<RouteId>(['overview', 'requests', 'cache', 'models', 'usage', 'swarm']);

export interface ToastItem {
  id: number;
  message: string;
  tone: 'info' | 'good' | 'danger';
}

interface StoredPrefs {
  theme?: ThemeMode;
  density?: DensityMode;
  railCollapsed?: boolean;
}

function loadPrefs(): StoredPrefs {
  try {
    const raw = localStorage.getItem(PREFS_KEY);
    return raw ? (JSON.parse(raw) as StoredPrefs) : {};
  } catch {
    return {};
  }
}

function savePrefs(prefs: StoredPrefs): void {
  try {
    localStorage.setItem(PREFS_KEY, JSON.stringify(prefs));
  } catch {
    // ignore storage quota / private mode
  }
}

function detectSystemTheme(): 'dark' | 'light' {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return 'dark';
  return window.matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark';
}

function parseHashState(): { route: RouteId; filters: Partial<FilterState>; session: string | null } {
  if (typeof window === 'undefined') return { route: 'overview', filters: {}, session: null };
  const raw = window.location.hash.replace(/^#\/?/, '');
  const [pathPart, queryPart] = raw.split('?');
  const route: RouteId = VALID_ROUTES.has(pathPart as RouteId) ? (pathPart as RouteId) : 'overview';
  const sp = new URLSearchParams(queryPart || '');
  const filters: Partial<FilterState> = {};
  const source = sp.get('source');
  if (source === 'all' || source === 'official' || source === 'relay') filters.source = source;
  const slot = sp.get('slot');
  if (slot) filters.slot = slot;
  const range = sp.get('range');
  if (range) filters.range = range;
  return { route, filters, session: sp.get('session') };
}

export class PanelStore {
  readonly embed: boolean;
  readonly onClose?: () => void;
  readonly returnUrl: string | null;
  readonly client: ApiClient;
  readonly shadowRoot: ShadowRoot;

  readonly route = signal<RouteId>('overview');
  readonly source = signal<SourceFilter>('all');
  readonly slot = signal<string>('all');
  readonly range = signal<RangeKey>('7d');

  readonly themeMode = signal<ThemeMode>('system');
  readonly systemTheme = signal<'dark' | 'light'>(detectSystemTheme());
  readonly resolvedTheme = computed<'dark' | 'light'>(() =>
    this.themeMode.value === 'system' ? this.systemTheme.value : this.themeMode.value,
  );
  readonly density = signal<DensityMode>('comfortable');
  readonly railCollapsed = signal<boolean>(false);

  readonly summary = signal<SummaryResponse | null>(null);
  readonly summaryLoading = signal<boolean>(true);
  readonly summaryRefreshing = signal<boolean>(false);
  readonly summaryError = signal<{ message: string; status: number; isOffline: boolean } | null>(null);
  readonly lastUpdatedAt = signal<number>(0);
  readonly revision = signal<string>('');
  readonly connectionMode = signal<ConnectionMode>('connecting');

  readonly drawerKey = signal<string | null>(null);
  readonly drawerData = signal<SessionDetailResponse | null>(null);
  readonly drawerLoading = signal<boolean>(false);
  readonly drawerError = signal<string | null>(null);
  readonly drawerTab = signal<'overview' | 'turns' | 'context' | 'cache'>('overview');

  readonly commandOpen = signal<boolean>(false);
  readonly toasts = signal<ToastItem[]>([]);
  readonly clockMs = signal<number>(Date.now());
  readonly dataVersion = signal<number>(0);

  private readonly isVisibleFn: () => boolean;
  private readonly stream: TelemetryStream;
  private readonly cleanups: Array<() => void> = [];
  private toastSeq = 1;
  private destroyed = false;

  constructor(shadowRoot: ShadowRoot, opts: MountOptions = {}) {
    this.shadowRoot = shadowRoot;
    this.embed = Boolean(opts.embed);
    this.onClose = opts.onClose;
    this.isVisibleFn = () => {
      if (typeof document !== 'undefined' && document.hidden) return false;
      if (typeof opts.isVisible === 'function') {
        try {
          return Boolean(opts.isVisible());
        } catch {
          return true;
        }
      }
      return true;
    };

    const sp = typeof window !== 'undefined' ? new URLSearchParams(window.location.search) : new URLSearchParams();
    this.returnUrl = this.embed ? null : safeReturnPath(sp.get('return'));

    this.client = new ApiClient({
      apiBase: opts.apiBase || './',
      getHeaders: opts.getHeaders,
    });

    const prefs = loadPrefs();
    if (prefs.theme === 'dark' || prefs.theme === 'light' || prefs.theme === 'system') this.themeMode.value = prefs.theme;
    if (prefs.density === 'compact' || prefs.density === 'comfortable') this.density.value = prefs.density;
    if (typeof prefs.railCollapsed === 'boolean') this.railCollapsed.value = prefs.railCollapsed;

    if (!this.embed) {
      const initial = parseHashState();
      this.route.value = initial.route;
      if (initial.filters.source) this.source.value = initial.filters.source;
      if (initial.filters.slot) this.slot.value = initial.filters.slot;
      if (initial.filters.range) this.range.value = initial.filters.range;
      if (initial.session) this.drawerKey.value = initial.session;
    }

    this.stream = new TelemetryStream(this.client, {
      onMode: (m) => { this.connectionMode.value = m; },
      onRevision: (rev) => {
        this.revision.value = rev;
        if (this.isVisibleFn()) void this.refreshSummary(true);
      },
      onPollTick: () => { void this.refreshSummary(true); },
      isVisible: this.isVisibleFn,
    });
  }

  start(): void {
    // System theme watcher
    if (typeof window !== 'undefined' && typeof window.matchMedia === 'function') {
      const mq = window.matchMedia('(prefers-color-scheme: light)');
      const onTheme = () => { this.systemTheme.value = mq.matches ? 'light' : 'dark'; };
      mq.addEventListener?.('change', onTheme);
      this.cleanups.push(() => mq.removeEventListener?.('change', onTheme));
    }

    // Standalone URL hash sync
    if (!this.embed && typeof window !== 'undefined') {
      const onHash = () => {
        const next = parseHashState();
        let filterChanged = false;
        if (this.route.value !== next.route) this.route.value = next.route;
        if (next.filters.source && next.filters.source !== this.source.value) { this.source.value = next.filters.source; filterChanged = true; }
        if (next.filters.slot && next.filters.slot !== this.slot.value) { this.slot.value = next.filters.slot; filterChanged = true; }
        if (next.filters.range && next.filters.range !== this.range.value) { this.range.value = next.filters.range; filterChanged = true; }
        if (next.session !== this.drawerKey.value) {
          if (next.session) void this.openSession(next.session, false);
          else this.closeSession(false);
        }
        if (filterChanged) void this.refreshSummary(false);
      };
      window.addEventListener('hashchange', onHash);
      this.cleanups.push(() => window.removeEventListener('hashchange', onHash));
    }

    // Visibility resume refresh
    if (typeof document !== 'undefined') {
      const onVis = () => {
        if (!document.hidden && this.isVisibleFn()) void this.refreshSummary(true);
      };
      document.addEventListener('visibilitychange', onVis);
      this.cleanups.push(() => document.removeEventListener('visibilitychange', onVis));
    }

    // Cmd/Ctrl+K shortcut: bind to ShadowRoot in embed mode (never hijack host shortcuts); window in standalone mode
    if (typeof window !== 'undefined') {
      const target: EventTarget = this.embed ? this.shadowRoot : window;
      const onKey = (ev: Event) => {
        const kev = ev as KeyboardEvent;
        if (!this.isVisibleFn()) return;
        if ((kev.metaKey || kev.ctrlKey) && kev.key.toLowerCase() === 'k') {
          kev.preventDefault();
          kev.stopPropagation();
          this.commandOpen.value = !this.commandOpen.value;
        }
      };
      target.addEventListener('keydown', onKey);
      this.cleanups.push(() => target.removeEventListener('keydown', onKey));
    }

    // Lightweight 1s live timer tick (only read by timer components)
    const timer = setInterval(() => {
      if (!this.destroyed && this.isVisibleFn()) this.clockMs.value = Date.now();
    }, 1000);
    this.cleanups.push(() => clearInterval(timer));

    void this.refreshSummary(false);
    if (this.drawerKey.value) void this.openSession(this.drawerKey.value, false);
    this.stream.start();
  }

  destroy(): void {
    this.destroyed = true;
    this.stream.stop();
    this.client.abortAll();
    for (const fn of this.cleanups) fn();
    this.cleanups.length = 0;
  }

  syncUrl(): void {
    if (this.embed || typeof window === 'undefined') return;
    const sp = new URLSearchParams();
    if (this.source.value !== 'all') sp.set('source', this.source.value);
    if (this.slot.value !== 'all') sp.set('slot', this.slot.value);
    if (this.range.value !== '7d') sp.set('range', this.range.value);
    if (this.drawerKey.value) sp.set('session', this.drawerKey.value);
    const qs = sp.toString();
    const target = `#/${this.route.value}${qs ? `?${qs}` : ''}`;
    if (window.location.hash !== target) {
      window.history.replaceState(null, '', target);
    }
  }

  setRoute(next: RouteId): void {
    if (this.route.value === next) return;
    this.route.value = next;
    this.syncUrl();
  }

  setFilters(patch: Partial<FilterState>): void {
    let changed = false;
    if (patch.source !== undefined && patch.source !== this.source.value) {
      this.source.value = patch.source;
      // Clear incompatible slot when switching source
      if (patch.source === 'relay' && this.slot.value !== 'all' && this.slot.value !== 'relay') {
        this.slot.value = 'all';
      } else if (patch.source === 'official' && this.slot.value === 'relay') {
        this.slot.value = 'all';
      }
      changed = true;
    }
    if (patch.slot !== undefined && patch.slot !== this.slot.value) {
      this.slot.value = patch.slot;
      changed = true;
    }
    if (patch.range !== undefined && patch.range !== this.range.value) {
      this.range.value = patch.range;
      changed = true;
    }
    if (changed) {
      this.syncUrl();
      void this.refreshSummary(false);
    }
  }

  cycleTheme(): void {
    const order: ThemeMode[] = ['system', 'dark', 'light'];
    const idx = order.indexOf(this.themeMode.value);
    this.themeMode.value = order[(idx + 1) % order.length];
    this.persistPrefs();
  }

  setThemeMode(mode: ThemeMode): void {
    this.themeMode.value = mode;
    this.persistPrefs();
  }

  toggleDensity(): void {
    this.density.value = this.density.value === 'compact' ? 'comfortable' : 'compact';
    this.persistPrefs();
  }

  toggleRail(): void {
    this.railCollapsed.value = !this.railCollapsed.value;
    this.persistPrefs();
  }

  private persistPrefs(): void {
    savePrefs({
      theme: this.themeMode.value,
      density: this.density.value,
      railCollapsed: this.railCollapsed.value,
    });
  }

  scopeParams(): Record<string, string | number> {
    return {
      source: this.source.value,
      slot: this.slot.value,
      range: this.range.value,
      tz: getClientTzOffsetMin(),
    };
  }

  async refreshSummary(background = false): Promise<void> {
    if (this.destroyed) return;
    if (!background || !this.summary.value) this.summaryLoading.value = !this.summary.value;
    this.summaryRefreshing.value = true;

    try {
      const res = await this.client.getJson<SummaryResponse>('summary', 'api/v2/summary', this.scopeParams());
      if (!res || this.destroyed) return;
      this.summary.value = res.data;
      this.summaryError.value = null;
      this.lastUpdatedAt.value = Math.round(Date.now() / 1000);
      if (res.data.revision) this.revision.value = res.data.revision;
      if (!res.notModified || !background) this.dataVersion.value += 1;
    } catch (err) {
      if (this.destroyed) return;
      const apiErr = err instanceof ApiError ? err : new ApiError(String(err), 0, true);
      this.summaryError.value = { message: apiErr.message, status: apiErr.status, isOffline: apiErr.isOffline };
      if (apiErr.isOffline) this.connectionMode.value = 'offline';
    } finally {
      if (!this.destroyed) {
        this.summaryLoading.value = false;
        this.summaryRefreshing.value = false;
      }
    }
  }

  async openSession(sessionKey: string, sync = true): Promise<void> {
    this.drawerKey.value = sessionKey;
    this.drawerData.value = null;
    this.drawerError.value = null;
    this.drawerLoading.value = true;
    this.drawerTab.value = 'overview';
    if (sync) this.syncUrl();

    try {
      const res = await this.client.getJson<SessionDetailResponse>(
        'session-detail',
        `api/v2/session/${encodeURIComponent(sessionKey)}`,
      );
      if (!res || this.destroyed) return;
      this.drawerData.value = res.data;
      this.drawerError.value = null;
    } catch (err) {
      if (this.destroyed) return;
      this.drawerError.value = err instanceof Error ? err.message : '加载会话详情失败';
    } finally {
      if (!this.destroyed) this.drawerLoading.value = false;
    }
  }

  closeSession(sync = true): void {
    this.client.abortChannel('session-detail');
    this.drawerKey.value = null;
    this.drawerData.value = null;
    this.drawerError.value = null;
    this.drawerLoading.value = false;
    if (sync) this.syncUrl();
  }

  async exportReport(format: 'csv' | 'md' | 'json', view: 'overview' | 'requests' = 'overview', extra: Record<string, string | number | undefined> = {}): Promise<void> {
    try {
      const filename = await downloadAuthenticatedExport(
        this.client,
        { ...this.scopeParams(), format, view, ...extra },
        `xiaoguo-${view}.${format}`,
      );
      this.pushToast(`已导出 ${filename}`, 'good');
    } catch (err) {
      this.pushToast(err instanceof Error ? err.message : '导出失败', 'danger');
    }
  }

  pushToast(message: string, tone: ToastItem['tone'] = 'info'): void {
    const id = this.toastSeq++;
    this.toasts.value = [...this.toasts.value.slice(-3), { id, message, tone }];
    setTimeout(() => {
      if (!this.destroyed) this.toasts.value = this.toasts.value.filter((t) => t.id !== id);
    }, 3200);
  }
}

export const PanelStoreContext = createContext<PanelStore | null>(null);

export function usePanelStore(): PanelStore {
  const ctx = useContext(PanelStoreContext);
  if (!ctx) throw new Error('usePanelStore must be used inside PanelStoreContext');
  return ctx;
}
