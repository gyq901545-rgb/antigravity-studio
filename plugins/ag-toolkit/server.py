#!/usr/bin/env python3
"""ag-toolkit: Zero-dependency stdio MCP server exposing antigravity-web's unified superpowers to official Antigravity."""
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

def _detect_agy_web_dir():
    for cand in (
        os.environ.get("AGY_WEB_DIR", ""),
        "/srv/antigravity-web",
        "/opt/antigravity-web",
        str(Path.home() / "antigravity-web"),
    ):
        if cand and os.path.isdir(cand) and os.path.isfile(os.path.join(cand, "server.py")):
            return cand
    return "/srv/antigravity-web"


def _has_android_bridge():
    return bool(os.environ.get("DSHA_BRIDGE_URL") or os.path.exists("/root/dsh-bin/adb-shell"))


AGY_WEB_DIR = _detect_agy_web_dir()
if AGY_WEB_DIR not in sys.path:
    sys.path.insert(0, AGY_WEB_DIR)

PROTOCOL_VERSIONS = ["2025-06-18", "2025-03-26", "2024-11-05"]
DB_PATH = os.path.join(os.environ.get("AGY_STATE_DIR") or os.path.expanduser("~/.antigravity-web"), "transcripts.db")
MAX_OUT_CHARS = 36000

_DB_LOCK = threading.Lock()
_DB_INST = None

_SAFE_DEVICE_KINDS = {
    "basic", "all", "hardware", "battery", "storage", "network",
    "apps", "location", "sensors", "sensor", "usage", "clipboard",
}


def _get_db():
    global _DB_INST
    with _DB_LOCK:
        if _DB_INST is not None:
            return _DB_INST
        if not os.path.isfile(DB_PATH):
            return None
        import transcript_db as TDB
        # legacy_dir=None guarantees no write migration side effects from read queries
        _DB_INST = TDB.TranscriptDB(DB_PATH, legacy_dir=None)
        return _DB_INST


def _clip(text, limit=MAX_OUT_CHARS):
    s = str(text or "")
    if len(s) <= limit:
        return s
    return s[:limit] + f"\n\n...(已截断，原始长度 {len(s)} 字符)"


