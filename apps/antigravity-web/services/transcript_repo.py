"""Transcript repository: SQLite WAL DB ownership, UI projection, search, export, usage & session meta.

Zero import-time side effects (no directory creation, no DB open on import).
Never imports ``server``.
"""
from datetime import datetime
import json
import os
import re
import threading
import time
import uuid

import compress as compress_mod
import providers as providers_mod
from session_titles import safe_session_title
from state_paths import resolve_state_dir as _resolve_state_dir
import transcript_db

STATE = _resolve_state_dir()
TRANS_DIR = os.path.join(STATE, "transcripts")
META_FILE = os.path.join(STATE, "session_meta.json")
AGY_BRAIN_DIR = "/root/.gemini/antigravity-cli/brain"
AGY_CONV_DIR = "/root/.gemini/antigravity-cli/conversations"

_TRANS_LOCK = threading.RLock()
_TRANS_DB_INSTANCES = {}

_UI_TRANS_CACHE_LOCK = threading.RLock()
_UI_TRANS_CACHE = {}  # sid -> (web_sig, native_sids, native_fps, list[dict])
_UI_TRANS_CACHE_MAX = 64

_LOCAL_SID_RE = re.compile(
    r'^(?:[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}|[rb][0-9a-zA-Z]{6,24})$'
)
_TRANS_INDEX_LOCK = threading.Lock()
_TRANS_INDEX_CACHE = {}  # sid -> (stat_sig, summary_dict)

_USER_REQ_RE = re.compile(r"<USER_REQUEST>\s*([\s\S]*?)\s*</USER_REQUEST>")
_RELAY_SYNC_HEAD = "[以下为同会话中转站对话同步]"
_RELAY_SYNC_MARKER = "\n\n---\n[用户当前新消息]\n"
_RECOVERY_HEAD = "[系统自动附带：上一轮被中断/截断前的进度交接]"
_RECOVERY_MARKER = "\n\n---\n[用户当前指令]\n"
_MODE_TAG_HEAD = "[模式指令:"
_MODE_TAG_MARKER = "\n\n[用户问题]\n"

# Optional cross-service hooks wired by bootstrap.py (and synchronized by server facade).
_notify_peer_sync = None
_clean_history_for_compact = None
_trim_live_tail_for_ui = None


def _strip_relay_sync_prefix(utext):
    """Default pure prefix stripper (also synchronized with session_service)."""
    s = (utext or "").strip()
    if s.startswith("<USER_REQUEST>"):
        s = s[len("<USER_REQUEST>"):].strip()
        if s.endswith("</USER_REQUEST>"):
            s = s[:-len("</USER_REQUEST>")].strip()
    for _ in range(4):
        changed = False
        if s.startswith(_RELAY_SYNC_HEAD):
            if _RELAY_SYNC_MARKER in s:
                s = s.split(_RELAY_SYNC_MARKER, 1)[1].strip()
                changed = True
            else:
                return ""
        if s.startswith(_RECOVERY_HEAD):
            if _RECOVERY_MARKER in s:
                s = s.split(_RECOVERY_MARKER, 1)[1].strip()
                changed = True
            else:
                return ""
        if s.startswith(_MODE_TAG_HEAD) and _MODE_TAG_MARKER in s:
            s = s.split(_MODE_TAG_MARKER, 1)[1].strip()
            changed = True
        if not changed:
            break
    return s


def invalidate_ui_cache(sid=None):
    with _UI_TRANS_CACHE_LOCK:
        if sid is None:
            _UI_TRANS_CACHE.clear()
        else:
            _UI_TRANS_CACHE.pop(sid, None)


def close_all_dbs():
    """Close all open SQLite TranscriptDB handles cleanly (idempotent)."""
    with _TRANS_LOCK:
        dbs = list(_TRANS_DB_INSTANCES.values())
        _TRANS_DB_INSTANCES.clear()
    for db in dbs:
        try:
            if hasattr(db, "close"):
                db.close()
            elif hasattr(db, "_conn") and db._conn is not None:
                db._conn.close()
        except Exception:
            pass


def _get_trans_db():
    """Return SQLite WAL TranscriptDB scoped to current TRANS_DIR (test-safe & idempotent migration)."""
    tdir = os.path.abspath(TRANS_DIR)
    db = _TRANS_DB_INSTANCES.get(tdir)
    if db is not None:
        return db
    with _TRANS_LOCK:
        db = _TRANS_DB_INSTANCES.get(tdir)
        if db is None:
            os.makedirs(tdir, exist_ok=True)
            parent = os.path.dirname(tdir) or STATE
            db_path = (
                os.path.join(parent, "transcripts.db")
                if tdir == os.path.abspath(os.path.join(STATE, "transcripts"))
                else os.path.join(tdir, "_transcripts.db")
            )
            db = transcript_db.TranscriptDB(db_path, legacy_dir=tdir)
            _TRANS_DB_INSTANCES[tdir] = db
        return db


def _trans_path(sid):
    safe = "".join(c for c in (sid or "x") if c.isalnum() or c in "-_")[:80]
    return os.path.join(TRANS_DIR, safe + ".json")


def trans_load(sid):
    with _TRANS_LOCK:
        try:
            d = _get_trans_db().load_transcript(sid)
            if d.get("messages") or len(d.keys()) > 2:
                return d
        except Exception:
            pass
        try:
            fp = _trans_path(sid)
            if os.path.isfile(fp):
                with open(fp, encoding="utf-8") as f:
                    d = json.load(f)
                if isinstance(d, dict):
                    d.setdefault("messages", [])
                    d.setdefault("usage", {})
                    try:
                        _get_trans_db().save_transcript(sid, d, updated_at=int(os.path.getmtime(fp)))
                    except Exception:
                        pass
                    return d
        except Exception:
            pass
        return {"messages": [], "usage": {}}


