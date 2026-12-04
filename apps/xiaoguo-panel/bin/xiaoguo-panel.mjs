#!/usr/bin/env node
/**
 * Xiaoguo TPS Panel CLI Entrypoint
 * Commands:
 *   serve       Start standalone visualization web server
 *   statusline  Render single-line ANSI status bar for Antigravity CLI (`agy`)
 *   summary     Print terminal table of multi-model TPS / TTFT / Cache / Cost
 *   install-cli Configure `statusLine` in ~/.gemini/antigravity-cli* (dry-run by default; requires --apply)
 */

import '../src/core/quiet-sqlite-warning.mjs';
import { copyFileSync, existsSync, readFileSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { buildCollectedOverview, collectStatuslineSnapshot } from '../src/adapters/collector.mjs';
import { discoverSources } from '../src/adapters/slot-discovery.mjs';
import { installIntoAntigravityWeb } from '../src/adapters/web-installer.mjs';
import { createPanelServer, isLoopbackHost } from '../src/server/standalone.mjs';

const THIS_FILE = fileURLToPath(import.meta.url);

function parseArgs(argv) {
  const args = { _: [] };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a.startsWith('--')) {
      const eq = a.indexOf('=');
      if (eq !== -1) {
        args[a.slice(2, eq)] = a.slice(eq + 1);
      } else {
        const next = argv[i + 1];
        if (next && !next.startsWith('--')) {
          args[a.slice(2)] = next;
          i++;
        } else {
          args[a.slice(2)] = true;
        }
      }
    } else {
      args._.push(a);
    }
  }
  return args;
}

function formatCompactNum(n) {
  const v = Number(n) || 0;
  if (v >= 1e6) return `${(v / 1e6).toFixed(1)}M`;
  if (v >= 1e3) return `${(v / 1e3).toFixed(1)}k`;
  return String(Math.round(v));
}

function cmdServe(args) {
  const host = String(args.host || '127.0.0.1');
  const port = Number(args.port || 8787);
  const token = typeof args.token === 'string' ? args.token : (process.env.XIAOGUO_PANEL_TOKEN || '');
  const tlsCert = typeof args['tls-cert'] === 'string' ? args['tls-cert'] : undefined;
  const tlsKey = typeof args['tls-key'] === 'string' ? args['tls-key'] : undefined;
  const allowInsecureHttp = Boolean(args['allow-insecure-http']);
  const allowSameOriginFrame = Boolean(args['allow-same-origin-frame']);
  const allowIdeWebview = Boolean(args['allow-ide-webview']);

  const server = createPanelServer({
    host,
    port,
    token,
    tlsCert,
    tlsKey,
    allowInsecureHttp,
    allowSameOriginFrame,
    allowIdeWebview,
    geminiRoot: typeof args['gemini-root'] === 'string' ? args['gemini-root'] : undefined,
    relayDir: typeof args['relay-dir'] === 'string' ? args['relay-dir'] : undefined,
    disableRelay: Boolean(args['no-relay']),
  });

  server.listen(port, host, () => {
    const scheme = tlsCert && tlsKey ? 'https' : 'http';
    const url = `${scheme}://${host === '0.0.0.0' ? '127.0.0.1' : host}:${port}`;
    console.log(`[xiaoguo-panel] listening on ${host}:${port} -> ${url}`);
    if (token) console.log('[xiaoguo-panel] token authentication enabled');
    if (!isLoopbackHost(host) && !tlsCert && allowInsecureHttp) {
      console.warn('[xiaoguo-panel] WARNING: Running non-loopback HTTP without TLS (--allow-insecure-http). Only use behind a TLS reverse proxy, encrypted VPN, or trusted LAN.');
    }
  });
}

function cmdStatusline(args) {
  const targetSlot = typeof args.slot === 'string' ? args.slot : '';
  const collected = collectStatuslineSnapshot({
    slot: targetSlot,
    geminiRoot: typeof args['gemini-root'] === 'string' ? args['gemini-root'] : undefined,
    relayDir: typeof args['relay-dir'] === 'string' ? args['relay-dir'] : undefined,
    disableRelay: Boolean(args['no-relay']),
  });

  let candidates = collected.sessionSummaries;
  if (targetSlot) {
    candidates = candidates.filter((s) => s.slot === targetSlot);
  } else {
    const hostSlots = new Set(collected.discovered.slots.filter((s) => s.isCurrentHost).map((s) => s.id));
    if (hostSlots.size > 0) {
      candidates = candidates.filter((s) => hostSlots.has(s.slot));
    }
  }

  const cur = candidates[0];
  if (!cur) {
    process.stdout.write('\x1b[38;5;245m[xiaoguo] no active session\x1b[0m\n');
    return;
  }

  const tpsText = cur.latestTimingUncertain
    ? '~? tok/s'
    : (cur.latestDecodeTps !== null && cur.latestDecodeTps !== undefined ? `${cur.latestDecodeTps} t/s` : '—');
  const ttftText = cur.latestTtftSec !== null && cur.latestTtftSec !== undefined && cur.latestTtftSec > 0 ? `${cur.latestTtftSec}s` : '-';
  const ctxColor = cur.contextPercent >= 85 ? '\x1b[38;5;203m' : cur.contextPercent >= 60 ? '\x1b[38;5;221m' : '\x1b[38;5;114m';

  const line = [
    `\x1b[38;5;39m[${cur.slot}]\x1b[0m`,
    `\x1b[1m${cur.latestModel}\x1b[0m`,
    `⚡\x1b[38;5;117m${tpsText}\x1b[0m`,
    `TTFT:${ttftText}`,
    `Cache:${cur.latestCacheHitPct}%`,
    `${ctxColor}Ctx:${formatCompactNum(cur.contextUsed)}/${formatCompactNum(cur.compactionLimit)}(${cur.contextPercent}%)\x1b[0m`,
    `$${cur.totals.costUsd.toFixed(3)}`,
  ].join(' | ');

  process.stdout.write(line + '\n');
}

