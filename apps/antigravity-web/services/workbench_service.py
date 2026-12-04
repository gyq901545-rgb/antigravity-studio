"""Workbench services: path boundaries, file tree, preview, MCP/plugins, skills, subagents, artifacts, git diff, memory.

Zero import-time side effects; never imports ``server`` or ``services.acp_client``.
"""
import json
import os
import re
import shutil
import subprocess
import threading
import time

from services import acp_slots, interaction_service, transcript_repo
from state_paths import resolve_state_dir as _resolve_state_dir


def _agent_tools():
    import agent_tools as _mod
    return _mod

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE = _resolve_state_dir()
WORKDIR = os.environ.get("AGY_WORKDIR") or "/root"
UPLOAD_DIR = os.path.join(STATE, "uploads")
AGY = os.environ.get("AGY_BIN") or shutil.which("agy") or "/root/.local/bin/agy"
AGY_BRAIN_DIR = "/root/.gemini/antigravity-cli/brain"

# Optional ACP handle wired by bootstrap.py / server facade for list_subagent_runs.
ACP = None

_SENSITIVE_NAME_RE = re.compile(
    r"(providers\.json|local_token|sync_config\.json|transcripts\.db|runtime\.json|"
    r"token|secret|credential|password|cookie|oauth|id_rsa|\.env($|\.)|\.pem$|\.key$)",
    re.I,
)

_AGY_LIST_CACHE_LOCK = threading.Lock()
_AGY_LIST_CACHE = {
    "mcp": {"ts": 0.0, "data": None, "refreshing": False},
    "plugins": {"ts": 0.0, "data": None, "refreshing": False},
}
_AGY_LIST_TTL = 120.0

_SAFE_GIT_FLAGS = [
    "-c", "core.fsmonitor=false",
    "-c", "core.hooksPath=/dev/null",
    "-c", "diff.external=",
    "-c", "core.pager=cat",
    "-c", "protocol.ext.allow=never",
]


def _resolve_memory_jsonl_path():
    env_p = (os.environ.get("AGY_MEMORY_JSONL") or "").strip()
    if env_p:
        return os.path.realpath(env_p)
    legacy_p = "/root/.gemini/memory/memory.jsonl"
    state_p = os.path.join(STATE, "memory.jsonl")
    if os.path.isfile(legacy_p) or os.path.isdir("/root/.gemini/memory"):
        return os.path.realpath(legacy_p)
    if os.path.isfile(state_p):
        return os.path.realpath(state_p)
    return os.path.realpath(legacy_p)


def _is_sensitive_abs_path(fp_real):
    st_real = os.path.realpath(STATE)
    sensitive = (
        os.path.join(st_real, "providers.json"),
        os.path.join(st_real, "token.txt"),
        os.path.join(st_real, "local_token"),
        os.path.join(st_real, "runtime.json"),
        os.path.join(st_real, "sync_config.json"),
        os.path.join(st_real, "vaults"),
        os.path.join(st_real, "transcripts.db"),
        "/etc/sing-box",
        "/var/lib/gemini-bridge",
        "/etc/shadow",
        "/etc/gshadow",
        "/root/.ssh",
        "/proc",
    )
    for bad in sensitive:
        if bad and (fp_real == bad or fp_real.startswith(bad.rstrip("/") + os.sep)):
            return True
    return False


def _is_within_dir(fp_real, base_dir):
    if not base_dir:
        return False
    b_real = os.path.realpath(base_dir)
    return fp_real == b_real or fp_real.startswith(b_real.rstrip("/") + os.sep)


def _is_broker_enforced():
    return _agent_tools()._broker_enforced()


def _is_under_dir(fp, base_dir):
    if not fp or not base_dir:
        return False
    return _is_within_dir(os.path.realpath(fp), base_dir)


