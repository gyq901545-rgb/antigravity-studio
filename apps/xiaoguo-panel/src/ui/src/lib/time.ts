const SHORT_TIME_FMT = new Intl.DateTimeFormat('zh-CN', {
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hour12: false,
});

const SHORT_HM_FMT = new Intl.DateTimeFormat('zh-CN', {
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  hour12: false,
});

export function getClientTzOffsetMin(): number {
  return new Date().getTimezoneOffset();
}

export function fmtLocalTime(tsSec: number | null | undefined, withSeconds = true): string {
  if (!tsSec || !Number.isFinite(tsSec)) return '—';
  const d = new Date(tsSec * 1000);
  return (withSeconds ? SHORT_TIME_FMT : SHORT_HM_FMT).format(d);
}

export function fmtRelativeAge(tsSec: number | null | undefined, nowMs = Date.now()): string {
  if (!tsSec || !Number.isFinite(tsSec)) return '—';
  const diffSec = Math.max(0, Math.floor(nowMs / 1000 - tsSec));
  if (diffSec < 5) return '刚刚';
  if (diffSec < 60) return `${diffSec} 秒前`;
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)} 分钟前`;
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)} 小时前`;
  return `${Math.floor(diffSec / 86400)} 天前`;
}

export function fmtCountdown(sec: number): string {
  const s = Math.max(0, Math.round(sec));
  if (s <= 0) return '已冷';
  const m = Math.floor(s / 60);
  const r = s % 60;
  return m > 0 ? `${m}m ${String(r).padStart(2, '0')}s` : `${r}s`;
}

export function computeLiveWarmth(
  warmth: { lastActivityTs?: number; estimatedWindowSec: number; remainingSec?: number } | null | undefined,
  nowMs: number,
): { remainingSec: number; status: 'warm' | 'expiring' | 'cold' } {
  if (!warmth) return { remainingSec: 0, status: 'cold' };
  const remainingSec = warmth.lastActivityTs
    ? Math.max(0, Math.round(warmth.estimatedWindowSec - (nowMs / 1000 - warmth.lastActivityTs)))
    : Math.max(0, warmth.remainingSec || 0);
  const status = remainingSec <= 0 ? 'cold' : remainingSec <= 60 ? 'expiring' : 'warm';
  return { remainingSec, status };
}
