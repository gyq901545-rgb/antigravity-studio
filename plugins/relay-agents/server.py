#!/usr/bin/env python3
"""relay-agents: Zero-dependency stdio MCP server bridging antigravity-web relay providers."""
import base64
import concurrent.futures
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
import uuid

def _detect_agy_web_dir():
    for cand in (
        os.environ.get("AGY_WEB_DIR", ""),
        "/root/Documents/deepseek-harness/default-workspace/antigravity-web",
        "/srv/antigravity-web",
        "/opt/antigravity-web",
        os.path.expanduser("~/antigravity-web"),
    ):
        if cand and os.path.isdir(cand) and os.path.isfile(os.path.join(cand, "providers.py")):
            return cand
    return "/srv/antigravity-web"


AGY_WEB_DIR = _detect_agy_web_dir()
if AGY_WEB_DIR not in sys.path:
    sys.path.insert(0, AGY_WEB_DIR)

import providers as P  # noqa: E402

THREADS_FILE = os.path.expanduser("~/.gemini/memory/relay_threads.json")
THREADS_LOCK = threading.Lock()
STDOUT_LOCK = threading.Lock()
ACTIVE_LOCK = threading.Lock()
ACTIVE_CALLS = {}
MAX_REPLY_CHARS = 16000
MAX_TOOL_OUT_CHARS = 8000
MAX_IMAGES_PER_CALL = 8
MAX_WORKER_IMAGE_TURNS = 2
_IMAGE_EXTS = frozenset((".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"))

SENSITIVE_RE = re.compile(
    r"(token|secret|credential|password|cookie|oauth|id_rsa|\.env($|\.)|\.pem$|\.key$|providers\.json$)",
    re.I,
)


def _detect_img_mime(path, data=b""):
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    ext = os.path.splitext(path)[1].lower()
    return {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
        ".gif": "image/gif",
        ".bmp": "image/bmp",
    }.get(ext, "image/png")


def _encode_local_image(path, cwd="/root", max_side=1600, max_bytes=320 * 1024):
    """Read & optionally downscale a local image into (mime, base64_str, w, h, resolved_path)."""
    fp = _resolve_path(path, cwd)
    if SENSITIVE_RE.search(os.path.basename(fp)):
        raise RuntimeError("敏感文件禁止作为图像读取: " + fp)
    if not os.path.isfile(fp):
        raise RuntimeError("图片文件不存在: " + fp)
    ext = os.path.splitext(fp)[1].lower()
    if ext not in _IMAGE_EXTS:
        raise RuntimeError("不支持的图片格式 (%s): %s" % (ext or "无后缀", fp))
    with open(fp, "rb") as f:
        raw = f.read()
    if not raw:
        raise RuntimeError("图片文件为空: " + fp)
    w, h = 0, 0
    out_bytes = raw
    mime = _detect_img_mime(fp, raw)
    try:
        from PIL import Image as _PILImage
        with _PILImage.open(io.BytesIO(raw)) as im:
            w, h = im.size
            need_resize = max(w, h) > max_side
            need_compress = len(raw) > max_bytes
            if need_resize or need_compress:
                if need_resize:
                    scale = max_side / float(max(w, h))
                    nw, nh = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
                    work = im.resize((nw, nh), _PILImage.LANCZOS)
                else:
                    nw, nh = w, h
                    work = im.copy()
                if work.mode in ("RGBA", "LA", "P"):
                    bg = _PILImage.new("RGB", work.size, (255, 255, 255))
                    conv = work.convert("RGBA")
                    bg.paste(conv, mask=conv.split()[-1])
                    work = bg
                elif work.mode not in ("RGB", "L"):
                    work = work.convert("RGB")
                buf = io.BytesIO()
                work.save(buf, format="JPEG", quality=90, optimize=True)
                cand = buf.getvalue()
                if cand and (need_resize or len(cand) < len(raw)):
                    out_bytes = cand
                    mime = "image/jpeg"
                    w, h = nw, nh
    except Exception:
        pass
    return mime, base64.b64encode(out_bytes).decode("ascii"), w, h, fp


def _load_image_list(images, cwd="/root"):
    if not images:
        return []
    if isinstance(images, str):
        images = [images]
    items = []
    for p in list(images)[:MAX_IMAGES_PER_CALL]:
        if isinstance(p, str) and p.strip():
            items.append(_encode_local_image(p.strip(), cwd=cwd))
    return items


def _build_multimodal_content(text, image_items, kind="openai", api_mode="chat"):
    """Build protocol-appropriate user content (plain str when no images)."""
    if not image_items:
        return text
    if kind == "anthropic":
        parts = [{"type": "text", "text": text}]
        for mime, b64, w, h, label in image_items:
            dim = (" (%dx%d)" % (w, h)) if (w and h) else ""
            parts.append({"type": "text", "text": "[本地图像: %s%s]" % (label, dim)})
            parts.append({"type": "image", "source": {"type": "base64", "media_type": mime, "data": b64}})
        return parts
    if kind == "openai" and api_mode == "responses":
        parts = [{"type": "input_text", "text": text}]
        for mime, b64, w, h, label in image_items:
            dim = (" (%dx%d)" % (w, h)) if (w and h) else ""
            parts.append({"type": "input_text", "text": "[本地图像: %s%s]" % (label, dim)})
            parts.append({"type": "input_image", "image_url": "data:%s;base64,%s" % (mime, b64)})
        return parts
    parts = [{"type": "text", "text": text}]
    for mime, b64, w, h, label in image_items:
        dim = (" (%dx%d)" % (w, h)) if (w and h) else ""
        parts.append({"type": "text", "text": "[本地图像: %s%s]" % (label, dim)})
        parts.append({"type": "image_url", "image_url": {"url": "data:%s;base64,%s" % (mime, b64)}})
    return parts


def _trim_worker_images(seq, max_keep=MAX_WORKER_IMAGE_TURNS):
    """Strip older image blocks in multi-round worker loops to avoid base64 bloat."""
    img_idxs = []
    for idx, m in enumerate(seq):
        if isinstance(m, dict) and isinstance(m.get("content"), list):
            if any(isinstance(x, dict) and x.get("type") in ("image_url", "input_image", "image") for x in m["content"]):
                img_idxs.append(idx)
    if len(img_idxs) <= max_keep:
        return
    for idx in img_idxs[:-max_keep]:
        parts = seq[idx]["content"]
        kept = [x for x in parts if not (isinstance(x, dict) and x.get("type") in ("image_url", "input_image", "image"))]
        txt_type = "input_text" if any(isinstance(x, dict) and x.get("type") == "input_text" for x in kept) else "text"
        kept.append({"type": txt_type, "text": "[历史图像已裁剪以节省上下文]"})
        seq[idx]["content"] = kept


def _load_threads():
    if not os.path.isfile(THREADS_FILE):
        return {}
    try:
        with open(THREADS_FILE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save_threads(data):
    os.makedirs(os.path.dirname(THREADS_FILE), exist_ok=True)
    tmp = THREADS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, THREADS_FILE)


