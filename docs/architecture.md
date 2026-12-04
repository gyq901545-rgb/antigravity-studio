# System Architecture & Data Flow

Antigravity Studio is engineered as a lightweight, modular local-first stack designed to run smoothly on low-memory Linux VPS (<= 4 GB RAM), tablets, and desktops without heavy backend frameworks.

## High-Level Topology

```mermaid
flowchart LR
  subgraph Client["Browser / Tablet PWA"]
    UI["ESM Frontend (13 modules + esbuild)"]
    CR["Live Council Room (AG-UI SSE)"]
    TS["Theme Studio (15 Themes / OKLCH / Mascots)"]
    SH["Shadow DOM Telemetry Modal"]
  end

  subgraph Web["apps/antigravity-web (:4099)"]
    S["server.py (Thin Entry Shell)"]
    R["routes/* (4 Domain Routers)"]
    SV["services/* (9 Business Services)"]
    RL["relay/* (14 Protocol Modules)"]
    PV["privacy_vault.py & continuation_engine.py"]
  end

  subgraph Panel["apps/xiaoguo-panel (:8787)"]
    PW["worker_threads Collector"]
    PH["TelemetryHub (LRU + ETag 304)"]
    PUI["Prebuilt dist/ui (Zero Runtime Deps)"]
  end

  subgraph Plugins["plugins/* (MCP Servers)"]
    M1["relay-agents (Council / Chat / Worker)"]
    M2["ag-toolkit (Search / Fetch / History)"]
  end

  subgraph State["Local State (~/.antigravity-web/)"]
    DB["SQLite WAL · JSONL Councils · settings.json"]
  end

  UI --> S --> R --> SV --> RL
  CR <-->|SSE| R
  SV --> PV
  SV <--> DB
  M1 <-->|JSONL Event Sync| DB
  PW -->|Read-Only WAL Snapshot| DB
  PW --> PH --> PUI
  SH <-->|HTTP / SSE| PH
```

## Strict Layering Rules
1. **Unidirectional imports**: `routes/*` → `services/*` → `relay/*`. Neither routes nor services ever `import server`.
2. **Zero-side-effect imports**: Extracting `bootstrap.py` and `services/*` ensures unit tests can import modules cleanly without launching background daemons.
3. **Graceful reload draining**: `/api/server/reload` drains active streaming turns and scheduled tasks before exec-restarting, preventing lost responses.
4. **Long-running keepalive**: `services/acp_client.py` polls active subagents every 15s to refresh idle deadlines during multi-hour delegated workflows.