function cmdSummary(args) {
  const days = args.days !== undefined ? Number(args.days) : 7;
  const overview = buildCollectedOverview({
    useCache: false,
    rangeDays: Number.isFinite(days) ? days : 7,
    slot: typeof args.slot === 'string' ? args.slot : 'all',
    source: typeof args.source === 'string' ? args.source : 'all',
    geminiRoot: typeof args['gemini-root'] === 'string' ? args['gemini-root'] : undefined,
    relayDir: typeof args['relay-dir'] === 'string' ? args['relay-dir'] : undefined,
    disableRelay: Boolean(args['no-relay']),
  });

  const k = overview.kpis;
  const fmtTps = (v, unit = ' t/s') => (v !== null && v !== undefined ? `${v}${unit}` : '—');
  const fmtSec = (v) => (v !== null && v !== undefined ? `${v}s` : '—');
  const visStr = fmtTps(k.medianVisibleDecodeTps, ' tok/s');
  const genIso = overview.generatedAt ? new Date(overview.generatedAt * 1000).toISOString().replace('T', ' ').slice(0, 19) + 'Z' : '-';
  console.log(`\n=== Xiaoguo TPS Panel Summary (${overview.filters.rangeDays || 'All'}d | slot=${overview.filters.slot} | source=${overview.filters.source} | snapshot=${genIso}) ===`);
  console.log(`Total Decode: ${fmtTps(k.medianDecodeTps, ' tok/s')} | Visible Decode: ${visStr} | E2E: ${fmtTps(k.medianE2eTps, ' tok/s')} | P50 TTFT: ${fmtSec(k.p50TtftSec)} | Cache: ${k.cacheHitPct}%`);
  console.log(`Total Calls: ${k.totalCalls} | Tokens: ${formatCompactNum(k.totalTokens)} (Out: ${formatCompactNum(k.outputTokens)}) | Est API Cost (list price): $${k.costUsd.toFixed(4)} (Saved: $${k.savedUsd.toFixed(4)})`);
  if (overview.diagnostics?.available) {
    const cs = overview.diagnostics.cacheSummary || {};
    console.log(`Cache Diagnostics: ${cs.totalObserved || 0} observed, ${cs.dropsCount || 0} drops/events | Active Running: ${overview.diagnostics.activeRequests?.length || 0}`);
    for (const q of overview.diagnostics.quotaSnapshots || []) {
      const summaryQ = (q.groups || []).map((g) => `${g.group}:${g.label}=${g.pct}%`).join(' | ');
      if (summaryQ) console.log(`Quota [${q.slot}]: ${summaryQ}`);
    }
  }
  if (overview.warnings?.length) {
    console.log(`Warnings (${overview.warnings.length}): ${overview.warnings[0].error}`);
  }
  console.log('');

  if (overview.models.length === 0) {
    console.log('No model telemetry found for current filters.');
    return;
  }

  const isMeasured = (m) => (m.timedCalls ?? 0) > 0
    || m.medianDecodeTps !== null
    || m.medianE2eTps !== null
    || m.p50TtftSec !== null
    || m.avgTtftSec !== null;
  const measured = overview.models.filter(isMeasured);
  const aggregated = overview.models.filter((m) => !isMeasured(m));

  const printTable = (rows, heading) => {
    if (!rows.length) return;
    console.log(heading);
    console.log('Source    Model                        Calls   Decode(Med)  E2E(Med)  AvgTTFT  Cache%    Tokens    Cost');
    console.log('--------  ---------------------------  ------  -----------  --------  -------  ------  --------  -------');
    for (const m of rows.slice(0, 20)) {
      const src = m.source.padEnd(8);
      const name = m.label.slice(0, 27).padEnd(27);
      const calls = String(m.calls).padStart(6);
      const dec = fmtTps(m.medianDecodeTps).padStart(11);
      const e2e = fmtTps(m.medianE2eTps).padStart(8);
      const ttft = fmtSec(m.avgTtftSec).padStart(7);
      const cache = `${m.cacheHitPct}%`.padStart(6);
      const tok = formatCompactNum(m.totalTokens).padStart(8);
      const cost = `$${m.costUsd.toFixed(2)}`.padStart(7);
      console.log(`${src}  ${name}  ${calls}  ${dec}  ${e2e}  ${ttft}  ${cache}  ${tok}  ${cost}`);
    }
    console.log('');
  };

  printTable(measured, '[Measured Models · per-call timing]');
  printTable(aggregated, '[Session-Aggregated Fallback · usage_json only, no per-call timing]');
}

