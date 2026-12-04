import type { ComponentChildren, JSX } from 'preact';
import { AlertTriangle, Inbox, Lock, RefreshCw, WifiOff } from 'lucide-preact';
import type { ToastItem } from '../store/panel-store';

export interface SegOption<T extends string> {
  value: T;
  label: string;
}

export function SegmentedControl<T extends string>({
  value,
  options,
  onChange,
  ariaLabel,
}: {
  value: T;
  options: Array<SegOption<T>>;
  onChange: (next: T) => void;
  ariaLabel: string;
}) {
  return (
    <div class="xg-seg" role="group" aria-label={ariaLabel}>
      {options.map((opt) => (
        <button
          key={opt.value}
          type="button"
          class="xg-seg-btn"
          aria-pressed={value === opt.value}
          onClick={() => onChange(opt.value)}
        >
          {opt.label}
        </button>
      ))}
    </div>
  );
}

export function StatusTag({
  tone,
  children,
}: {
  tone: 'good' | 'warn' | 'danger' | 'info' | 'official' | 'relay' | 'neutral';
  children: ComponentChildren;
}) {
  const styles: Record<typeof tone, { bg: string; fg: string }> = {
    good: { bg: 'var(--xg-good-soft)', fg: 'var(--xg-good)' },
    warn: { bg: 'var(--xg-warn-soft)', fg: 'var(--xg-warn)' },
    danger: { bg: 'var(--xg-danger-soft)', fg: 'var(--xg-danger)' },
    info: { bg: 'var(--xg-info-soft)', fg: 'var(--xg-info)' },
    official: { bg: 'var(--xg-official-soft)', fg: 'var(--xg-official)' },
    relay: { bg: 'var(--xg-relay-soft)', fg: 'var(--xg-relay)' },
    neutral: { bg: 'var(--xg-surface-2)', fg: 'var(--xg-fg-secondary)' },
  };
  const s = styles[tone];
  return (
    <span
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: '4px',
        padding: '2px 7px',
        borderRadius: '5px',
        background: s.bg,
        color: s.fg,
        fontSize: '12px',
        fontWeight: 600,
        lineHeight: 1.3,
        whiteSpace: 'nowrap',
      }}
    >
      {children}
    </span>
  );
}

