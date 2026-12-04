#!/usr/bin/env python3
"""多上游中转站接入层（薄兼容门面）：全量实现已模块化至 relay/ 包。"""
import base64
import http.client
import inspect
import itertools
import json
import os
import re
import ssl
import sys
import threading
import time
import types
import urllib.error
import urllib.parse
import urllib.request

import continuation_engine as CE
import privacy_vault as PV
import tool_engine as TE
from session_titles import safe_session_title

from relay import (
    catalog as _catalog,
    contracts as _contracts,
    messages as _messages,
    metrics as _metrics,
    proto_anthropic as _proto_anthropic,
    proto_chat as _proto_chat,
    proto_responses as _proto_responses,
    proto_xml as _proto_xml,
    runtime_support as _runtime_support,
    store as _store,
    tools_runtime as _tools_runtime,
    transport as _transport,
    wire as _wire,
)

# Canonical owner map: every exported symbol -> its owning relay submodule.
# Ensures legacy tests patching `providers.<name>` propagate cleanly to the real owner
# while new/migrated tests patch `relay.<owner>` directly.
_OWNER_MAP = {}

_MODULES_EXPORTS = (
    (_contracts, (
        "StopRequested", "UpstreamHTTPError", "UA", "DEFAULT_PROVIDERS", "MAX_IMAGES_KEEP",
        "_PLAN_BLOCKED_TOOLS", "_ERR_HINTS", "_PRIVACY_SYSTEM_HINT",
        "_TRANSIENT_HTTP_STATUSES", "_STREAM_INCOMPLETE_CODES", "_TRANSIENT_STREAM_CODES",
        "_SENSITIVE_REDIRECT_HDRS", "_BLOCKED_METADATA_HOSTS",
    )),
    (_metrics, (
        "_context_input", "_record_round_context", "_sanitize_call_duration", "_record_llm_call",
    )),
    (_transport, (
        "_httpx", "_SSL_CTX", "_HTTPX_LOCK", "_HTTPX_CLIENT", "_TRANSIENT_RETRY_DELAYS",
        "_is_stream_incomplete_err", "_is_transient_stream_err", "_clean_html_err",
        "_is_transient_http_err", "_httpx_retryable_exc_types", "_sleep_with_stop",
        "_with_retry_exhausted_note", "_parse_http_err", "_read_httpx_err",
        "_check_upstream_url_safe", "_should_strip_auth_on_redirect",
        "_SafeRedirectHandler", "_safe_urlopen", "_SafeHttpxClient", "_get_httpx_client",
        "_norm_base", "_match_optional_param",
    )),
    (_store, (
        "STATE", "PROVIDERS_FILE", "HISTORY_FILE",
        "_PROVIDERS_LOCK", "_HISTORY_LOCK", "_PROVIDER_HEALTH_LOCK",
        "_PROVIDER_HEALTH",
        "load_providers", "save_providers", "_provider_health_key",
        "note_provider_result", "provider_health", "public_view", "get_provider",
        "load_history", "save_history", "append_msg", "truncate", "fork",
        "pop_last", "get_msgs", "save_msgs", "list_history",
    )),
    (_messages, (
        "_detect_image_mime", "_inject_memory_into_messages", "_make_trace_item",
        "_is_surplus_provider", "_clean_providers_blocked", "_apply_surplus_controls",
        "build_payload", "endpoint_and_headers",
        "_trim_images", "_trim_canonical_images",
        "_ELIDE_WATERMARK", "clear_elide_watermark", "_mask_old_tool_outputs",
        "_collect_round_images", "_encode_image_item",
        "_to_responses_input", "_to_anthropic_messages",
        "_map_effort_for_chat", "_map_effort_for_responses",
        "_map_effort_for_anthropic", "_note_effort_fallback",
    )),
    (_tools_runtime, (
        "_validate_tool_args", "_DoomLoopTracker", "_is_tool_error_text",
        "_callable_accepts_kwarg", "_run_tools_parallel",
    )),
    (_wire, (
        "_extract_delta_thinking", "_InlineThinkSplitter", "_HTTPXLines",
        "_finalize_tcs", "stream_upstream", "_oai_stream", "_read_stream",
        "_responses_stream",
    )),
    (_catalog, (
        "fetch_models_detail", "fetch_models", "fetch_bridge_stats",
        "probe_channel_fidelity", "probe",
    )),
    (_runtime_support, (
        "_make_unmask_callbacks", "_call_with_run_ctx",
        "_refresh_rotated_bridge_model", "_make_continuation", "_make_distill_fn",
    )),
    (_proto_responses, ("agent_run_responses", "_agent_run_responses_impl")),
    (_proto_xml, ("agent_run_xml", "_agent_run_xml_impl")),
    (_proto_chat, ("agent_run", "_agent_run_chat_impl")),
    (_proto_anthropic, ("agent_run_anthropic", "_agent_run_anthropic_impl")),
)

for _mod, _names in _MODULES_EXPORTS:
    for _nm in _names:
        globals()[_nm] = getattr(_mod, _nm)
        _OWNER_MAP[_nm] = _mod


class _ProvidersFacade(types.ModuleType):
    """Thin facade keeping live attribute parity with owning relay.* submodules."""

    def __getattr__(self, name):
        owner = _OWNER_MAP.get(name)
        if owner is not None:
            return getattr(owner, name)
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

    def __setattr__(self, name, value):
        owner = _OWNER_MAP.get(name)
        if owner is not None:
            setattr(owner, name, value)
        super().__setattr__(name, value)

    def __delattr__(self, name):
        owner = _OWNER_MAP.get(name)
        if owner is not None and hasattr(owner, name):
            delattr(owner, name)
        super().__delattr__(name)


sys.modules[__name__].__class__ = _ProvidersFacade
