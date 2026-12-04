# Changelog

All notable changes to `xiaoguo-panel` are documented in this file.

## [Unreleased] — v2 Architecture Overhaul

### Added
- **Background `TelemetryHub` & Worker Thread Collector**: Moved synchronous SQLite/JSONL collection off the HTTP event loop into `worker_threads`, with cheap stat-based change detection for cold files, hot-file SHA-256 fallback, single-flight refresh deduplication, and revision-keyed LRU caches.
- **v2 Sliced APIs, SSE & Compression**: Added `/api/v2/summary`, `/api/v2/requests` (search/facets/sort/pagination), `/api/v2/sessions`, `/api/v2/swarm` (cycle-safe + subtree rollup), `/api/v2/session/:key`, `/api/stream` SSE invalidation channel, stable ETags (`304 Not Modified`), and zero-dependency `gzip`/`br` negotiation.
- **Modern Self-Hosted Frontend (`src/ui/` → `dist/ui/`)**: Rebuilt on Vite 8 + Preact + `@preact/signals` + Tailwind CSS v4 + lazy-loaded ECharts 6 + `@tanstack/virtual-core`. Prebuilt `dist/ui/` ships in git for offline/intranet use with zero external CDNs.
- **Six Instrument-Deck Views + Command Palette**:
  - Overview with 6 KPI cards (previous-window deltas + sparklines), live "Right Now" active requests & cache warmth countdown, and 2×2 linked ECharts with isolated anomaly markers.
  - Virtualized Requests Log with search, model/anomaly facets, column visibility, sorting, and authenticated CSV export.
  - Cache & Context diagnostics with 10-channel treemap (measured / estimated / unavailable three-state badges), cache-drop Pareto & TTL scatter plots, and slot quota bars.
  - Model Comparison with TPS × TTFT bubble plot, null-safe context decay curves, and separated measured vs. session-aggregated tables.
  - Usage analytics with stacked token/cost dual-axis trend, basis-filtered model rank (solid vs. dashed bars), and Monday-aligned local-timezone 180-day calendar heatmap.
  - Swarm forest with concurrent Gantt timeline, session directory, contained keyboard-accessible Session Drawer, and `⌘K` Command Palette.
- **Unified Shadow DOM Mount (`mountXiaoguoPanel`)**: Shared mount path for standalone and `antigravity-web` modal embedding, with automatic reference-counted Tailwind v4 `@property` extraction, `contain: layout style paint`, `WeakMap` lifecycle tracking, and container-scoped embed `⌘K`.
- **Installer Proxy v2.1 & Local Deploy**: Upgraded `install-web` reverse proxy to stream `/api/stream` SSE chunks, forward `gzip`/`br` & `HEAD`, and rewrite `3xx Location` headers under `/xiaoguo/`; added `npm run deploy:local`.
- **Verification Suite**: 33 backend tests (including multi-process WAL concurrent read/write stress), 16 Vitest UI & page component tests, static XSS/credential linter, TypeScript strict check, and real Chromium Playwright E2E.

### Fixed
- Eliminated 5s+ cold/warm overview blocking caused by repeated full-file SHA-256 hashing of conversation DBs.
- Fixed filter & session drawer race conditions via per-channel `AbortController` + monotonic sequence checks.
- Fixed open redirect in `?return=`, authenticated export downloads in embed mode, Swarm parent cycle crashes, UTC heatmap day-splitting, `collector.mjs` spread-argument stack overflow on 100k+ turns, `dbRecordCache` true LRU + turn budget, `Vary: Authorization, Cookie` + `private` caching on authenticated responses, SQLite `busy_timeout` under concurrent WAL checkpoints, and CLI `node:sqlite` `ExperimentalWarning` noise.
- Isolated session-level `usage_json` aggregated Relay rows from per-call measured models across Web UI, CLI `summary`, and CSV/Markdown exports.

## [0.1.0] — Initial Release
- Initial zero-dependency Antigravity multi-slot + Relay TPS/TTFT/Cache panel, CLI `statusline` / `summary`, `install-cli` / `install-web` installers, and VS Code extension.