def _is_allowed_attachment_path(fp):
    if not isinstance(fp, str) or not fp.strip():
        return False
    try:
        fp_real = os.path.realpath(fp)
    except Exception:
        return False
    if not os.path.isfile(fp_real):
        return False
    if _is_sensitive_abs_path(fp_real):
        return False
    if _SENSITIVE_NAME_RE.search(os.path.basename(fp_real)):
        return False
    if _agent_tools()._broker_enforced():
        return _is_within_dir(fp_real, UPLOAD_DIR) or _is_within_dir(fp_real, WORKDIR)
    return True


def _sanitize_add_dirs(raw_dirs):
    out = []
    enforced = _agent_tools()._broker_enforced()
    for d in (raw_dirs or []):
        if not isinstance(d, str) or not d.strip():
            continue
        rp = os.path.realpath(d.strip())
        if not os.path.isdir(rp) or _is_sensitive_abs_path(rp):
            continue
        if enforced and not _is_within_dir(rp, WORKDIR):
            continue
        if rp not in out:
            out.append(rp)
    return out


def _run_agy(args, timeout=60):
    try:
        p = subprocess.run([AGY] + args, capture_output=True, text=True,
                           env=acp_slots._agy_subprocess_env(), timeout=timeout)
        return p.returncode == 0, (p.stdout or p.stderr or "").strip()
    except Exception as e:
        return False, str(e)[:200]


def _fetch_mcp_list_raw():
    ok, out = _run_agy(["mcp", "list"], 30)
    items = []
    if ok:
        for ln in out.splitlines()[1:]:
            parts = ln.split()
            if len(parts) >= 3:
                items.append({"name": parts[0], "type": parts[1],
                              "status": parts[2],
                              "cmd": " ".join(parts[3:])})
    return items


def _fetch_plugin_list_raw():
    ok, out = _run_agy(["plugin", "list"], 40)
    items = []
    if ok:
        cur = None
        for ln in out.splitlines():
            t = ln.strip()
            if t.startswith("- "):
                nm = t[2:].split("(")[0].strip()
                st = "enabled" if "enabled" in t else "disabled"
                cur = {"name": nm, "status": st, "source": "", "components": ""}
                items.append(cur)
            elif t.startswith("Source:") and cur is not None:
                cur["source"] = t.split(":", 1)[1].strip()
            elif t.startswith("Components:") and cur is not None:
                cur["components"] = t.split(":", 1)[1].strip()
    return items


def _cached_agy_list(kind, fetcher, force=False, allow_stale=False):
    now = time.time()
    with _AGY_LIST_CACHE_LOCK:
        slot = _AGY_LIST_CACHE[kind]
        data = slot["data"]
        age = now - slot["ts"]
    if not force and data is not None and age < _AGY_LIST_TTL:
        return [dict(x) for x in data]

    def _bg():
        try:
            res = fetcher()
            with _AGY_LIST_CACHE_LOCK:
                slot = _AGY_LIST_CACHE[kind]
                slot["data"] = [dict(x) for x in res]
                slot["ts"] = time.time()
        except Exception:
            pass
        finally:
            with _AGY_LIST_CACHE_LOCK:
                _AGY_LIST_CACHE[kind]["refreshing"] = False

    if allow_stale and not force:
        with _AGY_LIST_CACHE_LOCK:
            if not _AGY_LIST_CACHE[kind]["refreshing"]:
                _AGY_LIST_CACHE[kind]["refreshing"] = True
                threading.Thread(target=_bg, daemon=True).start()
        return [dict(x) for x in data] if data is not None else []

    res = fetcher()
    with _AGY_LIST_CACHE_LOCK:
        slot = _AGY_LIST_CACHE[kind]
        slot["data"] = [dict(x) for x in res]
        slot["ts"] = time.time()
        slot["refreshing"] = False
    return res


def _invalidate_agy_list(kind):
    with _AGY_LIST_CACHE_LOCK:
        _AGY_LIST_CACHE[kind]["ts"] = 0.0
        _AGY_LIST_CACHE[kind]["data"] = None


def mcp_list(force=False, allow_stale=False):
    return _cached_agy_list("mcp", _fetch_mcp_list_raw, force=force, allow_stale=allow_stale)


