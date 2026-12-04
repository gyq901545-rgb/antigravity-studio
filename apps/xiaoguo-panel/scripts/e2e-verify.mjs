import assert from 'node:assert/strict';
import { existsSync, mkdirSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { chromium } from 'playwright-core';
import { createPanelServer } from '../src/server/standalone.mjs';

const SHOTS_DIR = process.env.XG_SHOTS_DIR || join(tmpdir(), 'xiaoguo-e2e-shots');
mkdirSync(SHOTS_DIR, { recursive: true });

const CHROME = process.env.CHROME_PATH
  || ['/usr/local/bin/chromium', '/usr/bin/chromium', '/usr/bin/chromium-browser', '/usr/bin/google-chrome'].find((p) => existsSync(p))
  || undefined;

const server = createPanelServer({ host: '127.0.0.1' });
await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
const { port } = server.address();
const baseUrl = `http://127.0.0.1:${port}`;

const browser = await chromium.launch({
  executablePath: CHROME,
  headless: true,
  args: ['--no-sandbox', '--disable-gpu', '--disable-dev-shm-usage'],
});

const errors = [];
try {
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, colorScheme: 'dark' });
  const page = await ctx.newPage();
  page.on('pageerror', (e) => errors.push(`pageerror: ${e.message}`));
  page.on('console', (m) => {
    if (m.type() === 'error') errors.push(`console.error: ${m.text()}`);
  });

  // 1. Standalone Desktop Dark - Overview
  await page.goto(baseUrl, { waitUntil: 'domcontentloaded' });
  await page.waitForFunction(() => {
    const sr = document.querySelector('#app')?.shadowRoot;
    return Boolean(sr && sr.querySelector('h2') && sr.querySelectorAll('canvas').length >= 4);
  }, { timeout: 15000 });
  await page.waitForTimeout(500);

  // Verify Shadow DOM style isolation & Tailwind utilities active
  const layoutCheck = await page.evaluate(() => {
    const sr = document.querySelector('#app')?.shadowRoot;
    const root = sr?.querySelector('.xg-root');
    const rail = sr?.querySelector('.xg-rail');
    const main = sr?.querySelector('main');
    return {
      overflowX: document.documentElement.scrollWidth > window.innerWidth,
      bg: root ? getComputedStyle(root).backgroundColor : '',
      railW: rail ? rail.getBoundingClientRect().width : 0,
      mainW: main ? main.getBoundingClientRect().width : 0,
      canvases: sr ? sr.querySelectorAll('canvas').length : 0,
      liveText: sr?.querySelector('header')?.textContent || '',
    };
  });
  console.log('Desktop overview metrics:', { ...layoutCheck, liveText: layoutCheck.liveText.slice(0, 80) });
  assert.ok(layoutCheck.liveText.includes('实时'), 'SSE live status beacon should be connected');
  assert.equal(layoutCheck.overflowX, false, 'No horizontal overflow on desktop');
  assert.ok(layoutCheck.railW >= 180, 'Left NavRail rendered');
  assert.ok(layoutCheck.canvases >= 4, '4 linked ECharts canvases rendered');
  await page.screenshot({ path: join(SHOTS_DIR, '01-overview-dark.png') });

  // Helper to switch tab inside shadow root
  const clickTab = async (label) => {
    await page.evaluate((text) => {
      const sr = document.querySelector('#app')?.shadowRoot;
      const btn = [...(sr?.querySelectorAll('button[role="tab"]') || [])].find((b) => b.textContent?.includes(text));
      if (!btn) throw new Error(`Tab not found: ${text}`);
      btn.click();
    }, label);
    await page.waitForTimeout(600);
  };

  // 2. Requests page + open Session Drawer
  await clickTab('请求流水');
  await page.waitForFunction(() => {
    const sr = document.querySelector('#app')?.shadowRoot;
    return (sr?.querySelectorAll('[role="row"]').length || 0) > 2;
  }, { timeout: 10000 });
  await page.waitForTimeout(300);
  await page.evaluate(() => {
    const sr = document.querySelector('#app')?.shadowRoot;
    const rows = sr?.querySelectorAll('div[role="row"][tabindex="0"]');
    if (rows && rows[0]) rows[0].click();
  });
  await page.waitForFunction(() => {
    const sr = document.querySelector('#app')?.shadowRoot;
    return Boolean(sr?.querySelector('[role="dialog"] canvas'));
  }, { timeout: 10000 });
  await page.waitForTimeout(450);
  await page.screenshot({ path: join(SHOTS_DIR, '02-requests-drawer.png') });
  await page.keyboard.press('Escape');
  await page.waitForTimeout(250);

  // 3. Cache & Context
  await clickTab('缓存与上下文');
  await page.waitForTimeout(650);
  await page.screenshot({ path: join(SHOTS_DIR, '03-cache-context.png') });

  // 4. Models
  await clickTab('模型对比');
  await page.waitForTimeout(650);
  await page.screenshot({ path: join(SHOTS_DIR, '04-models.png') });

  // 5. Usage in Light Theme
  await clickTab('用量');
  // Cycle theme from system -> dark -> light (2 clicks)
  await page.evaluate(() => {
    const sr = document.querySelector('#app')?.shadowRoot;
    const btn = sr?.querySelector('button[aria-label*="主题"]');
    btn?.click();
    btn?.click();
  });
  await page.waitForTimeout(700);
  const themeAfter = await page.evaluate(() => document.querySelector('#app')?.shadowRoot?.querySelector('.xg-root')?.getAttribute('data-theme'));
  console.log('Theme toggled to:', themeAfter);
  assert.equal(themeAfter, 'light');
  await page.screenshot({ path: join(SHOTS_DIR, '05-usage-light.png') });

  // Switch back to dark for Swarm
  await page.evaluate(() => {
    const sr = document.querySelector('#app')?.shadowRoot;
    const btn = sr?.querySelector('button[aria-label*="主题"]');
    btn?.click();
    btn?.click();
  });
  await page.waitForTimeout(300);

  // 6. Swarm
  await clickTab('Swarm');
  await page.waitForTimeout(700);
  await page.screenshot({ path: join(SHOTS_DIR, '06-swarm.png') });

  // 7. Embedded Shadow DOM Host Simulation (hostile host styles + modal bounds check)
  const embedPage = await ctx.newPage();
  embedPage.on('pageerror', (e) => errors.push(`embed pageerror: ${e.message}`));
  embedPage.on('console', (m) => {
    if (m.type() === 'error') errors.push(`embed console.error: ${m.text()}`);
  });
  await embedPage.setViewportSize({ width: 1360, height: 860 });
  await embedPage.goto(baseUrl, { waitUntil: 'domcontentloaded' });
  await embedPage.evaluate(async () => {
    document.body.innerHTML = '';
    document.body.style.cssText = 'margin:0;background:#1e293b;color:red;letter-spacing:9px;font-family:cursive;display:flex;align-items:center;justify-content:center;height:100vh;';
    const box = document.createElement('div');
    box.id = 'modal-box';
    box.style.cssText = 'width:1180px;height:760px;border:2px solid #475569;border-radius:14px;overflow:hidden;display:flex;flex-direction:column;background:#0b0e13;';
    const hd = document.createElement('div');
    hd.style.cssText = 'height:42px;background:#0f172a;color:#e2e8f0;letter-spacing:normal;font-family:system-ui;display:flex;align-items:center;padding:0 14px;font-weight:600;';
    hd.textContent = 'antigravity-web 宿主浮窗模拟 (1180×760)';
    const host = document.createElement('div');
    host.id = 'tpsHost';
    host.style.cssText = 'flex:1;min-height:0;width:100%;overflow:hidden;';
    box.append(hd, host);
    document.body.append(box);

    const mod = await import('/app.js');
    mod.mountXiaoguoPanel(host, {
      apiBase: '/',
      embed: true,
      getHeaders: () => ({ 'X-Host-Check': '1' }),
      isVisible: () => true,
      onClose: () => { window.__closed = true; },
    });
  });
  await embedPage.waitForFunction(() => {
    const sr = document.querySelector('#tpsHost')?.shadowRoot;
    return Boolean(sr && sr.querySelectorAll('canvas').length >= 4);
  }, { timeout: 15000 });
  await embedPage.waitForTimeout(450);

  // Open a session drawer inside embed modal and verify containment + style isolation
  await embedPage.evaluate(() => {
    const sr = document.querySelector('#tpsHost')?.shadowRoot;
    const reqTab = [...(sr?.querySelectorAll('button[role="tab"]') || [])].find((b) => b.textContent?.includes('请求流水'));
    reqTab?.click();
  });
  await embedPage.waitForFunction(() => (document.querySelector('#tpsHost')?.shadowRoot?.querySelectorAll('div[role="row"][tabindex="0"]').length || 0) > 0, { timeout: 10000 });
  await embedPage.evaluate(() => {
    const sr = document.querySelector('#tpsHost')?.shadowRoot;
    sr?.querySelector('div[role="row"][tabindex="0"]')?.click();
  });
  await embedPage.waitForFunction(() => Boolean(document.querySelector('#tpsHost')?.shadowRoot?.querySelector('[role="dialog"]')), { timeout: 10000 });
  await embedPage.waitForTimeout(450);

  const embedCheck = await embedPage.evaluate(() => {
    const host = document.querySelector('#tpsHost');
    const sr = host?.shadowRoot;
    const root = sr?.querySelector('.xg-root');
    const dialog = sr?.querySelector('[role="dialog"]');
    const hostRect = host.getBoundingClientRect();
    const dlgRect = dialog.getBoundingClientRect();
    return {
      letterSpacingIsolated: getComputedStyle(root).letterSpacing === 'normal',
      drawerContained:
        dlgRect.top >= hostRect.top - 1
        && dlgRect.bottom <= hostRect.bottom + 1
        && dlgRect.right <= hostRect.right + 1
        && dlgRect.left >= hostRect.left - 1,
      hostRect: { t: hostRect.top, b: hostRect.bottom, l: hostRect.left, r: hostRect.right },
      dlgRect: { t: dlgRect.top, b: dlgRect.bottom, l: dlgRect.left, r: dlgRect.right },
    };
  });
  console.log('Embed modal check:', embedCheck);
  assert.equal(embedCheck.letterSpacingIsolated, true, 'Hostile host CSS must not bleed into Shadow DOM');
  assert.equal(embedCheck.drawerContained, true, 'Drawer must stay strictly inside embed host modal');
  await embedPage.screenshot({ path: join(SHOTS_DIR, '07-embed-modal.png') });

  // 8. Mobile 390x844 viewport
  const mobCtx = await browser.newContext({ viewport: { width: 390, height: 844 }, colorScheme: 'dark' });
  const mobPage = await mobCtx.newPage();
  mobPage.on('pageerror', (e) => errors.push(`mobile pageerror: ${e.message}`));
  await mobPage.goto(baseUrl, { waitUntil: 'domcontentloaded' });
  await mobPage.waitForFunction(() => Boolean(document.querySelector('#app')?.shadowRoot?.querySelector('canvas')), { timeout: 15000 });
  await mobPage.waitForTimeout(500);
  const mobCheck = await mobPage.evaluate(() => {
    const sr = document.querySelector('#app')?.shadowRoot;
    const rail = sr?.querySelector('.xg-rail');
    const bottom = sr?.querySelector('.xg-bottom-tabs');
    return {
      overflowX: document.documentElement.scrollWidth > window.innerWidth,
      railHidden: rail ? getComputedStyle(rail).display === 'none' : true,
      bottomVisible: bottom ? getComputedStyle(bottom).display === 'flex' : false,
    };
  });
  console.log('Mobile 390 check:', mobCheck);
  assert.equal(mobCheck.overflowX, false, 'No horizontal overflow on 390px mobile');
  assert.equal(mobCheck.railHidden, true, 'NavRail hidden on mobile');
  assert.equal(mobCheck.bottomVisible, true, 'BottomTabs visible on mobile');
  await mobPage.screenshot({ path: join(SHOTS_DIR, '08-mobile-390.png') });

  assert.equal(errors.length, 0, `Browser errors detected:\n${errors.join('\n')}`);
  console.log(`[e2e] PASS: all 8 visual & functional checks passed, screenshots saved to ${SHOTS_DIR}`);
} finally {
  await browser.close();
  await new Promise((resolve) => server.close(resolve));
}
