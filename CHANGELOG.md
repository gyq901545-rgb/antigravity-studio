# Changelog

All notable changes to **Antigravity Studio** are documented in this file.

## [v1.0.0] - 2026-12-04

### Highlights
- **Initial Public Monorepo Release** under GNU GPL v3.0:
  - `apps/antigravity-web`: Modular Python backend (`server.py` + `bootstrap.py` + 9 `services/*` + 4 `routes/*` + 14-module `relay/*` gateway) and ESM frontend (`esbuild` content-hashed bundle).
  - `apps/xiaoguo-panel`: Zero-runtime-dependency Node 22.5+ TPS/TTFT & Prompt Cache telemetry panel with prebuilt `dist/ui/` and Shadow DOM embed support.
  - `plugins/relay-agents` & `plugins/ag-toolkit`: Bundled MCP servers for multi-model orchestration, live council sync, web search, URL fetching, and session history.

### New in v1.0.0
- **Live AG-UI Multi-Model Council Room**: Real-time streaming deliberation (independent drafts → anonymized cross-review → chair synthesis) with **mid-discussion user interjection** (Queue into next round or Interrupt & Steer), plus per-model latency and token meters.
- **Standalone Relay Mode (Zero-CLI Quick Start)**: Automatically detects when Antigravity CLI is absent (or `AGY_STANDALONE_RELAY=1`), hides CLI-specific slot capsules, and guides users to plug in any OpenAI, Anthropic, DeepSeek, or `bf16.ai` API key immediately.
- **EN / 中文 UI Language Toggle**: One-click top-bar language switcher (`langTopBtn`) persisted in `localStorage`.
- **Tablet & Desktop Visual Studio**: 15 open-source themes, OKLCH accent derivation, Material You palette extraction, lossless original-resolution wallpapers, clear glass panels (`panelBlur=0` default), independent bubble/composer colors, adjustable chat avatars, and 5 built-in dock mascots.
- **Long-Running Task Resilience**: 15-second subagent activity heartbeat keepalive (1h idle / 8h total defaults) and graceful `/api/server/reload` draining.
- **Documentation & Deployment**: Live bilingual GitHub Pages site (`https://gyq901545-rgb.github.io/antigravity-studio/`), `install.sh`, `docker-compose.yml`, and `.gitleaks.toml` secret-scanning guardrails.