def _resolve_provider(pid_or_name, model=None):
    all_p = P.load_providers()
    if not all_p:
        raise RuntimeError("中转站尚未配置任何上游（providers.json 为空）")
    target = (pid_or_name or "").strip().lower()
    pr = None
    if target:
        for p in all_p:
            if (p.get("id") or "").lower() == target or (p.get("name") or "").lower() == target:
                pr = p
                break
        if not pr:
            for p in all_p:
                if target in (p.get("id") or "").lower() or target in (p.get("name") or "").lower():
                    pr = p
                    break
    else:
        pr = all_p[0]
    if not pr:
        avail = [p.get("id") for p in all_p]
        raise RuntimeError("找不到上游 '%s'，可用上游：%s" % (pid_or_name, ", ".join(avail)))
    mdl = (model or "").strip() or ((pr.get("models") or [""])[0])
    if not mdl:
        raise RuntimeError("上游 '%s' 未配置默认模型，请显式传 model" % pr.get("id"))
    return pr, mdl


def _make_deadline_stop(timeout, cancel_stop=None):
    deadline = time.monotonic() + max(5.0, float(timeout or 90))
    state = {"reason": None}

    def _pred():
        if cancel_stop and cancel_stop():
            state["reason"] = "cancelled"
            return True
        if time.monotonic() >= deadline:
            state["reason"] = "timeout"
            return True
        return False

    return _pred, state


def _map_effort_value(effort, api_mode="chat"):
    e = (effort or "").strip().lower()
    if not e:
        return None
    if api_mode == "responses" and hasattr(P, "_map_effort_for_responses"):
        v = P._map_effort_for_responses(e)
        return v if v in ("low", "medium", "high", "xhigh", "max") else None
    if hasattr(P, "_map_effort_for_chat"):
        v = P._map_effort_for_chat(e)
        return v if v in ("low", "medium", "high", "xhigh", "max") else None
    return e if e in ("low", "medium", "high", "xhigh", "max") else None


def _needs_reasoning_roundtrip(model):
    low = (model or "").lower()
    return any(k in low for k in ("deepseek", "kimi", "glm", "qwen", "minimax", "r1", "grok"))


def _match_rejected_param(exc, candidates):
    if hasattr(P, "_match_optional_param"):
        bad = P._match_optional_param(exc, candidates)
        if bad:
            return bad
    status = getattr(exc, "status", None) or getattr(exc, "code", None)
    body = (getattr(exc, "body", None) or str(exc) or "").lower()
    if status not in (400, 403, 422):
        return None
    if "tool_choice" in candidates and "provider_not_in_key_scope" in body:
        return "tool_choice"
    for p in candidates:
        if p.lower() in body:
            return p
    return None


def _accumulate_usage(total_usage, u):
    if not isinstance(u, dict):
        return
    total_usage["in"] = total_usage.get("in", 0) + (int(u.get("in") or 0))
    total_usage["out"] = total_usage.get("out", 0) + (int(u.get("out") or 0))
    for k in ("cacheRead", "cacheWrite", "think"):
        if u.get(k):
            total_usage[k] = total_usage.get(k, 0) + int(u[k])


def _call_chat_once(provider, model, messages, effort=None, timeout=90, should_stop=None, on_delta=None, on_think=None):
    """Single non-tool completion across OpenAI chat / Responses / Anthropic."""
    kind = (provider.get("kind") or "openai").lower()
    api_mode = (provider.get("api") or "chat").lower()
    base = P._norm_base(provider.get("base")) if hasattr(P, "_norm_base") else (provider.get("base") or "").rstrip("/")
    key = provider.get("key") or ""
    acc_text, acc_think = [], []
    eff_stop, stop_state = _make_deadline_stop(timeout, should_stop)
    stop_cls = getattr(P, "StopRequested", RuntimeError)

    def _emit_t(t):
        if not t:
            return
        acc_text.append(t)
        if on_delta:
            try:
                on_delta(t)
            except Exception:
                pass

    def _emit_th(th):
        if not th:
            return
        acc_think.append(th)
        if on_think:
            try:
                on_think(th)
            except Exception:
                pass

    if kind == "openai" and api_mode == "responses":
        url = base + "/v1/responses"
        hdr = {
            "content-type": "application/json",
            "authorization": "Bearer " + key,
            "user-agent": provider.get("ua") or P.UA,
            "accept": "text/event-stream",
        }
        if provider.get("originator"):
            hdr["originator"] = provider["originator"]
        sys_parts = [m["content"] for m in messages if m.get("role") == "system" and m.get("content")]
        non_sys = [m for m in messages if m.get("role") != "system"]
        inp = []
        for m in non_sys:
            c = m.get("content")
            role = m.get("role")
            txt_type = "output_text" if role == "assistant" else "input_text"
            if isinstance(c, list):
                parts = []
                for x in c:
                    if not isinstance(x, dict):
                        continue
                    t = x.get("type")
                    if t in ("input_text", "output_text", "input_image"):
                        parts.append(x)
                    elif t == "text":
                        parts.append({"type": txt_type, "text": x.get("text") or ""})
                    elif t == "image_url":
                        u = (x.get("image_url") or {}).get("url") or ""
                        parts.append({"type": "input_image", "image_url": u})
                inp.append({"role": role, "content": parts or [{"type": txt_type, "text": ""}]})
            else:
                inp.append({"role": role, "content": [{"type": txt_type, "text": str(c or "")}]})
        body = {"model": model, "input": inp, "stream": True, "store": False}
        if sys_parts:
            body["instructions"] = "\n\n".join(sys_parts)
        eff_val = _map_effort_value(effort, "responses")
        if eff_val:
            body["reasoning"] = {"effort": eff_val}
        if hasattr(P, "_apply_surplus_controls"):
            P._apply_surplus_controls(provider, body=body, hdr=hdr)
        for _attempt in range(4):
            acc_text.clear()
            acc_think.clear()
            try:
                text, _calls, usage = P._responses_stream(
                    url, hdr, body,
                    _emit_t,
                    _emit_th,
                    timeout=timeout,
                    should_stop=eff_stop,
                )
                return (text or "".join(acc_text)), "".join(acc_think), usage
            except stop_cls:
                if stop_state["reason"] == "cancelled":
                    raise RuntimeError("请求已取消")
                partial = "".join(acc_text)
                if partial.strip():
                    return partial + ("\n\n[注意：已达 timeout_sec=%ds 上限，输出已截断]" % int(timeout)), "".join(acc_think), {}
                raise RuntimeError("请求超时 (超过 %ds)" % int(timeout))
            except RuntimeError as exc:
                bad = _match_rejected_param(exc, ("reasoning", "store"))
                if bad == "reasoning" and isinstance(body.get("reasoning"), dict) and body["reasoning"].get("effort") in ("xhigh", "max"):
                    body["reasoning"] = {"effort": "high"}
                    continue
                if bad and bad in body:
                    body.pop(bad, None)
                    continue
                raise

    body = P.build_payload(provider, model, messages)
    if kind == "openai":
        body["stream_options"] = {"include_usage": True}
        eff_val = _map_effort_value(effort, "chat")
        if eff_val:
            body["reasoning_effort"] = eff_val
    for _attempt in range(4):
        acc_text.clear()
        acc_think.clear()
        try:
            usage = P.stream_upstream(
                provider, body,
                _emit_t,
                _emit_th,
                timeout=timeout,
                should_stop=eff_stop,
            )
            return "".join(acc_text), "".join(acc_think), usage
        except stop_cls:
            if stop_state["reason"] == "cancelled":
                raise RuntimeError("请求已取消")
            partial = "".join(acc_text)
            if partial.strip():
                return partial + ("\n\n[注意：已达 timeout_sec=%ds 上限，输出已截断]" % int(timeout)), "".join(acc_think), {}
            raise RuntimeError("请求超时 (超过 %ds)" % int(timeout))
        except RuntimeError as exc:
            bad = _match_rejected_param(exc, ("reasoning_effort", "stream_options"))
            if bad == "reasoning_effort" and body.get("reasoning_effort") in ("xhigh", "max"):
                body["reasoning_effort"] = "high"
                continue
            if bad and bad in body:
                body.pop(bad, None)
                continue
            raise
    return "".join(acc_text), "".join(acc_think), {}