def trans_load_meta(sid):
    """快速读取会话元信息（cwd/worktree/usage），避免为元数据全表解析几百条历史消息。"""
    with _TRANS_LOCK:
        try:
            meta = _get_trans_db().load_session_meta(sid)
            if meta is not None:
                return meta
        except Exception:
            pass
    d = trans_load(sid)
    return {k: v for k, v in d.items() if k != "messages"}


def _save_session_model_meta(sid, model_val, effort_val=""):
    """O(1) 持久化每个会话专属的最后使用模型与思考档位，防止切会话串模型。"""
    sid = (sid or "").strip()
    model_val = (model_val or "").strip()
    if not sid or not model_val:
        return
    patch = {"lastModel": model_val, "lastEffort": (effort_val or "").strip()}
    if not model_val.startswith("relay:"):
        patch["preferredModel"] = model_val
    with _TRANS_LOCK:
        try:
            _get_trans_db().update_session_extras(sid, patch)
        except Exception:
            pass


def _extract_session_ctx(meta):
    raw = (meta or {}).get("lastCtx")
    if not isinstance(raw, dict):
        return {"used": 0, "size": 0}
    ctx = {key: max(0, raw[key]) if type(raw.get(key)) is int else 0 for key in ("used", "size")}
    for key in ("source", "model"):
        if isinstance(raw.get(key), str):
            ctx[key] = raw[key]
    return ctx


def _resolve_session_ctx(sid, meta=None):
    """Use a reported single request, or a labelled history estimate for old sessions."""
    ctx = _extract_session_ctx(meta)
    if ctx.get("source") == "unreported":
        return ctx
    legacy_overflow = not ctx.get("source") and 0 < ctx["size"] < ctx["used"]
    if (ctx["used"] > 0 and not legacy_overflow) or not sid:
        return ctx
    if legacy_overflow:
        ctx = {"used": 0, "size": ctx["size"]}
    try:
        clean_fn = globals().get("_clean_history_for_compact")
        if not callable(clean_fn):
            return ctx
        raw = clean_fn(sid)
        if not raw:
            return ctx
        rec = compress_mod.get_valid_record(sid, raw)
        kept = raw[int(rec.get("covered") or 0):] if rec else raw
        toks = sum(compress_mod.count_tokens(m.get("text") or "") for m in kept)
        if rec:
            toks += compress_mod.count_tokens(rec.get("summary") or "")
        if toks > 0:
            return _save_session_ctx_meta(sid, toks, ctx["size"], source="estimate",
                                          only_if_legacy=True) or ctx
    except Exception:
        pass
    return ctx


def _save_session_ctx_meta(sid, used, size=0, force=False, *, source=None, model=None,
                           only_if_legacy=False):
    sid = (sid or "").strip()
    used_i = max(0, int(used or 0))
    size_i = max(0, int(size or 0))
    if not sid or (not force and used_i <= 0):
        return None
    with _TRANS_LOCK:
        try:
            db = _get_trans_db()
            prev = _extract_session_ctx(db.load_session_meta(sid))
            if only_if_legacy and (prev.get("source") == "unreported" or (
                    prev["used"] > 0 and (prev.get("source") or not (0 < prev["size"] < prev["used"])))):
                return prev
            ctx = {"used": used_i, "size": size_i or (prev["size"] if model is None else 0)}
            if source:
                ctx["source"] = source
            if model:
                ctx["model"] = model
            db.update_session_extras(sid, {"lastCtx": ctx})
            return ctx
        except Exception:
            return None


def _format_usage_payload(usage_raw):
    u = dict(usage_raw or {})
    u.setdefault("in", 0)
    u.setdefault("out", 0)
    u["total"] = u["in"] + u["out"]
    denom = u["in"] + u.get("cacheRead", 0)
    has_cache = bool(u.get("cacheReported") or u.get("cacheRead") or u.get("cacheWrite"))
    u["cacheReported"] = has_cache
    u["cacheRate"] = (round(u.get("cacheRead", 0) / denom * 100, 1) if denom else 0.0) if has_cache else None
    return u


def _new_generation_meter():
    # Chunk gaps are NOT generation duration: streams may be buffered, reasoning
    # may be hidden, and tool turns have separate prefill/first-token waits.
    return {"started": time.monotonic(), "first": None, "last": None, "seconds": 0.0}


def _mark_generation_chunk(meter):
    """Capture only observable first-content latency, never infer decoder speed."""
    now = time.monotonic()
    if meter["first"] is None:
        meter["first"] = now
    meter["last"] = now


def _pause_generation_meter(meter):
    # Kept for existing tool callbacks. Full-turn duration MUST include waits.
    meter["last"] = None


