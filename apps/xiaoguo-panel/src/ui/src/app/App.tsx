import { CommandPalette } from '../components/CommandPalette';
import { ErrorState, OverviewSkeleton, ToastStack } from '../components/Primitives';
import { CacheContextPage } from '../features/cache/CacheContextPage';
import { ModelsPage } from '../features/models/ModelsPage';
import { OverviewPage } from '../features/overview/OverviewPage';
import { RequestsPage } from '../features/requests/RequestsPage';
import { SessionDrawer } from '../features/session-drawer/SessionDrawer';
import { SwarmPage } from '../features/swarm/SwarmPage';
import { UsagePage } from '../features/usage/UsagePage';
import { PanelStoreContext, type PanelStore } from '../store/panel-store';
import { BottomTabs, NavRail, TopBar } from './Shell';

function ActiveView({ store }: { store: PanelStore }) {
  const route = store.route.value;
  const summary = store.summary.value;
  const loading = store.summaryLoading.value;
  const error = store.summaryError.value;

  if (route === 'requests') return <RequestsPage />;
  if (route === 'swarm') return <SwarmPage />;

  if (loading && !summary) return <OverviewSkeleton />;
  if (error && !summary) {
    return (
      <ErrorState
        status={error.status}
        isOffline={error.isOffline}
        message={error.message}
        onRetry={() => void store.refreshSummary(false)}
      />
    );
  }
  if (!summary) return <OverviewSkeleton />;

  if (route === 'cache') return <CacheContextPage data={summary} />;
  if (route === 'models') return <ModelsPage data={summary} />;
  if (route === 'usage') return <UsagePage data={summary} />;
  return <OverviewPage data={summary} />;
}

export function App({ store }: { store: PanelStore }) {
  const theme = store.resolvedTheme.value;
  const density = store.density.value;
  const staleError = store.summary.value && store.summaryError.value ? store.summaryError.value : null;

  return (
    <PanelStoreContext.Provider value={store}>
      <div class="xg-root" data-theme={theme} data-density={density} tabIndex={-1} style={{ outline: 'none' }}>
        <TopBar />

        <div class="flex flex-1 min-h-0 overflow-hidden">
          <NavRail />

          <main class="xg-scroll flex-1 min-w-0 overflow-y-auto" style={{ padding: 'var(--xg-pad-card)' }}>
            {staleError && (
              <div
                role="alert"
                class="flex items-center justify-between gap-2 mb-3"
                style={{
                  padding: '8px 12px',
                  borderRadius: '8px',
                  background: 'var(--xg-warn-soft)',
                  border: '1px solid var(--xg-warn)',
                  color: 'var(--xg-fg)',
                  fontSize: 'var(--xg-text-meta)',
                }}
              >
                <span>最近一次刷新失败（当前显示上次缓存数据）：{staleError.message}</span>
                <button type="button" class="xg-btn" onClick={() => void store.refreshSummary(false)}>
                  重试
                </button>
              </div>
            )}

            <ActiveView store={store} />
          </main>
        </div>

        <BottomTabs />
        <SessionDrawer />
        <CommandPalette />
        <ToastStack toasts={store.toasts.value} />
      </div>
    </PanelStoreContext.Provider>
  );
}