# ---------- Safe Read-Only Tools for relay_worker ----------
WORKER_TOOLS_OAI = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a text file (1-based inclusive line range, max 250 lines) or natively view a local image file (.png/.jpg/.jpeg/.webp/.gif/.bmp).",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "start_line": {"type": "integer"},
                    "end_line": {"type": "integer"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": "List files and subdirectories in a directory.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_text",
            "description": "Search text/regex in files using ripgrep (rg).",
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string"},
                    "path": {"type": "string"},
                },
                "required": ["pattern"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "find_files",
            "description": "Find files by filename pattern using fd.",
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string"},
                    "path": {"type": "string"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "git_readonly",
            "description": "Run read-only git subcommands (status, diff, log, show, branch, rev-parse).",
            "parameters": {
                "type": "object",
                "properties": {
                    "args": {"type": "array", "items": {"type": "string"}},
                    "cwd": {"type": "string"},
                },
                "required": ["args"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": "Multi-engine web search (Exa/Bing/AnySearch/DDG + github/hn/wikipedia/stackoverflow/npm/reddit/v2ex/juejin/arxiv).",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "count": {"type": "integer"},
                    "mode": {"type": "string"},
                    "platform": {"type": "string"},
                    "time_range": {"type": "string"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fetch_url",
            "description": "Fetch a web page or remote PDF/Office doc and extract clean Markdown.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string"},
                    "max_chars": {"type": "integer"},
                    "render": {"type": "string"},
                },
                "required": ["url"],
            },
        },
    },
]

WORKER_TOOLS_RESPONSES = [
    {
        "type": "function",
        "name": t["function"]["name"],
        "description": t["function"]["description"],
        "parameters": t["function"]["parameters"],
    }
    for t in WORKER_TOOLS_OAI
]

WORKER_TOOL_SCHEMAS = {
    t["function"]["name"]: t["function"]["parameters"]
    for t in WORKER_TOOLS_OAI
}


def _coerce_xml_arg(val, prop_schema):
    raw = val.strip()
    ptype = (prop_schema or {}).get("type") if isinstance(prop_schema, dict) else None
    if ptype == "integer":
        try:
            return int(raw)
        except Exception:
            return raw
    if ptype == "number":
        try:
            return float(raw)
        except Exception:
            return raw
    if ptype == "boolean":
        low = raw.lower()
        if low in ("true", "1", "yes"):
            return True
        if low in ("false", "0", "no"):
            return False
        return raw
    if ptype in ("array", "object"):
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, (list, dict)):
                return parsed
        except Exception:
            pass
        if ptype == "array":
            try:
                return shlex.split(raw)
            except Exception:
                return [raw] if raw else []
    return raw


def _parse_xml_call_block(inner, tool_schemas):
    s = inner.strip()
    if not s:
        return None
    if s.startswith("{"):
        try:
            obj = json.loads(s)
            if isinstance(obj, dict) and obj.get("name"):
                args = obj.get("arguments") or obj.get("args") or obj.get("parameters") or {}
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except Exception:
                        args = {}
                return {"name": str(obj["name"]).strip(), "args": json.dumps(args if isinstance(args, dict) else {}, ensure_ascii=False)}
        except Exception:
            pass

    m_fn = re.search(
        r"<function(?:=([A-Za-z0-9_.-]+)|\s+name\s*=\s*['\"]?([A-Za-z0-9_.-]+)['\"]?\s*)>([\s\S]*?)</function>",
        s,
    )
    if not m_fn:
        m_fn = re.search(
            r"<invoke\s+name\s*=\s*['\"]?([A-Za-z0-9_.-]+)['\"]?\s*>([\s\S]*?)</invoke>",
            s,
        )
        if not m_fn:
            return None
        fname = (m_fn.group(1) or "").strip()
        fbody = m_fn.group(2) or ""
    else:
        fname = (m_fn.group(1) or m_fn.group(2) or "").strip()
        fbody = m_fn.group(3) or ""

    if fname not in tool_schemas:
        return None
    props = (tool_schemas[fname] or {}).get("properties") or {}
    parsed_args = {}
    for pm in re.finditer(
        r"<parameter(?:=([A-Za-z0-9_.-]+)|\s+name\s*=\s*['\"]?([A-Za-z0-9_.-]+)['\"]?\s*)>([\s\S]*?)</parameter>",
        fbody,
    ):
        pkey = (pm.group(1) or pm.group(2) or "").strip()
        pval = pm.group(3) or ""
        if pkey:
            parsed_args[pkey] = _coerce_xml_arg(pval, props.get(pkey))
    if not parsed_args and props:
        for pk in props:
            km = re.search(r"<%s>([\s\S]*?)</%s>" % (re.escape(pk), re.escape(pk)), fbody)
            if km:
                parsed_args[pk] = _coerce_xml_arg(km.group(1), props.get(pk))
    return {"name": fname, "args": json.dumps(parsed_args, ensure_ascii=False)}


def _extract_xml_tool_calls(text, tool_schemas):
    if not text or ("<tool_call" not in text and "<invoke" not in text):
        return [], text or ""
    masked = re.sub(r"```[\s\S]*?```", lambda m: " " * len(m.group(0)), text)
    calls = []
    spans = []
    for m in re.finditer(r"<tool_call>([\s\S]*?)</tool_call>", masked):
        parsed = _parse_xml_call_block(m.group(1), tool_schemas)
        if parsed:
            parsed["id"] = "xml_call_%d" % (len(calls) + 1)
            calls.append(parsed)
            spans.append((m.start(), m.end()))
    if not calls:
        for m in re.finditer(r"<invoke\s+name\s*=\s*['\"]?[A-Za-z0-9_.-]+['\"]?\s*>[\s\S]*?</invoke>", masked):
            parsed = _parse_xml_call_block(m.group(0), tool_schemas)
            if parsed:
                parsed["id"] = "xml_call_%d" % (len(calls) + 1)
                calls.append(parsed)
                spans.append((m.start(), m.end()))
    if not calls:
        return [], text
    out_parts = []
    last_pos = 0
    for s, e in spans:
        out_parts.append(text[last_pos:s])
        last_pos = e
    out_parts.append(text[last_pos:])
    return calls, "".join(out_parts).strip()


def _build_xml_tool_guide():
    lines = [
        "\n\n【只读工具调用格式（XML 模式）】",
        "当你需要调用工具时，请直接输出如下 XML 块（可在一轮内连续输出多个以并行执行），输出后立即结束本轮等待结果：",
        "<tool_call>\n<function=工具名>\n<parameter=参数名>参数值</parameter>\n</function>\n</tool_call>",
        "可用工具：",
    ]
    for t in WORKER_TOOLS_OAI:
        fn = t["function"]
        props = (fn.get("parameters") or {}).get("properties") or {}
        req = set((fn.get("parameters") or {}).get("required") or [])
        pdesc = ", ".join(("%s*" if k in req else "%s") % k for k in props)
        lines.append("- %s(%s): %s" % (fn["name"], pdesc, fn["description"]))
    return "\n".join(lines)


def _resolve_path(p, cwd):
    p = (p or "").strip() or cwd
    if not os.path.isabs(p):
        p = os.path.join(cwd, p)
    return os.path.realpath(p)


