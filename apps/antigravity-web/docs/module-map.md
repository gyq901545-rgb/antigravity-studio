# Antigravity Web 维护地图（V4.4 一页速查）

> **仓库**：`/srv/antigravity-web`（分支 `master`）｜**默认端口**：`127.0.0.1:4099`｜**运行时约束**：宿主机 3.8G RAM，`antigravity-web.service` cgroup `MemoryMax=1800M`。

---

## 1. 后端架构速查表（严格单向依赖，禁止反向 `import server`）

| 路径 | 职责与边界 |
| :--- | :--- |
| `server.py` | 薄入口壳（~692L）：CLI 启动与自守护、调用 `bootstrap.build_application`、认证/CSRF/HTTP 传输原语与 4 域 `routes/*` 分发、`_ServerFacade` 兼容门面。 |
| `bootstrap.py` | 组合根（`AppConfig` / `AppServices` / `build_application()`）：显式幂等 `start()` / `close()` 与 reload drain 状态管理，零 import-time 副作用。 |
| `services/acp_client.py` | 官方 ACP 客户端（`AcpClient`）、OAuth 登录流、404 重试与运行时配置。 |
| `services/acp_slots.py` | **6 槽位配置与锁区边界**：国家锁区代理探测与子进程环境注入（防跨区污染）。 |
| `services/colab_status.py` | **只读脱敏 Colab GPU 状态聚合器**：读取本机状态并按白名单脱敏输出（不泄露账号/token/私钥，不执行远程控制）。 |
| `services/event_hub.py` | 纯内存 SSE `EventBus`：发布/订阅与投递去重。 |
| `services/interaction_service.py` | 实时运行快照（`_LIVE_RUNS`）、崩溃抢救检查点、挂起交互（ask/steer/confirm）。 |
| `services/observers.py` | 显式启停后台观察者：转录变化、源码/UI 文件签名监控与 ACP 预热。 |
| `services/session_service.py` | 会话重绑、历史清洗、压缩交接（compaction）、中断恢复与 `CheckpointManager`。 |
| `services/transcript_repo.py` | SQLite WAL 转录库所有权、UI 投影、检索、导出、用量与会话元数据。 |
| `services/workbench_service.py` | 工作台后端：路径安全边界、文件树、预览、MCP/Plugins/Skills、Subagents、Artifacts、Git Diff。 |
| `routes/__init__.py` | 路由包公共装配：`RouteContext`、`COMMANDS`、`DEFAULT_SETTINGS`、`RELOAD_DRAIN_TIMEOUT`、`normalize_upload_path` 与统一派发。 |
| `routes/pages_static.py` | 静态页与资源哈希注入、`/manifest.json`、`/static/*`（含哈希 bundle `immutable` 与 `sw.js`/`app-studio.manifest.json` `no-cache`）、`/healthz`、`/uploads/*` 与 8787 代理。 |
| `routes/chat_stream.py` | 聊天、SSE 流式输出、会话/转录/检查点/交互控制与中转站 prompt 路由。 |
| `routes/workbench.py` | 工作台文件树、Artifacts、`/api/tool-output` 懒加载、Subagents、Git、MCP/Plugins、定时任务、Task Spaces 与同步路由。 |
| `routes/admin_quota.py` | 管理员接口、6 槽位管理、配额/用量、中转站配置、`/api/settings`、`/api/runtime`（含脱敏 Colab 字段）与 `/api/server/reload` 准入排空。 |
| `providers.py` + `relay/*` | 多上游中转站接入层：`providers.py` 为薄兼容门面；`relay/` 含 13 个模块（`contracts` / `store` / `transport` / `catalog` / `messages` / `metrics` / `wire` / `tools_runtime` / `runtime_support` / `proto_{chat,responses,anthropic,xml}`）。 |
| `scheduler.py` | 定时任务调度器：cron 式周期执行命令/提示词，配合 `/api/server/reload` 支持 `pause`/`resume` 与 `inflight_count()` 排空。 |
| `v2/engine/*` & `v2/ledger/handoff.py` | **现役保留模块**：`git_ops.py`、`micro_gates.py`、`notify.py`、`timetravel.py` 与 `elide_stale_reads` 仍由现役主链直接调用，**不可误删**。 |
| `v2/app`、`v2/web`、`v2/runtimes` | **冻结边界**：历史 v2 实验壳与运行时，现役主链不依赖，保持冻结不混入新业务。 |

---

## 2. 前端架构速查表（零框架 ESM + 单文件 esbuild 内容哈希打包）