def mcp_action(act, b):
    if _is_broker_enforced():
        return False, "生产沙箱模式禁止通过 Web 修改 MCP 配置"
    name = (b.get("name") or "").strip()
    if act == "add":
        typ = b.get("type") or "stdio"
        target = (b.get("target") or "").strip()
        if not name or not target:
            return False, "需要 name 和 target"
        args = ["mcp", "add", "--type", typ, name, target]
        if b.get("header"):
            args[3:3] = ["--header", b["header"]]
        res = _run_agy(args, 90)
        _invalidate_agy_list("mcp")
        return res
    if act in ("remove", "enable", "disable"):
        if not name:
            return False, "需要 name"
        res = _run_agy(["mcp", act, name], 60)
        _invalidate_agy_list("mcp")
        return res
    return False, "未知操作"


def plugin_list(force=False, allow_stale=False):
    return _cached_agy_list("plugins", _fetch_plugin_list_raw, force=force, allow_stale=allow_stale)


def plugin_action(act, b):
    if _is_broker_enforced():
        return False, "生产沙箱模式禁止通过 Web 修改插件配置"
    name = (b.get("name") or "").strip()
    if act == "install":
        if not name:
            return False, "需要 name"
        res = _run_agy(["plugin", "install", name], 180)
        _invalidate_agy_list("plugins")
        return res
    if act in ("uninstall", "enable", "disable"):
        if not name:
            return False, "需要 name"
        res = _run_agy(["plugin", act, name], 90)
        _invalidate_agy_list("plugins")
        return res
    if act == "import":
        res = _run_agy(["plugin", "import", b.get("source") or "gemini"], 120)
        _invalidate_agy_list("plugins")
        return res
    return False, "未知操作"


def file_tree(root, depth=3):
    root = os.path.realpath(root or WORKDIR)
    if _is_sensitive_abs_path(root) or (_is_broker_enforced() and not _is_within_dir(root, WORKDIR)):
        return {"name": "forbidden", "path": root, "children": []}
    skip = {"node_modules", ".git", "__pycache__", ".cache", ".venv",
            "dist", "build", ".next", ".npm", ".local"}

    def walk(p, d):
        if d < 0:
            return []
        try:
            names = sorted(os.listdir(p))
        except Exception:
            return []
        out = []
        for n in names:
            if n in skip or n.startswith(".git"):
                continue
            fp = os.path.join(p, n)
            try:
                if os.path.isdir(fp):
                    out.append({"name": n, "type": "dir", "path": fp,
                                "children": walk(fp, d - 1)})
                else:
                    out.append({"name": n, "type": "file", "path": fp,
                                "size": os.path.getsize(fp)})
            except Exception:
                pass
            if len(out) >= 200:
                break
        return out

    return {"name": os.path.basename(root) or root, "type": "dir",
            "path": root, "children": walk(root, depth - 1)}


def _parse_skill_md(fp, source):
    try:
        with open(fp, encoding="utf-8", errors="replace") as f:
            head = f.read(2500)
    except Exception:
        return None
    name = os.path.basename(os.path.dirname(fp))
    desc = ""
    if head.startswith("---"):
        parts = head.split("---", 2)
        if len(parts) >= 3:
            fm = parts[1]
            mn = re.search(r"^name:\s*(.+)$", fm, re.M)
            if mn:
                name = mn.group(1).strip().strip("\"'")
            md_m = re.search(r"^description:\s*(>-|>|\|)?\s*(.*)$", fm, re.M)
            if md_m:
                first = (md_m.group(2) or "").strip().strip("\"'")
                if first:
                    desc = first
                else:
                    lines = []
                    after = fm[md_m.end():].splitlines()
                    for ln in after:
                        if ln.startswith((" ", "\t")):
                            lines.append(ln.strip())
                        elif ln.strip():
                            break
                    desc = " ".join(lines)
    return {"name": name, "description": desc[:260], "source": source, "path": fp}