def _build_turn_usage_record(route, model, usage, elapsed_sec, generation_sec=None, *,
                             first_content_sec=None):
    """Full-turn reported output tokens / matching full-turn wall time (schema 2).

    generation_sec is a legacy argument, intentionally ignored. Summed content
    chunk gaps omit prefill, hidden reasoning, buffering, tool waits and first
    chunks of later requests, producing implausibly inflated throughput.
    """
    u = usage if isinstance(usage, dict) else {}

    def count(*keys):
        for key in keys:
            value = u.get(key)
            if type(value) is int and value > 0:
                return value
        return None

    def duration(value, allow_zero=False):
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if (value >= 0 if allow_zero else value > 0) and value <= 86400:
                return float(value)
        return None

    input_tokens = count("in", "inputTokens", "prompt_tokens")
    output_tokens = count("out", "outputTokens", "completion_tokens")
    total_tokens = count("total", "totalTokens", "total_tokens")
    cache_read_tokens = count("cacheRead", "cacheReadTokens", "cache_read_input_tokens")
    cache_write_tokens = count("cacheWrite", "cacheWriteTokens", "cache_creation_input_tokens")
    thinking_tokens = count("think", "thinkingTokens", "reasoning_tokens")
    if total_tokens is None and input_tokens is not None and output_tokens is not None:
        total_tokens = input_tokens + output_tokens
    elapsed = duration(elapsed_sec)
    first = duration(first_content_sec, allow_zero=True)
    if first is not None and (elapsed is None or first > elapsed):
        first = None
    tps = round(output_tokens / elapsed, 1) if output_tokens is not None and elapsed else None
    rec = {
        "schemaVersion": 2,
        "route": "official" if route == "official" else "relay",
        "model": str(model or "")[:200],
        "modelSource": "acp_session" if route == "official" else "request_alias",
        "upstreamModelVerified": False,
        "inputTokens": input_tokens,
        "outputTokens": output_tokens,
        "totalTokens": total_tokens,
        "generationSec": None,
        "elapsedSec": round(elapsed, 3) if elapsed is not None else None,
        "firstContentSec": round(first, 3) if first is not None else None,
        "outputTps": tps,
        "tpsKind": "turn_average",
        "tokenSource": "upstream_reported" if input_tokens is not None or output_tokens is not None else "unreported",
        "speedBasis": "整轮平均TPS = 本轮上游报告输出token ÷ 完整轮次耗时；包含首内容等待、工具执行及多次续算。"
                      "不是单请求解码速度，不能与中转站某一笔请求直接等同。首内容延迟为本机收到首个正文或思考片段，非上游TTFT。"
                      "模型为请求别名或ACP会话标识，未认证底层模型身份；输出token是否含隐藏推理由上游口径决定。",
    }
    if cache_read_tokens is not None:
        rec["cacheReadTokens"] = cache_read_tokens
    if cache_write_tokens is not None:
        rec["cacheWriteTokens"] = cache_write_tokens
    if thinking_tokens is not None:
        rec["thinkingTokens"] = thinking_tokens

    raw_calls = u.get("llmCalls")
    if isinstance(raw_calls, list) and raw_calls:
        def _nonneg_int(v):
            return int(v) if type(v) is int and v >= 0 else 0

        sanitized_calls = []
        sum_stream = 0.0
        has_stream = False
        sum_llm_elapsed = 0.0
        has_llm_elapsed = False
        for c in raw_calls[:120]:
            if not isinstance(c, dict):
                continue
            c_ttft = duration(c.get("ttftSec"), allow_zero=True)
            c_stream = duration(c.get("streamSec"), allow_zero=True)
            c_elapsed = duration(c.get("elapsedSec"), allow_zero=False)
            c_in = _nonneg_int(c.get("in"))
            c_in_uncached = _nonneg_int(c.get("inUncached")) if "inUncached" in c else None
            c_cr = _nonneg_int(c.get("cacheRead"))
            c_cw = _nonneg_int(c.get("cacheWrite"))
            c_out = _nonneg_int(c.get("out"))
            if c_in <= 0 and c_out <= 0 and c_cr <= 0 and c_cw <= 0 and c_elapsed is None:
                continue
            item = {
                "ts": int(c["ts"]) if isinstance(c.get("ts"), (int, float)) and not isinstance(c.get("ts"), bool) and c["ts"] > 0 else None,
                "round": _nonneg_int(c.get("round")),
                "api": str(c.get("api") or "")[:24],
                "model": str(c.get("model") or "")[:200],
                "in": c_in,
                "cacheRead": c_cr,
                "cacheWrite": c_cw,
                "out": c_out,
                "ttftSec": round(c_ttft, 3) if c_ttft is not None else None,
                "streamSec": round(c_stream, 3) if c_stream is not None else None,
                "elapsedSec": round(c_elapsed, 3) if c_elapsed is not None else None,
                "hasTools": bool(c.get("hasTools")),
                "toolsCount": _nonneg_int(c.get("toolsCount")),
            }
            if c_in_uncached is not None:
                item["inUncached"] = c_in_uncached
            c_think = _nonneg_int(c.get("think"))
            if c_think > 0:
                item["think"] = c_think
            c_ctx = _nonneg_int(c.get("ctxIn"))
            if c_ctx > 0:
                item["ctxIn"] = c_ctx
            if c.get("finishReason"):
                item["finishReason"] = str(c["finishReason"])[:40]
            if c.get("incomplete"):
                item["incomplete"] = True
            sanitized_calls.append(item)
            if c_stream is not None and c_stream > 0:
                sum_stream += c_stream
                has_stream = True
            if c_elapsed is not None:
                sum_llm_elapsed += c_elapsed
                has_llm_elapsed = True
        if sanitized_calls:
            rec["llmCalls"] = sanitized_calls
            rec["llmCallsCount"] = len(sanitized_calls)
            rec["llmStreamSec"] = round(sum_stream, 3) if has_stream else None
            rec["llmElapsedSec"] = round(sum_llm_elapsed, 3) if has_llm_elapsed else None
    return rec


