# Multi-Protocol Relay Gateway & Standalone Mode

## Supported Upstream Protocols (`apps/antigravity-web/relay/`)

The 14-module `relay/` package unifies heterogeneous LLM providers behind a single streaming interface:

| Protocol | Module | Key Capabilities |
| :--- | :--- | :--- |
| **OpenAI Chat Completions** | `relay/proto_chat.py` | Streaming SSE, tool calls, usage telemetry, transient 502/429 retry |
| **OpenAI Responses API** | `relay/proto_responses.py` | Native `/v1/responses` streaming & reasoning items |
| **Anthropic Messages** | `relay/proto_anthropic.py` | Full `thinking` / `signature` / `redacted_thinking` round-trip preservation + explicit error stream guards |
| **XML Agent Loop** | `relay/proto_xml.py` | Structured tool execution for models without native function calling |

## Standalone Relay Mode (Zero-CLI Onboarding)

Users who do **not** have Antigravity CLI installed can run Antigravity Studio immediately:
- **Auto-Detection**: `/api/bootstrap` and `/api/runtime` check whether `agy` is installed and executable. When absent (or when `AGY_STANDALONE_RELAY=1`), the UI enters **Standalone Relay Mode**.
- **Clean UX**: Antigravity-specific multi-slot capsules are automatically hidden, and an onboarding card directs you to **Providers** to paste any OpenAI, Anthropic, DeepSeek, or `bf16.ai` API key.

## Multi-Slot Region-Locked Proxy Support (Optional CLI Users)

When running alongside multi-slot Antigravity CLI accounts, `services/acp_slots.py` enforces per-slot proxy isolation via `AGY_PROXY_JP_URL`, `AGY_PROXY_US_URL`, and `AGY_PROXY_US_HOME_URL`, with fail-closed blocking if a locked proxy is misconfigured.