def _git_head_content(file_path: Path):
    """Best-effort read of git HEAD version of file_path for AST signature diffing."""
    try:
        p = file_path.resolve()
        r_top = subprocess.run(
            ["git", "-C", str(p.parent), "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, timeout=2.0,
        )
        if r_top.returncode != 0:
            return None
        top = Path(r_top.stdout.strip()).resolve()
        rel = p.relative_to(top).as_posix()
        r_show = subprocess.run(
            ["git", "-C", str(top), "show", f"HEAD:{rel}"],
            capture_output=True, text=True, timeout=2.5,
        )
        if r_show.returncode == 0:
            return r_show.stdout
    except Exception:
        pass
    return None


MCP_TOOLS = [
    {
        "name": "web_search",
        "description": (
            "Multi-engine failover web search (Exa MCP / Bing / AnySearch / DuckDuckGo) with automatic cooldown, "
            "optional mode='multi' RRF cross-engine fusion, time_range filter, and direct vertical APIs "
            "(github / hn / wikipedia / stackoverflow / npm / reddit / v2ex / juejin / arxiv)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query string."},
                "count": {"type": "integer", "description": "Number of results (1..15, default 6; multi default 10)."},
                "mode": {"type": "string", "enum": ["auto", "multi"], "description": "auto=fast failover, multi=parallel RRF fusion."},
                "platform": {
                    "type": "string",
                    "enum": ["", "github", "hn", "wikipedia", "stackoverflow", "npm", "reddit", "v2ex", "juejin", "arxiv"],
                    "description": "Optional vertical API direct search.",
                },
                "time_range": {"type": "string", "enum": ["", "day", "week", "month", "year"]},
                "engine": {"type": "string", "enum": ["", "exa", "bing", "anysearch", "ddg", "ddg_html"]},
            },
            "required": ["query"],
        },
    },
    {
        "name": "fetch_url",
        "description": (
            "6-tier web page & remote document reader: urllib -> curl_cffi (HTTP/2+Brotli) -> direct PDF/DOCX/XLSX/PPTX "
            "extraction (PyMuPDF/MarkItDown/pdftotext) -> trafilatura/pydefuddle/markdownify -> Lightpanda -> "
            "Chromium -> public-safe Jina Reader. Stops honestly on CAPTCHA/anti-bot gates without bypassing."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "Target http(s):// URL (HTML, JSON, PDF, DOCX, XLSX, PPTX, etc.)."},
                "max_chars": {"type": "integer", "description": "Max characters to return (500..60000, default 20000)."},
                "render": {
                    "type": "string",
                    "enum": ["auto", "fast", "curl", "doc", "lightpanda", "browser", "jina"],
                    "description": "Fetch strategy (default: auto).",
                },
            },
            "required": ["url"],
        },
    },
    {
        "name": "crawl_site",
        "description": (
            "Lightweight documentation/site reader: probes /llms-full.txt & /llms.txt first for 1-shot full docs, "
            "otherwise crawls sitemap.xml or same-host links concurrently and merges clean Markdown."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "Site or docs entry URL."},
                "max_pages": {"type": "integer", "description": "Max pages to crawl (1..12, default 8)."},
                "max_chars": {"type": "integer", "description": "Total merged char cap (1000..60000, default 30000)."},
                "path_prefix": {"type": "string", "description": "Optional path prefix filter, e.g. '/docs/'."},
                "use_llms_txt": {"type": "boolean", "description": "Whether to probe /llms.txt first (default true)."},
            },
            "required": ["url"],
        },
    },
    {
        "name": "session_history",
        "description": (
            "Query antigravity-web's SQLite WAL + FTS5 cross-session conversation ledger (millisecond full-text search, "
            "recent session listing, or paginated message inspection)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["search", "list", "read"],
                    "description": "search=FTS5 full-text search, list=recent sessions, read=messages of one session.",
                },
                "query": {"type": "string", "description": "Required when action='search'."},
                "session_id": {"type": "string", "description": "Required when action='read'."},
                "limit": {"type": "integer", "description": "Max items/messages (default 15, max 40)."},
                "offset": {"type": "integer", "description": "Message start index when action='read' (default 0; negative reads from tail)."},
            },
            "required": ["action"],
        },
    },
    {
        "name": "device_info",
        "description": (
            "Read local host (Linux VPS or Android DSHA bridge when connected) telemetry & system state (read-only): "
            "basic, all, hardware (CPU/RAM/uptime), battery, storage, network, apps, location, sensors, sensor, usage, or clipboard."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "kind": {
                    "type": "string",
                    "enum": sorted(_SAFE_DEVICE_KINDS),
                    "description": "Telemetry category (default: basic).",
                },
                "target": {"type": "string", "description": "Sensor name when kind='sensor'."},
                "query": {"type": "string", "description": "App filter keyword when kind='apps'."},
            },
        },
    },
    {
        "name": "notify_user",
        "description": (
            "Send a privacy-scrubbed push alert to the user's configured A1 channels (Bark / Telegram) for long task "
            "completion or blocker alerts. Secrets & local paths are automatically redacted."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Short alert title."},
                "body": {"type": "string", "description": "Concise alert message (max 180 chars after redaction)."},
                "click_url": {"type": "string", "description": "Optional safe URL to open on tap."},
            },
            "required": ["title", "body"],
        },
    },
    {
        "name": "micro_gate_check",
        "description": (
            "Zero-resident-RAM (<30ms) post-patch code gate: checks Python AST syntax + exported signature caller impact "
            "(via rg) and JS/ESM syntax (`node --check`) + relative import resolution."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "paths": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "List of file paths (.py / .js / .mjs) to verify.",
                },
                "path": {"type": "string", "description": "Single file path shorthand (alternative to paths)."},
                "repo_root": {"type": "string", "description": "Optional project root for caller scan."},
                "compare_git_head": {
                    "type": "boolean",
                    "description": "Compare Python exports against git HEAD to detect breaking signature changes (default true).",
                },
            },
        },
    },
    {
        "name": "watch_video",
        "description": (
            "Watch and understand a YouTube (or Bilibili/supported) video URL using dual-insurance zero-cost routing: "
            "uses native `gemini-api analyze` (full vision+audio without downloading) if a free GEMINI_API_KEY is configured, "
            "and seamlessly falls back to unlimited local metadata + full timestamped transcript (.md/.srt) + optional ffmpeg keyframes."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "YouTube or supported video URL."},
                "prompt": {"type": "string", "description": "Question or focus for native video analysis."},
                "frames": {"type": "integer", "description": "Optional number of keyframes to extract in local fallback mode (0..12, default 0)."},
                "at": {"type": "string", "description": "Optional comma-separated timestamps to capture frames, e.g. '00:45,02:10'."},
                "mode": {"type": "string", "enum": ["auto", "gemini", "local"], "description": "Routing mode (default: auto)."},
            },
            "required": ["url"],
        },
    },
    {
        "name": "toolkit_health",
        "description": "Inspect live readiness of unified search engines, web/doc extractors, media/video CLI, SQLite session ledger, A1 notify channels, and local CLI arsenal.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def _handle_session_history(args):
    db = _get_db()
    if db is None:
        return {"ok": False, "error": f"会话数据库不存在: {DB_PATH}"}
    action = str(args.get("action") or "search").strip().lower()
    limit = max(1, min(int(args.get("limit") or 15), 40))

    if action == "search":
        q = str(args.get("query") or "").strip()
        if not q:
            return {"ok": False, "error": "action='search' 需要提供 query"}
        hits = db.search_messages(q, limit=limit)
        for h in hits:
            ts = int(h.get("ts") or 0)
            if ts > 0:
                h["iso_ts"] = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(ts))
        return {"ok": True, "query": q, "count": len(hits), "hits": hits}

    if action == "list":
        idx = db.list_session_index()
        idx.sort(key=lambda pair: pair[1].get("iso_ts") or "", reverse=True)
        rows = []
        for sid, info in idx[:limit]:
            rows.append({
                "session_id": sid,
                "title": info.get("title") or "",
                "updated_at": info.get("iso_ts") or "",
                "relay": bool(info.get("relay")),
                "has_msgs": bool(info.get("has_msgs")),
            })
        return {"ok": True, "total_sessions": len(idx), "sessions": rows}

    if action == "read":
        sid = str(args.get("session_id") or "").strip()
        if not sid:
            return {"ok": False, "error": "action='read' 需要提供 session_id"}
        data = db.load_transcript(sid)
        msgs = data.get("messages") or []
        total = len(msgs)
        offset = int(args.get("offset") or 0)
        if offset < 0:
            start = max(0, total + offset)
        else:
            start = min(offset, total)
        sliced = msgs[start : start + limit]
        clean = []
        for i, m in enumerate(sliced, start=start):
            if not isinstance(m, dict):
                continue
            txt = str(m.get("text") or "")
            if len(txt) > 1800:
                txt = txt[:1800] + f"...(截断, 原长 {len(txt)})"
            item = {
                "seq": i,
                "role": m.get("role") or "",
                "model": m.get("model") or "",
                "text": txt,
            }
            ts = int(m.get("ts") or 0)
            if ts > 0:
                item["iso_ts"] = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(ts))
            clean.append(item)
        return {"ok": True, "session_id": sid, "total_messages": total, "start": start, "messages": clean}

    return {"ok": False, "error": f"未知 action: {action}"}


