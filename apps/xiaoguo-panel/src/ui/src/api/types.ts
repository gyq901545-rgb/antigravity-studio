export type SourceFilter = 'all' | 'official' | 'relay';
export type RangeKey = '1d' | '7d' | '30d' | '90d' | 'all' | string;
export type ThemeMode = 'system' | 'dark' | 'light';
export type DensityMode = 'comfortable' | 'compact';
export type RouteId = 'overview' | 'requests' | 'cache' | 'models' | 'usage' | 'swarm';

export interface MountOptions {
  apiBase?: string;
  embed?: boolean;
  getHeaders?: () => Record<string, string>;
  isVisible?: () => boolean;
  onClose?: () => void;
}

export interface FilterState {
  source: SourceFilter;
  slot: string;
  range: RangeKey;
}

export interface MountHandle {
  refresh: () => void;
  destroy: () => void;
  setFilters: (patch: Partial<FilterState>) => void;
}

export interface AvailableSlot {
  id: string;
  surface: string;
  source: 'official' | 'relay';
  isCurrentHost?: boolean;
}

export interface KpiSummary {
  medianDecodeTps: number | null;
  medianVisibleDecodeTps: number | null;
  medianE2eTps: number | null;
  p50TtftSec: number | null;
  cacheHitPct: number;
  totalCalls: number;
  activeSessions: number;
  inputUncached: number;
  cacheRead: number;
  outputTokens: number;
  thinkingTokens: number | null;
  totalTokens: number;
  costUsd: number;
  savedUsd: number;
  costBasis?: string;
}

export interface WindowKpis {
  medianDecodeTps: number | null;
  medianE2eTps: number | null;
  p50TtftSec: number | null;
  cacheHitPct: number | null;
  totalCalls: number;
  totalTokens: number;
  costUsd: number;
}

export interface ModelRow {
  canonicalModel: string;
  label: string;
  family: string;
  provider: string;
  source: 'official' | 'relay';
  calls: number;
  timedCalls: number;
  hasAggregatedFallback: boolean;
  medianDecodeTps: number | null;
  medianVisibleDecodeTps: number | null;
  weightedDecodeTps: number | null;
  medianE2eTps: number | null;
  avgTtftSec: number | null;
  p50TtftSec: number | null;
  cacheHitPct: number;
  inputUncached: number;
  cacheRead: number;
  output: number;
  thinking: number | null;
  totalTokens: number;
  costUsd: number;
  savedUsd: number;
}

export interface SlotRow {
  slot: string;
  source: 'official' | 'relay';
  calls: number;
  totalTokens: number;
  output: number;
  costUsd: number;
  medianDecodeTps: number | null;
}

export interface HeatmapDay {
  date: string;
  tokens: number;
  output: number;
  calls: number;
  costUsd: number;
}

export interface ContextDecayBucket {
  id: string;
  label: string;
  samples: number;
  medianDecodeTps: number | null;
  medianTtftSec: number | null;
}

export interface ContextDecaySeries {
  key: string;
  source: 'official' | 'relay';
  label: string;
  samplesCount: number;
  tpsDecayPct: number | null;
  buckets: ContextDecayBucket[];
  points: Array<{ contextTokens: number; decodeTps: number | null; ttftSec: number | null; ts: number }>;
}

export interface UsageTrendBucket {
  key: string;
  label: string;
  inputUncached: number;
  cacheRead: number;
  output: number;
  totalTokens: number;
  costUsd: number;
  calls: number;
  cacheHitPct: number;
}

export interface TimelinePoint {
  ts: number;
  sessionKey: string;
  stepIndex: number;
  slot: string;
  source: 'official' | 'relay';
  model: string;
  decodeTps: number | null;
  rawDecodeTps: number | null;
  e2eTps: number | null;
  ttftSec: number | null;
  cacheHitPct: number | null;
  outputTokens: number;
  contextTokens: number;
  timingUncertain: boolean;
  uncalibrated: boolean;
  compacted: boolean;
  reason: string;
}

export interface CacheDiagnosticRow {
  requestId?: string;
  observedAt: number;
  slot: string;
  model: string;
  role?: string;
  nativeSid?: string;
  cacheHitPct: number;
  inputUncached: number;
  cacheRead: number;
  output?: number;
  idleSeconds?: number | null;
  rootCause: string;
  severity?: string;
  detail?: string;
}

export interface QuotaGroupItem {
  label?: string;
  name?: string;
  model?: string;
  remainingFraction?: number | null;
  remainingPct?: number | null;
  resetTime?: string | null;
  resetAt?: number | null;
}

export interface QuotaSnapshot {
  slot: string;
  ts?: number;
  groups?: QuotaGroupItem[];
  model?: string;
  remainingPct?: number | null;
  label?: string;
  status?: string;
}

export interface ActiveRequest {
  requestId: string;
  slot: string;
  nativeSid: string;
  parentRequestId: string;
  role: string;
  startedAt: number;
  elapsedSec: number;
}

export interface DiagnosticsBundle {
  available: boolean;
  cacheSummary: {
    totalObserved: number;
    dropsCount: number;
    byCause: Record<string, number>;
  };
  cacheDiagnostics: CacheDiagnosticRow[];
  quotaSnapshots: QuotaSnapshot[];
  activeRequests: ActiveRequest[];
}

export interface ContextChannel {
  key: string;
  label: string;
  tokens: number;
  kind: 'measured' | 'estimated' | 'unavailable';
  color: string;
  pctOfUsed: number;
  pctOfLimit: number;
}

export interface ContextChannelsData {
  available: boolean;
  hasMeasuredTranscript?: boolean;
  sessionKey?: string;
  sessionTitle?: string;
  totalContext: number;
  compactionLimit: number;
  channels: ContextChannel[];
}

