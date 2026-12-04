/**
 * Markdown & CSV exporters with spreadsheet formula-injection neutralization.
 */

export function sanitizeCsvCell(val) {
  let s = String(val ?? '');
  if (/^[=+\-@\t\r]/.test(s)) {
    s = `'${s}`;
  }
  if (/[",\n\r]/.test(s)) {
    return `"${s.replace(/"/g, '""')}"`;
  }
  return s;
}

function isMeasuredModelRow(m) {
  return (m.timedCalls ?? 0) > 0
    || (m.medianDecodeTps !== null && m.medianDecodeTps !== undefined)
    || (m.medianE2eTps !== null && m.medianE2eTps !== undefined)
    || (m.p50TtftSec !== null && m.p50TtftSec !== undefined)
    || (m.avgTtftSec !== null && m.avgTtftSec !== undefined);
}

export function exportOverviewToCsv(overview) {
  const headers = [
    'Source',
    'Basis',
    'Model',
    'Family',
    'Provider',
    'Calls',
    'Median Total Decode TPS',
    'Median Visible Decode TPS',
    'Weighted Decode TPS',
    'Median E2E TPS',
    'Avg TTFT (s)',
    'P50 TTFT (s)',
    'Cache Hit (%)',
    'Input Uncached',
    'Cache Read',
    'Output',
    'Thinking',
    'Total Tokens',
    'Est Cost (USD)',
    'Cache Saved (USD)',
  ];

  const rows = [headers.map(sanitizeCsvCell).join(',')];
  for (const m of overview.models || []) {
    rows.push([
      m.source,
      isMeasuredModelRow(m) ? 'measured' : 'session_aggregated',
      m.label,
      m.family,
      m.provider,
      m.calls,
      m.medianDecodeTps ?? 'N/A',
      m.medianVisibleDecodeTps ?? 'N/A',
      m.weightedDecodeTps ?? 'N/A',
      m.medianE2eTps ?? 'N/A',
      m.avgTtftSec ?? 'N/A',
      m.p50TtftSec ?? 'N/A',
      m.cacheHitPct,
      m.inputUncached,
      m.cacheRead,
      m.output,
      m.thinking ?? 'N/A',
      m.totalTokens,
      m.costUsd,
      m.savedUsd,
    ].map(sanitizeCsvCell).join(','));
  }
  return rows.join('\n') + '\n';
}

export function exportRequestsToCsv(rows) {
  const cols = [
    ['Time (UTC)', (r) => (r.ts ? new Date(r.ts * 1000).toISOString() : '')],
    ['Source', (r) => r.source],
    ['Slot', (r) => r.slot],
    ['Provider', (r) => r.provider],
    ['Model', (r) => r.model],
    ['Session', (r) => r.sessionTitle],
    ['Session Key', (r) => r.sessionKey],
    ['Step', (r) => r.stepIndex],
    ['Input Uncached', (r) => r.inputUncached],
    ['Cache Read', (r) => r.cacheRead],
    ['Output', (r) => r.outputTokens],
    ['Thinking', (r) => r.thinkingTokens ?? ''],
    ['Cache Hit (%)', (r) => r.cacheHitPct],
    ['TTFT (s)', (r) => r.ttftSec ?? ''],
    ['Total (s)', (r) => r.totalSec ?? ''],
    ['Decode TPS', (r) => r.decodeTps ?? ''],
    ['E2E TPS', (r) => r.e2eTps ?? ''],
    ['Est Cost (USD)', (r) => r.costUsd],
    ['Timing Uncertain', (r) => (r.timingUncertain ? 'yes' : '')],
    ['Uncalibrated', (r) => (r.uncalibrated ? 'yes' : '')],
  ];
  const lines = [cols.map(([h]) => sanitizeCsvCell(h)).join(',')];
  for (const r of rows || []) lines.push(cols.map(([, f]) => sanitizeCsvCell(f(r))).join(','));
  return lines.join('\n') + '\n';
}

export function exportOverviewToMarkdown(overview) {
  const k = overview.kpis || {};
  const fmtTps = (v) => (v !== null && v !== undefined ? `${v} tok/s` : 'N/A');
  const fmtSec = (v) => (v !== null && v !== undefined ? `${v}s` : 'N/A');
  const generatedIso = overview.generatedAt ? new Date(overview.generatedAt * 1000).toISOString() : new Date().toISOString();
  const visibleTpsStr = fmtTps(k.medianVisibleDecodeTps);
  const models = overview.models || [];
  const measured = models.filter(isMeasuredModelRow);
  const aggregated = models.filter((m) => !isMeasuredModelRow(m));

  const lines = [
    '# Xiaoguo TPS Panel Report',
    '',
    `- Generated At (UTC): \`${generatedIso}\` | Filters: slot=\`${overview.filters?.slot}\`, source=\`${overview.filters?.source}\`, range=\`${overview.filters?.rangeDays || 'all'}d\``,
    `- Total Decode TPS (Med): **${fmtTps(k.medianDecodeTps)}** | Visible Decode TPS (Med): **${visibleTpsStr}** | E2E TPS (Med): **${fmtTps(k.medianE2eTps)}** | P50 TTFT: **${fmtSec(k.p50TtftSec)}**`,
    `- Cache Hit: **${k.cacheHitPct ?? 0}%** | Total Tokens: **${(k.totalTokens ?? 0).toLocaleString()}** | Est API List Cost (not relay billing): **$${(k.costUsd ?? 0).toFixed(4)}** (Saved $${(k.savedUsd ?? 0).toFixed(4)})`,
    '',
    '## Model Comparison (Measured Per-Call Timing)',
    '',
    '| Source | Model | Calls | Total Decode (Med) | Visible Decode (Med) | E2E TPS (Med) | Avg TTFT | Cache Hit | Output | Est Cost (USD) |',
    '|---|---|---:|---:|---:|---:|---:|---:|---:|---:|',
  ];

  for (const m of measured) {
    const dec = m.medianDecodeTps !== null && m.medianDecodeTps !== undefined ? `${m.medianDecodeTps}` : '—';
    const vis = m.medianVisibleDecodeTps !== null && m.medianVisibleDecodeTps !== undefined ? `${m.medianVisibleDecodeTps}` : '—';
    const e2e = m.medianE2eTps !== null && m.medianE2eTps !== undefined ? `${m.medianE2eTps}` : '—';
    const ttft = m.avgTtftSec !== null && m.avgTtftSec !== undefined ? `${m.avgTtftSec}s` : '—';
    lines.push(
      `| ${m.source} | ${m.label.replace(/\|/g, '\\|')} | ${m.calls} | ${dec} | ${vis} | ${e2e} | ${ttft} | ${m.cacheHitPct}% | ${m.output} | $${m.costUsd.toFixed(4)} |`
    );
  }

  if (aggregated.length > 0) {
    lines.push(
      '',
      '## Session-Aggregated Fallback (No Per-Call Timing)',
      '',
      '| Source | Model | Est Turns | Cache Hit | Input Uncached | Cache Read | Output | Total Tokens | Est Cost (USD) |',
      '|---|---|---:|---:|---:|---:|---:|---:|---:|',
    );
    for (const m of aggregated) {
      lines.push(
        `| ${m.source} | ${m.label.replace(/\|/g, '\\|')} | ${m.calls} | ${m.cacheHitPct}% | ${m.inputUncached} | ${m.cacheRead} | ${m.output} | ${m.totalTokens} | $${m.costUsd.toFixed(4)} |`
      );
    }
  }

  return lines.join('\n') + '\n';
}
