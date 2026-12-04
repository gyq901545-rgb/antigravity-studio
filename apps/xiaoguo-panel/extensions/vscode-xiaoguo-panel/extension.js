'use strict';

const vscode = require('vscode');
const http = require('node:http');
const fs = require('node:fs');
const path = require('node:path');
const { spawn } = require('node:child_process');

let serverChild = null;
let activePanel = null;
let activeSidebar = null;

function getConfig() {
  const cfg = vscode.workspace.getConfiguration('xiaoguoPanel');
  const port = Math.max(1, Math.min(65535, Number(cfg.get('port', 8787)) || 8787));
  const autoStart = Boolean(cfg.get('autoStart', true));
  const customCli = String(cfg.get('cliPath', '') || '').trim();
  const bundledCli = path.resolve(__dirname, '..', '..', 'bin', 'xiaoguo-panel.mjs');
  const cliPath = customCli || (fs.existsSync(bundledCli) ? bundledCli : '');
  return { port, autoStart, cliPath };
}

function checkHealth(port) {
  return new Promise((resolve) => {
    const req = http.get({ host: '127.0.0.1', port, path: '/api/health', timeout: 800 }, (res) => {
      res.resume();
      resolve(res.statusCode === 200);
    });
    req.on('error', () => resolve(false));
    req.on('timeout', () => {
      try { req.destroy(); } catch {}
      resolve(false);
    });
  });
}

async function ensureLocalServer() {
  const { port, autoStart, cliPath } = getConfig();
  if (await checkHealth(port)) return { port, ok: true };
  if (!autoStart || !cliPath || !fs.existsSync(cliPath)) return { port, ok: false };

  if (!serverChild || serverChild.killed) {
    serverChild = spawn(process.execPath, [
      cliPath,
      'serve',
      '--host',
      '127.0.0.1',
      '--port',
      String(port),
      '--allow-ide-webview',
    ], {
      cwd: path.resolve(path.dirname(cliPath), '..'),
      stdio: 'ignore',
    });
    serverChild.on('exit', () => { serverChild = null; });
  }

  for (let i = 0; i < 20; i++) {
    await new Promise((r) => setTimeout(r, 150));
    if (await checkHealth(port)) return { port, ok: true };
  }
  return { port, ok: false };
}

function buildWebviewHtml(port, ok) {
  const url = `http://127.0.0.1:${port}/?embed=1`;
  if (!ok) {
    return `<!doctype html><html><body style="font-family:sans-serif;padding:20px;color:#e2e8f0;background:#0c0f14">
      <h3>Xiaoguo TPS Panel 未连接 (127.0.0.1:${port})</h3>
      <p>请在设置中配置 <code>xiaoguoPanel.cliPath</code> 指向 <code>xiaoguo-panel/bin/xiaoguo-panel.mjs</code>，或手动运行 <code>node bin/xiaoguo-panel.mjs serve --port ${port} --allow-ide-webview</code>。</p>
    </body></html>`;
  }
  return `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8" />
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; frame-src http://127.0.0.1:${port} http://localhost:${port}; style-src 'unsafe-inline'; script-src 'unsafe-inline';" />
<style>html,body,iframe{margin:0;padding:0;width:100%;height:100%;border:0;overflow:hidden;background:#0c0f14;}</style>
</head><body>
<iframe src="${url}" title="Xiaoguo TPS Panel"></iframe>
</body></html>`;
}

async function renderWebview(webview) {
  webview.options = { enableScripts: true };
  const { port, ok } = await ensureLocalServer();
  webview.html = buildWebviewHtml(port, ok);
}

function activate(context) {
  const sb = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Right, 95);
  sb.text = '$(pulse) TPS 看板';
  sb.tooltip = '点击在编辑器内直接打开 Xiaoguo TPS 看板';
  sb.command = 'xiaoguo-panel.openPanel';
  sb.show();
  context.subscriptions.push(sb);

  const sidebarProvider = {
    async resolveWebviewView(webviewView) {
      activeSidebar = webviewView;
      await renderWebview(webviewView.webview);
    },
  };
  context.subscriptions.push(
    vscode.window.registerWebviewViewProvider('xiaoguo-panel.sidebarView', sidebarProvider, {
      webviewOptions: { retainContextWhenHidden: true },
    }),
  );

  context.subscriptions.push(
    vscode.commands.registerCommand('xiaoguo-panel.openPanel', async () => {
      if (activePanel) {
        activePanel.reveal(vscode.ViewColumn.Beside);
        return;
      }
      activePanel = vscode.window.createWebviewPanel(
        'xiaoguoTpsPanel',
        'Xiaoguo TPS Panel',
        vscode.ViewColumn.Beside,
        { enableScripts: true, retainContextWhenHidden: true },
      );
      activePanel.onDidDispose(() => { activePanel = null; });
      await renderWebview(activePanel.webview);
    }),
  );

  context.subscriptions.push(
    vscode.commands.registerCommand('xiaoguo-panel.refreshPanel', async () => {
      if (activePanel) await renderWebview(activePanel.webview);
      if (activeSidebar) await renderWebview(activeSidebar.webview);
    }),
  );
}

function deactivate() {
  if (serverChild && !serverChild.killed) {
    try { serverChild.kill('SIGTERM'); } catch {}
    serverChild = null;
  }
}

module.exports = { activate, deactivate };
