#!/usr/bin/env node
/**
 * Local release & service-sync helper (`npm run deploy:local`).
 * 1. Runs `npm run verify` (build + lint + tsc + backend & UI tests).
 * 2. Restarts `xiaoguo-panel.service` when active on systemd and verifies `/api/health`.
 * 3. Runs `install-web` dry-run; only writes or restarts `antigravity-web` when explicitly opted in
 *    (`--apply-web` / `--restart-web`) so an active web session is never interrupted unexpectedly.
 */

import { spawnSync } from 'node:child_process';

const args = new Set(process.argv.slice(2));
const port = Number(process.env.XIAOGUO_PORT || 8787);

function run(cmd, cmdArgs, { inherit = true } = {}) {
  const res = spawnSync(cmd, cmdArgs, {
    stdio: inherit ? 'inherit' : 'pipe',
    encoding: 'utf8',
  });
  if (res.status !== 0) {
    if (!inherit && res.stderr) console.error(res.stderr.trim());
    process.exit(res.status || 1);
  }
  return res;
}

console.log('[deploy] 1/3 Running full verification (build + lint + tsc + backend & UI tests)...');
run('npm', ['run', 'verify']);

console.log('[deploy] 2/3 Syncing local xiaoguo-panel.service...');
const isActive = spawnSync('systemctl', ['is-active', '--quiet', 'xiaoguo-panel.service']);
if (isActive.status === 0) {
  run('systemctl', ['restart', 'xiaoguo-panel.service']);
  let healthy = false;
  for (let i = 0; i < 20; i++) {
    try {
      const res = await fetch(`http://127.0.0.1:${port}/api/health`);
      if (res.ok) {
        const j = await res.json();
        console.log(`[deploy] Health OK on 127.0.0.1:${port} -> version=${j.version} ui=${j.ui} features=${(j.features || []).join(',')}`);
        healthy = true;
        break;
      }
    } catch {
      // wait for listener
    }
    await new Promise((r) => setTimeout(r, 150));
  }
  if (!healthy) {
    console.error(`[deploy] FAIL: xiaoguo-panel.service did not pass /api/health on port ${port}`);
    process.exit(1);
  }
} else {
  console.log('[deploy] xiaoguo-panel.service is not active on systemd (skipped restart).');
}

console.log('[deploy] 3/3 Checking antigravity-web integration...');
const installArgs = ['bin/xiaoguo-panel.mjs', 'install-web', '--port', String(port)];
if (args.has('--apply-web')) installArgs.push('--apply');
const webCheck = run(process.execPath, installArgs, { inherit: false });
process.stdout.write(webCheck.stdout || '');

if (args.has('--apply-web')) {
  run('python3', ['-m', 'py_compile', '/srv/antigravity-web/server.py']);
  console.log('[deploy] antigravity-web/server.py syntax check passed.');
  if (args.has('--restart-web')) {
    run('systemctl', ['restart', 'antigravity-web.service']);
    console.log('[deploy] Restarted antigravity-web.service.');
  } else {
    console.log('[deploy] Note: pass --restart-web (or reload manually) to activate updated proxy.');
  }
} else if ((webCheck.stdout || '').includes('would-update')) {
  console.log('[deploy] Hint: run `npm run deploy:local -- --apply-web` to apply the proxy update.');
}