def _handle_micro_gate(args):
    from v2.engine.micro_gates import run_post_patch_gate

    raw_paths = []
    if args.get("path"):
        raw_paths.append(str(args["path"]))
    for p in (args.get("paths") or []):
        if p:
            raw_paths.append(str(p))
    if not raw_paths:
        return {"ok": False, "error": "请提供 path 或 paths"}

    repo_root = args.get("repo_root") or None
    compare_head = True if args.get("compare_git_head") is None else bool(args.get("compare_git_head"))
    results = []
    all_ok = True
    for rp in raw_paths[:20]:
        fp = Path(rp).expanduser()
        if not fp.is_file():
            all_ok = False
            results.append({"path": rp, "ok": False, "hard_error": True, "error": f"文件不存在: {rp}"})
            continue
        after_src = fp.read_text(encoding="utf-8", errors="replace")
        before_src = _git_head_content(fp) if (compare_head and fp.suffix.lower() == ".py") else None
        res = run_post_patch_gate(fp, before_src, after_src, repo_root=repo_root)
        res["path"] = str(fp)
        res["compared_git_head"] = before_src is not None
        if not res.get("ok"):
            all_ok = False
        results.append(res)
    return {"ok": all_ok, "checked": len(results), "results": results}


def _handle_toolkit_health():
    import search_engine as se
    from v2.engine.notify import load_notify_config, public_notify_view

    db = _get_db()
    sess_count = len(db.list_session_index()) if db is not None else 0
    notify_view = public_notify_view(load_notify_config())
    cli_bins = {
        name: (shutil.which(name) or "")
        for name in (
            "rg", "fd", "gh", "uv", "jq", "sqlite3", "repomix",
            "markitdown", "rtk", "lightpanda", "agent-browser",
            "gitleaks", "dig", "mtr", "yt-dlp", "edge-tts", "youtube-transcript-api",
            "pandoc", "pdftotext", "tesseract", "colab", "ag-media", "ag-web", "ffmpeg",
        )
    }
    return {
        "search_and_fetch": se.get_search_health(),
        "session_ledger": {"db_path": DB_PATH, "exists": os.path.isfile(DB_PATH), "sessions": sess_count},
        "notify": notify_view,
        "cli_tools": {k: v for k, v in cli_bins.items() if v},
        "missing_cli": [k for k, v in cli_bins.items() if not v],
    }