| 路径 | 职责与边界 |
| :--- | :--- |
| `index.html` | Studio 版 HTML 骨架（~408L），引用 `/static/themes.css`、`/static/base.css`、`/static/studio/studio.css`、vendor 脚本与构建产物 `/static/app-studio.<hash>.js`。 |
| `frontend/src/boot.js` | 幂等启动编排器：挂载核心与 9 个业务模块、显式初始化 `studio-ui.js`、注册 `/static/sw.js`、统一 iPad 切后台/弱网恢复生命周期。 |
| `frontend/src/core/api-auth.js` | 私有 `TOKEN` 作用域（严禁挂 `window`）、URL `?t=` 清理、反代前缀 `prefixUrl` 与鉴权 `apiFetch`。 |
| `frontend/src/core/store.js` | 跨模块集中响应式状态存储（会话、草稿、附件、模型/槽位、设置与 UI 状态）。 |
| `frontend/src/core/dom-events.js` | DOM 引用缓存、轻量 EventBus、Toast/Modal 原语与格式化工具。 |
| `frontend/src/core/icons.js` | Lucide SVG 图标按需命名导入（严格禁止 `import * as lucide`，受 tree-shaking 门禁保护）。 |
| `frontend/src/core/floating.js` | 基于 `@floating-ui/dom` 的弹层定位原语（`flip`/`shift`/`offset`/`size`）。 |
| `frontend/src/modules/composer.js` | 输入框、单次粘贴/拖拽上传（去重）、引用、草稿、`/` 与 `@` 自动补全、移动端虚拟键盘适配。 |
| `frontend/src/modules/sessions.js` | 会话列表、历史加载、自定义标签/项目分组色标、模型选择、Dispatch 看板与 Task Spaces。 |
| `frontend/src/modules/streaming.js` | SSE 消费、微时间轴工具卡（含 `/api/tool-output` 懒加载）、代码 Diff 卡片、停止/续传与 iPad 尾部快照恢复→历史校准。 |
| `frontend/src/modules/rendering.js` | Markdown / KaTeX / mhchem 渲染、图片生命周期、印刷级代码块（语言/行号/静默绿勾/折叠）与全屏灯箱 `#agLightbox`。 |
| `frontend/src/modules/status-bar.js` | 毛玻璃顶栏状态带、6 槽位色标胶囊、本机/Colab GPU 实时计时微点、`720px` 聚焦↔宽屏切换、用量/配额栏。 |
| `frontend/src/modules/theme-studio.js` | 主题调色板抽屉（15 套主题真实预览卡、日夜双绑定、OKLCH 无限主色、双边头像/壁纸/立绘、128×128 离屏 Canvas 本地取色）。 |
| `frontend/src/modules/workbench.js` | 右侧开发工作台：文件树、预览、Artifacts、Subagents 监控、Git Worktree/Diff、定时任务与 Memory。 |
| `frontend/src/modules/providers-modal.js` | 中转站配置、测速/探活、模型路由核验与 6 槽位账号登录流。 |
| `frontend/src/modules/settings.js` | 设置面板、正文字号/代码字号/阅读宽度/密度滑块、隐私盾、同步与 MCP/Plugins。 |
| `static/themes.css` & `static/base.css` | 主题单一事实源（15 套主题、OKLCH 主色派生、双模式排版）与基础布局/Token 别名样式。 |
| `static/studio/studio.css` & `studio-ui.js` | Studio 视觉层与由 `boot.js` 显式挂载的 UI 增强器（无 `DOMContentLoaded` 竞态）。 |
| `static/sw.js` | Service Worker（缓存键 `agweb-v15`）：`activate` 仅清理同实例 `agweb-` 前缀旧缓存；`/static/*.js`、`*.css`、`/static/app-studio.manifest.json` 及页面 HTML 均走网络优先；`/static/vendor/*` 与图标缓存优先；`/api/*` 与 `/uploads/*` 跳过拦截。 |
| `index_classic.html` | **冻结兜底版**：Phase 3–6 全程 0 字节改动，仅作紧急降级回退使用。 |

---

## 3. 开发与构建命令

```bash
cd /srv/antigravity-web

# 生产构建（原子写入 static/app-studio.<8位hash>.js + static/app-studio.manifest.json，
# 自动同步 index.html 引用并保留最近 5 份历史哈希供在线标签页平滑过渡）
npm run build

# 开发监听（完全隔离输出到 static/.dev/app-studio.dev.js 与 dev manifest，绝不污染生产产物）
npm run watch
```

