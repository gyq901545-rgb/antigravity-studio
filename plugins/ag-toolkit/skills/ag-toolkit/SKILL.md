---
name: ag-toolkit
description: 官方 Antigravity 与中转站共享的统一增强工具包：多引擎联网搜索、6 级网页/远程PDF/Office直读、整站文档爬取、SQLite 跨会话历史全文检索、视频字幕/配音与零内存 AST/JS 代码门禁。
---

# Antigravity Unified Super-Toolkit (`ag-toolkit_toolkit` MCP)

本插件将 `antigravity-web` 的核心后端引擎以单一真相源接入官方 Antigravity（懒加载 MCP）：

## 1. 联网搜索、抓取与远程文档（共享 `search_engine.py`）
- **`web_search`**：Exa MCP / Bing / AnySearch / DDG 自动容灾与冷却；支持 `mode="multi"` 并发 RRF 融合、`time_range`（`day/week/month/year`）及 9 大垂直直连（`github` / `hn` / `wikipedia` / `stackoverflow` / `npm` / `reddit` / `v2ex` / `juejin` / `arxiv`）。
- **`fetch_url`**：6 级抓取流水线——`urllib` → `curl_cffi`（HTTP/2 + Brotli）→ **远程 `.pdf`/`.docx`/`.xlsx`/`.pptx` 直读**（PyMuPDF / MarkItDown / pdftotext）→ `trafilatura`/`pydefuddle`/`markdownify` 正文提纯 → Lightpanda → Chromium SPA → Jina Reader。遇到人机验证/CAPTCHA 门禁时如实停止汇报。
- **`crawl_site`**：优先探测 `/llms-full.txt` 与 `/llms.txt`，否则按 `sitemap.xml` 或同域链接并发提取。
- **Swarm / 终端无 MCP 场景**：直接运行 `/root/bin/ag-web <search|fetch|crawl|health> ...`。

## 2. 会话历史、代码门禁与状态自检
- **`session_history`**：对 `~/.antigravity-web/transcripts.db` 执行毫秒级 FTS5 全文检索（`action="search"`）、列近期会话（`action="list"`）或分段回读历史对话（`action="read"`）。
- **`micro_gate_check`**：`<30ms` 检查 Python AST 语法 + 对比 `git HEAD` 识别公共函数/类签名变更并 `rg` 扫描调用方 + JS `node --check` 与相对 ESM 导入核查。
- **`watch_video`**：看 YouTube / B 站等视频链接——默认走本机零费用栈（`yt-dlp` 元信息 + `youtube-transcript-api` 完整时间轴 `.md`/`.srt` 落盘 + 可选 `ffmpeg` 关键帧抽图）；若已配 `GEMINI_API_KEY` 与 `gemini-api` 则可直看原画。
- **`notify_user`**：仅在用户已在 WebUI 配妥 Bark / Telegram 渠道时发送脱敏提醒（调用前可通过 `toolkit_health` 确认渠道是否已配置）。
- **`toolkit_health`**：一键核验搜索引擎、抓取提取器、会话库、推送渠道与本机 CLI 状态。

## 3. 落盘只吐路径多模态 CLI（`/root/bin/ag-media`）
产物直接写硬盘、仅返回文件路径（省上下文 Token）：
- 看在线视频字幕与抽帧：`ag-media yt "<url>" [--frames 6] [--at 01:20,03:40]`
- 免费配音（`edge-tts` 单人/多角色+同步 SRT）：`ag-media tts "文本或@文件" -o /tmp/out.mp3 --srt [--multi-speaker]`
- 本地视频抽关键帧：`ag-media keyframes video.mp4 -o /tmp/frames -n 6`
- 本地音视频高精度转写：未配 `GEMINI_API_KEY` / `GROQ_API_KEY` 时，≥5 分钟音视频直接按 `colab-operator` 走云端 T4 `faster-whisper`。