def list_skills():
    seen = set()
    out = []
    roots = [
        ("/root/.gemini/config/skills", False, "user"),
        ("/root/.gemini/config/plugins", True, "plugin"),
        ("/root/.gemini/antigravity-cli/builtin/skills", False, "builtin"),
    ]
    for base, is_plugins, src_label in roots:
        if not os.path.isdir(base):
            continue
        if is_plugins:
            for pname in sorted(os.listdir(base)):
                sdir = os.path.join(base, pname, "skills")
                if not os.path.isdir(sdir):
                    continue
                for sname in sorted(os.listdir(sdir)):
                    fp = os.path.join(sdir, sname, "SKILL.md")
                    if os.path.isfile(fp):
                        item = _parse_skill_md(fp, pname)
                        if item and item["name"] not in seen:
                            seen.add(item["name"])
                            out.append(item)
        else:
            for sname in sorted(os.listdir(base)):
                fp = os.path.join(base, sname, "SKILL.md")
                if os.path.isfile(fp):
                    item = _parse_skill_md(fp, src_label)
                    if item and item["name"] not in seen:
                        seen.add(item["name"])
                        out.append(item)
    out.sort(key=lambda x: (x["source"] == "builtin", x["source"] != "user", x["source"], x["name"]))
    return out


_SUBAGENT_CID_RE = re.compile(
    r"conversation[Ii]d(?:\\?[\"'])?\s*[:=]\s*(?:\\?[\"'])?([0-9a-fA-F-]{8,})"
)
_SUBAGENT_TASK_ID_RE = re.compile(r"task id:\s*([^\s\"'\\]+)", re.I)
_SUBAGENT_INIT_GRACE_SEC = 180.0
_SUBAGENT_STEP_ACTIVE_SEC = 900.0
_SUBAGENT_BG_TASK_ACTIVE_SEC = 3600.0


def _unquote_json_str(val):
    """Unwrap double-JSON-encoded string args stored in agy transcript.jsonl."""
    if val is None:
        return ""
    if not isinstance(val, str):
        return str(val)
    s = val.strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        try:
            decoded = json.loads(s)
            if isinstance(decoded, str):
                return decoded
        except Exception:
            pass
    if len(s) >= 2 and s[0] == '"' and s[-1] != '"':
        return s[1:].replace("\\n", "\n").replace('\\"', '"')
    return val


def _extract_subagent_cid(raw_line):
    """Extract subagent conversationId from a raw JSONL transcript line."""
    if not raw_line:
        return ""
    text = raw_line
    try:
        obj = json.loads(raw_line)
        if isinstance(obj, dict) and isinstance(obj.get("content"), str):
            text = obj["content"]
    except Exception:
        pass
    m = _SUBAGENT_CID_RE.search(text)
    if m:
        return m.group(1)
    if text is not raw_line:
        m = _SUBAGENT_CID_RE.search(raw_line)
        if m:
            return m.group(1)
    return ""


def _is_subagent_killed_in_lines(lines, start_idx, cid):
    """Return True if parent transcript later invoked manage_subagents kill/kill_all for cid."""
    if not cid:
        return False
    for line in lines[start_idx + 1:]:
        if "manage_subagents" not in line:
            continue
        try:
            o = json.loads(line)
        except Exception:
            continue
        if o.get("type") != "PLANNER_RESPONSE":
            continue
        for tc in (o.get("tool_calls") or []):
            if tc.get("name") != "manage_subagents":
                continue
            args = tc.get("args") or {}
            act = _unquote_json_str(args.get("Action") or "").strip().lower()
            if act == "kill_all":
                return True
            if act == "kill" and cid in json.dumps(args, ensure_ascii=False):
                return True
    return False