def _exec_worker_tool(name, args_raw, cwd, pending_images=None):
    try:
        args = json.loads(args_raw) if isinstance(args_raw, str) else (args_raw or {})
    except Exception:
        args = {}
    if not isinstance(args, dict):
        args = {}

    if name == "read_file":
        fp = _resolve_path(args.get("path"), cwd)
        if SENSITIVE_RE.search(os.path.basename(fp)):
            return "ERROR: 敏感凭据文件禁止读取"
        if not os.path.isfile(fp):
            return "ERROR: 文件不存在: " + fp
        ext = os.path.splitext(fp)[1].lower()
        if ext in _IMAGE_EXTS:
            try:
                item = _encode_local_image(fp, cwd=cwd)
                if pending_images is not None:
                    pending_images.append(item)
                _, _, w, h, rfp = item
                dim = ("%dx%d" % (w, h)) if (w and h) else "尺寸未知"
                return "已加载本地图片 %s（%s），画面已附在紧随的视觉消息中供你直接观察分析。" % (rfp, dim)
            except Exception as ex:
                return "ERROR: 图片加载失败: " + str(ex)[:200]
        try:
            with open(fp, encoding="utf-8", errors="replace") as f:
                lines = f.readlines()
            s = max(1, int(args.get("start_line") or 1))
            e = min(len(lines), int(args.get("end_line") or (s + 199)))
            if e - s > 250:
                e = s + 250
            out = "".join("%d: %s" % (i, lines[i - 1]) for i in range(s, e + 1))
            return out[:MAX_TOOL_OUT_CHARS]
        except Exception as ex:
            return "ERROR: " + str(ex)[:200]

    if name == "list_dir":
        dp = _resolve_path(args.get("path"), cwd)
        if not os.path.isdir(dp):
            return "ERROR: 目录不存在: " + dp
        try:
            items = sorted(os.listdir(dp))[:120]
            lines = []
            for it in items:
                full = os.path.join(dp, it)
                tag = "/" if os.path.isdir(full) else ""
                lines.append(it + tag)
            return "\n".join(lines)[:MAX_TOOL_OUT_CHARS]
        except Exception as ex:
            return "ERROR: " + str(ex)[:200]

    if name == "search_text":
        pat = str(args.get("pattern") or "").strip()
        if not pat:
            return "ERROR: pattern 不能为空"
        target = _resolve_path(args.get("path"), cwd)
        rg = shutil.which("rg")
        if not rg:
            return "ERROR: rg 不可用"
        try:
            r = subprocess.run(
                [rg, "-n", "--max-count", "15", "--max-columns", "200",
                 "--glob", "!.git", "--glob", "!node_modules", "--glob", "!*.env*",
                 "--glob", "!*token*", "--glob", "!*credential*", pat, target],
                capture_output=True, text=True, timeout=10,
            )
            txt = (r.stdout or "").strip()
            return (txt[:MAX_TOOL_OUT_CHARS] if txt else "(无匹配)")
        except Exception as ex:
            return "ERROR: " + str(ex)[:200]

    if name == "find_files":
        pat = str(args.get("pattern") or "").strip()
        target = _resolve_path(args.get("path"), cwd)
        fd = shutil.which("fd") or shutil.which("fdfind")
        if not fd:
            return "ERROR: fd 不可用"
        cmd = [fd, "--max-depth", "4", "--max-results", "40",
               "--exclude", ".git", "--exclude", "node_modules"]
        if pat:
            cmd += ["-i", pat]
        cmd.append(target)
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=8)
            lines = [ln for ln in (r.stdout or "").splitlines()
                     if ln.strip() and not SENSITIVE_RE.search(os.path.basename(ln))]
            return ("\n".join(lines)[:MAX_TOOL_OUT_CHARS] if lines else "(无匹配)")
        except Exception as ex:
            return "ERROR: " + str(ex)[:200]

    if name == "git_readonly":
        raw_gargs = args.get("args")
        if isinstance(raw_gargs, str):
            try:
                loaded = json.loads(raw_gargs)
                raw_gargs = loaded if isinstance(loaded, list) else shlex.split(raw_gargs)
            except Exception:
                raw_gargs = shlex.split(raw_gargs)
        gargs = [str(x) for x in (raw_gargs or []) if str(x).strip()]
        allowed = {"status", "diff", "log", "show", "branch", "rev-parse", "ls-files"}
        if not gargs or gargs[0] not in allowed:
            return "ERROR: 仅允许只读 git 子命令: " + ", ".join(sorted(allowed))
        gcwd = _resolve_path(args.get("cwd"), cwd)
        try:
            r = subprocess.run(["git", "-C", gcwd] + gargs,
                               capture_output=True, text=True, timeout=10)
            out = (r.stdout or "") + (("\nSTDERR: " + r.stderr) if r.stderr else "")
            return (out.strip()[:MAX_TOOL_OUT_CHARS] or "(空输出)")
        except Exception as ex:
            return "ERROR: " + str(ex)[:200]

    if name == "web_search":
        try:
            import search_engine as _se
            return _se.web_search(
                args.get("query") or "",
                count=args.get("count") or 6,
                mode=args.get("mode") or "auto",
                platform=args.get("platform") or "",
                time_range=args.get("time_range") or "",
            )[:MAX_TOOL_OUT_CHARS]
        except Exception as ex:
            return "ERROR: " + str(ex)[:200]

    if name == "fetch_url":
        try:
            import search_engine as _se
            mx = min(int(args.get("max_chars") or MAX_TOOL_OUT_CHARS), MAX_TOOL_OUT_CHARS)
            return _se.fetch_url(
                args.get("url") or "",
                max_chars=mx,
                render=args.get("render") or "auto",
            )[:MAX_TOOL_OUT_CHARS]
        except Exception as ex:
            return "ERROR: " + str(ex)[:200]

    return "ERROR: 未知只读工具: " + str(name)


