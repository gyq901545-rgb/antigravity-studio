"""Relay pure metrics & telemetry helpers (context, usage, duration, llmCalls)."""
import time


def _context_input(usage, *extra_keys):
    """Return a single upstream request's input, not a turn's cumulative billing."""
    raw = usage.get("in")
    if type(raw) is not int or raw < 0:
        return 0
    extras = (usage.get(k) for k in extra_keys)
    return raw + sum(v for v in extras if type(v) is int and v > 0)


def _record_round_context(total, usage):
    # Missing usage on the last round must not turn a prior (smaller) round into the latest one.
    total["lastCtxIn"] = usage.get("_ctx_input") or 0


def _sanitize_call_duration(value, allow_zero=False):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if value == value and value != float("inf") and value != float("-inf"):
            if (value >= 0 if allow_zero else value > 0) and value <= 86400:
                return round(float(value), 3)
    return None


def _record_llm_call(total, round_idx, api, model, usage, tools_count=0):
    """Record one upstream LLM HTTP call's token + pure stream timing telemetry."""
    if not isinstance(total, dict) or not isinstance(usage, dict):
        return
    calls = total.setdefault("llmCalls", [])
    if len(calls) >= 120:
        return
    ct = usage.get("_call_timing") if isinstance(usage.get("_call_timing"), dict) else {}

    def _pos_int(val):
        return int(val) if type(val) is int and val > 0 else 0

    in_tok = _pos_int(usage.get("in"))
    out_tok = _pos_int(usage.get("out"))
    cache_read = _pos_int(usage.get("cacheRead"))
    cache_write = _pos_int(usage.get("cacheWrite"))
    think_tok = _pos_int(usage.get("think"))
    ctx_in = _pos_int(usage.get("_ctx_input"))

    if api == "anthropic":
        in_uncached = in_tok
    elif type(usage.get("_in_uncached")) is int and usage.get("_in_uncached") >= 0:
        in_uncached = int(usage["_in_uncached"])
    elif in_tok >= cache_read:
        in_uncached = in_tok - cache_read
    else:
        in_uncached = in_tok

    ttft_sec = _sanitize_call_duration(ct.get("ttftSec"), allow_zero=True)
    stream_sec = _sanitize_call_duration(ct.get("streamSec"), allow_zero=True)
    elapsed_sec = _sanitize_call_duration(ct.get("elapsedSec"), allow_zero=False)
    if ttft_sec is not None and elapsed_sec is not None and ttft_sec > elapsed_sec:
        ttft_sec = elapsed_sec
    if stream_sec is not None and elapsed_sec is not None and stream_sec > elapsed_sec:
        stream_sec = elapsed_sec

    if in_tok <= 0 and out_tok <= 0 and cache_read <= 0 and cache_write <= 0 and elapsed_sec is None:
        return

    ts_raw = ct.get("ts")
    ts_val = (
        int(ts_raw)
        if isinstance(ts_raw, (int, float)) and not isinstance(ts_raw, bool) and ts_raw > 0
        else int(time.time())
    )
    rec = {
        "ts": ts_val,
        "round": int(round_idx),
        "api": str(api or "chat")[:24],
        "model": str(model or "")[:200],
        "in": in_tok,
        "inUncached": in_uncached,
        "cacheRead": cache_read,
        "cacheWrite": cache_write,
        "out": out_tok,
        "ttftSec": ttft_sec,
        "streamSec": stream_sec,
        "elapsedSec": elapsed_sec,
        "hasTools": bool(tools_count and tools_count > 0),
        "toolsCount": int(max(0, tools_count or 0)),
    }
    if think_tok > 0:
        rec["think"] = think_tok
    if ctx_in > 0:
        rec["ctxIn"] = ctx_in
    fr = usage.get("_finish_reason")
    if fr:
        rec["finishReason"] = str(fr)[:40]
    if usage.get("_stream_incomplete"):
        rec["incomplete"] = True
    calls.append(rec)