def _subagent_transcript_active(cid, now=None):
    """Infer whether a native agy subagent is currently executing from its local logs."""
    safe = "".join(c for c in (cid or "") if c.isalnum() or c in "-_")[:80]
    if not safe:
        return False
    now_ts = time.time() if now is None else float(now)
    brain_dir = os.path.join(AGY_BRAIN_DIR, safe)
    if not os.path.isdir(brain_dir):
        return False
    log_dir = os.path.join(brain_dir, ".system_generated", "logs")
    fp = os.path.join(log_dir, "transcript.jsonl")
    if not os.path.isfile(fp):
        try:
            dir_mtime = os.path.getmtime(log_dir if os.path.isdir(log_dir) else brain_dir)
            return (now_ts - dir_mtime) <= _SUBAGENT_INIT_GRACE_SEC
        except OSError:
            return False
    try:
        st = os.stat(fp)
        age = max(0.0, now_ts - st.st_mtime)
        if age > _SUBAGENT_BG_TASK_ACTIVE_SEC:
            return False
        with open(fp, "rb") as f:
            if st.st_size > 131072:
                f.seek(-131072, os.SEEK_END)
            raw = f.read().decode("utf-8", errors="replace")
    except OSError:
        return False

    tail_lines = [ln for ln in raw.splitlines() if ln.strip()][-25:]
    objs = []
    for ln in tail_lines:
        try:
            o = json.loads(ln)
            if isinstance(o, dict):
                objs.append(o)
        except Exception:
            continue
    if not objs:
        return age <= _SUBAGENT_INIT_GRACE_SEC

    # Track whether a background command task is still running without a completion notice.
    pending_tasks = set()
    for o in objs:
        content = o.get("content") if isinstance(o.get("content"), str) else ""
        if o.get("status") == "RUNNING":
            m = _SUBAGENT_TASK_ID_RE.search(content)
            pending_tasks.add(m.group(1) if m else "__running__")
        elif o.get("type") == "SYSTEM_MESSAGE" and pending_tasks:
            done_ids = [tid for tid in pending_tasks if tid != "__running__" and tid in content]
            for tid in done_ids:
                pending_tasks.discard(tid)
            if "sender=" in content and "__running__" in pending_tasks:
                pending_tasks.discard("__running__")
    if pending_tasks and age <= _SUBAGENT_BG_TASK_ACTIVE_SEC:
        return True

    last = objs[-1]
    ltype = last.get("type") or ""
    lstatus = last.get("status") or ""
    if lstatus == "RUNNING":
        return age <= _SUBAGENT_BG_TASK_ACTIVE_SEC
    if ltype == "PLANNER_RESPONSE":
        if last.get("tool_calls"):
            return age <= _SUBAGENT_STEP_ACTIVE_SEC
        # Final text response with no pending tool calls or background tasks => completed.
        return False
    if ltype in ("GENERIC", "SYSTEM_MESSAGE", "USER_INPUT"):
        return age <= _SUBAGENT_STEP_ACTIVE_SEC
    return False


def is_agy_subagent_active(cid, now=None):
    """Return True if a native agy subagent has active live state or active transcript progress."""
    safe = "".join(c for c in (cid or "") if c.isalnum() or c in "-_")[:80]
    if not safe:
        return False
    if interaction_service._live_snapshot(safe):
        return True
    acp = ACP
    if acp is not None and hasattr(acp, "active_lock") and hasattr(acp, "active_prompts"):
        with acp.active_lock:
            if safe in acp.active_prompts:
                return True
    return _subagent_transcript_active(safe, now=now)


def has_active_subagent_activity(*sids, now=None):
    """Return True if any provided session id currently has a running subagent."""
    seen = set()
    for sid in sids:
        safe = "".join(c for c in (sid or "") if c.isalnum() or c in "-_")[:80]
        if not safe or safe in seen:
            continue
        seen.add(safe)
        try:
            for r in list_subagent_runs(safe):
                if r.get("status") == "running":
                    return True
        except Exception:
            pass
    return False