def _slim_messages_for_ui(msgs, max_tool_title=260):
    """为前端列表页裁剪超长工具调用标题（单行胶囊展示无需数 KB 原始脚本），绝不修改底层存储。"""
    out = []
    for m in msgs:
        if not isinstance(m, dict):
            continue
        item = dict(m)
        tools = item.get("tools")
        if isinstance(tools, list) and tools:
            slim_tools = []
            for t in tools:
                if not isinstance(t, dict):
                    continue
                title = t.get("title")
                if isinstance(title, str) and len(title) > max_tool_title:
                    t = dict(t)
                    t["title"] = title[:max_tool_title].rstrip() + "…"
                slim_tools.append(t)
            item["tools"] = slim_tools
        out.append(item)
    return out


def trans_save(sid, d):
    with _TRANS_LOCK:
        try:
            _get_trans_db().save_transcript(sid, d)
        except Exception:
            try:
                os.makedirs(TRANS_DIR, exist_ok=True)
                tmp = _trans_path(sid) + ".tmp.%d.%d" % (os.getpid(), threading.get_ident())
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(d, f, ensure_ascii=False)
                os.replace(tmp, _trans_path(sid))
            except Exception:
                pass
        with _UI_TRANS_CACHE_LOCK:
            _UI_TRANS_CACHE.pop(sid, None)


def _trim_think_for_storage(think, limit=200000):
    s = str(think or "")
    if len(s) <= limit:
        return s
    head = 7000
    tail = max(4000, limit - head - 80)
    omitted = len(s) - head - tail
    return s[:head] + ("\n\n……（思考过程较长，中间省略 %d 字，保留开头与结尾进度）……\n\n" % omitted) + s[-tail:]


def trans_add(sid, role, text, usage=None, model=None, think=None, tools=None,
              files=None, relay=False, checkpoint=None, aborted=False,
              is_error=False, turn_trace=None, resume_draft=None,
              think_sec=None, elapsed_sec=None, crash_salvaged=False, model_info=None,
              usage_record=None):
    with _TRANS_LOCK:
        _u = globals().get("uuid")
        _sid_tok = _u.uuid4().hex[:16] if _u is not None else ("%x_%d" % (int(time.time() * 1000), len(text or "")))
        entry = {"role": role, "text": text,
                 "ts": int(time.time()), "model": model or "",
                 "syncId": _sid_tok}
        if model_info:
            entry["modelInfo"] = dict(model_info)
        if isinstance(usage_record, dict):
            entry["usageRecord"] = dict(usage_record)
        if relay:
            entry["relay"] = True
        if aborted:
            entry["aborted"] = True
        if is_error:
            entry["isError"] = True
        if crash_salvaged:
            entry["crashSalvaged"] = True
        if think:
            entry["think"] = _trim_think_for_storage(think, 200000)
        if think_sec is not None and float(think_sec) > 0:
            entry["thinkSec"] = round(float(think_sec), 1)
        if elapsed_sec is not None and float(elapsed_sec) > 0:
            entry["elapsedSec"] = round(float(elapsed_sec), 1)
        if resume_draft:
            entry["resumeDraft"] = str(resume_draft)[-16500:]
        if tools:
            entry["tools"] = tools[:80]
        if turn_trace:
            entry["turnTrace"] = turn_trace[:40]
        if files:
            entry["files"] = files[:20]
        if checkpoint:
            entry["checkpoint"] = checkpoint
        try:
            _get_trans_db().append_message(sid, entry, usage_delta=usage)
            with _UI_TRANS_CACHE_LOCK:
                _UI_TRANS_CACHE.pop(sid, None)
            _nps = globals().get("_notify_peer_sync")
            if callable(_nps):
                _nps()
            return
        except Exception:
            pass
        d = trans_load(sid)
        d["messages"].append(entry)
        if usage:
            u = d["usage"]
            for k in ("in", "out", "think", "cacheRead", "cacheWrite", "total"):
                if usage.get(k):
                    u[k] = u.get(k, 0) + int(usage[k])
            if usage.get("cacheReported") or usage.get("cacheRead") or usage.get("cacheWrite"):
                u["cacheReported"] = True
            u["turns"] = u.get("turns", 0) + 1
        trans_save(sid, d)
        _nps = globals().get("_notify_peer_sync")
        if callable(_nps):
            _nps()


def _parse_iso_ts(val):
    if not val:
        return 0
    try:
        return int(datetime.fromisoformat(str(val).replace("Z", "+00:00")).timestamp())
    except Exception:
        return 0


def _fmt_tool_call(tc):
    if not isinstance(tc, dict):
        return {"id": "", "title": str(tc)[:120], "status": "completed"}
    name = tc.get("name") or "tool"
    args = tc.get("args") or {}
    detail = ""
    if isinstance(args, dict):
        if name == "call_mcp_tool":
            detail = "%s/%s" % (args.get("ServerName") or "", args.get("ToolName") or "")
        else:
            for k in ("toolSummary", "CommandLine", "Path", "query", "Description", "Role"):
                if args.get(k):
                    detail = str(args[k])
                    break
    title = ("%s: %s" % (name, detail)) if detail else name
    return {"id": tc.get("id") or "", "title": title[:160], "status": "completed"}


def _file_stat_sig(fp):
    try:
        st = os.stat(fp)
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _agy_transcript_path(sid):
    safe = "".join(c for c in (sid or "") if c.isalnum() or c in "-_")[:80]
    if not safe:
        return ""
    log_dir = os.path.join(AGY_BRAIN_DIR, safe, ".system_generated", "logs")
    fp = os.path.join(log_dir, "transcript_full.jsonl")
    if os.path.exists(fp):
        return fp
    fp2 = os.path.join(log_dir, "transcript.jsonl")
    return fp2 if os.path.exists(fp2) else ""