> 禁止将 `node_modules/`、`static/.staging/`、`static/.dev/` 纳入 Git。

---

## 4. 自动化验收命令（严格串行防 OOM）

> **防 OOM 硬红线**：宿主机仅 3.8G RAM，`antigravity-web.service` cgroup 限制 `MemoryMax=1800M`。**全量 `pytest` 及所有 Playwright/Chromium 用例必须单进程串行执行，严禁并发启动 ≥2 个 Chromium 实例**（禁用 `pytest -n` 或多路并发 runner）。

```bash
cd /srv/antigravity-web

# 1. 全量后端 + 浏览器回归测试（单进程严格串行，目标：0 failed, 0 skipped）
/opt/agy-py-venv/bin/python -m pytest tests/ -q

# 2. 双版本（index.html + index_classic.html）模型选择回归校验
node tests/verify_model_selection.cjs

# 3. 生产前端 Bundle 与 Service Worker 语法预检
node --check "$(node -p "require('./static/app-studio.manifest.json').file")"
node --check static/sw.js
```

---

## 5. 优雅生效与回滚手册

### 5.1 优雅重载（带语法看门狗、聊天准入拦截与 `scheduler.py` 排空）

```bash
AGY_TOKEN="$(cat /root/.gemini/antigravity-web/token.txt 2>/dev/null || cat ~/.antigravity-web/token.txt)"

# 1. 记录重载前 bootId
curl -sf http://127.0.0.1:4099/healthz -H "X-Auth-Token: $AGY_TOKEN"

# 2. 触发优雅重载（先执行 .py 语法看门狗 -> 暂停新聊天准入与 scheduler -> 等待活跃 run/定时任务排空后重载）
curl -sf -X POST http://127.0.0.1:4099/api/server/reload -H "X-Auth-Token: $AGY_TOKEN"
# 如排队排空期间需取消：
# curl -sf -X POST "http://127.0.0.1:4099/api/server/reload?cancel=1" -H "X-Auth-Token: $AGY_TOKEN"

# 3. 重载后核对新 bootId 发生变化且 needsReload == false、acp_ready == true
curl -sf http://127.0.0.1:4099/healthz -H "X-Auth-Token: $AGY_TOKEN"
```

### 5.2 V4.4 阶段安全检查点与 Git 回滚指令

| 阶段 | Commit | 里程碑内容 |
| :--- | :--- | :--- |
| Baseline | `28ae114` | V4.4 改造前基线快照 |
| Phase 1 | `c2ffd7d` / `d47dc18` / `e8b53fa` | 修复 B1–B9（上传去重、构建哨兵、工具签名、SW 作用域、安全接管、配额防抖、0-failed 基线） |
| Phase 1.5 | `2a0b526` | `static/themes.css` 15 套主题单一事实源 + OKLCH 主色 + 双模式排版 |
| Phase 2 | `76316fb` | `providers.py` 拆分为 `relay/` 13 模块并清零 4 项技术债 |
| Phase 3a | `dbf8b85` | 抽取 `bootstrap.py` 与 9 个 `services/*.py`（含脱敏只读 `colab_status.py`） |
| Phase 3b | `6430ce9` | 抽取 4 域 `routes/*.py`、加固 POST AST 守卫、补齐 Phase 5 数据契约 |
| Phase 4a | `b7a7b29` | Studio IIFE 迁出至 esbuild 内容哈希打包并适配前端测试 |
| Phase 4b | `ea2ee6f` | 前端拆分为 `boot.js` + `core/*` + 9 个 `modules/*.js`，删除 `legacy-entry.js` |
| Phase 5a | `63b1d3e` | 调色板抽屉（Material You 取色）、毛玻璃顶栏状态带、自定义标签、Lucide/Floating UI |
| Phase 5b | `a8d3b76` | 微时间轴工具卡、代码 Diff 卡片、印刷级代码块、全屏灯箱与 iPad 恢复校准 |
| Phase 6 | `HEAD` | SW 升级 `agweb-v15`、目录边界与收口测试固化、沉淀本维护地图 |

```bash
# 安全回滚示例（保留工作树外修改或先新建备份分支，按需选定检查点）：
git checkout -b backup-before-rollback
git revert --no-edit <bad_commit>          # 推荐：无破坏性回退单次提交
# 或整阶段硬回退到指定检查点（确认工作树无未保存改动后执行）：
# git reset --hard <checkpoint_commit> && npm run build
```
