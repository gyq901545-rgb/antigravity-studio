<div align="center">

# Antigravity Studio

**全能本地自托管 AI 协作工作台 · 多模型中转网关 · 实时 AG-UI 议会室 · 小果 TPS 性能遥测看板**

**[English](./README.md)** | **简体中文** | **[项目官网与文档站](https://gyq901545-rgb.github.io/antigravity-studio/)** | **[🚀 在线互动 Demo](https://gyq901545-rgb.github.io/antigravity-studio/demo/)**

[![CI](https://github.com/gyq901545-rgb/antigravity-studio/actions/workflows/ci.yml/badge.svg)](https://github.com/gyq901545-rgb/antigravity-studio/actions/workflows/ci.yml)
[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](./LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](https://www.python.org/)
[![Node.js 22.5+](https://img.shields.io/badge/Node.js-22.5%2B-339933.svg)](https://nodejs.org/)
[![MCP Ready](https://img.shields.io/badge/MCP-Relay%20%26%20Toolkit-6E56CF.svg)](#3-配套-mcp-插件-plugins)

Inference supported by [bf16.ai](https://bf16.ai) (1M-context uncensored LLM API · Zero Data Retention)

</div>

> 专为低内存 Linux VPS / 平板 / 桌面多端协作打磨，零重型框架依赖，纯本地隐私可控，内置 1,600+ 项自动化测试。

---

## 界面预览

### Antigravity Web Studio — 透明玻璃主界面、主题调色板与实时议会室

| 主工作台（动漫人物头像 · 透明玻璃卡片 · 趴框桌宠 · 代码/公式） | 主题调色板（15 套开源护眼主题 · 日夜自动双绑定） |
| :---: | :---: |
| ![Studio Main Workspace](docs/assets/screenshots/studio-main-workspace.png) | ![Theme Palette](docs/assets/screenshots/studio-theme-palette.png) |

| 深度 UI 装扮（OKLCH · 头像大小 · 壁纸透明度/模糊 · 5 款桌宠） | 多模型实时讨论室（AG-UI 流式直播 · 交叉评审 · 中途插话） |
| :---: | :---: |
| ![Theme Customization](docs/assets/screenshots/studio-theme-customization.png) | ![Live Council Room](docs/assets/screenshots/studio-council-room.png) |

### 小果 TPS 性能遥测看板（`apps/xiaoguo-panel`，脱敏演示数据）

| 总览仪表舱（深色 · TPS / TTFT / 实时状态） | 多模型对比（实测矩阵与会话聚合分栏） |
| :---: | :---: |
| ![Overview Dark](apps/xiaoguo-panel/docs/screenshots/overview-dark.png) | ![Models Dark](apps/xiaoguo-panel/docs/screenshots/models-dark.png) |

| 用量趋势与本地时区热力图（浅色） | 零 iframe Shadow DOM 嵌入式浮窗 |
| :---: | :---: |
| ![Usage Light](apps/xiaoguo-panel/docs/screenshots/usage-light.png) | ![Embed Modal](apps/xiaoguo-panel/docs/screenshots/embed-modal.png) |

### 内置 5 款透明趴框桌宠（`apps/antigravity-web/static/mascots/`）

| 暗夜黑猫 | 银发少女 | 围巾柴犬 | 粉发猫娘 | 像素三花猫 |
| :---: | :---: | :---: | :---: | :---: |
| <img src="apps/antigravity-web/static/mascots/black-cat.png" width="96" alt="Black Cat" /> | <img src="apps/antigravity-web/static/mascots/silver-girl.png" width="96" alt="Silver Girl" /> | <img src="apps/antigravity-web/static/mascots/shiba.png" width="96" alt="Shiba" /> | <img src="apps/antigravity-web/static/mascots/catgirl.png" width="96" alt="Catgirl" /> | <img src="apps/antigravity-web/static/mascots/pixel-cat.png" width="96" alt="Pixel Cat" /> |

---

## 为什么选择 Antigravity Studio？（三大核心优势）

| 核心维度 | 我们的独特优势 | 对比普通自托管聊天前端 |
| :--- | :--- | :--- |
| **🎨 极致美观与自由 UI 定制** | 内置 15 套开源主题、OKLCH 强调色、Material You 传图取色；支持**自定义动漫/照片人物头像与大小滑块（20–64px）**、**原画无损壁纸 + 气泡/工具条/思考胶囊/顶栏全链路统一透明玻璃**、**5 款内置透明桌宠 + 自定义照片桌宠美化工作台（6 种样式）+ 长按自由拖动定位**，以及 **3 款原生高刷（90/120/144Hz）思考过程动效图标**。 | 大多数开源前端只有死板的黑白切换，既不能调全界面透明玻璃与配色，也不支持照片美化桌宠与高刷思考图标定制。 |
| **⚖️ 多模型实时议会室（Council Room）** | 2–5 家异构模型并发**独立初见 → 匿名交叉挑刺 → 主席汇总裁决**，消除单模型幻觉与盲区；AG-UI 逐字流式直播零闪烁，支持**讨论中途随时插话**（平滑排入下一轮或一键打断转向），每张卡片实时显示耗时与 Token。 | 单模型容易一本正经胡说八道；传统多 Agent 方案则是黑盒干等半天吐一大坨 JSON，无法围观也无法中途纠偏。 |
| **⚡ 小果 TPS 性能与掉缓存看板** | 零运行时依赖（仅需 Node 22.5+ 离线直跑），精准追踪 **Decode / E2E TPS**、**首字延迟 TTFT**、**Prompt Cache 掉缓存归因**、**10 通道上下文拆解**与多代理链路，严格区分逐次实测与会话聚合口径，支持零 iframe Shadow DOM 嵌入主界面。 | 普通用量统计只给一个模糊的总 Token 数，根本看不出为什么突然变慢、为什么掉缓存、哪家模型长上下文更稳。 |

---

## 核心特性

### 1. Antigravity Web Studio (`apps/antigravity-web`)
- **多协议中转网关（`relay/` 14 模块）**：统一接入 OpenAI Chat/Responses、Anthropic Messages（完整支持 `thinking`/`signature` 回传）与 XML Agent 工具调用，内置重试、无缝续接（`continuation_engine.py`）、上下文压缩与隐私脱敏库（`privacy_vault.py`）。
- **多模型实时讨论室（AG-UI 流式议会）**：
  - 顶栏静默 `⚖️` 入口 + 透明玻璃大弹窗，支持时间轴 / 多栏并排对比视图；
  - 并发独立初见 → 匿名交叉评审 → 主席汇总裁决；
  - 支持讨论中途 **📌 排入插话**（自动注入下一轮）与 **⚡ 打断转向**，实时展示各模型耗时与 Token 消耗。
- **高颜值多端工作台与主题系统**：
  - 内置 15 套开源护眼主题、日夜双绑定、OKLCH 强调色、Material You 传图取色；
  - 原画无损壁纸 + 清晰透明玻璃板、聊天气泡/输入框独立配色、聊天头像大小调节、5 款内置透明趴框桌宠 + 自定义立绘；
  - 印刷级代码块、KaTeX/mhchem 公式与配图全屏放大、微时间轴折叠工具卡、`edit/write` Diff 高亮卡、自定义会话标签色标。
- **多账号中心 v2 & 跨浏览器独立 OAuth 登录页（`oauth-gate.html`）**：
  - 最多管理 **12 个独立隔离槽位**（`MAX_AGY_SLOTS = 12`），严格单槽位国家硬锁 + AES-256-GCM 加密金库备份；
  - **突破谷歌单浏览器 7 账号上限**：登满 7 个谷歌号后，可直接复制独立 OAuth 登录链接到任意其他浏览器、无痕窗口或另一台设备完成授权，再复制回调链接粘回账号中心，即可轻松继续绑定更多槽位；
  - **丝滑切号与防封手动查额**：切号默认零冷却（`cooldownSec = 0`），额度总览改为纯手动刷新（3 秒防抖，打开面板或切号时不自动轮询官方接口）。
- **防误触交互与长任务稳定性**：
  - **切回经典版弹窗确认**：点击「经典版」按钮时弹出二次确认框（确认/取消），彻底防止平板浏览时误触切换（且切换无损、不中断后台任务）；
  - 15 秒子智能体活跃心跳保活（默认 1 小时静默超时 / 8 小时总上限，支持设为无限）；
  - 平滑热重载（`/api/server/reload` 支持排队任务一键 **「取消排空」**）、多槽位锁区代理防护与 Cloudflare Access JWT 源站验签。

### 2. Xiaoguo TPS 性能遥测看板 (`apps/xiaoguo-panel`)
- 离线自包含（内置预构建 `dist/ui/`，仅需 Node `>= 22.5` 即可运行，无需 `npm install`）；
- 覆盖 Decode / E2E TPS、首字延迟 TTFT、Prompt Cache 掉缓存归因、10 通道上下文拆解、多模型对比与 Swarm 链路追踪；
- 支持独立 Web 面板（默认 `127.0.0.1:8787`）与零 iframe Shadow DOM 嵌入式浮窗。

### 3. 配套 MCP 插件 (`plugins/`)
- **`plugins/relay-agents`**：跨模型单聊、多模型议会（与 Web 讨论室实时打通）、带只读工具的 Worker 派发；
- **`plugins/ag-toolkit`**：多引擎搜索、网页/文档抓取、跨会话历史检索、视频字幕与 AST 代码门禁。

---

## 文档导航地图

| 专题文档 | 核心内容 |
| :--- | :--- |
| [总架构与数据流 (`docs/architecture.md`)](./docs/architecture.md) | Mermaid 全景架构图、单向分层边界、平滑热重载排空与长任务心跳 |
| [多协议中转与无 CLI 模式 (`docs/relay-gateway.md`)](./docs/relay-gateway.md) | 14 模块 OpenAI/Anthropic/XML 中转、Standalone Relay 自动探测与锁区代理 |
| [小果 TPS 遥测看板专篇 (`docs/xiaoguo-panel.md`)](./docs/xiaoguo-panel.md) | Decode/E2E TPS、TTFT、掉缓存归因、10 通道上下文拆解与 Shadow DOM 嵌入 |
| [MCP 插件手册 (`docs/mcp-plugins.md`)](./docs/mcp-plugins.md) | `relay-agents` 与 `ag-toolkit` 工具清单及一键接入配置 |
| [配置与公网安全指南 (`docs/configuration.md`)](./docs/configuration.md) | 全部环境变量参数表 + Cloudflare Access 源站 JWT 验签指南 |
| [🛡️ Claude / AI 云端隔离沙箱模板 (`docs/cloud-sandbox.md`)](./docs/cloud-sandbox.md) | 非 root 硬隔离 Docker 沙箱（降权/限额/固定出口 IP/Cloudflare Tunnel 零开端口/可选 Claude Code CLI） |
| [🚀 魔搭创空间一键部署模板 (`deploy/modelscope-studio/README.md`)](./deploy/modelscope-studio/README.md) | 魔搭创空间 Docker SDK（7860 端口 · Standalone Relay 模式），免 CLI 开箱接入魔搭 / AMD / Cloudflare 免费模型 |
| [🚀 零门槛在线互动 Demo](https://gyq901545-rgb.github.io/antigravity-studio/demo/) | 免部署直接在浏览器试玩主题装扮、5 款桌宠、议会室模拟与 TPS 看板 |

---

## 快速开始（免 VPS 电脑直跑 / 云端 VPS 均可）

环境要求：**Python 3.10+**、**Node.js >= 22.5**（仅 TPS 看板需要）。**无需购买 VPS**，在自己的 **Windows / macOS / Linux 电脑** 上就能直接跑，手机和平板连同一个 Wi-Fi 即可直连畅玩！

### 方式一：自己电脑一键启动（推荐 · 支持手机/平板同 Wi-Fi 直连）

**Windows 10 / 11（PowerShell）**：
```powershell
git clone https://github.com/gyq901545-rgb/antigravity-studio.git
cd antigravity-studio

# 仅本机电脑打开：
powershell -ExecutionPolicy Bypass -File .\install.ps1

# 允许家里手机 / iPad / 安卓平板连同一个 Wi-Fi 直接访问（推荐）：
powershell -ExecutionPolicy Bypass -File .\install.ps1 -Lan
```

**macOS / Linux 电脑**：
```bash
git clone https://github.com/gyq901545-rgb/antigravity-studio.git
cd antigravity-studio && cp .env.example .env

# 仅本机打开：
bash install.sh

# 允许同 Wi-Fi 手机 / 平板直接访问（终端会自动打印局域网地址）：
bash install.sh --lan
```

启动后访问：
- **电脑浏览器**：`http://127.0.0.1:4099`（首次启动自动生成访问令牌于 `~/.antigravity-web/token.txt`）
- **手机 / 平板浏览器（同 Wi-Fi）**：打开终端打印出来的 `http://<电脑局域网IP>:4099`（如 Windows 弹出防火墙提示，勾选「专用网络」允许即可；外出想远程连家里电脑，配一个免费的 **Tailscale** 或 **Cloudflare Tunnel** 即可）
- **Xiaoguo TPS 看板**：`http://127.0.0.1:8787`

### 方式二：Docker Compose

```bash
cp .env.example .env
docker compose up -d --build
```

### 方式三：VPS 部署反重力（Antigravity）+ 手机 / 平板随时远程畅玩（3 步指南）

只要有一台 **2–4 GB 内存的 Linux VPS**，就能把反重力部署在云端 24 小时在线，用 **iPhone / 安卓手机 / iPad / 安卓平板**随时随地打开浏览器远程撸代码、跑命令、看多账号额度：

1. **在 VPS 上装好 `agy` CLI 并一键启动 Web 工作台**
   ```bash
   git clone https://github.com/gyq901545-rgb/antigravity-studio.git
   cd antigravity-studio && cp .env.example .env
   bash install.sh   # 自动启动 127.0.0.1:4099（反重力工作台）+ 127.0.0.1:8787（TPS 看板）
   cat ~/.antigravity-web/token.txt   # 查看首次生成的访问令牌
   ```
   > 若 VPS 上暂未安装 `agy` CLI，工作台会自动切换为 **独立中转模式**，填入 OpenAI / Anthropic / DeepSeek / `bf16.ai` 等 API Key 即可直接在手机/平板使用。
2. **安全打通公网到手机 / 平板（零开放高危端口，二选一）**
   - **Cloudflare Tunnel（推荐，支持公网 HTTPS + 邮箱门禁）**：用 `cloudflared` 将域名指向 `http://127.0.0.1:4099`，并建议开启 `docs/configuration.md` 中的 Cloudflare Access 源站 JWT 验签；
   - **Tailscale 私有组网（最省心，免域名）**：VPS 与手机/平板登录同一 Tailscale 账号后，在 VPS 执行 `tailscale serve --bg 4099`，平板直接打开 Tailscale HTTPS 地址即可。
3. **手机 / 平板浏览器直接开玩**
   - 打开你的远程网址并输入访问令牌（推荐在浏览器菜单点 **「添加到主屏幕」**，获得接近原生 App 的全屏体验，支持断线自动续传与长任务后台保活）；
   - 点击左侧 **「🛡️ 账号中心」** 即可直接在平板上完成反重力 OAuth 登录、多账号额度总览、一键推荐切号与壁纸/桌宠个性化装扮。

---

## 赞助致谢与开源协议

- Inference supported by [bf16.ai](https://bf16.ai) (1M-context uncensored LLM API · Zero Data Retention)
- `apps/antigravity-web`、`plugins/relay-agents` 与 `plugins/ag-toolkit` 为原创开发模块；
- `apps/xiaoguo-panel` 基于外部 GPL-3.0 开源 TPS 面板项目二次开发并深度扩展，完整保留其原 [GPL-3.0 LICENSE](./apps/xiaoguo-panel/LICENSE) 与演进记录，特此向原作者致谢。

本项目整体采用 **[GNU General Public License v3.0 (GPL-3.0)](./LICENSE)** 协议开源。