def _load_agy_transcript(sid):
    fp = _agy_transcript_path(sid)
    if not fp:
        return []
    msgs = []
    cur_a = None

    def flush_a():
        nonlocal cur_a
        if not cur_a:
            return
        text = "\n\n".join(cur_a["parts"]).strip()
        think = "\n\n".join(cur_a["think"]).strip()
        tools = cur_a["tools"]
        if text or think or tools:
            item = {"role": "assistant", "text": text,
                    "ts": cur_a["ts"], "model": cur_a["model"]}
            if think:
                item["think"] = think[:20000]
            if tools:
                item["tools"] = tools[:80]
            msgs.append(item)
        cur_a = None

    try:
        with open(fp, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    o = json.loads(line)
                except Exception:
                    continue
                tp = o.get("type")
                if tp == "USER_INPUT":
                    flush_a()
                    raw = o.get("content") or ""
                    m = _USER_REQ_RE.search(raw)
                    utext = _strip_relay_sync_prefix((m.group(1) if m else raw).strip())
                    media = o.get("media") or []
                    if media and "[附" not in utext:
                        utext = (utext + ("\n" if utext else "") + "[附 %d 张图]" % len(media))
                    if utext:
                        msgs.append({"role": "user", "text": utext,
                                     "ts": _parse_iso_ts(o.get("created_at")),
                                     "model": ""})
                elif tp == "PLANNER_RESPONSE":
                    if cur_a is None:
                        cur_a = {"parts": [], "think": [], "tools": [],
                                 "ts": _parse_iso_ts(o.get("created_at")),
                                 "model": o.get("model") or ""}
                    if o.get("model"):
                        cur_a["model"] = o["model"]
                    ts = _parse_iso_ts(o.get("created_at"))
                    if ts:
                        cur_a["ts"] = ts
                    th = (o.get("thinking") or "").strip()
                    if th:
                        cur_a["think"].append(th)
                    for tc in (o.get("tool_calls") or []):
                        cur_a["tools"].append(_fmt_tool_call(tc))
                    ct = (o.get("content") or "").strip()
                    if ct:
                        cur_a["parts"].append(ct)
        flush_a()
    except Exception:
        return []
    return msgs


def trans_messages_for_ui(sid):
    web_fp = _trans_path(sid)
    web_sig = _file_stat_sig(web_fp)
    with _UI_TRANS_CACHE_LOCK:
        hit = _UI_TRANS_CACHE.get(sid)
        if hit is not None and hit[0] == web_sig:
            cached_nsids, cached_nfps, cached_msgs = hit[1], hit[2], hit[3]
            cur_nfps = tuple(
                (nsid, nfp, _file_stat_sig(nfp))
                for nsid in cached_nsids
                for nfp in (_agy_transcript_path(nsid),)
                if nfp
            )
            if cur_nfps == cached_nfps:
                _trim = globals().get("_trim_live_tail_for_ui")
                _res = list(cached_msgs)
                return _trim(sid, _res) if callable(_trim) else _res

    td = trans_load(sid)
    # 收集该窗口对应的全部官方 ACP 原生轨迹（包含原 sid、历史换底 acpSessionHistory 与当前 acpSessionId），
    # 同时排除已被「编辑重发 / 回滚倒带」作废的旧原生 ID（acpRewoundNativeSids），防止旧消息复活。
    rewound_sids = set(str(x) for x in (td.get("acpRewoundNativeSids") or []) if x)
    native_sids = []
    for cand in ([sid] + list(td.get("acpSessionHistory") or []) + [td.get("acpSessionId")]):
        if cand and str(cand) not in rewound_sids and cand not in native_sids:
            native_sids.append(cand)
    native_fps = tuple(
        (nsid, nfp, _file_stat_sig(nfp))
        for nsid in native_sids
        for nfp in (_agy_transcript_path(nsid),)
        if nfp
    )

    web_msgs = td.get("messages") or []
    native_msgs = []
    for nsid, _, _ in native_fps:
        native_msgs.extend(_load_agy_transcript(nsid))
    if not native_msgs:
        result = web_msgs
    else:
        # Antigravity 原生轨迹为官方轮次权威源（覆盖换底前后的全部官方子会话）；
        # 从 web_msgs 补回上传图片缩略图、checkpoint，并按时间轴并入中转站轮次及原生尚未覆盖的网页轮次。
        _IMG_TAG_RE = re.compile(r"(?:\s*\[(?:附\s*\d+\s*张图|附件\s*\d+\s*个)\])+\s*$")

        def _bare_user_text(s):
            t = re.sub(r"\s+", " ", (s or "").strip())
            return _IMG_TAG_RE.sub("", t).strip()

        web_files_by_key = {}
        web_files_by_ts = []
        web_ckpt_by_ts = []
        web_timing_by_ts = []
        extra_web_msgs = []
        native_keys = []
        for nm in native_msgs:
            n_role = nm.get("role") or ""
            n_ts = int(nm.get("ts") or 0)
            n_full = re.sub(r"\s+", " ", (nm.get("text") or "").strip())
            n_compact = re.sub(r"\s+", "", n_full)
            n_bare = _bare_user_text(n_full) if n_role == "user" else n_full
            n_has_img = bool(n_role == "user" and _IMG_TAG_RE.search(n_full))
            native_keys.append((n_role, n_ts, n_full, n_compact, n_bare, n_has_img))

        def _text_overlap_high(a, b):
            if not a or not b:
                return False
            short, long_ = (a, b) if len(a) <= len(b) else (b, a)
            if len(short) >= 16 and short in long_:
                return True
            if len(short) >= 40 and (short[:48] in long_ or short[-48:] in long_):
                return True
            # 长回复 8-gram 采样重合度：防中间插入工具导致首尾略有偏差的长任务漏网
            if len(short) >= 80:
                step = max(4, len(short) // 30)
                grams = [short[i:i + 8] for i in range(0, len(short) - 7, step)]
                if grams:
                    hit = sum(1 for g in grams if g in long_)
                    if hit / len(grams) >= 0.55:
                        return True
            return False

        def _covered_by_native(wm):
            w_role = wm.get("role") or ""
            w_ts = int(wm.get("ts") or 0)
            w_full = re.sub(r"\s+", " ", (wm.get("text") or "").strip())
            if not w_full:
                return True
            w_compact = re.sub(r"\s+", "", w_full)
            w_bare = _bare_user_text(w_full) if w_role == "user" else w_full
            w_has_img = bool(w_role == "user" and (wm.get("files") or _IMG_TAG_RE.search(w_full)))
            w_head, w_tail = w_full[:80], w_full[-80:]
            for n_role, n_ts, n_full, n_compact, n_bare, n_has_img in native_keys:
                # Tool/thinking-only native turns have no textual coverage. In
                # particular, "" in w_head is True: never let an empty prefix
                # hide completed web replies after switching account/session.
                if n_role != w_role or not n_full:
                    continue
                # 长任务可达 10~30 分钟，放宽至 3600s 避免超 5 分钟后双份去重漏网
                near_ts = (not w_ts or not n_ts or abs(n_ts - w_ts) <= 3600)
                if not near_ts:
                    continue
                n_head, n_tail = n_full[:80], n_full[-80:]
                if n_head == w_head or (len(w_tail) >= 16 and n_tail == w_tail):
                    return True
                if w_role == "user":
                    # 短文案带图（如「这是什么」vs「这是什么 [附 1 张图]」）或纯图消息（「[附件 1 个]」vs「[附 1 张图]」）精准去重
                    if w_bare and n_bare and w_bare[:80] == n_bare[:80]:
                        return True
                    if (not w_bare) and (not n_bare) and w_has_img and n_has_img and (not w_ts or not n_ts or abs(n_ts - w_ts) <= 120):
                        return True
                if len(w_head) >= 12 and (w_head in n_head or n_head in w_head):
                    return True
                if w_role == "assistant" and _text_overlap_high(w_compact, n_compact):
                    return True
            return False

        for idx, wm in enumerate(web_msgs):
            if wm.get("relay"):
                extra_web_msgs.append((idx, dict(wm)))
                continue
            if wm.get("role") == "assistant" and wm.get("checkpoint"):
                web_ckpt_by_ts.append((wm.get("ts") or 0, wm["checkpoint"]))
            if wm.get("role") == "assistant" and (wm.get("thinkSec") or wm.get("elapsedSec")):
                web_timing_by_ts.append((wm.get("ts") or 0, wm.get("thinkSec"), wm.get("elapsedSec")))
            if wm.get("role") == "user" and wm.get("files"):
                bkey = _bare_user_text(wm.get("text") or "")[:80]
                if bkey:
                    web_files_by_key.setdefault(bkey, []).append((int(wm.get("ts") or 0), wm["files"]))
                else:
                    web_files_by_ts.append((int(wm.get("ts") or 0), wm["files"]))
            if not _covered_by_native(wm):
                extra_web_msgs.append((idx, dict(wm)))
        out = []
        for idx, m in enumerate(native_msgs):
            item = dict(m)
            if item.get("role") == "user":
                raw_t = item.get("text") or ""
                bkey = _bare_user_text(raw_t)[:80]
                mts = int(item.get("ts") or 0)
                matched_files = None
                if bkey and bkey in web_files_by_key and web_files_by_key[bkey]:
                    cand_list = web_files_by_key[bkey]
                    best_i = 0
                    if mts:
                        best_i = min(range(len(cand_list)), key=lambda i: abs((cand_list[i][0] or mts) - mts))
                    matched_files = cand_list.pop(best_i)[1]
                elif (not bkey) and web_files_by_ts:
                    for fi, (fts, fval) in enumerate(web_files_by_ts):
                        if not mts or not fts or abs(fts - mts) <= 120:
                            matched_files = fval
                            web_files_by_ts.pop(fi)
                            break
                if matched_files:
                    item["files"] = matched_files
                    cleaned = _IMG_TAG_RE.sub("", raw_t).strip()
                    if cleaned:
                        item["text"] = cleaned
            elif item.get("role") == "assistant":
                mts = item.get("ts") or 0
                if web_ckpt_by_ts:
                    for ci, (cts, ck) in enumerate(web_ckpt_by_ts):
                        if abs(cts - mts) <= 30:
                            item["checkpoint"] = ck
                            web_ckpt_by_ts.pop(ci)
                            break
                if web_timing_by_ts and not item.get("thinkSec"):
                    for ti, (tts, tsec, esec) in enumerate(web_timing_by_ts):
                        if abs(tts - mts) <= 180:
                            if tsec:
                                item["thinkSec"] = tsec
                            if esec:
                                item["elapsedSec"] = esec
                            web_timing_by_ts.pop(ti)
                            break
            out.append((item.get("ts") or 0, 0, idx, item))
        if not extra_web_msgs:
            out.sort(key=lambda x: (x[0], x[1], x[2]))
            result = [x[3] for x in out]
        else:
            for idx, rm in extra_web_msgs:
                out.append((rm.get("ts") or 0, 1, idx, rm))
            out.sort(key=lambda x: (x[0], x[1], x[2]))
            result = [x[3] for x in out]

    with _UI_TRANS_CACHE_LOCK:
        _UI_TRANS_CACHE[sid] = (web_sig, tuple(native_sids), native_fps, [dict(m) for m in result])
        if len(_UI_TRANS_CACHE) > _UI_TRANS_CACHE_MAX:
            oldest = next(iter(_UI_TRANS_CACHE))
            if oldest != sid:
                _UI_TRANS_CACHE.pop(oldest, None)
    _trim = globals().get("_trim_live_tail_for_ui")
    _res = [dict(m) for m in result]
    return _trim(sid, _res) if callable(_trim) else _res


def _summarize_transcript_file(sid, fpath, st_mtime):
    d = trans_load(sid)
    alias_acp = d.get("acpSessionId") or ""
    hist_acp = tuple(dict.fromkeys(
        x for x in (list(d.get("acpSessionHistory") or []) + list(d.get("acpRewoundNativeSids") or [])) if x
    ))
    cwd = d.get("cwd") or ""
    wt = d.get("worktree") if isinstance(d.get("worktree"), dict) else None
    msgs = d.get("messages") or []
    if not msgs:
        return {
            "alias_acp": alias_acp,
            "hist_acp": hist_acp,
            "has_msgs": False,
            "iso_ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(int(st_mtime or 0))) if st_mtime else "",
            "title": ("🌿 " + wt.get("branch", "")) if wt else "新对话",
            "relay": False,
            "cwd": cwd,
            "worktree": wt,
        }
    max_ts = 0
    for msg in msgs:
        try:
            ts = int(msg.get("ts") or 0)
            if ts > max_ts:
                max_ts = ts
        except Exception:
            pass
    if max_ts <= 0:
        max_ts = int(st_mtime or 0)
    iso_ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(max_ts)) if max_ts > 0 else ""
    title = ""
    first_u = ""
    for msg in msgs:
        if msg.get("role") != "user":
            continue
        t = (msg.get("text") or "").split("\n📎")[0].strip()
        t = re.sub(r"\s+", " ", t)
        if not t:
            continue
        if not first_u:
            first_u = t
        if len(t) > 4:
            title = t
            break
    title = safe_session_title(title or first_u or "新对话", 36)
    return {
        "alias_acp": alias_acp,
        "hist_acp": hist_acp,
        "has_msgs": True,
        "iso_ts": iso_ts,
        "title": title,
        "relay": any(bool(msg.get("relay")) for msg in msgs),
        "cwd": cwd,
        "worktree": wt,
    }


def _scan_local_transcript_index(meta_map=None):
    """优先走 SQLite WAL 索引表毫秒返回（自动兼容并迁移遗留 transcripts/*.json）。"""
    meta_map = meta_map if isinstance(meta_map, dict) else {}
    entries = []
    seen = set()
    try:
        db = _get_trans_db()
        for sid, info in db.list_session_index():
            if not _LOCAL_SID_RE.match(sid):
                continue
            seen.add(sid)
            if (meta_map.get(sid) or {}).get("deleted"):
                continue
            entries.append((sid, info))
    except Exception:
        pass
    try:
        with os.scandir(TRANS_DIR) as it:
            for de in it:
                fn = de.name
                if not fn.endswith(".json"):
                    continue
                sid = fn[:-5]
                if sid in seen or not _LOCAL_SID_RE.match(sid):
                    continue
                seen.add(sid)
                if (meta_map.get(sid) or {}).get("deleted"):
                    continue
                try:
                    st = de.stat()
                    sig = (st.st_mtime_ns, st.st_size)
                except OSError:
                    continue
                with _TRANS_INDEX_LOCK:
                    hit = _TRANS_INDEX_CACHE.get(sid)
                if hit is not None and hit[0] == sig:
                    info = hit[1]
                else:
                    info = _summarize_transcript_file(sid, de.path, st.st_mtime)
                    with _TRANS_INDEX_LOCK:
                        _TRANS_INDEX_CACHE[sid] = (sig, info)
                entries.append((sid, info))
        with _TRANS_INDEX_LOCK:
            stale = [k for k in _TRANS_INDEX_CACHE if k not in seen]
            for k in stale:
                _TRANS_INDEX_CACHE.pop(k, None)
    except Exception:
        pass
    return entries


def _paginate_messages(msgs, limit=0, before=None):
    """对消息列表做尾部/向前分页，兼容 limit<=0 时返回全量，同时返回精确的全局偏移。"""
    total = len(msgs)
    try:
        lim = int(limit or 0)
    except (TypeError, ValueError):
        lim = 0
    if lim <= 0:
        return msgs, {
            "total": total,
            "start": 0,
            "end": total,
            "hasMore": False,
            "userBefore": 0,
        }
    lim = max(1, min(lim, 500))
    if before is None or before == "":
        end = total
    else:
        try:
            end = max(0, min(total, int(before)))
        except (TypeError, ValueError):
            end = total
    start = max(0, end - lim)
    user_before = sum(1 for m in msgs[:start] if m.get("role") == "user")
    return msgs[start:end], {
        "total": total,
        "start": start,
        "end": end,
        "hasMore": start > 0,
        "userBefore": user_before,
    }


def trans_search(q):
    q = (q or "").strip()
    if not q:
        return []
    try:
        rows = _get_trans_db().search_messages(q, limit=60)
        if rows:
            return [
                {"session": r["sid"], "index": 0, "role": r["role"], "snippet": r["snippet"]}
                for r in rows
            ]
    except Exception:
        pass
    ql = q.lower()
    hits = []
    try:
        for fn in os.listdir(TRANS_DIR):
            if not fn.endswith(".json"):
                continue
            sid = fn[:-5]
            d = trans_load(sid)
            for i, m in enumerate(d["messages"]):
                if ql in (m.get("text") or "").lower():
                    hits.append({"session": sid, "index": i,
                                 "role": m.get("role"),
                                 "snippet": (m.get("text") or "")[:180]})
                    break
    except Exception:
        pass
    return hits[:60]


def trans_export(sid, fmt="md"):
    d = trans_load(sid)
    msgs = trans_messages_for_ui(sid)
    meta = _meta().get(sid) or {}
    title = meta.get("title") or "会话"
    if fmt == "json":
        return json.dumps({"session": sid, "title": title,
                           "exported": time.strftime("%Y-%m-%d %H:%M:%S"),
                           "messages": msgs,
                           "usage": d["usage"]}, ensure_ascii=False, indent=2)
    out = ["# " + title, "",
           "- 会话 ID: `%s`" % sid,
           "- 导出时间: %s" % time.strftime("%Y-%m-%d %H:%M:%S")]
    u = d["usage"]
    if u:
        out.append("- 用量: in %d / out %d%s / %d 轮" % (
            u.get("in", 0), u.get("out", 0),
            (" / think %d" % u["think"]) if u.get("think") else "",
            u.get("turns", 0)))
    out.append("")
    for m in msgs:
        who = "你" if m.get("role") == "user" else "Antigravity"
        ts = time.strftime("%H:%M:%S", time.localtime(m.get("ts") or 0))
        out.append("## %s  %s%s" % (who, ts,
                                    ("  `" + m["model"] + "`") if m.get("model") else ""))
        out.append("")
        out.append(m.get("text") or "")
        out.append("")
    return "\n".join(out)


def usage_all():
    rows = []
    try:
        for fn in os.listdir(TRANS_DIR):
            if not fn.endswith(".json"):
                continue
            sid = fn[:-5]
            d = trans_load(sid)
            u = d["usage"]
            if not u:
                continue
            meta = _meta().get(sid) or {}
            rows.append({"session": sid, "title": meta.get("title") or sid[:8],
                         "in": u.get("in", 0), "out": u.get("out", 0),
                         "think": u.get("think", 0),
                         "cacheRead": u.get("cacheRead", 0),
                         "cacheWrite": u.get("cacheWrite", 0),
                         "turns": u.get("turns", 0)})
    except Exception:
        pass
    rows.sort(key=lambda x: x["in"] + x["out"], reverse=True)
    tot = {"in": sum(r["in"] for r in rows), "out": sum(r["out"] for r in rows),
           "think": sum(r["think"] for r in rows),
           "cacheRead": sum(r["cacheRead"] for r in rows),
           "cacheWrite": sum(r["cacheWrite"] for r in rows),
           "turns": sum(r["turns"] for r in rows)}
    tot["total"] = tot["in"] + tot["out"]
    denom = tot["in"] + tot["cacheRead"]
    tot["cacheRate"] = round(tot["cacheRead"] / denom * 100, 1) if denom else 0.0
    return {"rows": rows, "total": tot}


def _meta():
    try:
        with open(META_FILE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save_meta(d):
    os.makedirs(STATE, exist_ok=True)
    tmp = META_FILE + ".tmp.%d" % threading.get_ident()
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(tmp, META_FILE)


def rename_session(sid, title):
    if not sid:
        return False
    m = _meta()
    m.setdefault(sid, {})["title"] = safe_session_title(title)
    _save_meta(m)
    return True


def delete_session(sid, purge=False):
    if not sid:
        return False
    m = _meta()
    m[sid] = {"deleted": True, "purged": bool(purge)} if purge else {"deleted": True}
    _save_meta(m)
    if purge:
        try:
            db_fn = globals().get("_get_trans_db")
            if callable(db_fn):
                db = db_fn()
                if hasattr(db, "delete_transcript"):
                    db.delete_transcript(sid)
                elif hasattr(db, "_conn"):
                    with db._lock:
                        db._conn.execute("DELETE FROM transcripts WHERE sid=?", (sid,))
                        db._conn.commit()
        except Exception:
            pass
        try:
            if "providers_mod" in globals() and hasattr(providers_mod, "truncate"):
                providers_mod.truncate(sid, 0)
        except Exception:
            pass
        try:
            if "compress_mod" in globals() and hasattr(compress_mod, "reset"):
                compress_mod.reset(sid)
        except Exception:
            pass
        try:
            vdir = os.path.join(STATE, "vaults")
            if os.path.isdir(vdir):
                for vfn in os.listdir(vdir):
                    if vfn.startswith("v_") and vfn.endswith(".json"):
                        vfp = os.path.join(vdir, vfn)
                        try:
                            with open(vfp, encoding="utf-8") as vf:
                                vd = json.load(vf)
                            if isinstance(vd, dict) and vd.get("session_id") == sid:
                                os.unlink(vfp)
                        except Exception:
                            pass
        except Exception:
            pass
    return True