def _run_worker(provider, model, task, cwd="/root", max_rounds=6, effort=None, timeout=120, images=None, should_stop=None):
    kind = (provider.get("kind") or "openai").lower()
    api_mode = (provider.get("api") or "chat").lower()
    base = P._norm_base(provider.get("base")) if hasattr(P, "_norm_base") else (provider.get("base") or "").rstrip("/")
    key = provider.get("key") or ""
    cwd = os.path.abspath(cwd or "/root")
    max_rounds = max(1, min(int(max_rounds or 6), 12))
    init_imgs = _load_image_list(images, cwd=cwd)
    sys_prompt = (
        "你是一个严谨的只读工程、调研与多模态盲审协作者（Worker Agent）。"
        "你可以调用提供的只读工具（read_file, list_dir, search_text, find_files, git_readonly, web_search, fetch_url）"
        "自主查阅代码、本地图片（read_file 原生支持直接查看 .png/.jpg/.webp 图像）、仓库状态或公开网页资料。"
        "禁止臆测未读过的代码或未看清的图像细节；完成后直接用简洁清晰的简体中文给出结构化结论、关键依据与文件路径。"
        "当前工作目录：" + cwd
    )
    tools_used = []
    total_usage = {"in": 0, "out": 0}
    eff_stop, stop_state = _make_deadline_stop(timeout, should_stop)
    stop_cls = getattr(P, "StopRequested", RuntimeError)

    # Anthropic 或无工具支持时退回高质量单轮多模态分析
    if kind == "anthropic":
        user_content = _build_multimodal_content(task, init_imgs, kind="anthropic", api_mode=api_mode)
        txt, th, u = _call_chat_once(
            provider, model,
            [{"role": "system", "content": sys_prompt}, {"role": "user", "content": user_content}],
            effort=effort, timeout=timeout, should_stop=should_stop,
        )
        return {"rounds": 1, "tools_used": [], "images_loaded": len(init_imgs),
                "report": txt[:MAX_REPLY_CHARS],
                "thinking": th[:2000], "usage": u}

    hdr = {
        "content-type": "application/json",
        "authorization": "Bearer " + key,
        "user-agent": provider.get("ua") or P.UA,
        "accept": "text/event-stream",
    }
    if provider.get("originator"):
        hdr["originator"] = provider["originator"]

    if api_mode == "responses":
        url = base + "/v1/responses"
        init_content = _build_multimodal_content(task, init_imgs, kind="openai", api_mode="responses")
        inp = [{"role": "user", "content": init_content}]
        last_text, last_think = "", ""
        images_loaded = len(init_imgs)
        eff_val = _map_effort_value(effort, "responses")
        use_effort = bool(eff_val)
        for rnd in range(1, max_rounds + 1):
            _trim_worker_images(inp)
            body = {
                "model": model, "instructions": sys_prompt, "input": inp,
                "tools": WORKER_TOOLS_RESPONSES, "stream": True, "store": False,
            }
            if use_effort and eff_val:
                body["reasoning"] = {"effort": eff_val}
            if hasattr(P, "_apply_surplus_controls"):
                P._apply_surplus_controls(provider, body=body, hdr=hdr)
            t_acc, th_acc = [], []
            text, calls, u = "", [], {}
            for _attempt in range(4):
                t_acc.clear()
                th_acc.clear()
                try:
                    text, calls, u = P._responses_stream(
                        url, hdr, body,
                        lambda x: t_acc.append(x), lambda x: th_acc.append(x),
                        timeout=timeout, should_stop=eff_stop,
                    )
                    break
                except stop_cls:
                    if stop_state["reason"] == "cancelled":
                        raise RuntimeError("请求已取消")
                    partial = "".join(t_acc) or last_text
                    return {"rounds": rnd, "tools_used": tools_used, "images_loaded": images_loaded,
                            "report": (partial + "\n\n[注意：已达 timeout_sec 上限提前返回]")[:MAX_REPLY_CHARS],
                            "thinking": ("".join(th_acc) or last_think)[:2000], "usage": total_usage}
                except RuntimeError as exc:
                    bad = _match_rejected_param(exc, ("reasoning", "store"))
                    if bad == "reasoning" and eff_val in ("xhigh", "max"):
                        eff_val = "high"
                        body["reasoning"] = {"effort": eff_val}
                        continue
                    if bad and bad in body:
                        if bad == "reasoning":
                            use_effort = False
                        body.pop(bad, None)
                        continue
                    raise
            last_text = text or "".join(t_acc)
            last_think = "".join(th_acc)
            _accumulate_usage(total_usage, u)
            if not calls:
                return {"rounds": rnd, "tools_used": tools_used, "images_loaded": images_loaded,
                        "report": last_text[:MAX_REPLY_CHARS],
                        "thinking": last_think[:2000], "usage": total_usage}
            if isinstance(u, dict) and u.get("_native_items"):
                inp.extend(u["_native_items"])
            else:
                if last_text:
                    inp.append({"role": "assistant", "content": [{"type": "output_text", "text": last_text}]})
                for i, c in enumerate(calls):
                    cid = c.get("call_id") or ("call_%d_%d" % (rnd, i))
                    cname = c.get("name") or ""
                    cargs = c.get("args") or "{}"
                    inp.append({"type": "function_call", "call_id": cid, "name": cname, "arguments": cargs})
            round_imgs = []
            for i, c in enumerate(calls):
                cid = c.get("call_id") or ("call_%d_%d" % (rnd, i))
                cname = c.get("name") or ""
                cargs = c.get("args") or "{}"
                tools_used.append("%s(%s)" % (cname, cargs[:80]))
                res = _exec_worker_tool(cname, cargs, cwd, pending_images=round_imgs)
                inp.append({"type": "function_call_output", "call_id": cid, "output": res})
            if round_imgs:
                images_loaded += len(round_imgs)
                vis_content = _build_multimodal_content(
                    "以下是你刚通过 read_file 读取的本地图像，请直接基于视觉内容继续分析：",
                    round_imgs, kind="openai", api_mode="responses",
                )
                inp.append({"role": "user", "content": vis_content})
        return {"rounds": max_rounds, "tools_used": tools_used, "images_loaded": images_loaded,
                "report": last_text[:MAX_REPLY_CHARS] or "（达到最大工具轮次，请缩小调研范围）",
                "thinking": last_think[:2000], "usage": total_usage}

    # OpenAI Chat Completions tool loop (with XML tool_call fallback for Qwen/xml providers)
    url = base + "/v1/chat/completions"
    xml_mode = (provider.get("toolMode") or "").lower() == "xml"
    use_tool_choice = "surplusintelligence.ai" not in base.lower()
    use_stream_opts = True
    eff_val = _map_effort_value(effort, "chat")
    eff_sys = sys_prompt + (_build_xml_tool_guide() if xml_mode else "")
    init_content = _build_multimodal_content(task, init_imgs, kind="openai", api_mode="chat")
    msgs = [{"role": "system", "content": eff_sys}, {"role": "user", "content": init_content}]
    last_text, last_think = "", ""
    images_loaded = len(init_imgs)
    for rnd in range(1, max_rounds + 1):
        _trim_worker_images(msgs)
        body = {"model": model, "messages": msgs, "stream": True}
        if use_stream_opts:
            body["stream_options"] = {"include_usage": True}
        if not xml_mode:
            body["tools"] = WORKER_TOOLS_OAI
            if use_tool_choice:
                body["tool_choice"] = "auto"
        if eff_val:
            body["reasoning_effort"] = eff_val
        if hasattr(P, "_apply_surplus_controls"):
            P._apply_surplus_controls(provider, body=body, hdr=hdr)
        t_acc, th_acc = [], []
        text, calls, u = "", [], {}
        for _attempt in range(5):
            t_acc.clear()
            th_acc.clear()
            try:
                text, calls, u = P._oai_stream(
                    url, hdr, body,
                    lambda x: t_acc.append(x), lambda x: th_acc.append(x),
                    timeout=timeout, should_stop=eff_stop,
                )
                break
            except stop_cls:
                if stop_state["reason"] == "cancelled":
                    raise RuntimeError("请求已取消")
                partial = "".join(t_acc) or last_text
                return {"rounds": rnd, "tools_used": tools_used, "images_loaded": images_loaded,
                        "report": (partial + "\n\n[注意：已达 timeout_sec 上限提前返回]")[:MAX_REPLY_CHARS],
                        "thinking": ("".join(th_acc) or last_think)[:2000], "usage": total_usage}
            except RuntimeError as exc:
                bad = _match_rejected_param(exc, ("reasoning_effort", "stream_options", "tool_choice"))
                if bad == "reasoning_effort" and body.get("reasoning_effort") in ("xhigh", "max"):
                    eff_val = "high"
                    body["reasoning_effort"] = "high"
                    continue
                if bad and bad in body:
                    body.pop(bad, None)
                    if bad == "reasoning_effort":
                        eff_val = None
                    elif bad == "stream_options":
                        use_stream_opts = False
                    elif bad == "tool_choice":
                        use_tool_choice = False
                    continue
                if rnd == 1 and not xml_mode and "tools" in body:
                    xml_mode = True
                    msgs[0]["content"] = sys_prompt + _build_xml_tool_guide()
                    body.pop("tools", None)
                    body.pop("tool_choice", None)
                    continue
                raise
        last_text = text or "".join(t_acc)
        last_think = "".join(th_acc)
        _accumulate_usage(total_usage, u)
        used_xml_calls = False
        if not calls and last_text:
            xml_calls, clean_text = _extract_xml_tool_calls(last_text, WORKER_TOOL_SCHEMAS)
            if xml_calls:
                calls = xml_calls
                used_xml_calls = True
        if not calls:
            return {"rounds": rnd, "tools_used": tools_used, "images_loaded": images_loaded,
                    "report": last_text[:MAX_REPLY_CHARS],
                    "thinking": last_think[:2000], "usage": total_usage}

        round_imgs = []
        if used_xml_calls:
            asst_msg = {"role": "assistant", "content": last_text}
            if last_think and _needs_reasoning_roundtrip(model):
                asst_msg["reasoning_content"] = last_think
            msgs.append(asst_msg)
            tool_resp_blocks = []
            for c in calls:
                cname = c.get("name") or ""
                cargs = c.get("args") or "{}"
                tools_used.append("%s(%s)" % (cname, cargs[:80]))
                res = _exec_worker_tool(cname, cargs, cwd, pending_images=round_imgs)
                tool_resp_blocks.append("<tool_response name=\"%s\">\n%s\n</tool_response>" % (cname, res))
            resp_text = "\n\n".join(tool_resp_blocks)
            if round_imgs:
                images_loaded += len(round_imgs)
                resp_text += "\n\n以下是你刚通过 read_file 读取的本地图像，请结合工具返回继续分析："
                msgs.append({"role": "user", "content": _build_multimodal_content(resp_text, round_imgs, kind="openai", api_mode="chat")})
            else:
                msgs.append({"role": "user", "content": resp_text + "\n\n请基于以上真实工具结果继续调研，或直接给出最终结构化结论。"})
        else:
            asst_msg = {
                "role": "assistant", "content": last_text or None,
                "tool_calls": [
                    {"id": c.get("id") or ("call_%d_%d" % (rnd, i)),
                     "type": "function",
                     "function": {"name": c.get("name") or "", "arguments": c.get("args") or "{}"}}
                    for i, c in enumerate(calls)
                ],
            }
            if last_think and _needs_reasoning_roundtrip(model):
                asst_msg["reasoning_content"] = last_think
            msgs.append(asst_msg)
            for i, c in enumerate(calls):
                cid = c.get("id") or ("call_%d_%d" % (rnd, i))
                cname = c.get("name") or ""
                cargs = c.get("args") or "{}"
                tools_used.append("%s(%s)" % (cname, cargs[:80]))
                res = _exec_worker_tool(cname, cargs, cwd, pending_images=round_imgs)
                msgs.append({"role": "tool", "tool_call_id": cid, "content": res})
            if round_imgs:
                images_loaded += len(round_imgs)
                vis_content = _build_multimodal_content(
                    "以下是你刚通过 read_file 读取的本地图像，请直接基于视觉内容继续分析：",
                    round_imgs, kind="openai", api_mode="chat",
                )
                msgs.append({"role": "user", "content": vis_content})
    return {"rounds": max_rounds, "tools_used": tools_used, "images_loaded": images_loaded,
            "report": last_text[:MAX_REPLY_CHARS] or "（达到最大工具轮次，请缩小调研范围）",
            "thinking": last_think[:2000], "usage": total_usage}