def list_subagent_runs(sid):
    safe = "".join(c for c in (sid or "") if c.isalnum() or c in "-_")[:80]
    if not safe:
        return []
    runs = []
    td = transcript_repo.trans_load(safe)
    native_sids = []
    for cand in ([safe] + list(td.get("acpSessionHistory") or []) + [td.get("acpSessionId")]):
        if cand and cand not in native_sids:
            native_sids.append(cand)
    active_acp = set()
    acp = ACP
    if acp is not None and hasattr(acp, "active_lock") and hasattr(acp, "active_prompts"):
        with acp.active_lock:
            active_acp = set(acp.active_prompts)
    seen_cids = set()
    for nsid in native_sids:
        log_dir = os.path.join(AGY_BRAIN_DIR, nsid, ".system_generated", "logs")
        fp = os.path.join(log_dir, "transcript.jsonl")
        if not os.path.exists(fp):
            continue
        try:
            with open(fp, encoding="utf-8", errors="replace") as f:
                lines = f.read().splitlines()
            for i, line in enumerate(lines):
                if "invoke_subagent" not in line and '"swarm"' not in line:
                    continue
                try:
                    o = json.loads(line)
                except Exception:
                    continue
                if o.get("type") != "PLANNER_RESPONSE":
                    continue
                tcs = o.get("tool_calls") or []
                scan_window = max(6, len(tcs) * 2 + 2)
                for tc in tcs:
                    nm = tc.get("name")
                    args = tc.get("args") or {}
                    if nm == "invoke_subagent":
                        cid = ""
                        for nxt in lines[i + 1:i + 1 + scan_window]:
                            cand_cid = _extract_subagent_cid(nxt)
                            if cand_cid and cand_cid not in seen_cids:
                                cid = cand_cid
                                break
                        if cid and cid in seen_cids:
                            continue
                        if cid:
                            seen_cids.add(cid)
                        th_chars, tx_chars, st_lbl = 0, 0, "done"
                        if cid:
                            lv = interaction_service._live_snapshot(cid)
                            killed = _is_subagent_killed_in_lines(lines, i, cid)
                            if lv or cid in active_acp or (not killed and _subagent_transcript_active(cid)):
                                st_lbl = "running"
                            if lv:
                                th_chars = lv.get("thinkChars") or 0
                                tx_chars = lv.get("textChars") or 0
                            else:
                                sub_msgs = transcript_repo._load_agy_transcript(cid)
                                for sm in sub_msgs:
                                    th_chars += len(sm.get("think") or "")
                                    tx_chars += len(sm.get("text") or "")
                        mdl = _unquote_json_str(args.get("Model") or "") or "inherit"
                        role_str = _unquote_json_str(args.get("Role") or "") or "子智能体"
                        type_str = _unquote_json_str(args.get("TypeName") or "") or "subagent"
                        prompt_str = _unquote_json_str(args.get("Prompt") or "")[:240]
                        runs.append({
                            "id": cid or ("agy_%d_%d" % (transcript_repo._parse_iso_ts(o.get("created_at")), len(runs))),
                            "source": "agy",
                            "kind": "subagent",
                            "type": type_str,
                            "role": role_str,
                            "model": mdl,
                            "isSelfModel": mdl in ("inherit", "self", ""),
                            "plan": "",
                            "prompt": prompt_str,
                            "status": st_lbl,
                            "ts": transcript_repo._parse_iso_ts(o.get("created_at")),
                            "startedAt": transcript_repo._parse_iso_ts(o.get("created_at")),
                            "thinkChars": th_chars,
                            "textChars": tx_chars,
                            "conversationId": cid,
                        })
                    elif nm == "swarm" and _unquote_json_str(args.get("action") or "") == "add":
                        s_mdl = _unquote_json_str(args.get("model") or "") or "inherit"
                        runs.append({
                            "id": "swarm_%d_%d" % (transcript_repo._parse_iso_ts(o.get("created_at")), len(runs)),
                            "source": "agy",
                            "kind": "swarm",
                            "type": "swarm",
                            "role": _unquote_json_str(args.get("name") or "") or "worker",
                            "model": s_mdl,
                            "isSelfModel": s_mdl in ("inherit", "self", ""),
                            "plan": "",
                            "prompt": _unquote_json_str(args.get("brief") or "")[:240],
                            "status": "done",
                            "ts": transcript_repo._parse_iso_ts(o.get("created_at")),
                            "startedAt": transcript_repo._parse_iso_ts(o.get("created_at")),
                            "conversationId": "",
                        })
        except Exception:
            pass
    try:
        at = _agent_tools()
        if hasattr(at, "list_subruns_for_session"):
            runs.extend(at.list_subruns_for_session(safe))
    except Exception:
        pass
    runs.sort(key=lambda x: x.get("startedAt") or x.get("ts") or 0, reverse=True)
    return runs


