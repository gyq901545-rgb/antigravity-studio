# Xiaoguo TPS & Prompt Cache Telemetry Panel

Located in `apps/xiaoguo-panel`, the Xiaoguo TPS Panel is a zero-runtime-dependency, offline-self-contained performance telemetry and diagnostics suite powered by **Node.js >= 22.5** (`node:sqlite` + `worker_threads` + prebuilt Vite/Preact/ECharts `dist/ui/`).

## Core Diagnostic Capabilities
- **Decode vs. E2E TPS & TTFT**: Separates true per-call decode throughput (excluding tool execution waits) from end-to-end turn averages, with MAD outlier filtering.
- **Prompt Cache Miss Attribution**: Diagnoses *why* cache hit rates dropped across turns instead of only showing a raw percentage.
- **10-Channel Context Breakdown**: Breaks down context consumption across system prompt, rules, tools, history, thinking, and attachments, resetting cleanly at compaction checkpoints.
- **Measured vs. Aggregated Isolation**: Strictly separates per-request measured telemetry from session-level aggregated fallback rows so benchmarks stay scientifically accurate.
- **Zero-Iframe Shadow DOM Embedding**: Mounts directly inside Antigravity Web via `mountXiaoguoPanel()` with isolated styles, ETag `304`, and SSE live invalidation.

## Running Standalone or Embedded
```bash
# Standalone (default 127.0.0.1:8787, zero npm install needed)
node apps/xiaoguo-panel/bin/xiaoguo-panel.mjs serve --host 127.0.0.1 --port 8787
```

IDE extension source is available in `apps/xiaoguo-panel/extensions/vscode-xiaoguo-panel/`.
