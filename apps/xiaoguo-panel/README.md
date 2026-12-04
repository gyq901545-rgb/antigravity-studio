# Xiaoguo TPS Panel (`xiaoguo-panel`)

面向 **Antigravity CLI（多槽位 `antigravity-cli*`）与中转站（`antigravity-web` Relay）** 的纯本地、零运行时依赖 **LLM 性能遥测与诊断面板**，覆盖 Decode / E2E TPS、首字延迟 TTFT、Prompt Cache 掉缓存归因、10 通道上下文拆解、多模型上下文衰减对比与 Swarm 多代理链路追踪。

> **离线自包含**：仓库内置预构建 `dist/ui/`（零外部 CDN、严格 CSP `script-src 'self'`），仅需 Node ≥ 22.5 即可直接运行，无需 `npm install`。

## 界面预览（脱敏演示数据）

| 总览仪表舱（深色 · 四图联动与此刻状态） | 多模型对比（实测矩阵与会话聚合严格分栏） |
| :---: | :---: |
| ![Overview Dark](docs/screenshots/overview-dark.png) | ![Models Dark](docs/screenshots/models-dark.png) |

| 用量趋势与本地时区热力图（浅色 · 实测/聚合视觉区分） | 零 iframe Shadow DOM 嵌入式浮窗与会话抽屉 |
| :---: | :---: |
| ![Usage Light](docs/screenshots/usage-light.png) | ![Embed Modal](docs/screenshots/embed-modal.png) |

## 三种原生入口

1. **独立 Web 面板**：`node bin/xiaoguo-panel.mjs serve`（默认仅监听 `127.0.0.1:8787`，内置暗/亮主题与响应式移动端导航）。
2. **Antigravity Web 内嵌浮窗（`install-web`）**：在侧边栏与顶栏挂载「⚡ TPS 看板」，通过零 iframe **Shadow DOM**（`mountXiaoguoPanel`）直接挂载进宿主弹框，支持 SSE 实时流式推送与 gzip/br 透传。
3. **Antigravity CLI & VS Code 扩展**：`install-cli` 写入终端状态栏，`summary` 提供分口径终端速查表；IDE 扩展见 [extensions/vscode-xiaoguo-panel/](extensions/vscode-xiaoguo-panel/)。

## 系统架构

```mermaid
flowchart LR
  subgraph Sources["纯只读本地数据源（零凭据）"]
    S1["~/.gemini/antigravity-cli*\nconversations/*.db · transcript.jsonl"]
    S2["~/.antigravity-web\ntranscripts.db · official_usage.db"]
  end

  subgraph Server["standalone.mjs（零运行时依赖）"]
    W["worker_threads 后台采集\nstat 变更检测 + 热文件 SHA-256"] --> H["TelemetryHub\nsingle-flight · LRU · revision"]
    H --> V1["/api/overview · /api/session/:key · /api/export"]
    H --> V2["/api/v2/summary · requests · sessions · swarm"]
    H --> SSE["/api/stream (SSE 失效通知)"]
    ST["dist/ui 静态托管\ngzip/br · immutable"]
  end

  subgraph UI["dist/ui（Vite + Preact + Signals + Tailwind v4 + ECharts）"]
    E1["index.html → entry-standalone"] --> M["mountXiaoguoPanel(host, opts)"]
    E2["app.js（稳定入口）→ entry-embed"] --> M
    M --> SH["ShadowRoot + adoptedStyleSheets\n自动 @property 引用计数抽离 + contain 隔离"]
  end

  Sources --> W
  SH -->|fetch + AbortController + ETag 304| V2
  SH -->|fetch-SSE，失败降级为可见性门控轮询| SSE
```

## 核心工程特性