def list_artifacts(sid):
    safe = "".join(c for c in (sid or "") if c.isalnum() or c in "-_")[:80]
    if not safe:
        return []
    base = os.path.join(AGY_BRAIN_DIR, safe)
    if not os.path.isdir(base):
        return []
    out = []
    for root, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if d not in (".system_generated", ".user_uploaded")]
        rel_dir = os.path.relpath(root, base)
        if rel_dir != "." and rel_dir.count(os.sep) >= 2:
            dirs[:] = []
        for fn in sorted(files):
            fp = os.path.join(root, fn)
            rel = os.path.relpath(fp, base)
            ext = os.path.splitext(fn)[1].lower()
            try:
                st = os.stat(fp)
                sz, mt = st.st_size, int(st.st_mtime)
            except Exception:
                sz, mt = 0, 0
            out.append({
                "name": fn,
                "rel": rel,
                "size": sz,
                "mtime": mt,
                "isImage": ext in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"),
                "isMd": ext in (".md", ".markdown"),
            })
            if len(out) >= 80:
                break
    out.sort(key=lambda x: x["mtime"], reverse=True)
    return out


def suggest_files(q, root=None):
    root = root or WORKDIR
    q = (q or "").strip()
    fd_bin = shutil.which("fd") or shutil.which("fdfind")
    out = []
    if fd_bin:
        cmd = [fd_bin, "--max-depth", "4", "--max-results", "25",
               "--exclude", ".git", "--exclude", "node_modules",
               "--exclude", ".cache", "--exclude", ".npm",
               "--exclude", ".gemini", "--exclude", ".dsh"]
        # 亲自审查修复：必须加 -- 分隔查询词，彻底封堵 fd -x / --exec 命令与选项注入
        if q:
            cmd += ["-i", "--", q, root]
        else:
            cmd += ["--", ".", root]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=4)
            for ln in r.stdout.splitlines():
                ln = ln.strip()
                if ln and not _SENSITIVE_NAME_RE.search(os.path.basename(ln)):
                    out.append(ln)
            return out[:25]
        except Exception:
            pass
    return out


def preview_file(path):
    fp = os.path.realpath(path or "")
    if not fp or not os.path.isfile(fp):
        return None, "文件不存在"
    # 亲自审查修复：拦截 providers.json 等控制面敏感文件，生产隔离模式强制限定在工作区/上传目录内
    if _is_sensitive_abs_path(fp) or _SENSITIVE_NAME_RE.search(os.path.basename(fp)):
        return None, "敏感凭据文件已屏蔽预览"
    if _agent_tools()._broker_enforced() and not (_is_within_dir(fp, WORKDIR) or _is_within_dir(fp, UPLOAD_DIR)):
        return None, "沙箱策略禁止预览工作区之外的文件"
    try:
        sz = os.path.getsize(fp)
        with open(fp, "rb") as f:
            raw = f.read(102400)
        if b"\x00" in raw[:2048]:
            return None, "二进制文件不支持文本预览"
        return {"path": fp, "size": sz, "truncated": sz > 102400,
                "content": raw.decode("utf-8", errors="replace")}, None
    except Exception as e:
        return None, str(e)[:120]