# ---------- MCP Tool Definitions ----------
MCP_TOOLS = [
    {
        "name": "relay_list",
        "description": "List all configured third-party relay providers and available models from antigravity-web providers.json (API keys are never returned), plus saved multi-turn thread IDs.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "relay_chat",
        "description": "Send a prompt (optionally with local image paths) to a third-party relay model (supports multi-turn persistence via thread_id across OpenAI Chat, Responses API, and Anthropic protocols).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "provider": {"type": "string", "description": "Provider id or name from relay_list"},
                "model": {"type": "string", "description": "Model name (defaults to provider's first model)"},
                "prompt": {"type": "string", "description": "Message to send to the relay model"},
                "images": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional list of local image paths (.png/.jpg/.webp, up to 8) sent natively for vision analysis",
                },
                "system": {"type": "string", "description": "Optional system instruction"},
                "thread_id": {"type": "string", "description": "Optional thread ID for persistent multi-turn conversation"},
                "effort": {"type": "string", "enum": ["low", "medium", "high", "xhigh", "max"]},
                "timeout_sec": {"type": "integer", "default": 120},
            },
            "required": ["provider", "prompt"],
        },
    },
    {
        "name": "relay_council",
        "description": "Run a parallel multi-model council across 1-5 relay models on the same task (optionally with local image paths), optionally executing a 2nd cross-critique round where each model reviews anonymized peer answers.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "targets": {
                    "type": "array",
                    "description": "List of relay participants (1-5)",
                    "items": {
                        "type": "object",
                        "properties": {
                            "provider": {"type": "string"},
                            "model": {"type": "string"},
                            "role": {"type": "string", "description": "Optional reviewer role, e.g. Security Auditor / Architect"},
                            "effort": {"type": "string", "enum": ["low", "medium", "high", "xhigh", "max"]},
                        },
                        "required": ["provider"],
                    },
                },
                "task": {"type": "string", "description": "Question, plan, or review task"},
                "context": {"type": "string", "description": "Optional code snippet, diff, or background"},
                "images": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional list of local image paths (.png/.jpg/.webp, up to 8) shared natively with all participants",
                },
                "effort": {"type": "string", "enum": ["low", "medium", "high", "xhigh", "max"]},
                "rounds": {"type": "integer", "enum": [1, 2], "default": 1},
                "timeout_sec": {"type": "integer", "default": 120},
            },
            "required": ["targets", "task"],
        },
    },
    {
        "name": "relay_worker",
        "description": "Dispatch an autonomous read-only worker agent backed by a relay model with local tools (read_file with native image viewing, list_dir, search_text, find_files, git_readonly, web_search, fetch_url) and optional initial image paths.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "provider": {"type": "string"},
                "model": {"type": "string"},
                "task": {"type": "string", "description": "Clear investigation or review objective"},
                "images": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional list of local image paths (.png/.jpg/.webp, up to 8) attached directly to the initial task",
                },
                "cwd": {"type": "string", "description": "Working directory (default /root)"},
                "max_rounds": {"type": "integer", "default": 6},
                "effort": {"type": "string", "enum": ["low", "medium", "high", "xhigh", "max"]},
                "timeout_sec": {"type": "integer", "default": 180},
            },
            "required": ["provider", "task"],
        },
    },
]