export interface CacheWarmth {
  modelLabel: string;
  lastActivityTs?: number;
  estimatedWindowSec: number;
  lastHitPct: number;
  remainingSec: number;
  status: 'warm' | 'expiring' | 'cold';
}

export interface HotSession {
  key: string;
  title: string;
  slot: string;
  source: 'official' | 'relay';
  status: string;
  latestModel: string;
  updatedAt: number;
  sessionCacheHitPct: number;
  contextPercent: number;
  cacheWarmth: CacheWarmth;
}

export interface SummaryResponse {
  generatedAt: number;
  revision: string;
  filters: { slot: string; source: SourceFilter; rangeDays: number; tzOffsetMin: number };
  kpis: KpiSummary;
  previousKpis: WindowKpis | null;
  models: ModelRow[];
  slots: SlotRow[];
  heatmap: HeatmapDay[];
  contextDecay: ContextDecaySeries[];
  usageTrend: UsageTrendBucket[];
  timeline: TimelinePoint[];
  availableSlots: AvailableSlot[];
  diagnostics: DiagnosticsBundle;
  hotSessions: HotSession[];
  latestContextChannels: ContextChannelsData;
  sessionsCount: number;
  warnings: Array<{ source?: string; file?: string; error: string }>;
  warningsCount: number;
}

export interface RequestLogRow {
  ts: number;
  sessionKey: string;
  sessionTitle: string;
  slot: string;
  source: 'official' | 'relay';
  provider: string;
  model: string;
  stepIndex: number;
  inputUncached: number;
  cacheRead: number;
  cacheAttributed: boolean;
  outputTokens: number;
  thinkingTokens: number | null;
  hasThinkingSplit: boolean;
  cacheHitPct: number;
  ttftSec: number | null;
  streamSec: number | null;
  totalSec: number | null;
  decodeTps: number | null;
  visibleDecodeTps: number | null;
  e2eTps: number | null;
  reportedTps: number;
  tpsKind: string;
  toolsCount: number;
  reason: string;
  costUsd: number;
  timingUncertain: boolean;
  uncalibrated: boolean;
  outlierReason: string;
  aggregatedFallback: boolean;
  callCount: number;
}

export interface FacetItem {
  value: string;
  count: number;
}

export interface RequestsResponse {
  generatedAt: number;
  revision: string;
  total: number;
  offset: number;
  limit: number;
  rows: RequestLogRow[];
  facets: {
    models: FacetItem[];
    providers: FacetItem[];
    slots: FacetItem[];
  };
}

export interface SessionSummary {
  key: string;
  sessionId: string;
  title: string;
  slot: string;
  source: 'official' | 'relay';
  agentName: string;
  parentSessionId: string;
  nestingDepth: number;
  status: string;
  startedAt?: number;
  updatedAt: number;
  latestModel: string;
  latestCanonicalModel: string;
  latestDecodeTps: number | null;
  latestVisibleDecodeTps: number | null;
  latestE2eTps: number | null;
  latestTimingUncertain: boolean;
  latestUncalibrated: boolean;
  latestTimingReason: string;
  aggregatedFallback: boolean;
  medianDecodeTps: number | null;
  medianVisibleDecodeTps: number | null;
  weightedDecodeTps: number | null;
  medianE2eTps: number | null;
  weightedE2eTps: number | null;
  peakDecodeTps: number | null;
  latestTtftSec: number | null;
  medianTtftSec: number | null;
  latestCacheHitPct: number;
  sessionCacheHitPct: number;
  contextUsed: number;
  compactionLimit: number;
  contextPercent: number;
  compactionCount: number;
  cacheWarmth: CacheWarmth | null;
  turnsCount: number;
  totals: {
    inputUncached: number;
    cacheRead: number;
    output: number;
    thinking: number | null;
    visible: number | null;
    totalTokens: number;
    costUsd: number;
    savedUsd: number;
  };
}

export interface SessionsResponse {
  total: number;
  rows: SessionSummary[];
}

export interface SwarmNode {
  key: string;
  title: string;
  agentName: string;
  slot: string;
  source: 'official' | 'relay';
  status: string;
  startedAt: number;
  updatedAt: number;
  turnsCount: number;
  latestModel: string;
  weightedDecodeTps: number | null;
  medianTtftSec: number | null;
  sessionCacheHitPct: number;
  totalTokens: number;
  costUsd: number;
  subtree: {
    totalTokens: number;
    costUsd: number;
    nodes: number;
    startedAt: number;
    endedAt: number;
  };
  children: SwarmNode[];
}

export interface SwarmResponse {
  roots: SwarmNode[];
}

export interface SessionTurn {
  ts: number;
  stepIndex: number;
  modelLabel: string;
  decodeTps: number;
  visibleDecodeTps: number | null;
  e2eTps: number;
  ttftSec: number;
  streamSec: number;
  inputUncached: number;
  cacheRead: number;
  outputTokens: number;
  thinkingTokens: number | null;
  visibleTokens: number | null;
  hasThinkingSplit: boolean;
  cacheHitPct: number;
  costUsd: number;
  eligibleDecode: boolean;
  eligibleE2e: boolean;
  timingUncertain: boolean;
  uncalibrated: boolean;
  compacted: boolean;
  postCompactContext?: number;
  ctxInputUncached?: number;
  ctxCacheRead?: number;
  outlierReason?: string;
  reason?: string;
}

export interface SessionDetailResponse {
  summary: SessionSummary;
  turns: SessionTurn[];
  contextChannels: ContextChannelsData;
}
