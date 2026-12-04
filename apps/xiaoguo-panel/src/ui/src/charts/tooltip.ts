import { escapeHtml } from '../lib/escape';

export interface TooltipLine {
  label: string;
  value: string;
  color?: string;
}

const SAFE_COLOR_RE = /^(?:#[0-9a-fA-F]{3,8}|rgba?\([\d.,\s%]+\)|var\(--xg-[a-z0-9-]+\))$/;

function safeColor(color?: string): string {
  if (!color || !SAFE_COLOR_RE.test(color.trim())) return '#14b8a6';
  return color.trim();
}

/**
 * Single audited HTML generator for ECharts tooltips.
 * Every user/telemetry string is escaped via `escapeHtml`; dot colors are regex-validated.
 */
export function buildTooltipHtml(title: string, lines: TooltipLine[], note?: string): string {
  const head = `<div style="font-weight:600;margin-bottom:6px;font-size:12.5px;line-height:1.35">${escapeHtml(title)}</div>`;
  const rows = lines
    .map((row) => {
      const dot = row.color
        ? `<span style="display:inline-block;width:7px;height:7px;border-radius:50%;background:${safeColor(row.color)};margin-right:6px;flex-shrink:0"></span>`
        : '';
      return `<div style="display:flex;align-items:center;justify-content:space-between;gap:14px;font-size:12px;line-height:1.55;font-variant-numeric:tabular-nums">`
        + `<span style="display:inline-flex;align-items:center;opacity:.82">${dot}${escapeHtml(row.label)}</span>`
        + `<span style="font-weight:600">${escapeHtml(row.value)}</span>`
        + `</div>`;
    })
    .join('');
  const footer = note
    ? `<div style="margin-top:6px;padding-top:5px;border-top:1px solid rgba(148,163,184,0.22);font-size:11.5px;opacity:.78">${escapeHtml(note)}</div>`
    : '';
  return `<div style="min-width:150px;max-width:300px;white-space:normal">${head}${rows}${footer}</div>`;
}