def handle_tool(name, args, should_stop=None):
    args = args or {}
    if name == "relay_list":
        provs = P.public_view(P.load_providers())
        with THREADS_LOCK:
            th = _load_threads()
        threads = [
            {"thread_id": k, "provider": v.get("provider"), "model": v.get("model"),
             "turns": len(v.get("messages") or []) // 2}
            for k, v in list(th.items())[-20:]
        ]
        return {"providers": provs, "threads": threads}

    if name == "relay_chat":
        pr, mdl = _resolve_provider(args.get("provider"), args.get("model"))
        prompt = str(args.get("prompt") or "").strip()
        if not prompt:
            raise RuntimeError("prompt 不能为空")
        sys_txt = str(args.get("system") or "").strip()
        tid = str(args.get("thread_id") or "").strip() or ("th_" + uuid.uuid4().hex[:8])
        timeout = max(15, min(int(args.get("timeout_sec") or 120), 300))
        img_items = _load_image_list(args.get("images"), cwd="/srv/antigravity-workspace")
        kind = (pr.get("kind") or "openai").lower()
        api_mode = (pr.get("api") or "chat").lower()
        with THREADS_LOCK:
            all_th = _load_threads()
            rec = all_th.get(tid) or {"provider": pr["id"], "model": mdl, "system": sys_txt, "messages": []}
            if sys_txt:
                rec["system"] = sys_txt
            hist = list(rec.get("messages") or [])[-20:]
        msgs = []
        if rec.get("system"):
            msgs.append({"role": "system", "content": rec["system"]})
        msgs.extend(hist)
        user_content = _build_multimodal_content(prompt, img_items, kind=kind, api_mode=api_mode)
        msgs.append({"role": "user", "content": user_content})
        reply, think, usage = _call_chat_once(pr, mdl, msgs, effort=args.get("effort"), timeout=timeout, should_stop=should_stop)
        hist_user_txt = prompt
        if img_items:
            hist_user_txt += "\n[本轮曾附图像: %s]" % ", ".join(x[4] for x in img_items)
        with THREADS_LOCK:
            all_th = _load_threads()
            rec["provider"] = pr["id"]
            rec["model"] = mdl
            rec["updated_at"] = int(time.time())
            rec["messages"] = (hist + [
                {"role": "user", "content": hist_user_txt},
                {"role": "assistant", "content": reply[:MAX_REPLY_CHARS]},
            ])[-24:]
            all_th[tid] = rec
            _save_threads(all_th)
        res = {"provider": pr["id"], "model": mdl, "thread_id": tid,
               "images_loaded": len(img_items),
               "reply": reply[:MAX_REPLY_CHARS], "usage": usage}
        if think:
            res["thinking_summary"] = think[:1500]
        return res

    if name == "relay_council":
        targets = (args.get("targets") or [])[:5]
        if not targets:
            raise RuntimeError("targets 不能为空")
        task = str(args.get("task") or "").strip()
        ctx = str(args.get("context") or "").strip()
        rounds = 2 if int(args.get("rounds") or 1) >= 2 else 1
        timeout = max(15, min(int(args.get("timeout_sec") or 120), 300))
        default_effort = args.get("effort")
        img_items = _load_image_list(args.get("images"), cwd="/srv/antigravity-workspace")
        resolved = []
        for idx, t in enumerate(targets):
            pr, mdl = _resolve_provider(t.get("provider"), t.get("model"))
            resolved.append({"idx": idx + 1, "provider": pr, "model": mdl,
                             "effort": t.get("effort") or default_effort,
                             "role": (t.get("role") or ("评审员 #%d" % (idx + 1)))})

        base_user = task + (("\n\n=== 背景/代码上下文 ===\n" + ctx[:24000]) if ctx else "")

        # Live AG-UI JSONL event stream for Web UI Council Room
        council_id = "c_" + time.strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6]
        c_dir = os.path.join(os.environ.get("AGY_STATE_DIR") or "/root/.antigravity-web", "councils")
        c_lock = threading.Lock()
        c_seq = [0]
        try:
            os.makedirs(c_dir, exist_ok=True)
            c_path = os.path.join(c_dir, council_id + ".jsonl")
        except OSError:
            c_path = ""

        def _c_emit(ev_type, payload=None):
            if not c_path:
                return
            with c_lock:
                c_seq[0] += 1
                ev = {"seq": c_seq[0], "ts": round(time.time(), 3), "type": ev_type}
                if isinstance(payload, dict):
                    ev.update(payload)
                try:
                    with open(c_path, "a", encoding="utf-8") as fh:
                        fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
                        fh.flush()
                except OSError:
                    pass

        def _c_coalesced(r_num, mid, kind="text"):
            buf, last_f, lk = [], [time.monotonic()], threading.Lock()
            def _flush(force=False):
                with lk:
                    if not buf:
                        return
                    now = time.monotonic()
                    if not force and (now - last_f[0]) < 0.08 and sum(len(x) for x in buf) < 120:
                        return
                    chunk = "".join(buf)
                    buf.clear()
                    last_f[0] = now
                _c_emit("TEXT_DELTA", {"round": r_num, "memberId": mid, "kind": kind, "delta": chunk})
            def _push(piece):
                if not piece:
                    return
                with lk:
                    buf.append(piece)
                _flush(False)
            return _push, lambda: _flush(True)

        members_meta = []
        for item in resolved:
            mm = (item["provider"].get("modelMeta") or {}).get(item["model"]) or {}
            members_meta.append({
                "id": "m%d" % item["idx"],
                "provider": item["provider"]["id"],
                "providerName": item["provider"].get("displayName") or item["provider"].get("name") or item["provider"]["id"],
                "model": item["model"],
                "label": mm.get("name") or item["model"],
                "role": item["role"],
            })
        t_council = time.monotonic()
        _c_emit("COUNCIL_CREATED", {
            "councilId": council_id,
            "topic": task[:4000],
            "context": ctx[:12000],
            "sessionId": "",
            "preset": "balanced",
            "roundsPlanned": rounds,
            "members": members_meta,
            "createdAt": round(time.time(), 3),
        })
        _c_emit("ROUND_STARTED", {"round": 1, "kind": "independent", "label": "第 1 轮 · 独立初见", "prompt": task[:2000]})

        def run_r1(item):
            mid = "m%d" % item["idx"]
            t0 = time.monotonic()
            _c_emit("MEMBER_STATUS", {"round": 1, "memberId": mid, "status": "thinking"})
            push_t, flush_t = _c_coalesced(1, mid, "text")
            push_th, flush_th = _c_coalesced(1, mid, "think")
            sys_p = "你的角色是「%s」。请独立、犀利、务实地给出你的分析与建议（简体中文，避免空话）。" % item["role"]
            pkind = (item["provider"].get("kind") or "openai").lower()
            pam = (item["provider"].get("api") or "chat").lower()
            u_content = _build_multimodal_content(base_user, img_items, kind=pkind, api_mode=pam)
            try:
                reply, _th, u = _call_chat_once(
                    item["provider"], item["model"],
                    [{"role": "system", "content": sys_p}, {"role": "user", "content": u_content}],
                    effort=item.get("effort"),
                    timeout=timeout,
                    should_stop=should_stop,
                    on_delta=push_t,
                    on_think=push_th,
                )
                flush_th(); flush_t()
                dur_ms = int((time.monotonic() - t0) * 1000)
                _c_emit("MEMBER_DONE", {"round": 1, "memberId": mid, "ok": True, "text": reply[:12000], "think": (_th or "")[:4000], "durationMs": dur_ms, "usage": u or {}})
                return {"id": item["idx"], "provider": item["provider"]["id"], "model": item["model"],
                        "role": item["role"], "ok": True, "reply": reply[:6000], "usage": u}
            except Exception as ex:
                flush_th(); flush_t()
                dur_ms = int((time.monotonic() - t0) * 1000)
                _c_emit("MEMBER_DONE", {"round": 1, "memberId": mid, "ok": False, "error": str(ex)[:200], "durationMs": dur_ms, "usage": {}})
                return {"id": item["idx"], "provider": item["provider"]["id"], "model": item["model"],
                        "role": item["role"], "ok": False, "error": str(ex)[:200]}

        with concurrent.futures.ThreadPoolExecutor(max_workers=len(resolved)) as ex:
            r1 = list(ex.map(run_r1, resolved))
        _c_emit("ROUND_DONE", {"round": 1})

        out = {"council_id": council_id, "images_loaded": len(img_items), "round_1": r1}
        if rounds == 2 and sum(1 for x in r1 if x.get("ok")) >= 2:
            r2_user_notes = []
            if c_path and os.path.isfile(c_path):
                try:
                    with open(c_path, "r", encoding="utf-8", errors="replace") as fh:
                        for raw_l in fh:
                            try:
                                ev_o = json.loads(raw_l)
                                if ev_o.get("type") == "USER_INTERJECTION" and str(ev_o.get("text") or "").strip():
                                    r2_user_notes.append(str(ev_o.get("text")).strip())
                            except Exception:
                                pass
                except OSError:
                    pass
            interject_block = (
                "\n\n=== 用户在讨论中实时插话补充（请务必优先回应） ===\n" +
                "\n".join("- " + x for x in r2_user_notes)
            ) if r2_user_notes else ""
            _c_emit("ROUND_STARTED", {"round": 2, "kind": "critique", "label": "第 2 轮 · 匿名交叉评审" + ("（已融入用户插话）" if r2_user_notes else "")})
            def run_r2(pair):
                item, mine = pair
                mid = "m%d" % item["idx"]
                t0 = time.monotonic()
                _c_emit("MEMBER_STATUS", {"round": 2, "memberId": mid, "status": "thinking"})
                push_t, flush_t = _c_coalesced(2, mid, "text")
                push_th, flush_th = _c_coalesced(2, mid, "think")
                peers = [
                    "【匿名同行 %d（%s）】\n%s" % (x["id"], x["role"], x["reply"][:3000])
                    for x in r1 if x["id"] != item["idx"] and x.get("ok")
                ]
                r2_prompt = (
                    "以下是其他匿名模型对同一任务的第 1 轮意见：\n\n" + "\n\n---\n\n".join(peers) +
                    interject_block +
                    "\n\n请基于你自己的第 1 轮结论，指出同行的盲区或错误，修正你自己的不足，给出精炼的最终结论。"
                )
                sys_p = "你的角色是「%s」。现在进行第 2 轮交叉评审，请客观收敛。" % item["role"]
                pkind = (item["provider"].get("kind") or "openai").lower()
                pam = (item["provider"].get("api") or "chat").lower()
                u_content = _build_multimodal_content(base_user, img_items, kind=pkind, api_mode=pam)
                try:
                    reply, _th, u = _call_chat_once(
                        item["provider"], item["model"],
                        [
                            {"role": "system", "content": sys_p},
                            {"role": "user", "content": u_content},
                            {"role": "assistant", "content": mine.get("reply") or ""},
                            {"role": "user", "content": r2_prompt},
                        ],
                        effort=item.get("effort"),
                        timeout=timeout,
                        should_stop=should_stop,
                        on_delta=push_t,
                        on_think=push_th,
                    )
                    flush_th(); flush_t()
                    dur_ms = int((time.monotonic() - t0) * 1000)
                    _c_emit("MEMBER_DONE", {"round": 2, "memberId": mid, "ok": True, "text": reply[:12000], "think": (_th or "")[:4000], "durationMs": dur_ms, "usage": u or {}})
                    return {"id": item["idx"], "provider": item["provider"]["id"], "model": item["model"],
                            "role": item["role"], "ok": True, "reply": reply[:5000], "usage": u}
                except Exception as exc:
                    flush_th(); flush_t()
                    dur_ms = int((time.monotonic() - t0) * 1000)
                    _c_emit("MEMBER_DONE", {"round": 2, "memberId": mid, "ok": False, "error": str(exc)[:200], "durationMs": dur_ms, "usage": {}})
                    return {"id": item["idx"], "provider": item["provider"]["id"], "model": item["model"],
                            "role": item["role"], "ok": False, "error": str(exc)[:200]}

            with concurrent.futures.ThreadPoolExecutor(max_workers=len(resolved)) as ex:
                out["round_2"] = list(ex.map(run_r2, zip(resolved, r1)))
            _c_emit("ROUND_DONE", {"round": 2})
        _c_emit("COUNCIL_DONE", {"status": "done", "totalDurationMs": int((time.monotonic() - t_council) * 1000)})
        return out

    if name == "relay_worker":
        pr, mdl = _resolve_provider(args.get("provider"), args.get("model"))
        task = str(args.get("task") or "").strip()
        if not task:
            raise RuntimeError("task 不能为空")
        timeout = max(20, min(int(args.get("timeout_sec") or 180), 300))
        res = _run_worker(
            pr, mdl, task,
            cwd=args.get("cwd") or "/root",
            max_rounds=args.get("max_rounds") or 6,
            effort=args.get("effort"),
            timeout=timeout,
            images=args.get("images"),
            should_stop=should_stop,
        )
        res["provider"] = pr["id"]
        res["model"] = mdl
        return res

    raise RuntimeError("未知工具: " + str(name))


