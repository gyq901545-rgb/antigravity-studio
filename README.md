<div align="center">

# Antigravity Studio

**Self-Hosted AI Collaboration Studio · Multi-Model Relay Gateway · Live AG-UI Council Room · Xiaoguo TPS Telemetry Panel**

**English** | **[简体中文](./README_ZH.md)** | **[Documentation Site](https://gyq901545-rgb.github.io/antigravity-studio/)** | **[🚀 Try Live Interactive Demo](https://gyq901545-rgb.github.io/antigravity-studio/demo/)**

[![CI](https://github.com/gyq901545-rgb/antigravity-studio/actions/workflows/ci.yml/badge.svg)](https://github.com/gyq901545-rgb/antigravity-studio/actions/workflows/ci.yml)
[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](./LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](https://www.python.org/)
[![Node.js 22.5+](https://img.shields.io/badge/Node.js-22.5%2B-339933.svg)](https://nodejs.org/)
[![MCP Ready](https://img.shields.io/badge/MCP-Relay%20%26%20Toolkit-6E56CF.svg)](#3-bundled-mcp-plugins-plugins)

Inference supported by [bf16.ai](https://bf16.ai) (1M-context uncensored LLM API · Zero Data Retention)

</div>

> Built for low-memory Linux VPS, tablets, and desktops — zero heavy frameworks, full local privacy, and 1,600+ automated tests.

---

## Visual Preview

### Antigravity Web Studio — Glass UI, Theme Studio & Live Council Room

| Main Workspace (Anime Avatar · Glass Cards · Dock Mascot · KaTeX) | Theme Palette (15 Open-Source Themes · Auto Day/Night) |
| :---: | :---: |
| ![Studio Main Workspace](docs/assets/screenshots/studio-main-workspace.png) | ![Theme Palette](docs/assets/screenshots/studio-theme-palette.png) |

| Deep UI Customization (OKLCH · Avatar Size · Opacity/Blur · 5 Mascots) | Live Multi-Model Council Room (AG-UI Streaming · Interjection) |
| :---: | :---: |
| ![Theme Customization](docs/assets/screenshots/studio-theme-customization.png) | ![Live Council Room](docs/assets/screenshots/studio-council-room.png) |

### Telemetry & Diagnostics Dashboard (`apps/xiaoguo-panel`, synthetic demo data)

| Overview Cockpit (Dark · TPS / TTFT / Live State) | Multi-Model Comparison (Measured vs Aggregated) |
| :---: | :---: |
| ![Overview Dark](apps/xiaoguo-panel/docs/screenshots/overview-dark.png) | ![Models Dark](apps/xiaoguo-panel/docs/screenshots/models-dark.png) |

| Usage Trends & Local-Timezone Heatmap (Light) | Zero-Iframe Shadow DOM Embedded Modal |
| :---: | :---: |
| ![Usage Light](apps/xiaoguo-panel/docs/screenshots/usage-light.png) | ![Embed Modal](apps/xiaoguo-panel/docs/screenshots/embed-modal.png) |

### Built-in Dock Mascots (`apps/antigravity-web/static/mascots/`)

| Black Cat | Silver Girl | Shiba | Catgirl | Pixel Cat |
| :---: | :---: | :---: | :---: | :---: |
| <img src="apps/antigravity-web/static/mascots/black-cat.png" width="96" alt="Black Cat" /> | <img src="apps/antigravity-web/static/mascots/silver-girl.png" width="96" alt="Silver Girl" /> | <img src="apps/antigravity-web/static/mascots/shiba.png" width="96" alt="Shiba" /> | <img src="apps/antigravity-web/static/mascots/catgirl.png" width="96" alt="Catgirl" /> | <img src="apps/antigravity-web/static/mascots/pixel-cat.png" width="96" alt="Pixel Cat" /> |

---

## Why Antigravity Studio? (3 Core Advantages)

| Pillar | What Makes It Stand Out | Compared to Typical Chat UIs |
| :--- | :--- | :--- |
| **🎨 Deep Visual & UI Customization** | 15 curated themes, OKLCH hue slider, Material You palette extraction, **custom anime/photo avatars with live size slider (20–64px)**, **lossless wallpapers with unified translucent glass across bubbles, tool bars, thinking capsules & headers**, **5 built-in transparent dock mascots + Custom Mascot Beautifier Studio (6 Canvas styles) + long-press drag positioning**, and **3 selectable native-Hz thinking icons**. | Most self-hosted chat UIs only offer basic dark/light toggles with rigid opaque bars and zero character/mascot personalization. |
| **⚖️ Live Multi-Model Council Room** | Run 2–5 heterogeneous models (e.g., DeepSeek + Claude + GPT) across **Round 1 independent drafts → Round 2 anonymized cross-review → Chair verdict**, streamed token-by-token via AG-UI SSE with **mid-discussion human interjection** (Queue or Interrupt & Steer) and live latency/token meters. | Single-model prompting suffers from blind spots; traditional multi-agent tools block silently until returning a raw JSON dump. |
| **⚡ Xiaoguo TPS & Cache Telemetry** | Zero-runtime-dependency Node 22.5+ diagnostics panel with **Decode vs. E2E TPS**, **TTFT**, **Prompt Cache miss root-cause attribution**, **10-channel context breakdown**, measured-vs-aggregated model separation, and zero-iframe Shadow DOM embedding. | Ordinary token counters only show raw totals — they never explain *why* your cache dropped or *which* model is actually faster under long context. |

---

## Key Features

### 1. Antigravity Web Studio (`apps/antigravity-web`)
- **Multi-Protocol Relay Gateway (`relay/`, 14 modules)**: Unified support for OpenAI Chat/Responses, Anthropic Messages (with full `thinking`/`signature` round-trip preservation), and XML Agent tool loops, backed by retry logic, lossless continuation (`continuation_engine.py`), context compression, and a local privacy vault (`privacy_vault.py`).
- **Live Multi-Model Council Room (AG-UI Streaming)**:
  - Quiet `⚖️` top-bar trigger opening a frosted-glass modal with **Timeline** and **Side-by-Side Comparison** views;
  - 3-stage deliberation: parallel independent drafts → anonymized cross-review → chair synthesis;
  - **Mid-discussion human interjection**: **Queue** follow-up instructions into the next round or **Interrupt & Steer** live streams immediately, with per-model latency and token meters.
- **Customizable Tablet & Desktop Workspace**:
  - 15 built-in open-source themes, auto day/night pairing, OKLCH accent slider, and Material You image palette extraction;
  - Lossless original-resolution wallpapers with crisp clear-glass panels, independent bubble/composer colors, adjustable chat avatars, and 5 built-in dock mascots;
  - Publication-grade code blocks, click-to-zoom KaTeX/mhchem math & images, compact micro-timeline tool cards, `edit/write` inline Diff cards, and color-coded session tags.
- **Multi-Account Center v2 & Cross-Browser OAuth Gate (`oauth-gate.html`)**:
  - Manage up to **12 isolated account slots** (`MAX_AGY_SLOTS = 12`) with strict country-lock proxy enforcement and AES-256-GCM encrypted vault backup;
  - **Break Google's ~7-account single-browser login ceiling**: copy the standalone OAuth Gate link into any incognito window, secondary browser, or device, sign in cleanly without browser session collisions, and paste the callback back into Account Center to bind new slots seamlessly;
  - **Zero-friction switching & anti-ban quota safety**: zero-cooldown slot switching (`cooldownSec = 0` default) and pure manual-only read-only quota refresh (3s debounce, never auto-polling on modal open or slot switch).
- **Production Reliability & Tablet Ergonomics**:
  - **Classic UI Switch Confirmation**: built-in confirmation prompt before switching between Studio and Classic UI to prevent accidental mis-taps on tablets (non-destructive, preserves running background tasks);
  - 15-second subagent activity heartbeat keepalive (1h idle / 8h total defaults, configurable to unlimited);
  - Graceful hot reload (`/api/server/reload` with one-click **Cancel Drain** button), region-locked multi-slot proxy protection, and Cloudflare Access JWT verification.

### 2. Xiaoguo TPS Telemetry Panel (`apps/xiaoguo-panel`)
- Offline self-contained with prebuilt `dist/ui/` (zero runtime dependencies, requires only Node.js `>= 22.5`);
- Tracks Decode/E2E TPS, TTFT, Prompt Cache miss attribution, 10-channel context breakdown, multi-model benchmarks, and Swarm agent traces;
- Works both standalone (`127.0.0.1:8787`) and embedded inside Antigravity Web via zero-iframe Shadow DOM.

### 3. Bundled MCP Plugins (`plugins/`)
- **`plugins/relay-agents`**: Cross-model chat, live multi-model council (synced directly to the Web Council Room), and read-only worker delegation.
- **`plugins/ag-toolkit`**: Multi-engine web search, URL/document fetcher, SQLite session history search, video transcripts, and zero-overhead AST/JS checks.

---

## Documentation Map

| Guide | What You'll Find |
| :--- | :--- |
| [System Architecture (`docs/architecture.md`)](./docs/architecture.md) | Mermaid topology diagram, strict layering rules, graceful reload & keepalive |
| [Relay Gateway & Standalone Mode (`docs/relay-gateway.md`)](./docs/relay-gateway.md) | 14-module OpenAI/Anthropic/XML relay, zero-CLI auto-detection & region proxy locks |
| [Xiaoguo TPS Panel (`docs/xiaoguo-panel.md`)](./docs/xiaoguo-panel.md) | Decode/E2E TPS, TTFT, Prompt Cache miss attribution, 10-channel context & Shadow DOM |
| [Bundled MCP Plugins (`docs/mcp-plugins.md`)](./docs/mcp-plugins.md) | `relay-agents` & `ag-toolkit` tools + copy-paste MCP client config |
| [Configuration & Security (`docs/configuration.md`)](./docs/configuration.md) | Full `.env` table + Cloudflare Access fail-closed JWT setup |
| [🛡️ Cloud-Isolated Sandbox (`docs/cloud-sandbox.md`)](./docs/cloud-sandbox.md) | Hardened non-root Docker sandbox for Claude / AI Agents (fixed egress IP + zero-port Tunnel) |
| [🚀 ModelScope Studio Deploy (`deploy/modelscope-studio/README.md`)](./deploy/modelscope-studio/README.md) | One-click Docker SDK template (port 7860, Standalone Relay Mode) for ModelScope Studio (魔搭创空间) |
| [Interactive Live Demo](https://gyq901545-rgb.github.io/antigravity-studio/demo/) | Try Theme Customizer, Mascots, Council Simulator & Telemetry right in your browser |

---

## Repository Structure

```text
.
├── apps/
│   ├── antigravity-web/     # Main Studio: Python backend (services/routes/relay) + ESM frontend (esbuild)
│   └── xiaoguo-panel/       # Xiaoguo TPS & diagnostics panel (Node >= 22.5, zero runtime deps)
├── plugins/
│   ├── relay-agents/        # Multi-model orchestration & live council MCP plugin
│   └── ag-toolkit/          # Unified search/fetch/history/media MCP plugin
├── deploy/
│   └── cloud-sandbox/       # Hardened non-root Docker sandbox (Claude Code + fixed egress + Tunnel)
├── install.sh               # One-command macOS / Linux launcher (supports --lan)
├── install.ps1              # One-command Windows 10/11 launcher (supports -Lan)
├── docker-compose.yml       # Docker Compose orchestration
├── .env.example             # Environment variable template
├── README_ZH.md             # Chinese documentation
└── LICENSE                  # GNU GPL v3.0
```

---

## Quick Start (No VPS Required — Runs on Windows / macOS / Linux PCs & VPS)

Requirements: **Python 3.10+** and **Node.js >= 22.5** (optional, for Xiaoguo TPS Panel). You **do NOT need a VPS** — run it directly on your **Windows, macOS, or Linux computer**, and open it from your **phone or tablet over the same Wi-Fi** (or anywhere via Tailscale / Cloudflare Tunnel).

### Option 1: One-Command PC Launch (Windows / macOS / Linux + Phone & Tablet on Wi-Fi)

**Windows 10 / 11 (PowerShell)**:
```powershell
git clone https://github.com/gyq901545-rgb/antigravity-studio.git
cd antigravity-studio

# Local PC only:
powershell -ExecutionPolicy Bypass -File .\install.ps1

# Allow phones & tablets on the same home Wi-Fi (prints your LAN URL automatically):
powershell -ExecutionPolicy Bypass -File .\install.ps1 -Lan
```

**macOS / Linux**:
```bash
git clone https://github.com/gyq901545-rgb/antigravity-studio.git
cd antigravity-studio && cp .env.example .env

# Local PC only:
bash install.sh

# Allow phones & tablets on the same Wi-Fi:
bash install.sh --lan
```

Then open:
- **PC Browser**: `http://127.0.0.1:4099` (access token auto-generated at `~/.antigravity-web/token.txt`)
- **Phone / Tablet (Same Wi-Fi)**: Open the `http://<your-PC-LAN-IP>:4099` URL printed in the terminal (if Windows Firewall prompts, allow Private Networks)
- **Xiaoguo TPS Panel**: `http://127.0.0.1:8787`

### Option 2: Docker Compose

```bash
cp .env.example .env
docker compose up -d --build
```

### Option 3: Self-Host Antigravity on a Linux VPS & Use From Any Phone / Tablet (3 Steps)

Run Antigravity 24/7 on a lightweight **2–4 GB RAM Linux VPS** and drive it smoothly from an **iPad, Android tablet, or phone browser** anywhere:

1. **Install Antigravity CLI (`agy`) on your VPS & launch Studio**
   ```bash
   git clone https://github.com/gyq901545-rgb/antigravity-studio.git
   cd antigravity-studio && cp .env.example .env
   bash install.sh   # Starts Web Studio on 127.0.0.1:4099 + TPS Panel on 127.0.0.1:8787
   cat ~/.antigravity-web/token.txt   # Print auto-generated access token
   ```
   > No `agy` CLI installed yet? Studio automatically activates **Standalone Relay Mode** so you can plug in any OpenAI, Anthropic, DeepSeek, or `bf16.ai` API key right away.
2. **Expose `:4099` safely to your phone / tablet (pick one — no open firewall ports needed)**
   - **Cloudflare Tunnel (recommended)**: Map your custom domain to `http://127.0.0.1:4099` via `cloudflared`, and optionally enable fail-closed Cloudflare Access JWT verification (see [`docs/configuration.md`](./docs/configuration.md)).
   - **Tailscale (zero domain required)**: Run `tailscale serve --bg 4099` on the VPS and open the private Tailscale HTTPS URL from your tablet/phone.
3. **Open on your tablet or phone**
   - Sign in with your access token (tip: use **Add to Home Screen** for a full-screen PWA experience with background long-task keepalive and reconnect recovery).
   - Open **🛡️ Account Center** in the sidebar to link Antigravity OAuth accounts, check multi-slot quotas, switch accounts, and customize glass wallpapers, dock mascots & thinking icons.

---

## Development & Testing

```bash
# Rebuild frontend ESM bundle (esbuild)
cd apps/antigravity-web
npm install
npm run build

# Run Python test suite
python3 -m pytest tests/ -q

# Run Xiaoguo TPS Panel tests
cd ../xiaoguo-panel
npm test
```

---

## Security & Privacy

- All runtime data, API keys (`providers.json`), transcripts, and tokens stay strictly in your local state directory (`~/.antigravity-web/`) and are never committed.
- Ships with `.gitleaks.toml` for automated secret scanning and optional Cloudflare Access JWT verification for public deployments.

---

## Sponsors & Acknowledgements

- Inference supported by [bf16.ai](https://bf16.ai) (1M-context uncensored LLM API · Zero Data Retention)
- `apps/antigravity-web`, `plugins/relay-agents`, and `plugins/ag-toolkit` are originally authored for Antigravity Studio.
- `apps/xiaoguo-panel` is extended from an external GPL-3.0 open-source TPS panel project, preserving its original [GPL-3.0 LICENSE](./apps/xiaoguo-panel/LICENSE) and attribution.

Licensed under the **[GNU General Public License v3.0 (GPL-3.0)](./LICENSE)**.
