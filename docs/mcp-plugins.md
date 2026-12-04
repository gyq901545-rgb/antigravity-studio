# Bundled MCP Plugins Guide

Antigravity Studio ships with two production MCP (Model Context Protocol) servers in `plugins/`.

## 1. `plugins/relay-agents` — Multi-Model Council & Orchestration
Exposes cross-model collaboration tools that sync live with the Web **Council Room**:
- `relay_list`: List configured relay providers and models.
- `relay_chat`: Multi-turn conversation with any third-party model (supports local image vision input).
- `relay_council`: Launch a parallel multi-model deliberation (Round 1 independent drafts → Round 2 anonymized cross-review → Chair synthesis), writing real-time AG-UI events to `~/.antigravity-web/councils/<id>.jsonl`.
- `relay_worker`: Delegate read-only codebase research to a third-party model with bounded tools.

## 2. `plugins/ag-toolkit` — Unified Web, Docs & History Toolkit
- `web_search`: Multi-engine failover web search (Exa / Bing / DuckDuckGo) with RRF fusion.
- `fetch_url` & `crawl_site`: 6-tier web & remote PDF/Office extractor.
- `session_history`: Full-text SQLite search across historical sessions.
- `watch_video` & `micro_gate_check`: Video subtitle/keyframe inspection and zero-overhead AST/JS syntax gating.

## Adding to Any MCP Client (Claude Desktop / Cursor / Antigravity CLI)
```json
{
  "mcpServers": {
    "relay": {
      "command": "python3",
      "args": ["/path/to/antigravity-studio/plugins/relay-agents/server.py"]
    },
    "toolkit": {
      "command": "python3",
      "args": ["/path/to/antigravity-studio/plugins/ag-toolkit/server.py"]
    }
  }
}
```