def _write(obj):
    line = json.dumps(obj, ensure_ascii=False) + "\n"
    with STDOUT_LOCK:
        sys.stdout.write(line)
        sys.stdout.flush()


def _dispatch_tool_call(mid, tname, targs, cancel_ev):
    try:
        out = handle_tool(tname, targs, should_stop=cancel_ev.is_set)
        _write({
            "jsonrpc": "2.0",
            "id": mid,
            "result": {
                "content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False, indent=2)}],
                "isError": False,
            },
        })
    except Exception as e:
        _write({
            "jsonrpc": "2.0",
            "id": mid,
            "result": {"content": [{"type": "text", "text": "ERROR: " + str(e)}], "isError": True},
        })
    finally:
        with ACTIVE_LOCK:
            ACTIVE_CALLS.pop(mid, None)


def main():
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=8)
    try:
        for raw in sys.stdin:
            line = raw.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except Exception:
                continue
            mid = msg.get("id")
            method = msg.get("method")
            params = msg.get("params") or {}
            if method == "notifications/initialized":
                continue
            if method == "notifications/cancelled":
                req_id = params.get("requestId")
                if req_id is not None:
                    with ACTIVE_LOCK:
                        ev = ACTIVE_CALLS.get(req_id)
                    if ev is not None:
                        ev.set()
                continue
            if mid is None:
                continue
            try:
                if method == "initialize":
                    _write({
                        "jsonrpc": "2.0",
                        "id": mid,
                        "result": {
                            "protocolVersion": "2024-11-05",
                            "capabilities": {"tools": {}},
                            "serverInfo": {"name": "relay-agents", "version": "1.0.0"},
                        },
                    })
                elif method == "tools/list":
                    _write({"jsonrpc": "2.0", "id": mid, "result": {"tools": MCP_TOOLS}})
                elif method == "tools/call":
                    tname = params.get("name")
                    targs = params.get("arguments") or {}
                    cancel_ev = threading.Event()
                    with ACTIVE_LOCK:
                        ACTIVE_CALLS[mid] = cancel_ev
                    pool.submit(_dispatch_tool_call, mid, tname, targs, cancel_ev)
                else:
                    _write({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "Method not found"}})
            except Exception as e:
                _write({"jsonrpc": "2.0", "id": mid, "error": {"code": -32000, "message": str(e)}})
    finally:
        with ACTIVE_LOCK:
            for ev in ACTIVE_CALLS.values():
                ev.set()
        pool.shutdown(wait=False)


if __name__ == "__main__":
    main()
