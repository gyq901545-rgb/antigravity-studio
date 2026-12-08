# Changelog

All notable changes to **Antigravity Studio** are documented in this file.

## [v1.2.0] - 2026-12-07

### Highlights & Reliability Improvements
- **Classic UI Switch Confirmation Dialog (`studio-ui.js`)**: Added an explicit confirmation prompt (`confirm`) before switching from Studio to Classic UI, preventing accidental mis-taps on tablets and touchscreens while keeping switching non-destructive.
- **Cross-Browser Multi-Account OAuth Flow & Zero-Friction Slot Switching**:
  - Highlighted and refined Account Center v2 + standalone `oauth-gate.html` copy-link / callback-paste workflow to bypass Google's ~7-account single-browser limit across up to **12 isolated account slots** (`MAX_AGY_SLOTS = 12`).
  - Defaulted slot-switch cooldown to `0s` and `activeWorkGuard` to `false` (opt-in) with automatic force retry so switching slots never stalls on stale guards.
- **Pure Manual-Only Quota Refresh (Anti-Ban Hardening)**: Stopped automatic background/on-open quota polling in `account-quota.js`, `status-bar.js`, and `routes/admin_quota.py`; lowered manual refresh debounce to `3s` in `quota_dashboard.py` so users only query official endpoints when explicitly clicking Refresh.
- **Hot-Reload Cancel Drain Button**: Added a one-click **Cancel Drain (`取消排空`)** button and click-again force-reload option when `/api/server/reload` queues behind active tasks.
- **ModelScope Studio (`创空间`) Docker Template (`deploy/modelscope-studio/`)**: Added a port-7860 Standalone Relay Mode Dockerfile and deployment guide for one-click hosting on ModelScope Studio.

## [v1.1.0] - 2026-12-05

### New Features & Visual Upgrades
- **Custom Mascot Beautifier Studio (`mascot-studio.js`)**: Automatically detects tall portrait/wide photos vs. transparent PNGs and transforms arbitrary user photos into crisp 512×512 transparent PNG dock mascots with live composer preview, touch/mouse pan & zoom, and **6 Canvas 2D beautifier styles** (Circle Sticker, Acrylic Standee, Mini Polaroid, Soft Blend, Edge-Flood Smart Cutout with vinyl white outline, and Raw Transparent Auto-Trim).
- **Long-Press Draggable Dock Mascot**: Hold the mascot for 380ms (mouse or tablet touch) to freely drag and reposition it anywhere in the viewport with viewport-safe clamping, haptic feedback, one-click reset, and persisted offsets (`mascotOffsetX` / `mascotOffsetY`) — while keeping `pointer-events: none` at rest so scrolling and tapping never misfire.
- **3 Selectable Native-Refresh-Rate Thinking Icons**: Replaced the cluttered brain glyph with 3 bespoke 20×20 SVGs (**Antigravity Orbit**, **Inspire Sparkle**, and **Thought Bubbles**) powered by GPU-composited CSS animations at native display refresh rate (60/90/120/144Hz), zero-jitter in-place timer updates, and instant switching in Theme Studio.
- **Unified Translucent Glass under Wallpapers**: Tool receipt bars (`.tool.tl-tool`), expanded tool drawers, thinking capsules (`.think.tl-think`), top header, welcome hero cards, and bottom task-spaces button now seamlessly inherit `--panel-opacity-pct` and `--panel-blur` under custom wallpapers instead of rendering opaque dark slabs.
- **Multi-Account Center v2 & Enhanced Quota Dashboard**: Added dedicated Account Center (`account-center.js`, `slot_login_manager.py`, `slot_vault.py`, `oauth-gate.html`), intelligent best-slot quota recommendation (`/api/account/recommend`), non-destructive estimated quota reset annotations (`estimatedReset` / `estimatedPct`), encrypted slot vault backup/restore, audit trail (`/api/account/audit`), and OAuth PKCE link reuse.

### High-Refresh-Rate & Instant Session Switching Performance
- **Native 90/120/144Hz VSync Streaming with 5.5ms Adaptive Pacing**: Replaced the legacy 66ms (15 FPS) streaming throttle in `streaming.js` with direct VSync `requestAnimationFrame` scheduling whenever incremental Markdown/KaTeX rendering stays `<= 5.5ms`, automatically pacing smoothly (`min(34ms, dur * 2)`) on unusually heavy blocks so scrolling and touch gestures never drop frames.
- **Off-Screen Scroll Virtualization**: Applied `content-visibility: auto` + `contain-intrinsic-size: auto 140px` to older messages (`:nth-last-child(n+9)`), `contain: layout style` to tool/thinking capsules, and GPU `will-change: transform` to the sidebar rail while keeping the latest 8 messages eagerly laid out for exact bottom anchoring.
- **Instant Session Switching & Optimistic New Chat**: Added idle & sidebar-open Top-5 session prewarming (2-way concurrency, 25s cooldown, 32-session LRU cache), 5ms-budget time-sliced older history rendering (`renderHistory`), and 0ms optimistic UI switching for `newSession()` with seamless send-time handoff.
- **Native Windows / macOS / Linux PC + Wi-Fi Phone/Tablet Mode (Zero VPS Needed)**: Guarded POSIX-only imports (`fcntl` / `pty` / `termios` / `os.killpg` / `start_new_session`) for native Windows 10/11 compatibility, added one-command `install.ps1` (`-Lan`) and `install.sh --lan` Wi-Fi LAN IP auto-discovery so phones and tablets can connect directly to a home PC over Wi-Fi.
- **Hardened Cloud-Isolated Sandbox Template (`deploy/cloud-sandbox/`)**: Added non-root (`uid 1000`, `cap_drop: ALL`, `no-new-privileges`, CPU/RAM/PID limits) Docker Compose sandbox with optional Claude Code CLI build arg, fixed egress proxy support, optional `cloudflared` zero-port tunnel sidecar, and full guide (`docs/cloud-sandbox.md`).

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
