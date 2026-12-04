const INT_FMT = new Intl.NumberFormat('zh-CN');

export function fmtCompact(n: number | null | undefined): string {
  if (n === null || n === undefined || !Number.isFinite(n)) return '—';
  const abs = Math.abs(n);
  if (abs >= 1e9) return `${(n / 1e9).toFixed(2)}B`;
  if (abs >= 1e6) return `${(n / 1e6).toFixed(2)}M`;
  if (abs >= 1e3) return `${(n / 1e3).toFixed(1)}k`;
  return INT_FMT.format(Math.round(n));
}

export function fmtInt(n: number | null | undefined): string {
  if (n === null || n === undefined || !Number.isFinite(n)) return '—';
  return INT_FMT.format(Math.round(n));
}

export function fmtTps(n: number | null | undefined): string {
  if (n === null || n === undefined || !Number.isFinite(n)) return '—';
  return `${n.toFixed(1)} t/s`;
}

export function fmtSec(n: number | null | undefined): string {
  if (n === null || n === undefined || !Number.isFinite(n)) return '—';
  if (n >= 60) {
    const m = Math.floor(n / 60);
    const s = Math.round(n % 60);
    return `${m}m ${s}s`;
  }
  return `${n.toFixed(2)}s`;
}

export function fmtPct(n: number | null | undefined, hasDenominator = true): string {
  if (!hasDenominator || n === null || n === undefined || !Number.isFinite(n)) return '—';
  return `${n.toFixed(1)}%`;
}

export function fmtUsd(n: number | null | undefined): string {
  if (n === null || n === undefined || !Number.isFinite(n)) return '—';
  if (n === 0) return '$0.00';
  if (Math.abs(n) < 0.01) return `$${n.toFixed(4)}`;
  return `$${n.toFixed(2)}`;
}

export function fmtDelta(
  current: number | null | undefined,
  previous: number | null | undefined,
  opts: { lowerIsBetter?: boolean; suffix?: string } = {},
): { text: string; tone: 'good' | 'danger' | 'neutral' } | null {
  if (current === null || current === undefined || previous === null || previous === undefined) return null;
  if (!Number.isFinite(current) || !Number.isFinite(previous) || previous === 0) return null;
  const pct = ((current - previous) / Math.abs(previous)) * 100;
  if (Math.abs(pct) < 0.5) return { text: '持平', tone: 'neutral' };
  const sign = pct > 0 ? '+' : '';
  const good = opts.lowerIsBetter ? pct < 0 : pct > 0;
  return {
    text: `${sign}${pct.toFixed(0)}%${opts.suffix || ''}`,
    tone: good ? 'good' : 'danger',
  };
}

export function fmtSlotLabel(slot: string): string {
  if (!slot || slot === 'all') return '全部槽位';
  if (slot === 'relay') return 'Relay 中转';
  return slot;
}

export function fmtSourceLabel(source: string): string {
  if (source === 'official') return '官方';
  if (source === 'relay') return '中转';
  return '全部';
}