function cmdInstallCli(args) {
  const apply = Boolean(args.apply);
  const force = Boolean(args.force);
  const discovered = discoverSources({
    geminiRoot: typeof args['gemini-root'] === 'string' ? args['gemini-root'] : undefined,
    disableRelay: true,
  });

  const targets = discovered.slots.filter((s) => s.surface.startsWith('antigravity-cli'));
  if (targets.length === 0) {
    console.log('No Antigravity CLI slots found.');
    return;
  }

  console.log(apply ? '[install-cli] Applying statusLine config:' : '[install-cli] Dry-run preview (pass --apply to write):');
  for (const slot of targets) {
    const settingsPath = join(slot.dir, 'settings.json');
    let settings = {};
    if (existsSync(settingsPath)) {
      try {
        settings = JSON.parse(readFileSync(settingsPath, 'utf8'));
      } catch {
        console.log(`  - ${slot.id}: invalid JSON in ${settingsPath}, skipping`);
        continue;
      }
    }

    if (settings.statusLine?.command && !force) {
      console.log(`  - ${slot.id}: existing statusLine kept (${settings.statusLine.command})`);
      continue;
    }

    const command = `node ${resolve(THIS_FILE)} statusline --slot ${slot.id}`;
    if (!apply) {
      console.log(`  - ${slot.id}: would set statusLine.command -> "${command}"`);
      continue;
    }

    if (existsSync(settingsPath)) {
      copyFileSync(settingsPath, `${settingsPath}.bak-xiaoguo`);
    }
    settings.statusLine = { ...(settings.statusLine || {}), command };
    writeFileSync(settingsPath, JSON.stringify(settings, null, 2) + '\n', 'utf8');
    console.log(`  - ${slot.id}: updated ${settingsPath}`);
  }
}

function cmdInstallWeb(args) {
  const apply = Boolean(args.apply);
  const webDir = typeof args['web-dir'] === 'string' ? args['web-dir'] : '/srv/antigravity-web';
  const port = Number(args.port || 8787);
  const res = installIntoAntigravityWeb({ webDir, port, apply });
  if (!res.found) {
    console.log(`[install-web] Not found: ${webDir} (${res.results[0]?.reason || 'missing'})`);
    return;
  }
  console.log(apply ? `[install-web] Applied in-app TPS modal + /xiaoguo/ proxy (${webDir}):` : `[install-web] Dry-run preview (${webDir}, pass --apply to write):`);
  for (const item of res.results) {
    console.log(`  - ${item.file}: ${item.status} (${item.reason})`);
  }
  if (apply && res.results.some((r) => r.status === 'updated')) {
    console.log('[install-web] Restart antigravity-web (or click the built-in reload banner) to activate the button & /xiaoguo/ route.');
  }
}

function printHelp() {
  console.log(`xiaoguo-panel CLI (v0.1.0)

Usage:
  node bin/xiaoguo-panel.mjs serve [--host 127.0.0.1] [--port 8787] [--token <secret>] [--allow-same-origin-frame] [--allow-ide-webview]
  # Non-loopback listener: provide --tls-cert + --tls-key, or explicit --allow-insecure-http (trusted LAN / VPN / TLS proxy)
  node bin/xiaoguo-panel.mjs serve --host 0.0.0.0 --port 8787 --token <secret> --tls-cert fullchain.pem --tls-key privkey.pem
  node bin/xiaoguo-panel.mjs serve --host 0.0.0.0 --port 8787 --token <secret> --allow-insecure-http
  node bin/xiaoguo-panel.mjs summary [--days 7] [--slot all|slot-1|relay] [--source all|official|relay]
  node bin/xiaoguo-panel.mjs statusline [--slot <slot-id>]
  node bin/xiaoguo-panel.mjs install-cli [--apply] [--force]
  node bin/xiaoguo-panel.mjs install-web [--web-dir /srv/antigravity-web] [--port 8787] [--apply]
`);
}

const args = parseArgs(process.argv.slice(2));
const cmd = args._[0] || 'help';

if (cmd === 'serve') cmdServe(args);
else if (cmd === 'statusline') cmdStatusline(args);
else if (cmd === 'summary') cmdSummary(args);
else if (cmd === 'install-cli') cmdInstallCli(args);
else if (cmd === 'install-web') cmdInstallWeb(args);
else printHelp();