def handle_tool(name, args):
    if name == "web_search":
        import search_engine as se
        return _clip(se.web_search(
            args.get("query") or "",
            count=args.get("count"),
            mode=args.get("mode") or "auto",
            platform=args.get("platform") or "",
            time_range=args.get("time_range") or "",
            engine=args.get("engine") or "",
        ))

    if name == "fetch_url":
        import search_engine as se
        return _clip(se.fetch_url(
            args.get("url") or "",
            max_chars=args.get("max_chars") or 20000,
            render=args.get("render") or "auto",
        ), limit=62000)

    if name == "crawl_site":
        import search_engine as se
        use_llms = True if args.get("use_llms_txt") is None else bool(args.get("use_llms_txt"))
        return _clip(se.crawl_site(
            args.get("url") or "",
            max_pages=args.get("max_pages") or 8,
            max_chars=args.get("max_chars") or 30000,
            path_prefix=args.get("path_prefix") or "",
            use_llms_txt=use_llms,
        ), limit=62000)

    if name == "session_history":
        return json.dumps(_handle_session_history(args), ensure_ascii=False, indent=2)

    if name == "device_info":
        kind = str(args.get("kind") or "basic").strip().lower()
        if kind not in _SAFE_DEVICE_KINDS:
            return f"错误：仅允许只读设备信息 kind：{', '.join(sorted(_SAFE_DEVICE_KINDS))}"
        import agent_tools as at
        if kind == "clipboard":
            ok, out = at._bridge("/app/clip", timeout=10)
            return _clip(out if ok else f"读取剪贴板失败: {out}", 8000)
        return _clip(at.t_device({
            "kind": kind,
            "target": args.get("target") or "",
            "q": args.get("query") or "",
        }), 12000)

    if name == "notify_user":
        from v2.engine.notify import load_notify_config, send_alert
        cfg = load_notify_config()
        if not (cfg.get("bark_url") or (cfg.get("telegram_bot_token") and cfg.get("telegram_chat_id"))):
            return json.dumps({
                "ok": False,
                "message": "尚未配置 Bark 或 Telegram 推送渠道；请在 WebUI「设置 → A1 锁屏安全推送」中配置后再试。",
            }, ensure_ascii=False)
        res = send_alert(
            title=str(args.get("title") or "Antigravity 提醒"),
            body=str(args.get("body") or ""),
            click_url=str(args.get("click_url") or ""),
            session_id="agy-official",
        )
        return json.dumps({"ok": bool(res.get("sent")), **res}, ensure_ascii=False, indent=2)

    if name == "micro_gate_check":
        return json.dumps(_handle_micro_gate(args), ensure_ascii=False, indent=2)

    if name == "watch_video":
        url = str(args.get("url") or "").strip()
        if not url.startswith(("http://", "https://")):
            return "错误：url 需以 http(s):// 开头"
        ag_media_bin = (
            shutil.which("ag-media")
            or next(
                (p for p in (
                    os.path.expanduser("~/bin/ag-media"),
                    "/usr/local/bin/ag-media",
                    "/root/bin/ag-media",
                ) if os.path.isfile(p) and os.access(p, os.X_OK)),
                "ag-media",
            )
        )
        cmd = [ag_media_bin, "yt", url]
        if args.get("prompt"):
            cmd += ["--prompt", str(args["prompt"])]
        if args.get("mode") in ("auto", "gemini", "local"):
            cmd += ["--mode", str(args["mode"])]
        frames = int(args.get("frames") or 0)
        if frames > 0:
            cmd += ["--frames", str(min(frames, 12))]
        if args.get("at"):
            cmd += ["--at", str(args["at"])]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=160, start_new_session=True)
        out = (r.stdout or "").strip()
        if not out and r.stderr:
            out = "ERROR: " + r.stderr.strip()[:600]
        return _clip(out or "(空输出)", 24000)

    if name == "toolkit_health":
        return json.dumps(_handle_toolkit_health(), ensure_ascii=False, indent=2)

    raise RuntimeError(f"Unknown tool: {name}")


