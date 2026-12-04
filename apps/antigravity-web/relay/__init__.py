"""Modular relay package split from legacy providers.py (Phase 2)."""
from . import (
    catalog,
    contracts,
    messages,
    metrics,
    proto_anthropic,
    proto_chat,
    proto_responses,
    proto_xml,
    runtime_support,
    store,
    tools_runtime,
    transport,
    wire,
)
from .catalog import fetch_bridge_stats, fetch_models, fetch_models_detail, probe, probe_channel_fidelity
from .contracts import DEFAULT_PROVIDERS, MAX_IMAGES_KEEP, StopRequested, UA, UpstreamHTTPError
from .messages import build_payload, clear_elide_watermark, endpoint_and_headers
from .proto_anthropic import agent_run_anthropic
from .proto_chat import agent_run
from .proto_responses import agent_run_responses
from .proto_xml import agent_run_xml
from .store import (
    HISTORY_FILE,
    PROVIDERS_FILE,
    STATE,
    append_msg,
    fork,
    get_msgs,
    get_provider,
    list_history,
    load_history,
    load_providers,
    note_provider_result,
    pop_last,
    provider_health,
    public_view,
    save_history,
    save_msgs,
    save_providers,
    truncate,
)
from .wire import stream_upstream

__all__ = [
    "catalog", "contracts", "messages", "metrics",
    "proto_anthropic", "proto_chat", "proto_responses", "proto_xml",
    "runtime_support", "store", "tools_runtime", "transport", "wire",
    "StopRequested", "UpstreamHTTPError", "UA", "DEFAULT_PROVIDERS", "MAX_IMAGES_KEEP",
    "STATE", "PROVIDERS_FILE", "HISTORY_FILE",
    "load_providers", "save_providers", "note_provider_result", "provider_health",
    "public_view", "get_provider", "load_history", "save_history", "append_msg",
    "truncate", "fork", "pop_last", "get_msgs", "save_msgs", "list_history",
    "build_payload", "endpoint_and_headers", "clear_elide_watermark",
    "stream_upstream", "fetch_models_detail", "fetch_models", "fetch_bridge_stats",
    "probe_channel_fidelity", "probe",
    "agent_run", "agent_run_xml", "agent_run_responses", "agent_run_anthropic",
]