- **毫秒级后台采集与稳定缓存**：SQLite/JSONL 采集在 `worker_threads` 中执行，不阻塞 HTTP 事件循环；热请求毫秒级返回，内容寻址稳定 ETag 支持 `304 Not Modified`，全接口协商 `gzip`/`br` 压缩。
- **统计口径严格隔离**：Web（模型对比页 / 用量页）、CLI `summary` 与 Markdown/CSV 导出三端统一将**逐次实测模型**与**仅会话级 `usage_json` 聚合兜底**清晰隔离，杜绝无时序聚合行误导测速对比。
- **双模式统一 Shadow DOM 契约**：独立模式与嵌入模式共用 `mountXiaoguoPanel(hostEl, { apiBase, embed, getHeaders, isVisible, onClose })`，返回 `{ refresh, destroy, setFilters }`；自动抽离 Tailwind v4 `@property` 规则（引用计数清理），抽屉严格锁定在宿主容器内，导出通过 `fetch + Blob` 透传自定义鉴权头。
- **纯只读与安全边界**：绝不读取 `providers.json` / `token.txt` / OAuth 凭据；禁用 `innerHTML` / `dangerouslySetInnerHTML`，ECharts Tooltip 经唯一转义出口 `charts/tooltip.ts` 渲染；`?return=` 防开放重定向；非回环监听强制 `--token` 与 TLS（或显式 `--allow-insecure-http`），鉴权响应带 `Vary: Accept-Encoding, Authorization, Cookie` 与 `private`。
- **运行时与并发说明**：服务端仅使用 Node ≥ 22.5 内置 `node:sqlite` 的最小只读子集（`DatabaseSync` / `prepare` / `iterate` / `close`），保持零运行时依赖与免编译；主读取路径使用带 `busy_timeout` 的 SQLite WAL 原生只读原子快照，兜底快照拷贝经 DB+WAL 全量 SHA-256 校验与重试，并发改写时 fail-closed 进入 `warnings`，并已通过双进程 WAL 并发读写压测。

## 快速开始与开发

```bash
# 1. 直接启动（使用仓库预构建的 dist/ui，无需 npm install）
node bin/xiaoguo-panel.mjs serve --port 8787

# 2. 终端速查表（分口径输出实测模型与会话聚合模型）
node bin/xiaoguo-panel.mjs summary --days 7 --source all

# 3. 远程监听（必须配 Token 与 TLS；位于可信隧道/反代后可加 --allow-insecure-http）
node bin/xiaoguo-panel.mjs serve --host 0.0.0.0 --port 8787 --token "your-secret" --tls-cert fullchain.pem --tls-key privkey.pem

# 4. 安装/升级 CLI statusLine 与 Antigravity Web 入口（默认 dry-run，加 --apply 写入并留备份）
node bin/xiaoguo-panel.mjs install-cli [--apply]
node bin/xiaoguo-panel.mjs install-web [--web-dir /srv/antigravity-web] [--port 8787] [--apply]

# 5. 前端开发、构建、全量验收与本地一键部署
npm ci
npm run dev          # Vite 开发服（代理 /api 到 127.0.0.1:8787）
npm run build        # 构建自包含 dist/ui（含 index.html 与稳定入口 app.js）
npm run verify       # build + lint + tsc + 后端 node:test + 前端 vitest
npm run test:e2e     # 真机 Chromium E2E（独立页 + Shadow DOM 嵌入隔离 + 390px 窄屏）
npm run deploy:local # 全量 verify + 重启本机 systemd 服务并健康校验 + 检查 web 反代
```

完整版本变更记录见 [CHANGELOG.md](CHANGELOG.md)。

## 开源协议与致谢（GPL-3.0）

本项目以 **GPL-3.0-or-later** 协议开源，设计架构与算法灵感综合自 [`AGY-Monitor`](https://github.com/infinitex233/AGY-Monitor)、[`antigravity-usage-monitor`](https://github.com/yuhuan-dev/antigravity-usage-monitor)、[`agy-pulse`](https://github.com/evenluo/agy-pulse)、[`antigrative-dashboard`](https://github.com/ATtacK030130/antigrative-dashboard)、[`antigravity-tokens-hud`](https://github.com/malie2f/antigravity-tokens-hud) 与 [`agy-max`](https://github.com/wangbingnan136/agy-max)。