def git_diff_summary(repo_dir):
    d = os.path.realpath(repo_dir or WORKDIR)
    if not os.path.isdir(d):
        return {"ok": False, "error": "目录不存在"}
    if _agent_tools()._broker_enforced() and not (_is_within_dir(d, WORKDIR) or _is_within_dir(d, HERE)):
        return {"ok": False, "error": "沙箱策略禁止查询工作区之外的 Git 目录"}
    try:
        top = subprocess.run(["git"] + _SAFE_GIT_FLAGS + ["-C", d, "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True, timeout=4)
        if top.returncode != 0:
            return {"ok": False, "error": "该目录不是 Git 仓库", "dir": d}
        root = os.path.realpath(top.stdout.strip())
        if _agent_tools()._broker_enforced() and not (_is_within_dir(root, WORKDIR) or _is_within_dir(root, HERE)):
            return {"ok": False, "error": "沙箱策略禁止跨出工作区读取 Git 仓库"}
        br = subprocess.run(["git"] + _SAFE_GIT_FLAGS + ["-C", root, "rev-parse", "--abbrev-ref", "HEAD"],
                            capture_output=True, text=True, timeout=4).stdout.strip()
        st = subprocess.run(["git"] + _SAFE_GIT_FLAGS + ["-C", root, "status", "--short"],
                            capture_output=True, text=True, timeout=4).stdout
        df = subprocess.run(["git"] + _SAFE_GIT_FLAGS + ["-C", root, "diff", "--no-ext-diff", "--no-color"],
                            capture_output=True, text=True, timeout=6).stdout
        return {"ok": True, "root": root, "branch": br,
                "status": st[:12000], "diff": df[:60000],
                "truncated": len(df) > 60000}
    except Exception as e:
        return {"ok": False, "error": str(e)[:160]}


def read_memory_graph():
    fp = _resolve_memory_jsonl_path()
    relations = []
    if not os.path.isfile(fp):
        return {"entities": [], "relations": [], "path": fp}
    tomb_ts = {}
    meta_ts = {}
    ent_order = []
    ent_map = {}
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
                if not isinstance(o, dict):
                    continue
                tp = o.get("type")
                nm = (o.get("name") or "").strip()
                if tp == "tombstone" and nm:
                    ts = float(o.get("deleted_at") or o.get("updated_at") or 1)
                    if ts > tomb_ts.get(nm, 0):
                        tomb_ts[nm] = ts
                elif tp == "entity_meta" and nm:
                    ts = float(o.get("updated_at") or 0)
                    if ts > meta_ts.get(nm, 0):
                        meta_ts[nm] = ts
                elif tp == "entity" and nm:
                    if o.get("_deleted") or o.get("deleted"):
                        ts = float(o.get("deleted_at") or o.get("updated_at") or 1)
                        if ts > tomb_ts.get(nm, 0):
                            tomb_ts[nm] = ts
                        continue
                    inl_ts = float(o.get("updated_at") or o.get("_ts") or 0)
                    if inl_ts > meta_ts.get(nm, 0):
                        meta_ts[nm] = inl_ts
                    if nm not in ent_map:
                        ent_order.append(nm)
                        ent_map[nm] = {
                            "name": nm,
                            "entityType": o.get("entityType") or "Concept",
                            "observations": [],
                        }
                    elif o.get("entityType") and not ent_map[nm]["entityType"]:
                        ent_map[nm]["entityType"] = o.get("entityType")
                    existing_obs = set(ent_map[nm]["observations"])
                    for obs in (o.get("observations") or []):
                        s_obs = str(obs)
                        if s_obs and s_obs not in existing_obs:
                            existing_obs.add(s_obs)
                            ent_map[nm]["observations"].append(s_obs)
                elif tp == "relation":
                    relations.append({
                        "from": o.get("from") or "",
                        "to": o.get("to") or "",
                        "relationType": o.get("relationType") or "",
                    })
    except Exception:
        pass
    entities = [
        ent_map[nm] for nm in ent_order
        if not (nm in tomb_ts and meta_ts.get(nm, 0) <= tomb_ts[nm])
    ]
    return {"entities": entities, "relations": relations, "path": fp}