def handle_message(msg):
    method = msg.get("method")
    mid = msg.get("id")
    params = msg.get("params") or {}
    if method == "notifications/initialized" or mid is None:
        return None
    try:
        if method == "initialize":
            client_proto = params.get("protocolVersion")
            proto = client_proto if client_proto in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
            return {
                "jsonrpc": "2.0",
                "id": mid,
                "result": {
                    "protocolVersion": proto,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "ag-toolkit", "version": "1.0.0"},
                },
            }
        if method == "ping":
            return {"jsonrpc": "2.0", "id": mid, "result": {}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": mid, "result": {"tools": MCP_TOOLS}}
        if method == "resources/list":
            return {"jsonrpc": "2.0", "id": mid, "result": {"resources": []}}
        if method == "prompts/list":
            return {"jsonrpc": "2.0", "id": mid, "result": {"prompts": []}}
        if method == "tools/call":
            tname = params.get("name")
            targs = params.get("arguments") or {}
            out_txt = handle_tool(tname, targs)
            return {
                "jsonrpc": "2.0",
                "id": mid,
                "result": {"content": [{"type": "text", "text": str(out_txt)}], "isError": False},
            }
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Method not found: {method}"}}
    except Exception as exc:
        if method == "tools/call":
            return {
                "jsonrpc": "2.0",
                "id": mid,
                "result": {"content": [{"type": "text", "text": f"ERROR: {exc}"}], "isError": True},
            }
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32000, "message": str(exc)}}


def main():
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception:
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}) + "\n")
            sys.stdout.flush()
            continue
        resp = handle_message(msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