export function SectionHeader({
  title,
  subtitle,
  actions,
}: {
  title: string;
  subtitle?: string;
  actions?: ComponentChildren;
}) {
  return (
    <div class="flex flex-wrap items-center justify-between gap-2 mb-3">
      <div class="min-w-0">
        <h2
          style={{
            margin: 0,
            fontSize: 'var(--xg-text-heading)',
            fontWeight: 650,
            letterSpacing: '-0.015em',
            color: 'var(--xg-fg)',
            lineHeight: 1.3,
          }}
        >
          {title}
        </h2>
        {subtitle && (
          <p style={{ margin: '2px 0 0', fontSize: 'var(--xg-text-meta)', color: 'var(--xg-fg-muted)' }}>
            {subtitle}
          </p>
        )}
      </div>
      {actions && <div class="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

export function Sparkline({
  values,
  color = 'var(--xg-accent)',
  width = 72,
  height = 24,
}: {
  values: Array<number | null | undefined>;
  color?: string;
  width?: number;
  height?: number;
}) {
  const pts = values.filter((v): v is number => typeof v === 'number' && Number.isFinite(v));
  if (pts.length < 2) return null;
  const min = Math.min(...pts);
  const max = Math.max(...pts);
  const span = max - min || 1;
  const stepX = width / (pts.length - 1);
  const coords = pts.map((v, i) => {
    const x = i * stepX;
    const y = height - 2 - ((v - min) / span) * (height - 4);
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  });
  return (
    <svg
      width={width}
      height={height}
      viewBox={`0 0 ${width} ${height}`}
      aria-hidden="true"
      style={{ display: 'block', flexShrink: 0, overflow: 'visible' }}
    >
      <polyline
        fill="none"
        stroke={color}
        stroke-width="1.75"
        stroke-linecap="round"
        stroke-linejoin="round"
        points={coords.join(' ')}
      />
    </svg>
  );
}

export function EmptyState({
  title,
  hint,
  action,
}: {
  title: string;
  hint: string;
  action?: JSX.Element;
}) {
  return (
    <div
      class="xg-surface flex flex-col items-center justify-center text-center"
      style={{ padding: '40px 24px', minHeight: '180px' }}
    >
      <Inbox size={26} style={{ color: 'var(--xg-fg-muted)', marginBottom: '10px' }} />
      <div style={{ fontWeight: 600, fontSize: 'var(--xg-text-body)', color: 'var(--xg-fg)' }}>{title}</div>
      <p style={{ margin: '6px 0 0', maxWidth: '420px', fontSize: 'var(--xg-text-meta)', color: 'var(--xg-fg-muted)' }}>
        {hint}
      </p>
      {action && <div style={{ marginTop: '14px' }}>{action}</div>}
    </div>
  );
}

export function ErrorState({
  status,
  isOffline,
  message,
  onRetry,
}: {
  status: number;
  isOffline?: boolean;
  message: string;
  onRetry: () => void;
}) {
  const is401 = status === 401;
  const Icon = is401 ? Lock : isOffline ? WifiOff : AlertTriangle;
  const heading = is401
    ? '需要访问令牌认证'
    : isOffline
      ? '无法连接到遥测服务'
      : `遥测接口异常 (HTTP ${status || 500})`;
  const detail = is401
    ? '当前会话未通过 Token 鉴权。请刷新主页面重新登录，或在独立地址中提交访问令牌。'
    : isOffline
      ? '请确认本机 xiaoguo-panel 服务正在运行，网络恢复后将自动重连。'
      : message;

  return (
    <div
      class="xg-surface flex flex-col items-center justify-center text-center"
      style={{ padding: '42px 24px', borderColor: 'var(--xg-danger-soft)' }}
    >
      <Icon size={28} style={{ color: is401 ? 'var(--xg-warn)' : 'var(--xg-danger)', marginBottom: '10px' }} />
      <div style={{ fontWeight: 650, fontSize: 'var(--xg-text-body)', color: 'var(--xg-fg)' }}>{heading}</div>
      <p style={{ margin: '6px 0 0', maxWidth: '460px', fontSize: 'var(--xg-text-meta)', color: 'var(--xg-fg-secondary)' }}>
        {detail}
      </p>
      <div class="flex items-center gap-2" style={{ marginTop: '16px' }}>
        <button type="button" class="xg-btn xg-btn-primary" onClick={onRetry}>
          <RefreshCw size={14} />
          重新加载
        </button>
      </div>
    </div>
  );
}

export function OverviewSkeleton() {
  return (
    <div class="flex flex-col" style={{ gap: 'var(--xg-gap-grid)' }}>
      <div class="grid gap-3" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(185px, 1fr))' }}>
        {Array.from({ length: 6 }).map((_, i) => (
          <div key={i} class="xg-surface" style={{ padding: 'var(--xg-pad-card)', height: '94px' }}>
            <div class="xg-skel" style={{ width: '55%', height: '13px', marginBottom: '12px' }} />
            <div class="xg-skel" style={{ width: '75%', height: '24px' }} />
          </div>
        ))}
      </div>
      <div class="grid gap-3" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(360px, 1fr))' }}>
        {Array.from({ length: 4 }).map((_, i) => (
          <div key={i} class="xg-surface" style={{ padding: 'var(--xg-pad-card)', height: '250px' }}>
            <div class="xg-skel" style={{ width: '40%', height: '14px', marginBottom: '14px' }} />
            <div class="xg-skel" style={{ width: '100%', height: '185px' }} />
          </div>
        ))}
      </div>
    </div>
  );
}

export function ToastStack({ toasts }: { toasts: ToastItem[] }) {
  if (!toasts.length) return null;
  return (
    <div
      role="status"
      aria-live="polite"
      style={{
        position: 'absolute',
        right: '16px',
        bottom: '16px',
        zIndex: 60,
        display: 'flex',
        flexDirection: 'column',
        gap: '8px',
        pointerEvents: 'none',
      }}
    >
      {toasts.map((t) => (
        <div
          key={t.id}
          style={{
            padding: '9px 14px',
            borderRadius: '8px',
            background: 'var(--xg-surface-3)',
            border: `1px solid ${t.tone === 'danger' ? 'var(--xg-danger)' : t.tone === 'good' ? 'var(--xg-good)' : 'var(--xg-border-strong)'}`,
            color: 'var(--xg-fg)',
            fontSize: 'var(--xg-text-meta)',
            fontWeight: 500,
            boxShadow: 'var(--xg-shadow-lg)',
          }}
        >
          {t.message}
        </div>
      ))}
    </div>
  );
}
