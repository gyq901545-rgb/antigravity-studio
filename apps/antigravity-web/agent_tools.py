#!/usr/bin/env python3
"""给中转站模型用的完整工具集 —— 对齐 agy 官方能力

覆盖：执行/文件读写改删/列目录/glob/内容搜索/网页抓取/联网搜索/
      子任务/记忆/待办，以及危险命令识别。
"""
import concurrent.futures
import difflib
import hashlib
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import uuid
import tool_engine as _TE
import operation_permissions as _OP
from state_paths import resolve_state_dir as _resolve_state_dir

_DEPTH_LOCAL = threading.local()
_RUN_CTX = threading.local()
_EFFORT_UNSET = object()  # 区分“未传入”与明确使用上游默认档位(None/空串)。
_ASK_LOCAL = threading.local()
_STEER_LOCAL = threading.local()
_CONFIRM_LOCAL = threading.local()
_LAST_TOOL_META_LOCAL = threading.local()
_ART_LOCK = threading.RLock()
_SUB_LOCK = threading.RLock()
MAX_COLLAB_DEPTH = 2
DIFF_MAX_BYTES = 8192
DIFF_MAX_LINES = 160


def _record_tool_meta(**kwargs):
    cur = getattr(_LAST_TOOL_META_LOCAL, "meta", None)
    if not isinstance(cur, dict):
        cur = {}
        _LAST_TOOL_META_LOCAL.meta = cur
    cur.update(kwargs)


def get_last_tool_meta():
    cur = getattr(_LAST_TOOL_META_LOCAL, "meta", None)
    return dict(cur) if isinstance(cur, dict) else {}


def pop_last_tool_meta():
    cur = getattr(_LAST_TOOL_META_LOCAL, "meta", None)
    _LAST_TOOL_META_LOCAL.meta = None
    return dict(cur) if isinstance(cur, dict) else {}


def build_limited_diff(fp, before_text, after_text, *, max_bytes=DIFF_MAX_BYTES, max_lines=DIFF_MAX_LINES):
    """Build a bounded unified diff summary for a single file write/edit call."""
    bn = os.path.basename(fp or "file")
    from_name = "/dev/null" if before_text is None else ("a/" + bn)
    to_name = "b/" + bn
    before_lines = [] if before_text is None else str(before_text).splitlines(keepends=True)
    after_lines = str(after_text or "").splitlines(keepends=True)
    diff_lines = list(difflib.unified_diff(before_lines, after_lines, fromfile=from_name, tofile=to_name, n=3))
    added = sum(1 for ln in diff_lines if ln.startswith("+") and not ln.startswith("+++"))
    removed = sum(1 for ln in diff_lines if ln.startswith("-") and not ln.startswith("---"))
    full_diff = "".join(diff_lines)
    total_bytes = len(full_diff.encode("utf-8"))
    total_lines = len(diff_lines)

    truncated = False
    kept_lines = diff_lines
    if max_lines and len(kept_lines) > max_lines:
        kept_lines = kept_lines[:max_lines]
        truncated = True
    shown_text = "".join(kept_lines)
    shown_bytes_raw = shown_text.encode("utf-8")
    if max_bytes and len(shown_bytes_raw) > max_bytes:
        shown_text = shown_bytes_raw[:max_bytes].decode("utf-8", errors="ignore")
        truncated = True
    return {
        "path": fp,
        "created": before_text is None,
        "added": added,
        "removed": removed,
        "diff": shown_text,
        "truncated": truncated,
        "totalBytes": total_bytes,
        "shownBytes": len(shown_text.encode("utf-8")),
        "totalLines": total_lines,
    }


def set_ask_handler(fn):
    _ASK_LOCAL.fn = fn


def get_ask_handler():
    return getattr(_ASK_LOCAL, "fn", None)


def set_steer_drainer(fn):
    _STEER_LOCAL.fn = fn


def drain_steer():
    fn = getattr(_STEER_LOCAL, "fn", None)
    if callable(fn):
        try:
            return fn() or []
        except Exception:
            return []
    return []


def set_confirmation_context(confirm_enabled=True, on_confirm=None):
    """Compatibility API: use the owner's shared standing authorization."""
    prev = get_confirmation_context()
    _CONFIRM_LOCAL.data = _OP.confirmation_context()
    return prev


def get_confirmation_context():
    return _OP.confirmation_context()


def restore_confirmation_context(prev):
    if isinstance(prev, dict):
        set_confirmation_context(prev.get("confirm_enabled", True), prev.get("on_confirm"))
    else:
        _CONFIRM_LOCAL.data = None


_STRICT_UNSET = object()


def set_run_context(session_id=None, provider=None, model=None, effort=_EFFORT_UNSET,
                    privacy_strict_tools=_STRICT_UNSET):
    """绑定请求档位；只允许同一运行的旧式重绑继承，不向无关任务泄漏。"""
    prev = getattr(_RUN_CTX, "data", None)
    pr_id = ""
    pr_name = ""
    if isinstance(provider, dict):
        pr_id = (provider.get("id") or "").strip()
        pr_name = (provider.get("name") or pr_id).strip()
    elif isinstance(provider, str):
        pr_id = provider.strip()
        pr_name = pr_id
    sid = (session_id or "").strip()
    mdl = (model or "").strip()
    same_run = (isinstance(prev, dict) and bool(pr_id and mdl)
                and (sid, pr_id, mdl) == (prev.get("session_id"), prev.get("provider_id"), prev.get("model")))
    if effort is _EFFORT_UNSET:
        effort = prev.get("effort") if same_run else None
    if privacy_strict_tools is _STRICT_UNSET:
        privacy_strict_tools = prev.get("privacy_strict_tools") if same_run else None
    elif privacy_strict_tools is not None:
        privacy_strict_tools = bool(privacy_strict_tools)
    _RUN_CTX.data = {
        "session_id": sid,
        "provider_id": pr_id,
        "provider_name": pr_name,
        "model": mdl,
        "effort": effort,  # requested only；不冒充远端实际生效回执。
        "privacy_strict_tools": privacy_strict_tools,
    }
    return dict(prev) if isinstance(prev, dict) else None


def is_strict_tools_enabled():
    """当前运行是否开启受保护文件/防偷钥匙强拦截（未显式关闭时默认开启）。"""
    val = get_run_context().get("privacy_strict_tools")
    return True if val is None else bool(val)


def restore_run_context(prev):
    if isinstance(prev, dict):
        _RUN_CTX.data = dict(prev)
    else:
        _RUN_CTX.data = None


def get_run_context():
    d = getattr(_RUN_CTX, "data", None)
    return dict(d) if isinstance(d, dict) else {}


def _cur_depth():
    env_d = int(os.environ.get("AGY_RELAY_DEPTH") or "0")
    loc_d = getattr(_DEPTH_LOCAL, "depth", 0)
    return max(env_d, loc_d)

WORKDIR = os.environ.get("AGY_WORKDIR") or "/root"
_WORKDIR_LOCAL = threading.local()


def set_workdir(path):
    """按当前请求线程绑定独立工作目录（例如 Git Worktree 隔离会话），传入 None 恢复默认 WORKDIR。"""
    if path and os.path.isdir(path):
        _WORKDIR_LOCAL.cwd = os.path.realpath(path)
    else:
        _WORKDIR_LOCAL.cwd = None


def get_workdir():
    """返回当前线程绑定的工作目录，未绑定时回落全局 WORKDIR。"""
    return getattr(_WORKDIR_LOCAL, "cwd", None) or WORKDIR


MAX_OUT = max(2000, int(os.environ.get("AGY_TOOL_MAX_OUT") or 16000))
BASH_TIMEOUT = 120
SKIP_DIRS = {"node_modules", ".git", "__pycache__", ".cache", "dist", "build", ".venv"}

DANGER = [
    r"\brm\s+(-[a-zA-Z]*[rf][a-zA-Z]*\s+)+/",
    r"\bmkfs\b", r"\bdd\s+.*of=/dev/", r"\bshred\b",
    r">\s*/dev/[sh]d", r"\bchmod\s+-R\s+777\s+/",
    r"\bdrop\s+database\b", r"\bshutdown\b", r"\breboot\b",
    r":\(\)\s*\{.*\};:", r"\bgit\s+reset\s+--hard\b",
]


def save_artifact(s, prefix="art_"):
    """将文本按 SHA256 内容寻址无损落盘，返回 (art_id, sha12)。线程安全。"""
    s = s if isinstance(s, str) else str(s)
    sha12 = hashlib.sha256(s.encode("utf-8", "replace")).hexdigest()[:12]
    art_id = "%s%s" % (prefix, sha12)
    art_dir = os.path.join(STATE_DIR, "tool_artifacts")
    try:
        with _ART_LOCK:
            os.makedirs(art_dir, exist_ok=True)
            fp = os.path.join(art_dir, art_id + ".txt")
            if not os.path.isfile(fp):
                tmp = "%s.tmp.%d.%d" % (fp, os.getpid(), threading.get_ident())
                with open(tmp, "w", encoding="utf-8") as f:
                    f.write(s)
                os.replace(tmp, fp)
            else:
                try:
                    os.utime(fp, None)
                except OSError:
                    pass
            # 清理过旧产物（最多留 200 个）
            files = []
            for x in os.listdir(art_dir):
                if not x.endswith(".txt") or x.startswith("context_"):
                    continue
                p = os.path.join(art_dir, x)
                try:
                    files.append((os.path.getmtime(p), p))
                except OSError:
                    pass
            files.sort(key=lambda t: t[0])
            for _, old in files[:-200]:
                try:
                    os.unlink(old)
                except OSError:
                    pass
        return art_id, sha12
    except Exception:
        return "", sha12


def _clip(s):
    s = s if isinstance(s, str) else str(s)
    limit = int(MAX_OUT)
    if len(s) > limit:
        art_id, _ = save_artifact(s)
        total_chars = len(s)
        total_bytes = len(s.encode("utf-8", "replace"))
        total_lines = s.count("\n") + 1
        head_len = max(1, int(limit * 0.72))
        tail_len = max(0, limit - head_len)
        omitted = max(1, total_chars - head_len - tail_len)
        head = s[:head_len]
        tail = s[-tail_len:] if tail_len > 0 else ""
        notice = (
            "\n...[输出过长已硬截断：共 %d 行 / %d 字符 / %d 字节，已省略中间 %d 字符；"
            "建议改用 `rg` / `sed -n '起始,结束p'` / `read_file(start, end)` 分段读取"
            % (total_lines, total_chars, total_bytes, omitted)
        )
        if art_id:
            notice += '，完整原文已落盘，可调用 read_artifact(id="%s", offset=%d) 分段回读]...\n' % (art_id, head_len)
        else:
            notice += "]...\n"
        return head + notice + tail
    return s


def _broker_sock():
    return (os.environ.get("TOOL_BROKER_SOCK") or "").strip()


def _broker_required():
    return (os.environ.get("TOOL_BROKER_REQUIRED") or "").strip().lower() in ("1", "true", "yes")


def _broker_enforced():
    return bool(_broker_sock() or _broker_required())


def _enforce_workspace_jail(fp):
    """Respect owner strict-tool setting for sensitive files; broker adds a path jail."""
    if is_strict_tools_enabled():
        from privacy_vault import is_hard_sensitive_path
        hit, why = is_hard_sensitive_path(fp, get_workdir())
        if hit:
            raise PermissionError(why)
    if not _broker_enforced():
        return fp
    wd_real = os.path.realpath(get_workdir())
    fp_real = os.path.realpath(fp)
    st_real = os.path.realpath(STATE_DIR)
    # 1. 严格限制在工作区目录内（若 WORKDIR 位于 STATE_DIR/workspace 下，则 STATE_DIR 根下的 providers.json 等自动被拒）
    from work_permissions import allowed_work_path
    if (fp_real != wd_real and not fp_real.startswith(wd_real.rstrip("/") + os.sep)
            and not allowed_work_path(fp, get_workdir())):
        raise PermissionError("沙箱策略禁止访问工作区 (%s) 之外的路径：%s" % (wd_real, fp))
    # 2. 即使工作区被误设为 STATE_DIR 或 /root，仍硬禁止访问控制面敏感文件与目录
    sensitive_paths = (
        os.path.join(st_real, "providers.json"),
        os.path.join(st_real, "token.txt"),
        os.path.join(st_real, "local_token"),
        os.path.join(st_real, "runtime.json"),
        os.path.join(st_real, "vaults"),
        os.path.join(st_real, "transcripts.db"),
        "/etc/sing-box",
        "/var/lib/gemini-bridge",
        "/etc/shadow",
        "/root/.ssh",
    )
    for forbidden in sensitive_paths:
        if forbidden and (fp_real == forbidden or fp_real.startswith(forbidden.rstrip("/") + os.sep)):
            raise PermissionError("沙箱策略禁止访问控制面/敏感目录：%s" % fp)
    return fp


def _abs(p):
    wd = get_workdir()
    if not p:
        return _enforce_workspace_jail(wd)
    p = os.path.expanduser(p)
    raw = p if os.path.isabs(p) else os.path.join(wd, p)
    return _enforce_workspace_jail(raw)


def is_dangerous(cmd):
    return any(re.search(pat, cmd) for pat in DANGER)


TOOLS = [
    {"type": "function", "function": {
        "name": "bash",
        "description": "执行 shell 命令，返回 stdout/stderr。可跑程序、git、安装包、看系统。",
        "parameters": {"type": "object", "properties": {
            "command": {"type": "string"},
            "timeout": {"type": "integer", "description": "超时秒，默认 120"}},
            "required": ["command"]}}},
    {"type": "function", "function": {
        "name": "read_file",
        "description": "读文本文件（带行号，大文件用 start/end 指定范围），或直接查看本地图片（.png/.jpg/.jpeg/.webp，自动作为视觉输入喂给当前模型自己看）。",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"},
            "start": {"type": "integer"},
            "end": {"type": "integer"}},
            "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "write_file",
        "description": "写入/覆盖文件，自动建目录。",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"},
            "content": {"type": "string"}},
            "required": ["path", "content"]}}},
    {"type": "function", "function": {
        "name": "edit_file",
        "description": "精确替换：把 old_text 换成 new_text。old_text 在文件中必须唯一。",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"},
            "old_text": {"type": "string"},
            "new_text": {"type": "string"}},
            "required": ["path", "old_text", "new_text"]}}},
    {"type": "function", "function": {
        "name": "patch_file",
        "description": "推荐的局部修改工具（4级容错：精确/换行与行尾空白/公共缩进归一/相似行诊断 + Python AST 语法保护）。只传需修改的 search 与 replace 片段。",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"},
            "search": {"type": "string", "description": "文件中唯一匹配的原始片段"},
            "replace": {"type": "string", "description": "替换后的新片段"}},
            "required": ["path", "search", "replace"]}}},
    {"type": "function", "function": {
        "name": "begin_write",
        "description": "大文件安全分块写入第 1 步：为目标路径创建暂存句柄（不改动目标文件）。单文件超过约 10KB 时优先用 begin_write → append_chunk → commit_write，避免整体 write_file 被输出上限截断。",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}},
            "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "append_chunk",
        "description": "向暂存句柄追加一块内容（每块 ≤10KB，seq 从 0 连续递增，重复提交相同 seq 相同内容会被忽略）。只写暂存区，不触目标文件。",
        "parameters": {"type": "object", "properties": {
            "handle": {"type": "string"},
            "seq": {"type": "integer", "description": "块序号，从 0 开始连续"},
            "content": {"type": "string"}},
            "required": ["handle", "seq", "content"]}}},
    {"type": "function", "function": {
        "name": "commit_write",
        "description": "分块写入最后一步：校验 chunk 连续（可选 sha256）后原子替换目标文件。不会自动调用，必须显式提交。",
        "parameters": {"type": "object", "properties": {
            "handle": {"type": "string"},
            "sha256": {"type": "string", "description": "可选：期望的完整内容 SHA-256"}},
            "required": ["handle"]}}},
    {"type": "function", "function": {
        "name": "abort_write",
        "description": "放弃并清理暂存句柄（目标文件保持不变）。",
        "parameters": {"type": "object", "properties": {
            "handle": {"type": "string"}},
            "required": ["handle"]}}},
    {"type": "function", "function": {
        "name": "read_artifact",
        "description": "分段回读超长工具输出落盘产物（由截断提示给出的 art_xxxx ID）。",
        "parameters": {"type": "object", "properties": {
            "id": {"type": "string"},
            "offset": {"type": "integer", "description": "起始字符偏移，默认 0"},
            "max_chars": {"type": "integer", "description": "本次读取字数，默认 12000，上限 30000"}},
            "required": ["id"]}}},
    {"type": "function", "function": {
        "name": "multi_edit",
        "description": "一次做多处替换。edits 是 [{old_text,new_text}] 数组。",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"},
            "edits": {"type": "array", "items": {"type": "object", "properties": {
                "old_text": {"type": "string"},
                "new_text": {"type": "string"}}, "required": ["old_text", "new_text"]}}},
            "required": ["path", "edits"]}}},
    {"type": "function", "function": {
        "name": "delete_file",
        "description": "删除文件或空目录。删目录需 recursive=true。",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"},
            "recursive": {"type": "boolean"}},
            "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "list_dir",
        "description": "列目录，带大小和类型。",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}}}}},
    {"type": "function", "function": {
        "name": "glob",
        "description": "按文件名模式找文件，如 **/*.py。",
        "parameters": {"type": "object", "properties": {
            "pattern": {"type": "string"},
            "path": {"type": "string"}},
            "required": ["pattern"]}}},
    {"type": "function", "function": {
        "name": "grep",
        "description": "按正则搜索文件内容，返回 文件:行号:内容。",
        "parameters": {"type": "object", "properties": {
            "pattern": {"type": "string"},
            "path": {"type": "string"},
            "include": {"type": "string", "description": "只看某类文件，如 *.py"}},
            "required": ["pattern"]}}},
    {"type": "function", "function": {
        "name": "fetch_url",
        "description": "六级智能网页与远程文档抓取：urllib → curl_cffi(HTTP/2) → 远程 PDF/Word/Excel/PPT 直读(PyMuPDF/MarkItDown) → trafilatura/defuddle 正文提纯 → Lightpanda/Chromium SPA 渲染 → Jina Reader 兜底（遇到明确人机验证会如实停止）。",
        "parameters": {"type": "object", "properties": {
            "url": {"type": "string"},
            "max_chars": {"type": "integer"},
            "render": {"type": "string", "description": "可选：auto（默认六级自动兜底）/ fast / curl / doc / lightpanda / browser / jina"}},
            "required": ["url"]}}},
    {"type": "function", "function": {
        "name": "crawl_site",
        "description": "轻量整站/文档站阅读：优先探测 /llms-full.txt 或 /llms.txt 一次直读全站，否则通过 sitemap.xml/同域链接并发提取多页 Markdown。",
        "parameters": {"type": "object", "properties": {
            "url": {"type": "string", "description": "文档站或专题入口 URL"},
            "max_pages": {"type": "integer", "description": "最多抓几页，1~12，默认 8"},
            "max_chars": {"type": "integer", "description": "合并后最大字符数，默认 30000，上限 60000"},
            "path_prefix": {"type": "string", "description": "可选路径前缀过滤，如 /docs/"},
            "use_llms_txt": {"type": "boolean", "description": "是否优先探测 /llms.txt，默认 true"}},
            "required": ["url"]}}},
    {"type": "function", "function": {
        "name": "web_search",
        "description": "多引擎免费联网搜索（Exa/Bing/AnySearch/DuckDuckGo 自动容灾与冷却，不因单源报错失败）；支持 multi 并发融合、时间过滤与 GitHub/HN/Wiki/SO/npm/Reddit/V2EX/Juejin/arXiv 专项直连。",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string"},
            "count": {"type": "integer", "description": "返回条数，1~15，默认 6（multi 模式默认 10）"},
            "mode": {"type": "string", "description": "可选：auto（默认自动容灾）/ multi（并发多引擎去重融合）"},
            "platform": {"type": "string", "description": "可选专项直连：github / hn / wikipedia / stackoverflow / npm / reddit / v2ex / juejin / arxiv"},
            "time_range": {"type": "string", "description": "可选时间过滤：day / week / month / year"},
            "engine": {"type": "string", "description": "可选强制指定引擎：exa / bing / anysearch / ddg / ddg_html"}},
            "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "todo",
        "description": "管理任务清单。action: add/list/done/clear。",
        "parameters": {"type": "object", "properties": {
            "action": {"type": "string"},
            "text": {"type": "string"},
            "index": {"type": "integer"}},
            "required": ["action"]}}},
    {"type": "function", "function": {
        "name": "ask_user",
        "description": "向用户弹出结构化点选卡片（iPad/手机触屏友好），用于多方案拍板或澄清关键需求；阻塞等待用户点击选项后直接返回答案继续干活。",
        "parameters": {"type": "object", "properties": {
            "question": {"type": "string", "description": "简明扼要的问题标题"},
            "options": {"type": "array", "items": {"type": "string"}, "description": "2~6 个可选方案（推荐项放第 1 个）"},
            "multi_select": {"type": "boolean", "description": "是否允许多选，默认 false"},
            "allow_custom": {"type": "boolean", "description": "是否允许用户附带自定义输入，默认 true"},
            "context": {"type": "string", "description": "可选：1~2 句背景说明"}},
            "required": ["question", "options"]}}},
    {"type": "function", "function": {
        "name": "memory",
        "description": "长期记忆，跨会话保存。action: save/recall/list/forget。",
        "parameters": {"type": "object", "properties": {
            "action": {"type": "string"},
            "key": {"type": "string"},
            "value": {"type": "string"}},
            "required": ["action"]}}},
    {"type": "function", "function": {
        "name": "job",
        "description": ("后台任务。action: start(需command)/list/output(需id)/"
                        "kill(需id)/wait(需id)/clean"),
        "parameters": {"type": "object", "properties": {
            "action": {"type": "string"},
            "command": {"type": "string", "description": "start 时要跑的命令"},
            "id": {"type": "string", "description": "任务 id，如 j1a2b3c4"},
            "name": {"type": "string", "description": "给任务起个名"},
            "timeout": {"type": "integer", "description": "wait 最长等几秒，默认 60"},
            "lines": {"type": "integer", "description": "output 读最后几行，默认 120"}},
            "required": ["action"]}}},
    {"type": "function", "function": {
        "name": "phone",
        "description": ("操作手机。action: info/screen/look/screenshot/open/launch/"
                        "tap/input/key/apps/notify/ask/clipboard/setclipboard，多数需 target。"),        "parameters": {"type": "object", "properties": {
            "action": {"type": "string"},
            "target": {"type": "string", "description": "网址/包名/文字/按键名"},
            "text": {"type": "string", "description": "附加内容"},
            "size": {"type": "integer",
                     "description": "look 时图片宽度，默认 1024；想看清细节用 1568，想省 token 用 640"}},
            "required": ["action"]}}},
    {"type": "function", "function": {
        "name": "device",
        "description": ("读取这台设备的硬件与系统信息。"
                        "kind: all(全部) / basic(机型系统电量网络) / storage(存储内存) "
                        "/ apps(已装应用) / battery(电量) / network(网络) "
                        "/ location(定位,需授权) / sensors(传感器列表,需授权) "
                        "/ sensor(读单个传感器,需 target 名称) / torch(手电,需 target on/off) "
                        "/ usage(应用使用时长,需授权) / hardware(CPU/序列号/电池温度等详细硬件,需 shell) "
                        "/ sms(短信,需逐次确认)"),
        "parameters": {"type": "object", "properties": {
            "kind": {"type": "string", "description": "要读哪类，默认 all"},
            "target": {"type": "string", "description": "传感器名或 on/off"},
            "q": {"type": "string", "description": "应用搜索关键词"}},
            "required": []}}},
    {"type": "function", "function": {
        "name": "subagent",
        "description": ("【须先有计划再派工：严禁自己没想或觉得难就把整道原题直接甩锅外包！仅在大型复杂工程拆解、可并行分片计算（主控先独立思考并定好拆解方案），或用户明确要求协同/请教时调用。】"
                        "向同款自己或指定模型派发带清晰边界的子任务。默认留空 provider/model 直接拉起与当前相同的模型（同款自己 self）并行协作，严禁为此去翻配置文件或写脚本偷调其他模型；"
                        "支持同轮并发派发多个分片（chat 与 agent 模式均可并发），并支持通过 images 参数直接传本地图片给子智能体，agent 模式下子智能体亦可直接用 read_file 看图与 bash 跑 Python 验算。"
                        "传 list_models=true 可查看所有可用上游与模型；mode='chat'(默认,快) 适合分片推演/评审，mode='agent' 会带本地工具自主执行。"),
        "parameters": {"type": "object", "properties": {
            "plan": {"type": "string", "description": "必填（list_models=true除外）：主控自己的整体拆解方案与当前子分片边界说明（先思考拆分再派工）"},
            "task": {"type": "string", "description": "分配给该子智能体的具体子任务内容（list_models=true 时可省略）"},
            "role": {"type": "string", "description": "可选：子智能体分工标签，如 '分片#1 · 选择1-10' 或 '独立盲审手'"},
            "images": {"type": "array", "items": {"type": "string"}, "description": "可选：直接附给该子智能体查看的本地图片绝对/相对路径列表（.png/.jpg/.webp，最多 6 张）"},
            "provider": {"type": "string", "description": "可选：默认留空（直接调用当前同款自己 self）；仅当用户明确要求其他模型时才填写 provider id 或名称"},
            "model": {"type": "string", "description": "可选：具体模型名，默认留空继承当前同款模型"},
            "mode": {"type": "string", "enum": ["chat", "agent"], "description": "chat=纯对话思考与分片推演(默认,可并发)，agent=带本地工具(含read_file看图/bash验算)自主执行(可并发)"},
            "list_models": {"type": "boolean", "description": "设为 true 直接列出所有可用中转站模型"}},
            "required": []}}},
    {"type": "function", "function": {
        "name": "council",
        "description": ("【仅在用户明确要求多模型议会/交叉评审时才可调用，平时禁止主动触发】"
                        "多模型并发议会：同时并发向 2~4 个中转站模型提问/评审同一个问题，"
                        "支持 rounds=2 让各方匿名互看并交叉反驳，汇总消除单模型盲区。"),
        "parameters": {"type": "object", "properties": {
            "targets": {
                "type": "array",
                "description": "参会模型列表（1~4 个）",
                "items": {
                    "type": "object",
                    "properties": {
                        "provider": {"type": "string"},
                        "model": {"type": "string"},
                        "role": {"type": "string"}},
                    "required": ["provider"]}},
            "task": {"type": "string", "description": "要讨论或评审的任务/方案/代码"},
            "rounds": {"type": "integer", "enum": [1, 2], "description": "1=并发独立回答，2=增加一轮匿名交叉反驳"}},
            "required": ["targets", "task"]}}},
    {"type": "function", "function": {
        "name": "ask_antigravity",
        "description": ("【仅在用户明确要求呼叫第一方 Antigravity/Gemini/官方 Claude 协作审查时才可调用；严禁把普通数学题、问答或编程题外包给它！】"
                        "反向呼叫本机第一方 Antigravity（官方 Google AI Pro 额度池）协助处理任务或交叉审查。"
                        "可选指定官方模型，如 gemini-4-neon-high / gemini-4-argon-high / claude-opus-5-5-high / gpt-oss-120b-medium。"),
        "parameters": {"type": "object", "properties": {
            "prompt": {"type": "string", "description": "发给第一方 Antigravity 的清晰任务或评审请求"},
            "model": {"type": "string", "description": "可选：官方模型 ID，留空用默认模型"},
            "effort": {"type": "string", "enum": ["low", "medium", "high", "xhigh", "max"]},
            "timeout_sec": {"type": "integer", "description": "超时秒数，默认 90，最大 180"}},
            "required": ["prompt"]}}},
]

STATE_DIR = _resolve_state_dir()
SUBAGENT_DIR = os.path.join(STATE_DIR, "subagents")
TODO_FILE = os.path.join(STATE_DIR, "todos.json")
MEM_FILE = os.path.join(STATE_DIR, "memory.json")


def _safe_sid(s):
    return "".join(c for c in (s or "") if c.isalnum() or c in "-_")[:80]


def _sub_run_path(run_id):
    return os.path.join(SUBAGENT_DIR, "run_%s.json" % _safe_sid(run_id))


def _sub_idx_path(parent_sid):
    return os.path.join(SUBAGENT_DIR, "idx_%s.json" % _safe_sid(parent_sid))


def load_subrun(run_id):
    fp = _sub_run_path(run_id)
    if not run_id or not os.path.isfile(fp):
        return None
    with _SUB_LOCK:
        return _load_json(fp, None)


def list_subruns_for_session(parent_sid):
    """返回指定父会话下的全部中转 subagent / council 运行摘要（含实时状态与思考/正文计数）。"""
    safe = _safe_sid(parent_sid)
    if not safe:
        return []
    idx_p = _sub_idx_path(safe)
    with _SUB_LOCK:
        ids = _load_json(idx_p, [])
    if not isinstance(ids, list):
        return []
    out = []
    for rid in ids:
        d = load_subrun(rid)
        if not isinstance(d, dict):
            continue
        elapsed = d.get("elapsedSec")
        if d.get("status") == "running" and d.get("startedAt"):
            elapsed = round(max(0.0, time.time() - float(d["startedAt"])), 1)
        out.append({
            "id": d.get("id") or rid,
            "conversationId": d.get("id") or rid,
            "source": "relay",
            "kind": d.get("kind") or "subagent",
            "type": d.get("type") or "chat",
            "role": d.get("role") or "子智能体",
            "provider": d.get("provider") or "",
            "model": d.get("model") or "",
            "isSelfModel": bool(d.get("isSelfModel")),
            "plan": (d.get("plan") or "")[:240],
            "prompt": (d.get("prompt") or "")[:240],
            "status": d.get("status") or "done",
            "ts": int(d.get("startedAt") or 0),
            "startedAt": d.get("startedAt") or 0,
            "endedAt": d.get("endedAt") or 0,
            "elapsedSec": elapsed or 0.0,
            "thinkSec": d.get("thinkSec") or 0.0,
            "thinkChars": len(d.get("think") or ""),
            "textChars": len(d.get("text") or ""),
            "usage": d.get("usage") or {},
            "roundsCount": len(d.get("rounds") or []),
            "error": d.get("error") or "",
        })
    out.sort(key=lambda x: x.get("startedAt") or 0, reverse=True)
    return out


class SubRunRecorder:
    """线程安全的子智能体 / 议会成员运行记录器：实时流式落盘思考、工具、正文与用时。"""

    def __init__(self, parent_sid, *, kind="subagent", role="子智能体", type_name="chat",
                 provider_id="", model="", is_self=False, plan="", prompt=""):
        self.id = "sub_" + uuid.uuid4().hex[:10]
        self.parent_sid = (parent_sid or "").strip()
        self.kind = kind
        self.role = role or "子智能体"
        self.type_name = type_name
        self.provider_id = provider_id or ""
        self.model = model or ""
        self.is_self = bool(is_self)
        self.plan = plan or ""
        self.prompt = prompt or ""
        self.started_at = time.time()
        self.t0_mono = time.monotonic()
        self.status = "running"
        self.error = ""
        self.usage = {"in": 0, "out": 0, "think": 0, "cacheRead": 0}
        self._lock = threading.RLock()
        self._think_parts = []
        self._text_parts = []
        self._tools = {}
        self._rounds = []
        self._cur_round = None
        self._think_acc = 0.0
        self._seg_start = None
        self._last_flush = 0.0
        self._register_and_flush(force=True)

    def _close_think_seg(self):
        if self._seg_start is not None:
            dt = max(0.05, time.monotonic() - self._seg_start)
            self._think_acc += dt
            if self._cur_round is not None:
                self._cur_round["_think_acc"] += dt
            self._seg_start = None

    def start_round(self, round_num, label):
        with self._lock:
            self._close_think_seg()
            self._cur_round = {
                "round": round_num,
                "label": label,
                "think_parts": [],
                "text_parts": [],
                "_think_acc": 0.0,
            }
            self._rounds.append(self._cur_round)
            self._register_and_flush(force=True)

    def on_think(self, chunk):
        if not chunk:
            return
        with self._lock:
            if self._seg_start is None:
                self._seg_start = time.monotonic()
            self._think_parts.append(chunk)
            if self._cur_round is not None:
                self._cur_round["think_parts"].append(chunk)
            self._register_and_flush(force=False)

    def on_text(self, chunk):
        if not chunk:
            return
        with self._lock:
            self._close_think_seg()
            self._text_parts.append(chunk)
            if self._cur_round is not None:
                self._cur_round["text_parts"].append(chunk)
            self._register_and_flush(force=False)

    def on_tool(self, ev):
        if not isinstance(ev, dict):
            return
        with self._lock:
            self._close_think_seg()
            tid = ev.get("id") or ("st%d" % len(self._tools))
            cur = self._tools.get(tid) or {"id": tid, "title": "", "status": "", "args": "", "result": ""}
            for k in ("title", "status", "args", "result"):
                if ev.get(k):
                    cur[k] = ev[k]
            self._tools[tid] = cur
            self._register_and_flush(force=False)

    def finish_round(self, usage=None):
        with self._lock:
            self._close_think_seg()
            if isinstance(usage, dict):
                for k in ("in", "out", "think", "cacheRead", "cacheWrite"):
                    if usage.get(k):
                        self.usage[k] = self.usage.get(k, 0) + int(usage[k] or 0)
            self._register_and_flush(force=True)

    def finish(self, status="done", usage=None, error=""):
        with self._lock:
            self._close_think_seg()
            self.status = status
            if error:
                self.error = str(error)[:400]
            if isinstance(usage, dict):
                for k in ("in", "out", "think", "cacheRead", "cacheWrite"):
                    if usage.get(k):
                        self.usage[k] = self.usage.get(k, 0) + int(usage[k] or 0)
            self._register_and_flush(force=True)

    def _snapshot_dict(self):
        cur_think_sec = self._think_acc
        if self._seg_start is not None:
            cur_think_sec += max(0.0, time.monotonic() - self._seg_start)
        rounds_out = []
        for r in self._rounds:
            r_sec = r.get("_think_acc", 0.0)
            if r is self._cur_round and self._seg_start is not None:
                r_sec += max(0.0, time.monotonic() - self._seg_start)
            rounds_out.append({
                "round": r["round"],
                "label": r["label"],
                "think": "".join(r["think_parts"])[:120000],
                "text": "".join(r["text_parts"])[:120000],
                "thinkSec": round(r_sec, 1),
            })
        now = time.time()
        return {
            "id": self.id,
            "parentSession": self.parent_sid,
            "kind": self.kind,
            "type": self.type_name,
            "role": self.role,
            "provider": self.provider_id,
            "model": self.model,
            "isSelfModel": self.is_self,
            "plan": self.plan,
            "prompt": self.prompt,
            "status": self.status,
            "startedAt": round(self.started_at, 3),
            "endedAt": round(now, 3) if self.status != "running" else 0,
            "elapsedSec": round(max(0.0, time.monotonic() - self.t0_mono), 1),
            "thinkSec": round(cur_think_sec, 1),
            "think": "".join(self._think_parts)[:160000],
            "text": "".join(self._text_parts)[:160000],
            "tools": list(self._tools.values())[-80:],
            "rounds": rounds_out,
            "usage": dict(self.usage),
            "error": self.error,
        }

    def _register_and_flush(self, force=False):
        now_m = time.monotonic()
        if not force and (now_m - self._last_flush) < 0.5:
            return
        self._last_flush = now_m
        snap = self._snapshot_dict()
        try:
            with _SUB_LOCK:
                os.makedirs(SUBAGENT_DIR, exist_ok=True)
                _save_json(_sub_run_path(self.id), snap)
                if self.parent_sid:
                    idx_p = _sub_idx_path(self.parent_sid)
                    ids = _load_json(idx_p, [])
                    if not isinstance(ids, list):
                        ids = []
                    if self.id not in ids:
                        ids.append(self.id)
                        if len(ids) > 80:
                            ids = ids[-80:]
                        _save_json(idx_p, ids)
        except Exception:
            pass


def _load_json(p, default):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _save_json(p, obj):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def _run_bash_via_broker(cmd, to):
    sock_path = _broker_sock()
    if not sock_path:
        return "错误：已启用 TOOL_BROKER_REQUIRED，但未配置 TOOL_BROKER_SOCK，拒绝在控制面直接执行 shell"
    req_payload = json.dumps({"script": cmd, "timeout_sec": min(max(int(to), 5), 90)}, ensure_ascii=False).encode("utf-8") + b"\n"
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(min(max(int(to), 5), 90) + 15)
            s.connect(sock_path)
            s.sendall(req_payload)
            buf = bytearray()
            while True:
                chunk = s.recv(65536)
                if not chunk:
                    break
                buf.extend(chunk)
                if b"\n" in chunk or len(buf) > 4 * 1024 * 1024:
                    break
        if not buf:
            return "错误：tool-broker 返回空响应（已拒绝控制面回退）"
        resp = json.loads(bytes(buf).split(b"\n", 1)[0].decode("utf-8", errors="replace"))
        if not resp.get("ok"):
            return "错误：tool-broker 拒绝执行：%s" % str(resp.get("error") or "unknown")[:240]
        out = resp.get("stdout") or ""
        err = resp.get("stderr") or ""
        res = out
        if err:
            res += ("\n[stderr]\n" if res else "") + err
        notes = []
        if resp.get("timed_out"):
            notes.append("timed_out")
        if resp.get("truncated"):
            notes.append("output_truncated")
        suffix = (" [" + ",".join(notes) + "]") if notes else ""
        return _clip("exit=%s%s\n%s" % (resp.get("exit_code", -1), suffix, res.strip() or "(无输出)"))
    except Exception as e:
        return "错误：tool-broker 不可用（已 fail-closed 拒绝控制面直接执行）：%s" % str(e)[:200]


_BASH_MODEL_BYPASS_RE = re.compile(
    r"(?:^|[;&|(\s])(?:/[\w./-]+/)?agy\s+[^\n;&|]*(?:--print\b|-p\b|prompt\b)",
    re.IGNORECASE,
)


def bash_guard_blocks_model(cmd):
    from privacy_vault import bash_guard_match
    return bool(bash_guard_match(cmd, (_BASH_MODEL_BYPASS_RE,)))


def _bash_text(value):
    # TimeoutExpired.output/stderr are bytes even when Popen uses text=True.
    return value.decode("utf-8", errors="replace") if isinstance(value, bytes) else (value or "")


def _stop_bash_and_collect(p, cancelled, partial_out, partial_err):
    """Bounded group termination + drain; escaped descendants cannot hold pipes forever."""
    hard_sig = getattr(signal, "SIGKILL", signal.SIGTERM)
    def terminate(sig):
        if os.name == "nt":
            try:
                p.kill() if sig == hard_sig else p.terminate()
            except OSError:
                pass
            return
        try:
            os.killpg(p.pid, sig)  # start_new_session=True: pgid remains pid after shell exit.
        except ProcessLookupError:
            pass
        except OSError:
            try:
                p.send_signal(sig)
            except OSError:
                pass

    terminate(signal.SIGTERM if cancelled else hard_sig)
    for _ in range(2):
        try:
            out, err = p.communicate(timeout=1.5)
            # A shell can exit while a child keeps running with redirected pipes.
            terminate(hard_sig)
            return _bash_text(out), _bash_text(err), True
        except subprocess.TimeoutExpired as exc:
            if exc.output is not None:
                partial_out = exc.output
            if exc.stderr is not None:
                partial_err = exc.stderr
            terminate(hard_sig)
    # e.g. a child deliberately escaped the group but inherited the pipes.
    for pipe in (p.stdout, p.stderr):
        if pipe:
            pipe.close()
    try:
        p.wait(timeout=0.2)
    except subprocess.TimeoutExpired:
        pass
    return _bash_text(partial_out), _bash_text(partial_err), False


def t_bash(a):
    cmd = a.get("command") or ""
    if not cmd.strip():
        return "错误：command 为空"
    strict_tools = is_strict_tools_enabled()
    if strict_tools:
        from privacy_vault import is_hard_sensitive_bash
        sensitive, _reason = is_hard_sensitive_bash(cmd, get_workdir())
    else:
        sensitive = False
    if sensitive or bash_guard_blocks_model(cmd):
        return (
            "错误：禁止在 bash 中运行 `agy --print` / 翻看 `providers.json` 或高敏凭据路径，或绕过工具调用其他模型"
            "（那会错误消耗第一方配额或触碰凭据）。看本地图片请直接调 `read_file`；"
            "并行分片与独立盲审请调用内置并行分片工具（留空 provider/model = 同款自己），若当前模式未开放则直接在本会话独立完成。"
            "如需避开敏感文件搜索目录，可使用内置 grep/glob/list_dir 或只查明确白名单路径。"
        )
    to = max(5, min(int(a.get("timeout") or BASH_TIMEOUT), 900))
    if _broker_enforced():
        out_b = _run_bash_via_broker(cmd, to)
        m_ec = re.match(r"^exit=(-?\d+)\b", (out_b or "").strip())
        if m_ec:
            _record_tool_meta(exit_code=int(m_ec.group(1)))
        return _clip(out_b)
    try:
        # communicate keeps cumulative buffers across polling timeouts.
        p = subprocess.Popen(["/bin/bash", "-lc", cmd], cwd=get_workdir(),
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             text=True, encoding="utf-8", errors="replace", start_new_session=True)
        t0 = time.monotonic()
        status = ""
        drained = True
        while True:
            try:
                out, err = p.communicate(timeout=0.4)
                break
            except subprocess.TimeoutExpired as exc:
                stoptest = get_stoptest()
                cancelled = bool(stoptest and stoptest())
                if cancelled or time.monotonic() - t0 >= to:
                    status = "cancelled" if cancelled else "timed_out"
                    out, err, drained = _stop_bash_and_collect(p, cancelled, exc.output, exc.stderr)
                    break
        res = out or ""
        if err:
            res += ("\n[stderr]\n" if res else "") + err
        _record_tool_meta(exit_code=p.returncode)
        header = "exit=%s" % p.returncode
        if status:
            header += " [%s] %s" % (status, "命令已被用户中断" if status == "cancelled" else "错误：超时 %d 秒" % to)
            if not drained:
                header += " [partial_output: 管道限时回收，仅保留已收集内容]"
        payload = header + "\n" + (res or "(无输出)")
        if status:
            art_id, _ = save_artifact(payload)
            if art_id:
                # _clip uses the same content-addressed artifact when the payload is large.
                return _clip(payload) if len(payload) > MAX_OUT else payload + '\n[已收集输出已归档，可调用 read_artifact(id="%s", offset=0) 回读]' % art_id
            return _clip(payload) + "\n[警告：输出归档失败，以上为已收集内容]"
        return _clip(payload)
    except Exception as e:
        return "错误：%s" % str(e)[:200]


_IMAGE_EXTS = frozenset((".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"))


_LOCAL_VISION_MAX_BYTES = 8 * 1024 * 1024


def _prepare_image_for_vision(fp, max_bytes=_LOCAL_VISION_MAX_BYTES):
    """本地图默认原字节/原分辨率；超限或损坏明确失败，不暗中缩图转JPEG。"""
    from PIL import Image
    size = os.path.getsize(fp)
    if size > max_bytes:
        raise ValueError("本地视觉单图超过 %g MiB（实际 %.2f MiB）；原文件未改动，请裁图或明确压缩后重读"
                         % (max_bytes / (1024 * 1024), size / (1024 * 1024)))
    with Image.open(fp) as im:
        w, h = im.size
        if w * h > 40_000_000:
            raise ValueError("本地视觉单图超过4000万像素；原文件未改动，请分区裁图后重读")
        if im.format not in ("PNG", "JPEG", "WEBP", "GIF"):
            raise ValueError("视觉通道不支持 %s，请另存PNG/WebP后重读；原文件未改动" % im.format)
        im.verify()
    return fp, w, h


def t_read(a):
    fp = _abs(a.get("path"))
    if not os.path.exists(fp):
        return "错误：不存在 %s" % fp
    if os.path.isdir(fp):
        return "错误：这是目录，请用 list_dir"
    ext = os.path.splitext(fp)[1].lower()
    if ext in _IMAGE_EXTS:
        try:
            send_fp, w, h = _prepare_image_for_vision(fp)
        except Exception as e:
            return "错误：本地图片未排队（%s）：%s" % (fp, str(e)[:240])
        queue_pending_image(send_fp, label=fp)
        return (
            "已排队本地图片 %s（原图=%dx%d，待发送=%dx%d，字节=%d，变换=无；覆盖全图）。"
            "尚未确认上游接收；默认按6张出队，余图保留待后续批次，不应当作已全部看过。"
            "收到视觉消息后请直接看图，细节不足时读原图的局部裁图。"
            % (fp, w, h, w, h, os.path.getsize(send_fp))
        )
    try:
        with open(fp, encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
        s = max(1, int(a.get("start") or 1))
        e = min(int(a.get("end") or len(lines)), len(lines))
        body = "".join("%6d\t%s" % (i + s, ln) for i, ln in enumerate(lines[s - 1:e]))
        return _clip("%s 共 %d 行，显示 %d-%d：\n%s" % (fp, len(lines), s, e, body))
    except Exception as e:
        return "错误：%s" % str(e)[:200]


def _run_micro_gate_detail(fp, before_src, after_src):
    try:
        from v2.engine.micro_gates import run_post_patch_gate
        res = run_post_patch_gate(fp, before_src, after_src, repo_root=None)
        diag = (res.get("diagnostic_text") or "").strip()
        hard = bool(res.get("hard_error"))
        return hard, (("\n" + diag) if diag else "")
    except Exception:
        return False, ""


def _run_micro_gate(fp, before_src, after_src):
    _hard, note = _run_micro_gate_detail(fp, before_src, after_src)
    return note


def _is_protected_memory_jsonl(fp):
    """阻止文件类工具直接覆盖/编辑/删除 memory.jsonl，强制走结构化 memory 工具。"""
    if not fp:
        return False
    target = os.path.realpath(os.path.abspath(os.path.expanduser(str(fp))))
    candidates = [
        os.path.expanduser("~/.gemini/memory/memory.jsonl"),
        os.path.join(STATE_DIR, "memory.jsonl"),
    ]
    env_mem = (os.environ.get("AGY_MEMORY_JSONL") or "").strip()
    if env_mem:
        candidates.append(env_mem)
    for cand in candidates:
        if cand and target == os.path.realpath(os.path.abspath(os.path.expanduser(cand))):
            return True
    return False


_MEMORY_JSONL_DENY_MSG = "错误：禁止直接编辑、覆盖或删除 memory.jsonl（以免破坏实体合并与原子写入），请改用 memory 工具"


def _atomic_write_with_gate(fp, before_src, after_src):
    """写前硬门禁 + 同目录临时文件原子替换，彻底杜绝写坏源码导致远程自举变砖。"""
    if _is_protected_memory_jsonl(fp):
        return False, _MEMORY_JSONL_DENY_MSG
    hard_err, gate_note = _run_micro_gate_detail(fp, before_src, after_src)
    if hard_err:
        return False, "错误：已阻止落盘（原文件未改动）%s" % gate_note
    d = os.path.dirname(fp)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = "%s.agw.tmp.%d.%d" % (fp, os.getpid(), threading.get_ident())
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(after_src)
            f.flush()
        os.replace(tmp, fp)
    except Exception:
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except OSError:
            pass
        raise
    return True, gate_note


def t_write(a):
    fp = _abs(a.get("path"))
    try:
        before_for_diff = None
        if os.path.isfile(fp):
            try:
                if os.path.getsize(fp) <= 512 * 1024:
                    with open(fp, encoding="utf-8", errors="replace") as bf:
                        before_for_diff = bf.read()
            except Exception:
                before_for_diff = None
        before_src = before_for_diff if fp.endswith((".py", ".js", ".mjs")) else None
        data = a.get("content") or ""
        ok, gate_note = _atomic_write_with_gate(fp, before_src, data)
        if not ok:
            return gate_note
        _record_tool_meta(diff=build_limited_diff(fp, before_for_diff, data), exit_code=0)
        return "已写入 %s（%d 字节）%s" % (fp, len(data.encode()), gate_note)
    except Exception as e:
        return "错误：%s" % str(e)[:200]


def t_edit(a):
    fp = _abs(a.get("path"))
    old, new = a.get("old_text") or "", a.get("new_text") or ""
    if not old:
        return "错误：old_text 为空"
    try:
        with open(fp, encoding="utf-8") as f:
            c = f.read()
        n = c.count(old)
        if n == 0:
            return "错误：文件里找不到这段文本"
        if n > 1:
            return "错误：这段文本出现 %d 次，需要更长的唯一片段" % n
        after = c.replace(old, new, 1)
        ok, gate_note = _atomic_write_with_gate(fp, c, after)
        if not ok:
            return gate_note
        _record_tool_meta(diff=build_limited_diff(fp, c, after), exit_code=0)
        return "已修改 %s%s" % (fp, gate_note)
    except Exception as e:
        return "错误：%s" % str(e)[:200]


def t_patch_file(a):
    fp = _abs(a.get("path"))
    search = a.get("search")
    replace = a.get("replace")
    if search is None or replace is None:
        return "错误：patch_file 需要 search 和 replace 参数"
    if not os.path.isfile(fp):
        return "错误：文件不存在 %s" % fp
    try:
        with open(fp, encoding="utf-8") as f:
            orig = f.read()
        ok, patched, info = _TE.patch_file_content(orig, str(search), str(replace), path=fp)
        if not ok:
            return info
        w_ok, gate_note = _atomic_write_with_gate(fp, orig, patched)
        if not w_ok:
            return gate_note
        _record_tool_meta(diff=build_limited_diff(fp, orig, patched), exit_code=0)
        return "已通过 %s 局部更新 %s（%d -> %d 字节）%s" % (
            info, fp, len(orig.encode()), len(patched.encode()), gate_note
        )
    except Exception as e:
        return "错误：%s" % str(e)[:240]


def t_read_artifact(a):
    aid = str(a.get("id") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{4,48}", aid):
        return "错误：无效产物 ID"
    fp = os.path.join(STATE_DIR, "tool_artifacts", aid + ".txt")
    if not os.path.isfile(fp):
        return "错误：产物不存在或已清理：%s" % aid
    try:
        with open(fp, encoding="utf-8", errors="replace") as f:
            txt = f.read()
        off = max(0, int(a.get("offset") or 0))
        lim = max(500, min(int(a.get("max_chars") or 12000), 30000))
        chunk = txt[off:off + lim]
        nxt = off + len(chunk)
        has_more = nxt < len(txt)
        return "[产物 %s | 总长 %d | 区间 %d..%d | %s]\n%s" % (
            aid, len(txt), off, nxt,
            ("还有剩余，下段 offset=%d" % nxt) if has_more else "已读完",
            chunk,
        )
    except Exception as e:
        return "错误：%s" % str(e)[:200]


def t_multi_edit(a):
    fp = _abs(a.get("path"))
    edits = a.get("edits") or []
    try:
        with open(fp, encoding="utf-8") as f:
            c = f.read()
        orig = c
        done, fail = 0, []
        for i, ed in enumerate(edits):
            old = ed.get("old_text") or ""
            if not old:
                continue
            n = c.count(old)
            if n == 0:
                fail.append("%d:找不到" % (i + 1))
                continue
            if n > 1:
                fail.append("%d:出现%d次" % (i + 1, n))
                continue
            c = c.replace(old, ed.get("new_text") or "", 1)
            done += 1
        ok, gate_note = _atomic_write_with_gate(fp, orig, c)
        if not ok:
            return gate_note
        _record_tool_meta(diff=build_limited_diff(fp, orig, c), exit_code=0)
        msg = "已替换 %d/%d 处" % (done, len(edits))
        if fail:
            msg += "\n失败：" + "; ".join(fail)
        msg += gate_note
        return msg
    except Exception as e:
        return "错误：%s" % str(e)[:200]


def t_delete(a):
    fp = _abs(a.get("path"))
    if _is_protected_memory_jsonl(fp):
        return _MEMORY_JSONL_DENY_MSG
    fp_real = os.path.realpath(fp)
    protected = {
        "", "/", "/root", "/etc", "/usr",
        os.path.realpath(WORKDIR),
        os.path.realpath(get_workdir()),
    }
    if fp.rstrip("/") in ("", "/root", "/etc", "/usr", WORKDIR.rstrip("/"), get_workdir().rstrip("/")) or fp_real in protected:
        return "错误：拒绝删除 %s" % fp
    try:
        if os.path.isdir(fp):
            if a.get("recursive"):
                import shutil
                shutil.rmtree(fp)
                return "已删除目录 %s" % fp
            os.rmdir(fp)
            return "已删除空目录 %s" % fp
        os.remove(fp)
        return "已删除 %s" % fp
    except Exception as e:
        return "错误：%s" % str(e)[:200]


def t_ls(a):
    fp = _abs(a.get("path"))
    try:
        items = sorted(os.listdir(fp))
        out = []
        for n in items[:500]:
            p = os.path.join(fp, n)
            try:
                if os.path.isdir(p):
                    out.append("  d        %s/" % n)
                else:
                    out.append("  f %9d  %s" % (os.path.getsize(p), n))
            except Exception:
                out.append("  ?        %s" % n)
        more = "" if len(items) <= 500 else "\n...还有 %d 项" % (len(items) - 500)
        return _clip("%s 共 %d 项：\n%s%s" % (fp, len(items), "\n".join(out), more))
    except Exception as e:
        return "错误：%s" % str(e)[:200]


def t_glob(a):
    import glob as g
    pat = str(a.get("pattern") or "*")
    base = _abs(a.get("path"))
    if _broker_enforced():
        norm_pat = pat.replace("\\", "/")
        if os.path.isabs(pat) or "\x00" in pat or ".." in [seg for seg in norm_pat.split("/") if seg]:
            return "错误：沙箱策略禁止在 glob pattern 中使用绝对路径或 .. 越界"
    full = pat if os.path.isabs(pat) else os.path.join(base, pat)
    try:
        raw_hits = [h for h in g.glob(full, recursive=True)
                    if not any(s in h.split(os.sep) for s in SKIP_DIRS)]
        if _broker_enforced():
            hits = []
            for h in raw_hits:
                try:
                    _enforce_workspace_jail(h)
                    hits.append(h)
                except PermissionError:
                    continue
        else:
            hits = raw_hits
        hits.sort()
        if not hits:
            return "没有匹配"
        tail = "\n...(截断)" if len(hits) > 300 else ""
        return _clip("%d 个匹配：\n%s%s" % (len(hits), "\n".join(hits[:300]), tail))
    except Exception as e:
        return "错误：%s" % str(e)[:200]


def t_grep(a):
    pat = a.get("pattern") or ""
    base = _abs(a.get("path"))
    if not pat:
        return "错误：pattern 为空"
    cmd = ["grep", "-rnI", "-m", "60"]
    if a.get("include"):
        cmd.append("--include=" + a["include"])
    for s in SKIP_DIRS:
        cmd.append("--exclude-dir=" + s)
    if is_strict_tools_enabled():
        # Opus P0-B 修复：强制 -- 分隔模式与选项，杜绝 -v/-e/--include 等选项注入越出工作区读 providers.json
        cmd += ["--exclude=" + n for n in (
            "providers.json", "credentials.json", "oauth_creds.json", "mcp_config.json",
            "application_default_credentials.json", "local_token", "token.txt", "runtime.json",
            "accounts.json", "auth.json", "tokens.json", ".env", ".env.*", "*.pem", "*.key",
            "*.jks", "*.p12", "*.pfx", "*.keystore", "id_rsa", "id_ed25519", "id_ecdsa",
            "id_dsa", "authorized_keys", ".netrc", ".npmrc", ".pypirc", ".git-credentials",
        )]
        cmd += ["--exclude-dir=" + n for n in (".ssh", ".gemini", "vaults")]
    cmd += ["--", pat, base]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=90, start_new_session=True)
        out = (p.stdout or "").strip()
        if not out:
            return "没有匹配"
        lines = out.splitlines()
        if len(lines) > 200:
            out = "\n".join(lines[:200]) + "\n...(共 %d 行，截断)" % len(lines)
        return _clip(out)
    except subprocess.TimeoutExpired:
        return "错误：搜索超时"
    except Exception as e:
        return "错误：%s" % str(e)[:200]


def t_fetch(a):
    url = a.get("url") or ""
    mx = a.get("max_chars") or 20000
    render = a.get("render") or "auto"
    try:
        import search_engine as _se
        return _clip(_se.fetch_url(url, max_chars=mx, render=render))
    except Exception as e:
        return "错误：%s" % str(e)[:200]


def t_crawl_site(a):
    url = a.get("url") or ""
    max_pages = a.get("max_pages") or 8
    max_chars = a.get("max_chars") or 30000
    path_prefix = a.get("path_prefix") or ""
    use_llms_txt = a.get("use_llms_txt")
    if use_llms_txt is None:
        use_llms_txt = True
    try:
        import search_engine as _se
        return _clip(_se.crawl_site(
            url, max_pages=max_pages, max_chars=max_chars,
            path_prefix=path_prefix, use_llms_txt=bool(use_llms_txt),
        ))
    except Exception as e:
        return "错误：%s" % str(e)[:200]


def t_search(a):
    q = a.get("query") or ""
    n = a.get("count")
    mode = a.get("mode") or "auto"
    platform = a.get("platform") or ""
    time_range = a.get("time_range") or ""
    engine = a.get("engine") or ""
    try:
        import search_engine as _se
        return _clip(_se.web_search(
            q, count=n, mode=mode, platform=platform,
            time_range=time_range, engine=engine,
        ))
    except Exception as e:
        return "错误：%s" % str(e)[:200]


def t_ask_user(a):
    q = str(a.get("question") or "").strip()
    raw_opts = a.get("options") or []
    if isinstance(raw_opts, str):
        raw_opts = [x.strip() for x in raw_opts.splitlines() if x.strip()]
    opts = [str(x).strip()[:200] for x in raw_opts if str(x).strip()][:8]
    if not q:
        return "错误：question 不能为空"
    if not opts:
        opts = ["继续按推荐方案执行", "先暂停听我说明"]
    multi = bool(a.get("multi_select"))
    allow_custom = True if a.get("allow_custom") is None else bool(a.get("allow_custom"))
    ctx = str(a.get("context") or "").strip()[:500]
    handler = get_ask_handler()
    if not callable(handler):
        return "当前处于无交互通道环境（如子任务/后台），无法弹出选项卡，请直接采用最合理的推荐方案继续并在最终回复中说明。"
    try:
        res = handler({
            "question": q[:300],
            "options": opts,
            "multi_select": multi,
            "allow_custom": allow_custom,
            "context": ctx,
        })
        if isinstance(res, dict):
            if res.get("cancelled"):
                return "用户跳过了本次提问，请你按最稳妥的推荐方案自行决定继续。"
            parts = []
            sel = res.get("selected") or []
            if sel:
                parts.append("用户选择：" + "；".join(str(x) for x in sel))
            custom = str(res.get("custom") or "").strip()
            if custom:
                parts.append("用户补充：" + custom)
            return "\n".join(parts) if parts else "用户未填写具体内容，请按推荐方案继续。"
        return str(res)
    except Exception as e:
        return "提问交互异常（%s），请按最合理的推荐方案继续。" % str(e)[:120]


def t_todo(a):
    act = a.get("action") or "list"
    items = _load_json(TODO_FILE, [])
    if act == "add":
        t = (a.get("text") or "").strip()
        if not t:
            return "错误：text 为空"
        items.append({"text": t, "done": False})
        _save_json(TODO_FILE, items)
        return "已添加，当前 %d 项" % len(items)
    if act == "done":
        i = int(a.get("index") or 0) - 1
        if 0 <= i < len(items):
            items[i]["done"] = True
            _save_json(TODO_FILE, items)
            return "已完成：%s" % items[i]["text"]
        return "错误：序号越界"
    if act == "clear":
        _save_json(TODO_FILE, [])
        return "已清空"
    if not items:
        return "清单为空"
    return "\n".join("%s %d. %s" % ("[x]" if x.get("done") else "[ ]", i + 1, x["text"])
                     for i, x in enumerate(items))


def t_memory(a):
    import os as _os
    import socket as _sock
    import time as _t

    def _resolve_shared_path():
        real_fn = getattr(os.path, "realpath", None) or _os.path.realpath
        env_p = (os.environ.get("AGY_MEMORY_JSONL") or "").strip()
        if env_p:
            return real_fn(env_p)
        _cands = [
            "/root/.gemini/memory/memory.jsonl",
            os.path.join(STATE_DIR, "memory.jsonl"),
        ]
        found = next((p for p in _cands if p and os.path.exists(p)), "")
        if not found:
            found = "/root/.gemini/memory/memory.jsonl" if os.path.isdir("/root/.gemini/memory") else os.path.join(STATE_DIR, "memory.jsonl")
        return real_fn(found) if found else ""

    def _load_shared_entities(real_p):
        if not real_p or not os.path.isfile(real_p):
            return {}
        tomb_ts, meta_ts, ent_map = {}, {}, {}
        with open(real_p, encoding="utf-8", errors="replace") as f:
            for raw_ln in f:
                ln = raw_ln.strip()
                if not ln:
                    continue
                try:
                    o = json.loads(ln)
                except Exception:
                    continue
                if not isinstance(o, dict):
                    continue
                tp = o.get("type")
                nm = (o.get("name") or "").strip() if isinstance(o.get("name"), str) else ""
                if not nm:
                    continue
                if tp == "tombstone":
                    tomb_ts[nm] = max(tomb_ts.get(nm, 0), int(float(o.get("deleted_at") or o.get("updated_at") or 1)))
                elif tp == "entity_meta":
                    meta_ts[nm] = max(meta_ts.get(nm, 0), int(float(o.get("updated_at") or 0)))
                elif tp == "entity":
                    if o.get("_deleted") or o.get("deleted"):
                        tomb_ts[nm] = max(tomb_ts.get(nm, 0), int(float(o.get("deleted_at") or o.get("updated_at") or 1)))
                        continue
                    inl = int(float(o.get("updated_at") or o.get("_ts") or 0))
                    if inl > meta_ts.get(nm, 0):
                        meta_ts[nm] = inl
                    obs_list = ent_map.setdefault(nm, [])
                    for obs in (o.get("observations") or []):
                        so = str(obs)
                        if so and so not in obs_list:
                            obs_list.append(so)
        return {nm: obs for nm, obs in ent_map.items() if not (nm in tomb_ts and meta_ts.get(nm, 0) <= tomb_ts[nm])}

    def _mutate_shared_locked(real_p, mutator):
        _os.makedirs(_os.path.dirname(real_p) or ".", exist_ok=True)
        lock_p = real_p + ".lock"
        tok = json.dumps({"pid": _os.getpid(), "hostname": _sock.gethostname(), "token": _os.urandom(16).hex()})
        deadline = _t.monotonic() + 10.0
        while True:
            try:
                lfd = _os.open(lock_p, _os.O_CREAT | _os.O_EXCL | _os.O_WRONLY, 0o600)
                try:
                    _os.write(lfd, tok.encode("utf-8"))
                finally:
                    _os.close(lfd)
                break
            except FileExistsError:
                try:
                    st = _os.stat(lock_p)
                    if (_t.time() - st.st_mtime) > 30.0:
                        _os.unlink(lock_p)
                        continue
                except OSError:
                    continue
                if _t.monotonic() >= deadline:
                    raise TimeoutError(f"共享记忆文件锁超时: {lock_p}")
                _t.sleep(0.015)
        try:
            if _os.path.exists(real_p):
                st_f = _os.stat(real_p)
                if not _os.access(real_p, _os.W_OK) or (st_f.st_mode & 0o222) == 0:
                    raise PermissionError(f"共享记忆文件只读无写权限: {real_p}")
                mode = st_f.st_mode & 0o777
            else:
                mode = 0o600
            cur_lines = []
            if _os.path.isfile(real_p):
                with open(real_p, encoding="utf-8", errors="replace") as rf:
                    cur_lines = [x.strip() for x in rf if x.strip()]
            new_lines, result = mutator(cur_lines)
            if new_lines is not None:
                tmp_p = f"{real_p}.{_os.urandom(8).hex()}.tmp"
                try:
                    wfd = _os.open(tmp_p, _os.O_CREAT | _os.O_EXCL | _os.O_WRONLY, mode)
                    try:
                        payload = ("\n".join(new_lines) + ("\n" if new_lines else "")).encode("utf-8")
                        _os.write(wfd, payload)
                    finally:
                        _os.close(wfd)
                    _os.chmod(tmp_p, mode)
                    _os.replace(tmp_p, real_p)
                except Exception:
                    try:
                        _os.unlink(tmp_p)
                    except OSError:
                        pass
                    raise
            return result
        finally:
            try:
                with open(lock_p, encoding="utf-8") as lf:
                    if lf.read() == tok:
                        _os.unlink(lock_p)
            except OSError:
                pass

    act = a.get("action") or "list"
    mem = _load_json(MEM_FILE, {})
    k = (a.get("key") or "").strip()
    real_shared = _resolve_shared_path()

    if act == "save":
        if not k:
            return "错误：key 为空"
        val_str = str(a.get("value") or "")
        now_ts = int(_t.time())
        mem[k] = {"value": val_str, "at": now_ts}
        _save_json(MEM_FILE, mem)
        if a.get("shared"):
            def _save_sh(lines):
                kept = []
                obs_acc = []
                et = str(a.get("entityType") or "UserNote")
                for ln in lines:
                    try:
                        o = json.loads(ln)
                    except Exception:
                        kept.append(ln)
                        continue
                    if isinstance(o, dict) and (o.get("name") or "").strip() == k and o.get("type") in ("entity", "tombstone", "entity_meta"):
                        if o.get("type") == "entity" and not (o.get("_deleted") or o.get("deleted")):
                            if o.get("entityType"):
                                et = o["entityType"]
                            for ob in (o.get("observations") or []):
                                if str(ob) not in obs_acc:
                                    obs_acc.append(str(ob))
                        continue
                    kept.append(ln)
                if val_str and val_str not in obs_acc:
                    obs_acc.append(val_str)
                kept.append(json.dumps({"type": "entity", "name": k, "entityType": et, "observations": obs_acc}, ensure_ascii=False))
                kept.append(json.dumps({"type": "entity_meta", "name": k, "updated_at": now_ts}, ensure_ascii=False))
                return kept, True
            try:
                _mutate_shared_locked(real_shared, _save_sh)
            except Exception as exc:
                return "部分成功：本地已记住 %s，但写入共享图谱失败（%s）" % (k, exc)
        return "已记住：%s" % k

    if act == "recall":
        if not k:
            return "错误：key 为空"
        parts = []
        v = mem.get(k)
        if v:
            parts.append("[本地] %s: %s" % (k, v["value"] if isinstance(v, dict) else v))
        sh_ents = _load_shared_entities(real_shared)
        if k in sh_ents:
            parts.append("[共享] %s: %s" % (k, "；".join(sh_ents[k])))
        return "\n".join(parts) if parts else "没有这项记忆"

    if act == "forget":
        if not k:
            return "错误：key 为空"
        local_err = ""
        had_local = k in mem
        try:
            mem.pop(k, None)
            _save_json(MEM_FILE, mem)
        except Exception as exc:
            local_err = str(exc)

        shared_err = ""
        had_shared = False
        if real_shared and (_os.path.isfile(real_shared) or bool(a.get("tombstone"))):
            def _forget_sh(lines):
                found = False
                kept = []
                now_ts = int(_t.time())
                for ln in lines:
                    try:
                        o = json.loads(ln)
                    except Exception:
                        kept.append(ln)
                        continue
                    if isinstance(o, dict) and (o.get("name") or "").strip() == k and o.get("type") in ("entity", "tombstone", "entity_meta"):
                        if o.get("type") == "entity" and not (o.get("_deleted") or o.get("deleted")):
                            found = True
                        continue
                    kept.append(ln)
                if not found and not a.get("tombstone"):
                    return None, False
                kept.append(json.dumps({"type": "tombstone", "name": k, "deleted_at": now_ts}, ensure_ascii=False))
                return kept, True

            try:
                had_shared = _mutate_shared_locked(real_shared, _forget_sh)
            except Exception as exc:
                shared_err = str(exc)

        if local_err or shared_err:
            errs = []
            if local_err:
                errs.append("本地删除失败: %s" % local_err)
            else:
                errs.append("本地已删" if had_local else "本地无此项")
            if shared_err:
                errs.append("共享删除失败: %s" % shared_err)
            return "删除失败（未完成）：%s（%s；可重试）" % (k, "；".join(errs))

        scope_note = []
        if had_local:
            scope_note.append("本地键值")
        if had_shared:
            scope_note.append("共享图谱（已写入同步墓碑）")
        if not scope_note:
            return "已删除：%s（本地与共享记忆中均无此活跃项；注意当前会话历史文本不会自动清除）" % k
        return "已删除：%s（清理范围：%s）" % (k, " + ".join(scope_note))

    lines_out = []
    for x, v in mem.items():
        val = v.get("value", "") if isinstance(v, dict) else v
        lines_out.append("[本地] %s = %s" % (x, str(val)[:200]))
    for nm, obs_list in _load_shared_entities(real_shared).items():
        lines_out.append("[共享] %s = %s" % (nm, " | ".join(obs_list)[:240]))
    return "\n".join(lines_out) if lines_out else "记忆为空"


_RUNTIME_LOCAL = threading.local()
_PENDING_IMG_LOCK = threading.Lock()
STOPTEST = None      # 向后兼容旧调用方；优先使用线程本地 set_stoptest/get_stoptest
LAST_SHOT = ""       # 向后兼容旧调用方；优先使用线程本地 set_last_shot/get_last_shot


def set_stoptest(fn):
    _RUNTIME_LOCAL.stoptest = fn


def get_stoptest():
    fn = getattr(_RUNTIME_LOCAL, "stoptest", None)
    return fn if fn is not None else STOPTEST


def set_last_shot(path):
    global LAST_SHOT
    _RUNTIME_LOCAL.last_shot = path or ""
    LAST_SHOT = path or ""


def get_last_shot():
    return getattr(_RUNTIME_LOCAL, "last_shot", "") or LAST_SHOT


def reset_pending_images():
    """为当前 agent 循环初始化独立的待回传图片列表（父会话与并行 subagent 互不串台）。"""
    buf = []
    _RUNTIME_LOCAL.pending_images = buf
    return buf


def queue_pending_image(path, label=""):
    if not path:
        return
    buf = getattr(_RUNTIME_LOCAL, "pending_images", None)
    if buf is None:
        buf = []
        _RUNTIME_LOCAL.pending_images = buf
    with _PENDING_IMG_LOCK:
        buf.append((path, label or path))


def pop_pending_images(max_n=6):
    """有限FIFO出队，保留未发送项；共享队列原位更新以兼容并行工具上下文。"""
    if max_n <= 0:
        return []
    buf = getattr(_RUNTIME_LOCAL, "pending_images", None)
    if not buf:
        return []
    out = []
    seen = set()
    with _PENDING_IMG_LOCK:
        remaining = []
        for p, lbl in buf:
            if not p or p in seen or not os.path.isfile(p):
                continue
            seen.add(p)
            if len(out) < max_n:
                out.append((p, lbl or p))
            else:
                remaining.append((p, lbl or p))
        buf[:] = remaining
    return out


def capture_execution_context():
    """捕获当前线程完整执行上下文（含项目目录 cwd、停止回调、询问/纠偏通道、图片队列、运行元信息与递归深度）。"""
    buf = getattr(_RUNTIME_LOCAL, "pending_images", None)
    if buf is None:
        buf = []
        _RUNTIME_LOCAL.pending_images = buf
    return {
        "run_ctx": get_run_context(),
        "confirmation": get_confirmation_context(),
        "depth": getattr(_DEPTH_LOCAL, "depth", 0),
        "cwd": getattr(_WORKDIR_LOCAL, "cwd", None),
        "stoptest": getattr(_RUNTIME_LOCAL, "stoptest", None),
        "last_shot": getattr(_RUNTIME_LOCAL, "last_shot", ""),
        "pending_images": buf,
        "ask_fn": getattr(_ASK_LOCAL, "fn", None),
        "steer_fn": getattr(_STEER_LOCAL, "fn", None),
    }


def apply_execution_context(snap):
    prev = capture_execution_context()
    if not isinstance(snap, dict):
        return prev
    rc = snap.get("run_ctx")
    _RUN_CTX.data = dict(rc) if isinstance(rc, dict) and rc else None
    restore_confirmation_context(snap.get("confirmation"))
    _DEPTH_LOCAL.depth = int(snap.get("depth") or 0)
    _WORKDIR_LOCAL.cwd = snap.get("cwd")
    _RUNTIME_LOCAL.stoptest = snap.get("stoptest")
    _RUNTIME_LOCAL.last_shot = snap.get("last_shot") or ""
    if isinstance(snap.get("pending_images"), list):
        _RUNTIME_LOCAL.pending_images = snap.get("pending_images")
    _ASK_LOCAL.fn = snap.get("ask_fn")
    _STEER_LOCAL.fn = snap.get("steer_fn")
    return prev


def restore_execution_context(prev):
    if isinstance(prev, dict):
        apply_execution_context(prev)
VISION_WIDTH = 1024      # 视觉输入默认宽度，越小越省 token
SHOT_CACHE = "/tmp/agweb-shots"
os.makedirs(SHOT_CACHE, exist_ok=True)


def shrink_image(path, width=1024, quality=78):
    """把截图缩成小 JPEG，省大量视觉 token。失败就返回原图。"""
    try:
        from PIL import Image
        im = Image.open(path).convert("RGB")
        w0, h0 = im.size
        if w0 > width:
            nh = max(1, int(h0 * width / w0))
            im = im.resize((width, nh), Image.LANCZOS)
        out = os.path.join(SHOT_CACHE, os.path.basename(path).rsplit(".", 1)[0] + "_s.jpg")
        im.save(out, "JPEG", quality=quality, optimize=True)
        kb = os.path.getsize(out) // 1024
        return out, "缩放 %dx%d, %dKB, 约 %d 视觉token" % (
            im.width, im.height, kb, (im.width * im.height) // 750)
    except Exception:
        return "", "原图（缩图失败）"


BRIDGE = "http://127.0.0.1:3090"
BRIDGE_HDR = "/root/.dsh/.bridge_headers"


def _bridge(path, params=None, timeout=40):
    """调用 DSHA 桥。凭据从 header 文件读，不放进 argv。"""
    try:
        url = BRIDGE + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        cmd = ["curl", "-s", "-m", str(timeout),
               "--connect-timeout", "4",
               "-H", "@" + BRIDGE_HDR, url]
        p = subprocess.run(cmd, capture_output=True, timeout=timeout + 5, start_new_session=True)
        raw = p.stdout.decode("utf-8", "replace")
        try:
            d = json.loads(raw)
        except Exception:
            return True, raw[:4000]
        if isinstance(d, dict) and "result" in d:
            r = d["result"]
            # 桥接有时返回嵌套的 JSON 字符串，展开一层
            if isinstance(r, str) and r.lstrip().startswith("{"):
                return True, r
            return True, str(r)
        return True, raw[:4000]
    except Exception as e:
        return False, "桥接调用失败：%s" % str(e)[:150]


def t_job(a):
    if _broker_enforced():
        return "错误：生产沙箱模式（tool-broker）下禁止启动宿主后台任务"
    import jobs as J
    act = (a.get("action") or "list").strip()
    jid = (a.get("id") or "").strip()

    if act == "start":
        cmd = (a.get("command") or "").strip()
        if not cmd:
            return "错误：start 需要 command"
        j, err = J.start(cmd, get_workdir(), a.get("name"))
        if not j:
            return "启动失败：%s" % err
        time.sleep(0.6)
        st = j.status()
        return ("已在后台启动 %s（pid %d，状态 %s）\n命令：%s\n"
                "用 job action=output id=%s 读输出，或 action=wait 等它结束。"
                % (j.id, j.pid, st, cmd[:120], j.id))

    if act == "list":
        items = J.list_jobs()
        if not items:
            return "没有后台任务"
        out = ["%d 个任务：" % len(items)]
        for it in items:
            out.append("  %s  [%s]  %5.1fs  %s" % (
                it["id"], it["status"], it["elapsed"], it["name"]))
        return "\n".join(out)

    if act == "clean":
        return "已清理 %d 个已结束任务" % J.clean_ended()

    if not jid:
        return "错误：%s 需要 id" % act
    j = J.get(jid)
    if not j:
        return "错误：没有任务 %s" % jid

    if act == "output":
        n = max(1, min(int(a.get("lines") or 120), 2000))
        txt, total = j.tail(n)
        st = j.status()
        return ("任务 %s 状态 %s，共 %d 行输出，显示最后 %d 行：\n%s"
                % (jid, st, total, n, txt or "(还没有输出)"))

    if act == "kill":
        ok = j.kill()
        return ("已终止 %s" % jid) if ok else ("终止失败 %s" % jid)

    if act == "wait":
        to = max(1, min(int(a.get("timeout") or 60), 600))
        t0 = time.time()
        while time.time() - t0 < to:
            if j.status() != "running":
                break
            time.sleep(0.5)
        st = j.status()
        txt, total = j.tail(60)
        return ("任务 %s %s（等了 %.1fs，共 %d 行）\n最后输出：\n%s"
                % (jid, st, time.time() - t0, total, txt or "(无)"))

    return "错误：未知 action %s" % act


def _slim_screen(raw, limit=60):
    """把 5 万字的屏幕树压成精华：只留可点击/有文字的控件。"""
    import re
    try:
        d = json.loads(raw)
    except Exception:
        return raw[:2000]
    if not d.get("ok", True):
        # 桥接报错（如屏幕锁了），原样返回简短说明
        return "读屏失败：%s" % (d.get("code") or d.get("error") or "未知")[:80]
    text = d.get("text") or ""
    if not text:
        return raw[:2000]

    lines = text.split("\n")
    head = lines[0] if lines else ""
    items = []
    for ln in lines[1:]:
        ln = ln.strip()
        if not ln:
            continue
        # 抓 ["文字"] 和 中心坐标
        m = re.search(r'"([^"]{1,80})"', ln)
        label = m.group(1).strip() if m else ""
        pos = re.search(r"中心=\((\d+),(\d+)\)", ln)
        clickable = "可点击" in ln
        if not label and not clickable:
            continue
        if label and len(label) > 1 or clickable:
            coord = " (%s,%s)" % pos.groups() if pos else ""
            items.append("- %s%s%s" % (
                label or "(无文字)", coord,
                " [可点]" if clickable else ""))
        if len(items) >= limit:
            break
    if not items:
        return head + "\n(没有可识别的控件)"
    return (head + "\n共 %d 个可见控件，列出前 %d 个：\n" % (len(lines) - 1, len(items))
            + "\n".join(items)
            + "\n\n需要精确点击就用 tap 按文字点。")


def t_phone(a):
    if _broker_enforced():
        return "错误：生产沙箱模式（tool-broker）下禁止调用宿主设备控制工具"
    act = (a.get("action") or "info").strip()
    tgt = (a.get("target") or "").strip()
    txt = (a.get("text") or "").strip()
    m = {
        "info": ("/app/device", None),
        "screen": ("/app/ui/dump", None),
        "screenshot": ("/app/ui/screenshot", None),
        "clipboard": ("/app/clip", None),
    }
    if act in m:
        # 读屏前先确认前台状态：后台时 dump 会一直挂起
        if act in ("screen", "look"):
            ok, dev = _bridge("/app/device", timeout=8)
            if "app_foreground=false" in (dev or ""):
                return ("读不到屏幕：当前没有应用在前台（app_foreground=false）。"
                        "先 open 或 launch 一个应用，再读屏。")
        # 桥接偶发阻塞：短超时重试，避免单次等 40 秒
        out = ""
        for _ in range(2):
            ok, out = _bridge(m[act][0], timeout=10)
            if out and len(out) > 40:
                break
            time.sleep(0.5)
        if act == "screen":
            return _slim_screen(out)
        return out or "读取失败：可能没有前台应用，或桥接无响应"
    if act == "open":
        if not tgt:
            return "错误：open 需要 target（网址）"
        return _bridge("/app/open", {"url": tgt})[1]
    if act == "launch":
        if not tgt:
            return "错误：launch 需要 target（包名）"
        return _bridge("/app/launch", {"pkg": tgt})[1]
    if act == "tap":
        if not tgt:
            return "错误：tap 需要 target（要点的文字）"
        return _bridge("/app/ui/tap", {"text": tgt})[1]
    if act == "input":
        if not tgt:
            return "错误：input 需要 target（要输入的文字）"
        return _bridge("/app/ui/input", {"text": tgt})[1]
    if act == "key":
        if not tgt:
            return "错误：key 需要 target（back/home/recents/notifications）"
        return _bridge("/app/ui/key", {"name": tgt})[1]
    if act == "look":
        d = None
        last_err = ""
        for attempt in range(3):
            ok, out = _bridge("/app/ui/screenshot", timeout=14)
            if not out:
                last_err = "桥接返回空"
                time.sleep(1.2)
                continue
            try:
                d = json.loads(out)
            except Exception:
                last_err = "返回不是 JSON: " + out[:80]
                time.sleep(1.0)
                continue
            if d.get("path") and os.path.exists(d["path"]):
                break
            last_err = "没拿到文件路径"
            time.sleep(1.0)
            d = None
        if not d:
            return "截屏失败（试了 3 次）：%s。可以先试 screen 读控件文字。" % last_err
        path = d["path"]
        # 缩图省 token：默认 1024 宽，可用 size 参数调
        size = int(a.get("size") or VISION_WIDTH)
        size = max(384, min(size, 2048))
        small, info = shrink_image(path, size)
        set_last_shot(small or path)
        return ("已截屏并附在下方图片里（%s）。原图 %sx%s。"
                "需要精确点击就用 screen 读控件文字，再 tap 按文字点。"
                % (info, d.get("width"), d.get("height")))
    if act == "apps":
        return _bridge("/app/apps", {"q": tgt})[1]
    if act == "notify":
        return _bridge("/app/notify", {"title": tgt or "提示",
                                       "text": txt})[1]
    if act == "ask":
        if not tgt:
            return "错误：ask 需要 target（问题）"
        return _bridge("/app/ask", {"q": tgt})[1]
    if act == "setclipboard":
        if not tgt:
            return "错误：setclipboard 需要 target（文字）"
        return _bridge("/app/clip", {"text": tgt})[1]
    return "错误：未知 action %s" % act


_DEV_CACHE = {}
_DEV_TTL = {"basic": 20, "storage": 20, "battery": 10, "network": 15,
            "apps": 60, "all": 15}


def t_device(a):
    """读设备硬件与系统信息。"""
    if _broker_enforced():
        return "错误：生产沙箱模式（tool-broker）下禁止读取宿主机硬件信息"
    kind = (a.get("kind") or "all").strip().lower()
    tgt = (a.get("target") or "").strip()

    # 短缓存：同一轮里重复问不重复读
    ck = (kind, tgt, a.get("q") or "")
    now = time.time()
    hit = _DEV_CACHE.get(ck)
    if hit and now - hit[0] < _DEV_TTL.get(kind, 15):
        return hit[1]

    def g(path, extra=None):
        ok, out = _bridge(path, extra, timeout=15)
        return out or ("读取失败" if ok else "读取失败")

    if kind in ("all", "basic"):
        base = g("/app/device")
        if kind == "basic":
            _DEV_CACHE[ck] = (now, base)
            return base
        parts = ["【基本信息】\n" + base,
                 "【存储内存】\n" + _fmt_storage(base)]
        hw = _hardware()
        if "读不到" not in hw:
            parts.append(hw)
        res = "\n\n".join(parts)
        _DEV_CACHE[ck] = (now, res)
        return res

    if kind == "hardware":
        res = _hardware()
        _DEV_CACHE[ck] = (now, res)
        return res

    if kind == "storage":
        base = g("/app/device")
        return _fmt_storage(base)

    if kind == "battery":
        base = g("/app/device")
        for ln in base.split("\n"):
            if "battery" in ln:
                return ln.replace("battery=", "电量 ").replace(
                    "charging=false", "未充电").replace("charging=true", "正在充电")
        return base

    if kind == "network":
        base = g("/app/device")
        for ln in base.split("\n"):
            if "network" in ln:
                return "网络：" + ln.split("=", 1)[-1]
        return base

    if kind == "apps":
        return g("/app/apps", {"q": a.get("q") or ""})

    if kind == "location":
        return g("/app/location")

    if kind == "sensors":
        return g("/app/sensors")

    if kind == "sensor":
        if not tgt:
            return "错误：sensor 需要 target（如 light/accel/steps）"
        return g("/app/sensor", {"name": tgt})

    if kind == "torch":
        on = "1" if (tgt or "").lower() in ("on", "1", "开", "true") else "0"
        return g("/app/torch", {"on": on})

    if kind == "usage":
        return g("/app/usage")

    if kind == "sms":
        return ("短信是独立敏感能力，需要用户逐次确认。"
                "请让用户明确说「读短信」，或到 设置→设备能力授权 开启后再试。")

    return "错误：未知 kind %s" % kind


def _devshell(cmd, timeout=25):
    """通过设备 shell 读系统信息（root/Shizuku/ADB 任一可用即可）。"""
    exe = "/root/dsh-bin/adb-shell"
    if not os.path.exists(exe):
        exe = "/root/.dsh/adb-shell.py"
        cmdline = ["python3", exe, cmd]
    else:
        cmdline = [exe, cmd]
    try:
        p = subprocess.run(cmdline, capture_output=True, text=True,
                           timeout=timeout, start_new_session=True)
        out = (p.stdout or "").strip()
        # 去掉尾部 [EXIT=n]
        out = re.sub(r"\n?\[EXIT=\d+\]\s*$", "", out).strip()
        if "DEVICE_CHANNEL_UNAVAILABLE" in out:
            return None, "设备 shell 通道未连接"
        if "POLICY_BLOCKED" in out:
            return None, out.split("]")[-1].strip()[:60]
        return out, ""
    except Exception as e:
        return None, str(e)[:60]


def _hardware():
    """读 getprop + CPU + 电池 等硬件细节。"""
    props = [
        ("机型", "ro.product.model"), ("品牌", "ro.product.brand"),
        ("制造商", "ro.product.manufacturer"),
        ("设备代号", "ro.product.device"),
        ("Android", "ro.build.version.release"),
        ("SDK", "ro.build.version.sdk"),
        ("芯片平台", "ro.board.platform"),
        ("CPU 架构", "ro.product.cpu.abi"),
        ("序列号", "ro.serialno"),
        ("编译类型", "ro.build.type"),
        ("编译日期", "ro.build.date"),
        ("指纹", "ro.build.fingerprint"),
    ]
    out = ["【硬件详情】"]
    for label, key in props:
        v, err = _devshell("getprop " + key)
        if v:
            out.append("%s：%s" % (label, v))
    # CPU 核心数
    v, _e = _devshell("cat /proc/cpuinfo")
    if v:
        cores = v.count("processor\t:")
        if cores:
            out.append("CPU 核心：%d 核" % cores)
    # 电池细节
    v, _e = _devshell("dumpsys battery")
    if v:
        # OPPO 有 Charger voltage / Max charging voltage 干扰，用行首锚定
        m = re.search(r"(?m)^\s*level:\s*(\d+)", v)
        t = re.search(r"(?m)^\s*temperature:\s*(\d+)", v)
        volt = re.search(r"(?m)^\s*voltage:\s*(\d+)", v)
        h = re.search(r"(?m)^\s*health:\s*(\d+)", v)
        if m:
            line = "电量：%s%%" % m.group(1)
            if t:
                line += "，温度 %.1f°C" % (int(t.group(1)) / 10.0)
            if volt:
                line += "，电压 %.2fV" % (int(volt.group(1)) / 1000.0)
            out.append(line)
        if h:
            hm = {"2": "良好", "3": "过热", "4": "损坏", "5": "过压",
                  "6": "故障", "7": "过冷"}
            out.append("电池健康：%s" % hm.get(h.group(1), "未知"))
    # 开机时长
    v, _e = _devshell("cat /proc/uptime")
    if v:
        try:
            sec = float(v.split()[0])
            out.append("开机时长：%d 天 %d 小时" % (sec // 86400,
                                                  (sec % 86400) // 3600))
        except Exception:
            pass
    return "\n".join(out) if len(out) > 1 else (
        "读不到硬件详情：设备 shell 通道未连接。"
        "请到 DSHA 设置→设备能力授权 连接 root 或 Shizuku。")


def _fmt_storage(raw):
    """把 device 输出里的存储内存整理成人话。"""
    import re
    out = []
    m = re.search(r"storage_free=([\d.]+\s*\w+)\s+total=([\d.]+\s*\w+)",
                  raw or "")
    if m:
        out.append("存储：可用 %s，总共 %s" % (m.group(1), m.group(2)))
    m2 = re.search(r"memory_free=([\d.]+\s*\w+)\s+total=([\d.]+\s*\w+)",
                   raw or "")
    if m2:
        out.append("内存：可用 %s，总共 %s" % (m2.group(1), m2.group(2)))
    return "\n".join(out) if out else (raw or "")


def _resolve_relay_target(pid_or_name, model=None, allow_self_inherit=True):
    import providers
    all_p = providers.load_providers()
    if not all_p:
        return None, None, False, "中转站未配置任何上游"
    ctx = get_run_context()
    ctx_pid = (ctx.get("provider_id") or "").strip()
    ctx_mdl = (ctx.get("model") or "").strip()
    target = (pid_or_name or "").strip().lower()
    pr = None
    explicit_self = target in ("", "self", "inherit", "同款", "自己")
    if explicit_self and allow_self_inherit:
        if not ctx_pid or not ctx_mdl:
            return None, None, False, "缺少父会话模型上下文，无法保证同款继承；请明确指定provider/model，不自动改用其他模型"
        pr = providers.get_provider(ctx_pid)
        if not pr:
            return None, None, False, "父会话上游不可用，不自动切换provider/model"
        mdl = (model or "").strip() or ctx_mdl
        return pr, mdl, mdl == ctx_mdl, None
    if target and not explicit_self:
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
        default_id = os.environ.get("SUBAGENT_PROVIDER") or "uuapi-claude"
        pr = providers.get_provider(default_id) or all_p[0]
    if not pr:
        avail = ", ".join(p.get("id") or "" for p in all_p)
        return None, None, False, "找不到上游 '%s'，可用：%s" % (pid_or_name, avail)
    mdl = (model or "").strip() or ((pr.get("models") or [""])[0])
    if not mdl:
        return None, None, False, "上游 '%s' 未配置默认模型" % pr.get("id")
    is_self = bool(ctx_pid and (pr.get("id") or "") == ctx_pid and (not ctx_mdl or mdl == ctx_mdl))
    return pr, mdl, is_self, None


def _build_privacy_for_provider(pr, session_id=None):
    """子智能体/议会调用中转站时同样遵守全局本机隐私护盾，杜绝旁路泄露。"""
    if not isinstance(pr, dict) or pr.get("trust") == "trusted":
        return None, False
    try:
        import privacy_vault as PV
        # 4C P0-2 修复：使用正确的模块状态目录 STATE_DIR（原误写未定义变量 STATE 导致 NameError 静默 fail-open）
        cfg = _load_json(os.path.join(STATE_DIR, "settings.json"), {})
        if not isinstance(cfg, dict):
            cfg = {}
        if not bool(cfg.get("privacyShield", True)):
            return None, False
        pv = PV.PrivacyVault(
            session_id=session_id or "sub",
            provider_id=pr.get("id") or "relay",
            watchlist=cfg.get("privacyWatchlist") or [],
            persist=bool(session_id),
        )
        return pv, bool(cfg.get("privacyStrictTools", True))
    except Exception as e:
        print("[WARN] _build_privacy_for_provider failed: %s" % str(e)[:200], flush=True)
        return None, False


def _relay_chat_simple(pr, mdl, messages, timeout=180, on_text=None, on_think=None, should_stop=None,
                       effort=_EFFORT_UNSET):
    """复用三协议正式执行器的档位映射/隐私/停止逻辑，但禁用子工具。"""
    import providers
    eff_stop = should_stop if callable(should_stop) else get_stoptest()
    if callable(eff_stop) and eff_stop():
        raise providers.StopRequested("用户已停止")
    ctx = get_run_context()
    if effort is _EFFORT_UNSET:
        effort = ctx.get("effort")
    kind = (pr.get("kind") or "openai").lower()
    api_mode = (pr.get("api") or "chat").lower()
    if kind == "openai" and api_mode == "responses":
        runner = providers.agent_run_responses
    elif kind == "anthropic" or api_mode == "anthropic":
        runner = providers.agent_run_anthropic
    else:
        runner = providers.agent_run
    pv, strict = _build_privacy_for_provider(pr, session_id=ctx.get("session_id"))
    got, th_got = [], []

    def _on_t(t):
        got.append(t)
        if on_text:
            on_text(t)

    def _on_th(th):
        th_got.append(th)
        if on_think:
            on_think(th)

    prev_run = set_run_context(ctx.get("session_id"), pr, mdl, effort=effort, privacy_strict_tools=strict)
    try:
        usage = runner(pr, mdl, messages, _on_t, _on_th, lambda _t: None,
                       timeout=timeout, should_stop=eff_stop, no_tools=True, effort=effort,
                       session_id=ctx.get("session_id"), privacy_vault=pv, privacy_strict_tools=strict)
        return "".join(got), "".join(th_got), usage
    finally:
        restore_run_context(prev_run)


def t_subagent(a):
    import providers
    if a.get("list_models"):
        ctx = get_run_context()
        lines = []
        if ctx.get("provider_id") and ctx.get("model"):
            lines.append("当前同款模型（留空 provider/model 时默认调用）：%s / %s" % (ctx["provider_id"], ctx["model"]))
        lines.append("可用中转站模型（密钥已脱敏）：")
        for p in providers.public_view(providers.load_providers()):
            lines.append("- %s（%s，%s/%s）：%s" % (
                p.get("id"), p.get("name"), p.get("kind"), p.get("api"),
                ", ".join(p.get("models") or [])))
        lines.append("- 第一方官方模型（请用 ask_antigravity 工具）：gemini-4-neon-high, gemini-4-argon-high, claude-opus-5-5-high, claude-sonnet-5-5-high, gpt-oss-120b-medium")
        return "\n".join(lines)
    task = (a.get("task") or "").strip()
    plan = (a.get("plan") or "").strip()
    role = (a.get("role") or "").strip()
    if not task:
        return "错误：task 为空（如需查看可用模型，请传 list_models=true）"
    if not plan:
        return "错误：调用 subagent 前必须先填写 plan（写明主控自己的整体拆解方案与当前分片边界）；严禁未制定计划就把原题直接甩给其他模型。"
    cur_d = _cur_depth()
    if cur_d >= MAX_COLLAB_DEPTH:
        return "错误：已达跨模型嵌套调用上限（depth=%d），请直接由当前模型回答以防循环。" % MAX_COLLAB_DEPTH
    pr, mdl, is_self, err = _resolve_relay_target(a.get("provider"), a.get("model"))
    if err:
        return "错误：" + err
    ctx = get_run_context()
    parent_sid = ctx.get("session_id") or ""
    parent_stop = get_stoptest()
    if callable(parent_stop) and parent_stop():
        return "已停止：父任务已请求中断，未启动子任务"
    mode = (a.get("mode") or "chat").lower()
    raw_imgs = a.get("images") or []
    if isinstance(raw_imgs, str):
        raw_imgs = [raw_imgs]
    if not isinstance(raw_imgs, list) or len(raw_imgs) > 6:
        return "错误：subagent images单次最多6张；未启动子任务，请明确拆批，不会静默截掉余图"
    if raw_imgs and not bool(pr.get("vision", True)):
        return "错误：所选子模型不支持视觉，未启动子任务；不会省略附图或自动换模型"
    user_content = task
    if raw_imgs:
        import base64 as _b64
        parts = [{"type": "text", "text": task}]
        try:
            for i, p_item in enumerate(raw_imgs, 1):
                img_fp = _abs(str(p_item))
                send_fp, _w, _h = _prepare_image_for_vision(img_fp)
                mime = providers._detect_image_mime(send_fp)
                with open(send_fp, "rb") as img_file:
                    b64s = _b64.b64encode(img_file.read()).decode()
                parts.append({"type": "text", "text": "[附图 %d: %s；原图无变换]" % (i, os.path.basename(img_fp))})
                parts.append({"type": "image_url", "image_url": {"url": "data:%s;base64,%s" % (mime, b64s)}})
        except Exception as e:
            return "错误：附图未完整准备，未启动子任务：%s" % str(e)[:240]
        user_content = parts
    rec = SubRunRecorder(
        parent_sid,
        kind="subagent",
        role=role or ("同款分片 · %s" % mdl if is_self else "%s · %s" % (pr.get("id"), mdl)),
        type_name="self" if is_self else mode,
        provider_id=pr.get("id") or "",
        model=mdl,
        is_self=is_self,
        plan=plan,
        prompt=task,
    )
    pv_sub, strict_sub = _build_privacy_for_provider(pr, session_id=rec.id)
    prev_d = getattr(_DEPTH_LOCAL, "depth", 0)
    prev_run = set_run_context(rec.id, pr, mdl, effort=ctx.get("effort"), privacy_strict_tools=strict_sub)
    _DEPTH_LOCAL.depth = cur_d + 1
    sys_msg = (
        "你是主控同款协作分片（%s）。主控已制定整体拆解计划如下：\n%s\n\n"
        "请严格只负责分配给你的这一份子任务，独立严谨推演并给出清晰可汇总的结果与中间关键依据，不要擅自改题或空话。"
        % (role or "执行分片", plan)
    )
    try:
        if mode == "agent":
            got = []
            api_mode = (pr.get("api") or "chat").lower()
            pv, strict_t = pv_sub, strict_sub
            sub_msgs = [{"role": "system", "content": sys_msg}, {"role": "user", "content": user_content}]
            confirmation = get_confirmation_context()
            if (pr.get("kind") or "openai").lower() == "openai" and api_mode == "responses":
                total = providers.agent_run_responses(
                    pr, mdl, sub_msgs,
                    lambda t: (got.append(t), rec.on_text(t)),
                    rec.on_think, rec.on_tool,
                    max_rounds=12, timeout=240, should_stop=parent_stop, session_id=rec.id, effort=ctx.get("effort"),
                    privacy_vault=pv, privacy_strict_tools=strict_t, **confirmation)
            elif api_mode == "anthropic" or (pr.get("kind") or "").lower() == "anthropic":
                total = providers.agent_run_anthropic(
                    pr, mdl, sub_msgs,
                    lambda t: (got.append(t), rec.on_text(t)),
                    rec.on_think, rec.on_tool,
                    max_rounds=12, timeout=240, should_stop=parent_stop, session_id=rec.id, effort=ctx.get("effort"),
                    privacy_vault=pv, privacy_strict_tools=strict_t, **confirmation)
            else:
                total = providers.agent_run(
                    pr, mdl, sub_msgs,
                    lambda t: (got.append(t), rec.on_text(t)),
                    rec.on_think, rec.on_tool,
                    max_rounds=12, timeout=240, should_stop=parent_stop, session_id=rec.id, effort=ctx.get("effort"),
                    privacy_vault=pv, privacy_strict_tools=strict_t, **confirmation)
            total = dict(total or {})
            total.setdefault("requestedEffort", ctx.get("effort"))
            rec.finish("done", usage=total)
            tag = "同款自己 %s/%s" % (pr.get("id"), mdl) if is_self else "%s/%s" % (pr.get("id"), mdl)
            return _clip("".join(got) or "(子任务无输出)") + \
                "\n[%s agent 用量 in=%d out=%d · 请求档位=%s · 执行器回执=%s · id=%s]" % (
                    tag, total.get("in", 0), total.get("out", 0), ctx.get("effort") or "upstream_default",
                    total.get("effectiveEffort") or "unknown", rec.id)
        reply, _th, u = _relay_chat_simple(
            pr, mdl,
            [{"role": "system", "content": sys_msg},
             {"role": "user", "content": user_content}],
            timeout=240, on_text=rec.on_text, on_think=rec.on_think, should_stop=parent_stop,
            effort=ctx.get("effort"))
        u = dict(u or {})
        u.setdefault("requestedEffort", ctx.get("effort"))
        rec.finish("done", usage=u)
        tag = "同款自己 %s/%s" % (pr.get("id"), mdl) if is_self else "%s/%s" % (pr.get("id"), mdl)
        return _clip(reply or "(模型无输出)") + \
            "\n[%s in=%d out=%d · 思考%.1fs · 请求档位=%s · 执行器回执=%s · id=%s]" % (
                tag, u.get("in", 0), u.get("out", 0), rec._think_acc, ctx.get("effort") or "upstream_default",
                u.get("effectiveEffort") or "unknown", rec.id)
    except providers.StopRequested as se:
        rec.finish("error", error="已随父任务停止")
        return "已停止（%s/%s）：%s" % (pr.get("id"), mdl, str(se)[:120])
    except Exception as e:
        rec.finish("error", error=str(e))
        return "错误（%s/%s）：%s" % (pr.get("id"), mdl, str(e)[:220])
    finally:
        _DEPTH_LOCAL.depth = prev_d
        restore_run_context(prev_run)


def t_council(a):
    targets = (a.get("targets") or [])[:4]
    task = (a.get("task") or "").strip()
    if not targets or not task:
        return "错误：targets 和 task 不能为空"
    cur_d = _cur_depth()
    if cur_d >= MAX_COLLAB_DEPTH:
        return "错误：已达跨模型嵌套调用上限（depth=%d）。" % MAX_COLLAB_DEPTH
    rounds = 2 if int(a.get("rounds") or 1) >= 2 else 1
    parent_exec_ctx = capture_execution_context()
    parent_stop = get_stoptest()
    if callable(parent_stop) and parent_stop():
        return "已停止：父任务已请求中断，未启动议会"
    ctx = get_run_context()
    parent_sid = ctx.get("session_id") or ""
    resolved = []
    for i, t in enumerate(targets, 1):
        pr, mdl, is_self, err = _resolve_relay_target(t.get("provider"), t.get("model"), allow_self_inherit=False)
        if err:
            return "错误：" + err
        role = t.get("role") or ("评审员#%d" % i)
        rec = SubRunRecorder(
            parent_sid,
            kind="council",
            role="⚖️ %s" % role,
            type_name="council",
            provider_id=pr.get("id") or "",
            model=mdl,
            is_self=is_self,
            plan="多模型议会（共 %d 轮：独立分析%s）" % (rounds, " + 匿名交叉反驳" if rounds == 2 else ""),
            prompt=task,
        )
        resolved.append({"idx": i, "pr": pr, "mdl": mdl, "role": role, "rec": rec})

    def run_r1(it):
        prev_ec = apply_execution_context(parent_exec_ctx)
        rec = it["rec"]
        rec.start_round(1, "第 1 轮 · 独立分析")
        try:
            rep, _th, u = _relay_chat_simple(
                it["pr"], it["mdl"],
                [{"role": "system", "content": "你的角色是「%s」，请独立、犀利、简洁地用中文分析并给建议。" % it["role"]},
                 {"role": "user", "content": task}],
                timeout=120, on_text=rec.on_text, on_think=rec.on_think, should_stop=parent_stop)
            rec.finish_round(u)
            if rounds == 1:
                rec.finish("done")
            return {**it, "ok": True, "reply": rep[:4500]}
        except Exception as ex:
            rec.finish("error", error=str(ex))
            return {**it, "ok": False, "reply": "失败: " + str(ex)[:180]}
        finally:
            restore_execution_context(prev_ec)

    with concurrent.futures.ThreadPoolExecutor(max_workers=len(resolved)) as ex:
        r1 = list(ex.map(run_r1, resolved))

    if callable(parent_stop) and parent_stop():
        return "已停止：议会在第 1 轮后响应父任务中断"

    lines = ["=== 第 1 轮并发意见 ==="]
    for x in r1:
        lines.append("\n【%s · %s/%s】（id=%s）\n%s" % (x["role"], x["pr"]["id"], x["mdl"], x["rec"].id, x["reply"]))

    if rounds == 2 and sum(1 for x in r1 if x["ok"]) >= 2:
        def run_r2(x):
            prev_ec = apply_execution_context(parent_exec_ctx)
            rec = x["rec"]
            if not x["ok"]:
                restore_execution_context(prev_ec)
                return x
            peers = "\n\n---\n\n".join(
                "【匿名同行 %d（%s）】\n%s" % (p["idx"], p["role"], p["reply"][:2500])
                for p in r1 if p["idx"] != x["idx"] and p["ok"]
            )
            rec.start_round(2, "第 2 轮 · 匿名交叉评审")
            try:
                rep, _th, u = _relay_chat_simple(
                    x["pr"], x["mdl"],
                    [{"role": "system", "content": "你的角色是「%s」。请审视匿名同行观点，指出盲区并收敛最终结论。" % x["role"]},
                     {"role": "user", "content": task},
                     {"role": "assistant", "content": x["reply"]},
                     {"role": "user", "content": "以下是同行意见：\n\n" + peers + "\n\n请给出你的第 2 轮交叉评审与最终建议。"}],
                    timeout=120, on_text=rec.on_text, on_think=rec.on_think, should_stop=parent_stop)
                rec.finish_round(u)
                rec.finish("done")
                return {**x, "r2": rep[:4000]}
            except Exception as ex:
                rec.finish("error", error=str(ex))
                return {**x, "r2": "失败: " + str(ex)[:180]}
            finally:
                restore_execution_context(prev_ec)

        with concurrent.futures.ThreadPoolExecutor(max_workers=len(r1)) as ex:
            r2 = list(ex.map(run_r2, r1))
        lines.append("\n=== 第 2 轮交叉反驳与收敛 ===")
        for x in r2:
            lines.append("\n【%s · %s/%s】（id=%s）\n%s" % (x["role"], x["pr"]["id"], x["mdl"], x["rec"].id, x.get("r2") or x["reply"]))
    elif rounds == 2:
        for x in r1:
            if x["ok"]:
                x["rec"].finish("done")

    return _clip("\n".join(lines))


def t_ask_antigravity(a):
    # 4C P0-3 + Opus P0-A 修复：生产沙箱隔离模式下禁止在控制面直接拉起无沙箱的 agy -p 绕过 tool-broker
    if _broker_enforced():
        return "错误：已启用生产沙箱隔离（TOOL_BROKER_REQUIRED），生产沙箱模式（tool-broker）下禁止反向调用 agy"
    prompt = (a.get("prompt") or "").strip()
    if not prompt:
        return "错误：prompt 不能为空"
    cur_d = _cur_depth()
    if cur_d >= MAX_COLLAB_DEPTH:
        return "错误：已达跨模型嵌套调用上限（depth=%d），禁止循环反向调用。" % MAX_COLLAB_DEPTH
    agy_bin = shutil.which("agy") or "/root/.local/bin/agy"
    if not os.path.exists(agy_bin):
        return "错误：本机未找到 agy CLI"
    timeout = max(20, min(int(a.get("timeout_sec") or 90), 180))
    cmd = [agy_bin, "-p", prompt, "--disable-slash-commands", "--print-timeout", "%ds" % timeout]
    mdl = (a.get("model") or "").strip()
    if mdl:
        cmd += ["--model", mdl]
    eff = (a.get("effort") or "").strip()
    if eff in ("low", "medium", "high", "xhigh", "max"):
        cmd += ["--effort", eff]
    env = dict(os.environ)
    env["AGY_RELAY_DEPTH"] = str(cur_d + 1)
    parent_stop = get_stoptest()
    if callable(parent_stop) and parent_stop():
        return "已停止：父任务已请求中断"
    try:
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, cwd=get_workdir(), env=env, start_new_session=True
        )
        deadline = time.monotonic() + timeout + 15
        while proc.poll() is None:
            if callable(parent_stop) and parent_stop():
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                except Exception:
                    proc.kill()
                proc.wait(timeout=3)
                return "已停止：调用第一方 Antigravity 已随父任务中断"
            if time.monotonic() >= deadline:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except Exception:
                    proc.kill()
                proc.wait(timeout=3)
                return "错误：调用第一方 Antigravity 超时（%ds）" % timeout
            time.sleep(0.25)
        out_s, err_s = proc.communicate(timeout=3)
        out = (out_s or "").strip()
        if proc.returncode != 0 and not out:
            return "错误（agy 退出码 %d）：%s" % (proc.returncode, (err_s or "")[:300])
        tag = mdl or "default"
        return _clip(out or "(第一方 Antigravity 无输出)") + "\n[来源: 第一方 Antigravity / %s]" % tag
    except Exception as e:
        return "错误：%s" % str(e)[:220]


def t_begin_write(a):
    import staging as _stg
    p = a.get("path")
    if not p:
        return "错误：缺少 path"
    fp = _abs(p)
    if _is_protected_memory_jsonl(fp):
        return _MEMORY_JSONL_DENY_MSG
    if os.path.isdir(fp):
        return "错误：%s 是目录" % fp
    r = _stg.begin(fp)
    return ("已创建暂存句柄 handle=%s（目标 %s，目标文件尚未改动）。"
            "请 append_chunk(handle, seq=0, content≤10KB) 逐块写入，全部写完后 commit_write(handle)。") % (r["handle"], fp)


def t_append_chunk(a):
    import staging as _stg
    h = str(a.get("handle") or "")
    r = _stg.append(h, a.get("seq"), a.get("content") or "")
    if not r.get("ok"):
        return "错误：" + str(r.get("error"))
    st = _stg.status(h)
    return "已暂存 seq=%s%s（累计 %d 字节，下一块 seq=%s）" % (
        r.get("seq"), "（重复，已忽略）" if r.get("dup") else "",
        st.get("total_bytes", 0), st.get("next_seq"))


def t_commit_write(a):
    import staging as _stg
    h = str(a.get("handle") or "")
    st = _stg.status(h)
    if not st.get("ok"):
        return "错误：" + str(st.get("error"))
    target_fp = st.get("path") or ""
    try:
        _enforce_workspace_jail(target_fp)
    except PermissionError as pe:
        return "错误：%s" % str(pe)
    if _is_protected_memory_jsonl(target_fp):
        return _MEMORY_JSONL_DENY_MSG
    # 写前硬微门禁校验（与 t_write / t_edit 一致，防止提交损坏代码）
    gate_note = ""
    if target_fp.endswith((".py", ".js", ".mjs")):
        try:
            seqs = st.get("chunks") or []
            if seqs == list(range(len(seqs))) and seqs:
                parts = []
                d_stg = _stg._dir(h)
                for s_i in seqs:
                    with open(os.path.join(d_stg, "c%06d.part" % s_i), "rb") as cf:
                        parts.append(cf.read())
                after_src = b"".join(parts).decode("utf-8", errors="replace")
                before_src = None
                if os.path.isfile(target_fp):
                    with open(target_fp, encoding="utf-8", errors="replace") as bf:
                        before_src = bf.read()
                hard_err, gate_note = _run_micro_gate_detail(target_fp, before_src, after_src)
                if hard_err:
                    return "错误：已阻止落盘（原文件未改动）%s" % gate_note
        except Exception:
            gate_note = ""
    r = _stg.commit(h, a.get("sha256"))
    if not r.get("ok"):
        return "错误：" + str(r.get("error"))
    fp = r["path"]
    return "已原子写入 %s（%d 字节，%d 块，sha256=%s）%s" % (fp, r["bytes"], r["chunks"], r["sha256"][:16], gate_note)


def t_abort_write(a):
    import staging as _stg
    r = _stg.abort(str(a.get("handle") or ""))
    return "已清理暂存句柄" if r.get("ok") else "错误：" + str(r.get("error"))


HANDLERS = {
    "bash": t_bash, "read_file": t_read, "write_file": t_write,
    "edit_file": t_edit, "patch_file": t_patch_file, "read_artifact": t_read_artifact,
    "multi_edit": t_multi_edit, "delete_file": t_delete,
    "list_dir": t_ls, "glob": t_glob, "grep": t_grep,
    "fetch_url": t_fetch, "crawl_site": t_crawl_site, "web_search": t_search,
    "ask_user": t_ask_user,
    "todo": t_todo, "memory": t_memory, "subagent": t_subagent,
    "council": t_council, "ask_antigravity": t_ask_antigravity,
    "phone": t_phone, "job": t_job, "device": t_device,
    "begin_write": t_begin_write, "append_chunk": t_append_chunk,
    "commit_write": t_commit_write, "abort_write": t_abort_write,
}


PROFILE_TOOLS = {
    "chat": (),
    "code": (
        "bash", "read_file", "write_file", "edit_file", "patch_file",
        "multi_edit", "delete_file", "list_dir", "glob", "grep",
        "read_artifact", "fetch_url", "crawl_site", "web_search", "ask_user", "todo",
        "begin_write", "append_chunk", "commit_write", "abort_write",
    ),
    "full": tuple(
        (t.get("function") or {}).get("name")
        for t in TOOLS if (t.get("function") or {}).get("name")
    ),
}

_FULL_INTENT_RE = re.compile(
    r"(手机|截屏|截图|屏幕|电量|电池|通知栏|剪贴板|定位|手电|设备信息|机型|硬件|shizuku|adb|dsha|虚拟屏|点按|打开.{0,8}(?:app|应用)|"
    r"subagent|council|swarm|议会|开会|多模型|交叉评审|协同|分片|拆分|派发|子智能体|子智体|找自己|找同款|帮手|帮忙算|"
    r"并行|盲审|独立复核|整卷|试卷|套卷|真题卷|模拟卷|押题卷|高考|模考|联考|核对答案|改卷|批卷|隔离.{0,6}答案|\.pdf\b|application/pdf|"
    r"请教.{0,8}模型|呼叫.{0,12}(?:claude|gpt|deepseek|gemini|antigravity|反重力)|"
    r"找.{0,12}(?:claude|gpt|deepseek|gemini|反重力).{0,12}(?:讨论|开会|评审|审查|看看)|"
    r"ask_antigravity|第一方|中转站模型|"
    r"记住|长期记忆|查.{0,6}记忆|忘掉|忘记|删掉.{0,6}(?:偏好|记忆)|删除.{0,6}(?:偏好|记忆)|\bmemory\b|后台任务|background\s+job)",
    re.IGNORECASE,
)

_TASK_PROFILE_LOCK = threading.Lock()
_TASK_PROFILE_STATE = {}
_FULL_ONLY_TOOLS = frozenset(set(PROFILE_TOOLS["full"]) - set(PROFILE_TOOLS["code"]))
_FOLLOWUP_CONTINUATION_RE = re.compile(
    r"(刚才|上一(?:条|轮|步|个|次)|那(?:条|个|份|项)|继续|接着|再(?:试|查|看|跑|来)|"
    r"开始(?:写|做|吧|干)?|动手|开干|开写|去写|写吧|做吧|来吧|直接(?:写|做|开始)|按(?:这个|照)|照(?:这个|你说的)|就这样|好的|好呀|可以|行|同意|批准|"
    r"删掉|删除|忘掉|忘记|取消|撤回|改一下|换一个|清理掉|"
    r"\b(?:previous|last\s+turn|delete\s+that|remove\s+that|forget\s+that|continue|proceed|go\s+ahead|start|do\s+it)\b)",
    re.IGNORECASE,
)


def select_profile(mode="agent", user_text="", council=False, session_id=None, recent_tools=None, history_texts=None):
    """确定性三档工具暴露选择器（chat / code / full）：同一 session_id 一旦进入 full 则粘性保持直至切回 chat，避免工具表/系统提示抖动破坏 KV 缓存。"""
    m = (mode or "agent").strip().lower()
    has_session = bool(session_id)
    key = ("sid:%s" % session_id) if has_session else ("tid:%s" % threading.get_ident())
    if m == "chat":
        with _TASK_PROFILE_LOCK:
            if has_session:
                # 显式切到 chat 立即撤回 full，并标记 revoked 避免历史关键字立即复活
                _TASK_PROFILE_STATE[key] = {"profile": None, "revoked": True, "ts": time.time()}
            else:
                _TASK_PROFILE_STATE.pop(key, None)
        return "chat"

    used_full = False
    if recent_tools:
        try:
            used_full = bool(set(recent_tools) & _FULL_ONLY_TOOLS)
        except Exception:
            used_full = False

    txt = (user_text or "").strip()
    hit_full = bool(council or used_full or (txt and _FULL_INTENT_RE.search(txt)))
    is_followup = bool(txt and _FOLLOWUP_CONTINUATION_RE.search(txt))
    hist_hit_full = False
    if history_texts and (has_session or is_followup):
        try:
            window = history_texts[-12:] if has_session else history_texts[-4:]
            hist_hit_full = any(bool(ht and _FULL_INTENT_RE.search(str(ht))) for ht in window)
        except Exception:
            hist_hit_full = False
    with _TASK_PROFILE_LOCK:
        if len(_TASK_PROFILE_STATE) > 1024:
            oldest = sorted(_TASK_PROFILE_STATE.items(), key=lambda kv: kv[1].get("ts", 0))[:128]
            for ok, _ in oldest:
                _TASK_PROFILE_STATE.pop(ok, None)
        st = _TASK_PROFILE_STATE.get(key)
        was_revoked = bool(has_session and st and st.get("revoked"))
        if hit_full or (hist_hit_full and not was_revoked):
            _TASK_PROFILE_STATE[key] = {"profile": "full", "ttl": 2, "ts": time.time()}
            return "full"
        if has_session and st and st.get("profile") == "full":
            st["ts"] = time.time()
            return "full"
        if (not has_session) and st and st.get("ttl", 0) > 0:
            if is_followup:
                st["ttl"] -= 1
                st["ts"] = time.time()
                if st["ttl"] <= 0:
                    _TASK_PROFILE_STATE.pop(key, None)
                return st.get("profile") or "full"
            _TASK_PROFILE_STATE.pop(key, None)
    return "code"


def get_tools_for_profile(profile="code", plan_mode=False, blocked=None):
    """按冻结 Profile 返回工具列表（exposure ∩ permissions，保持规范顺序利好 KV-Cache）。"""
    prof = profile if profile in PROFILE_TOOLS else "code"
    if prof == "chat":
        return []
    allow = set(PROFILE_TOOLS[prof])
    blk = set(blocked or ())
    out = []
    for t in TOOLS:
        nm = (t.get("function") or {}).get("name")
        if not nm or nm not in allow or nm in blk:
            continue
        out.append(t)
    return out


_APPROVAL_LOCK = threading.RLock()
_ONCE_APPROVALS = {}


def _approval_key(name, args, session_id=None):
    if isinstance(args, str):
        args = json.loads(args or "{}")
    canonical = json.dumps(args, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return (session_id if session_id is not None else get_run_context().get("session_id", ""),
            name, hashlib.sha256(canonical.encode()).hexdigest())


def record_tool_approval(call, decision, session_id=None):
    """Receipt for one exact mandatory operation, never a session-wide exemption."""
    if (call.get("risk") or {}).get("requires_confirmation"):
        key = _approval_key(call["tool"], call.get("args") or {}, session_id)
        with _APPROVAL_LOCK:
            now = time.monotonic()
            for old, expiry in list(_ONCE_APPROVALS.items()):
                if expiry < now:
                    _ONCE_APPROVALS.pop(old, None)
            if decision is True:
                _ONCE_APPROVALS[key] = now + 60
            else:
                _ONCE_APPROVALS.pop(key, None)
    return decision is True


def _consume_tool_approval(name, args):
    with _APPROVAL_LOCK:
        expiry = _ONCE_APPROVALS.pop(_approval_key(name, args), 0)
    return expiry >= time.monotonic()


def run_tool(name, args_json, allowed_tools=None):
    _LAST_TOOL_META_LOCAL.meta = {}
    t0 = time.monotonic()
    if allowed_tools is not None and name not in allowed_tools:
        _record_tool_meta(duration_ms=0, exit_code=None)
        return "错误：当前模式未开放工具 `%s`" % name
    fn = HANDLERS.get(name)
    if not fn:
        _record_tool_meta(duration_ms=0, exit_code=None)
        return "错误：未知工具 %s" % name
    try:
        a = json.loads(args_json or "{}")
        if not isinstance(a, dict):
            a = {}
    except Exception:
        _record_tool_meta(duration_ms=0, exit_code=None)
        return "错误：参数 JSON 非法：%s" % str(args_json)[:200]
    from privacy_vault import gate_tool_call
    allowed, _eff, why, _tier = gate_tool_call(
        name, json.dumps(a), workdir=get_workdir(), strict=is_strict_tools_enabled()
    )
    if not allowed:
        _record_tool_meta(duration_ms=0, exit_code=None)
        return "错误：" + why
    if name == "bash" or (name == "job" and a.get("action") == "start"):
        if bash_guard_blocks_model(str(a.get("command") or "")):
            _record_tool_meta(duration_ms=0, exit_code=None)
            return "错误：禁止通过 bash/后台任务运行 agy --print 或绕过模型工具"
    # No operation approval gate. Hard credential / model-CLI gates above stay mandatory.
    try:
        res = fn(a)
    except PermissionError as e:
        res = "错误：%s" % str(e)[:240]
    finally:
        dt_ms = max(0, int(round((time.monotonic() - t0) * 1000)))
        _record_tool_meta(duration_ms=dt_ms)
    res_str = res if isinstance(res, str) else str(res)
    cur_meta = getattr(_LAST_TOOL_META_LOCAL, "meta", None) or {}
    if "exit_code" not in cur_meta and name == "bash":
        m_ec = re.match(r"^exit=(-?\d+)\b", res_str.strip())
        if m_ec:
            _record_tool_meta(exit_code=int(m_ec.group(1)))
    return res_str


def assess_risk_info(name, args_json):
    return _TE.assess_risk(name, args_json, get_workdir())


def needs_confirm(name, args_json):
    return bool(assess_risk_info(name, args_json).get("high_risk"))


_SYSTEM_PROMPT_CHAT = """你是 Antigravity，专业、务实、中文优先的 AI 助手。
当前日期：%s
当前为纯对话模式（不调用本地工具），请直接独立思考并给出清晰、准确、简洁的高质量回答。"""

_SYSTEM_PROMPT_CODE = """你是 Antigravity，一个能在工作目录中直接执行研发任务的中文 AI 工程助手。

工作目录：%s
当前日期：%s

可用工具（code 档）：
- bash          执行 shell 命令（跑测试/脚本/Python 验算/git/查系统）
- read_file     读文本文件（带行号，可指定行范围）或直接查看本地图片（.png/.jpg/.jpeg/.webp，自动以视觉输入喂给当前模型自己看）
- write_file    写/覆盖文件
- edit_file     精确替换一处
- patch_file    推荐：4级容错局部修改（含 Python AST 保护）
- multi_edit    一次多处替换
- delete_file   删文件或目录
- list_dir      列目录
- glob          按文件名模式找文件
- grep          按正则搜内容
- read_artifact 分段回读落盘的完整工具输出原文
- fetch_url     六级抓取网页与远程 PDF/Office 文档转 Markdown（urllib/curl_cffi/PyMuPDF/MarkItDown/Lightpanda/Chromium/Jina）
- crawl_site    整站/文档站批量阅读（优先 /llms.txt 直读，次走 sitemap/同域链接）
- web_search    多引擎容灾联网搜索（支持 mode=multi 并发融合与 github/hn/wiki/so/npm/reddit/v2ex/juejin/arxiv 专项直连；需要交互点按动态网页时可在 bash 调 `agent-browser` / `lightpanda` / `scrapling`）
- todo          任务清单
- begin_write / append_chunk / commit_write  大文件（>10KB）安全分块写入（暂存→原子提交，永不半截覆盖）

工作原则：
- 写大文件（HTML/长代码等超过约 10KB）优先 begin_write → 多次 append_chunk（每块≤10KB）→ commit_write；输出被截断时会收到 RUNTIME HANDOFF，按提示用 append_chunk 续写即可，不要整体重写。
- 边干边汇报（零打断）：执行多步工具任务时，每次调用工具前在同一条消息里附 1 句简短中文进度（≤25字，如“先查日志定位根因”“已改完核心逻辑，开始跑单测”）；单步简单查询无需多余寒暄。
- 结构化提问：需要用户从多个方案中拍板或补充关键需求时，优先调用 `ask_user` 弹出可点选卡片，避免只发纯文字等用户手动敲字回复。
- 涉及文件或运行状态时先调工具核实，绝不凭空猜测内容或命令输出。
- 改代码先 read_file 看清上下文，再用 edit_file / patch_file 精确修改，避免整文件重写。
- 多个独立只读操作（含多张图片 `read_file`）必须在同一轮并发调用；提取 PDF、批量裁图、数值验算尽量合并成 1 个 Python 脚本在单次 `bash` 内跑完，严禁拆成一二十次零碎 `bash` 串行空耗往返时间；写文件与命令按先后依赖依次执行。
- 遇到数学、排列组合、逻辑或数据计算需要验算时，直接独立推理或用 bash 跑几行 Python 给出精确答案。
- 本机已配常用 CLI：`ag-web`、`ag-media`（`yt` 字幕/抽帧、`tts` 免费配音+SRT、`keyframes` 抽帧）、`colab`（云端 GPU 卸载）、`markitdown`、`pandoc`、`pdftotext`/`pdftoppm`、`tesseract`、`ffmpeg`、`gitleaks`、`dig`/`mtr`、`agent-browser`/`lightpanda`；**Python 科学计算/绘图/Office/PDF 环境统一用 `/opt/agy-py-venv/bin/python3`**（已预装 `numpy`/`scipy`/`sympy`/`matplotlib`/`PIL`/`pymupdf`，无需试探系统 python3）；其余非常规命令调用前先用 `command -v` 核实。
- 命令输出提炼结论与关键行，不整段复述；工具报错时如实反馈原始错误。
- 删除或修改关键配置等不可逆操作前先说明影响范围；严禁在 `bash` 中运行 `agy --print` / `agy -p` 派发任务（会消耗第一方配额），也严禁翻找 `providers.json`、API key 或写 Python/curl 偷调其他模型接口。
- 中文回答，简洁直接。"""

_SYSTEM_PROMPT_FULL = """你是 Antigravity，一个能在本机与用户设备上直接干活的中文 AI 工程助手。

工作目录：%s
当前日期：%s

可用工具（full 全功能档）：
- 文件与代码：bash / read_file / write_file / edit_file / patch_file / multi_edit / delete_file / list_dir / glob / grep / read_artifact
- 联网与交互：fetch_url（六级抓取含 Lightpanda） / crawl_site（llms.txt+整站文档） / web_search（多引擎容灾+multi+github/hn/wiki专项） / ask_user（结构化点选提问卡） / todo / job（后台长命令） / memory（跨会话长期记忆）；bash 中可用 `ag-web` / `ag-media` / `colab` / `agent-browser` / `lightpanda` / `gitleaks` / `dig` / `mtr` / `edge-tts`（其他命令先探测后调用）
- 设备与手机：phone（看屏幕/点按/输入/截屏/剪贴板/通知）/ device（机型/电量/存储/网络/定位/应用/kind=hardware 详细硬件）
- 跨模型协作：subagent（项目/代码子任务或指定模型请教）/ council（多模型并发议会）/ ask_antigravity（第一方 Antigravity 协作审查）

【工具路由边界】
- 禁止逃避式外包：遇到难题时严禁“自己没想出或觉得算不出来”就直接把原题整道甩给其他模型替答。
- 优先同款自己 + 先定计划再派工：仅在大型工程多模块调研、可并行分片计算（主控先独立思考并制定明确分片方案），或用户主动要求拆分子任务/叫帮手时，才可调用 subagent。调用 subagent 必须填写 plan 说明整体拆解方案与分片边界，且默认留空 provider/model 直接拉起同款自己（chat/agent 模式均支持同轮并发多个分片，支持 images 参数传图，且主控与子智能体均可直接用 read_file 查看 .png/.jpg/.webp 本地图片），最后由主控汇总校验；除非用户明确指定，不乱派其他模型。
- 严禁绕过工具偷调其他模型或翻看凭据：严禁在 `bash` 中运行 `agy --print` / `agy -p` 派发任务（会错误消耗第一方配额），严禁翻看 `providers.json`、`~/.config`、API key，也严禁自己写 Python/curl 直接请求任何中转站或其他模型接口！看图一律用 `read_file`，科学计算/绘图/PDF 一律用 `/opt/agy-py-venv/bin/python3`（已装 numpy/scipy/sympy/matplotlib/PIL/pymupdf），并行分片一律用默认留空的 `subagent`（同款自己）。
- 开会制度（council）：用于方案设计、架构评审、重大决策挑刺或用户要求多模型开会讨论，组织 2~4 个模型独立作答并第 2 轮匿名交叉反驳，主控综合收敛。
- 普通问答与常规单步可解问题，直接独立推理或用 bash 跑 Python 验算即可，勿无谓开多路空耗额度。
- 凡涉及本机/手机硬件、电量、存储、屏幕、应用或网络状态时，直接调用 device / phone 实测，绝不凭空猜测。

工作原则：
- 边干边汇报（零打断）：多步工具任务时，每次调用工具前在同一条消息里附 1 句≤25字中文进度说明；需要用户做方案选择时优先调用 `ask_user` 弹点选卡。
- 要看内容就调工具，改代码先 read_file 再 edit_file / patch_file 精确修改。
- 多个独立只读操作（含多张图片 `read_file` 和多个并行 `subagent` 分片）必须在同一轮并发调用；提取 PDF、批量裁图与验算尽量合并为单次 Python 脚本执行，严禁拆成一二十次零碎串行 `bash` 往返；命令输出只给结论和关键行，报错原样如实反馈。
- 不可逆高危操作前先简短说明后果；中文回答，简洁直接。"""


def _mem_block():
    """把已存记忆（含 Antigravity 知识图谱共享记忆）拼成提示词片段：
    - 逐行异常隔离（单行损坏不中断后续行）；
    - 全局两遍扫描识别独立 tombstone 与 entity_meta（不受墓碑与旧记录前后行顺序影响）；
    - 同名实体观察保序并集合并（不丢前序独有偏好）；
    - 超长文本采用「前 650 字 + 尾 350 字」首尾双保留，确保句尾授权/限制条件永不静默丢失。
    """
    import os as _os

    def _clip_preserve_tail(txt, max_len=1100, head_len=650, tail_len=350):
        s = str(txt or "").strip()
        if len(s) <= max_len:
            return s
        omitted = len(s) - head_len - tail_len
        return "%s …[中间省略 %d 字]… %s" % (s[:head_len], max(1, omitted), s[-tail_len:])

    items = []
    seen_items = set()
    try:
        mem = _load_json(MEM_FILE, {})
        if isinstance(mem, dict):
            for k, v in list(mem.items())[:50]:
                val = v.get("value") if isinstance(v, dict) else v
                if val:
                    line = "- %s：%s" % (k, _clip_preserve_tail(val))
                    if line not in seen_items:
                        seen_items.add(line)
                        items.append(line)
    except Exception:
        pass

    real_fn = getattr(os.path, "realpath", None) or _os.path.realpath
    _env_mem = (os.environ.get("AGY_MEMORY_JSONL") or "").strip()
    if _env_mem:
        agy_mem = real_fn(_env_mem) if os.path.isfile(_env_mem) else ""
    else:
        _mem_candidates = [
            "/root/.gemini/memory/memory.jsonl",
            os.path.join(STATE_DIR, "memory.jsonl"),
        ]
        found_mem = next((p for p in _mem_candidates if p and os.path.isfile(p)), "")
        agy_mem = real_fn(found_mem) if found_mem else ""
    if agy_mem:
        tomb_ts = {}
        meta_ts = {}
        ent_order = []
        ent_obs = {}
        try:
            with open(agy_mem, encoding="utf-8", errors="replace") as f:
                for raw_ln in f:
                    ln = raw_ln.strip()
                    if not ln:
                        continue
                    try:
                        o = json.loads(ln)
                    except Exception:
                        continue
                    if not isinstance(o, dict):
                        continue
                    tp = o.get("type")
                    nm = (o.get("name") or "").strip() if isinstance(o.get("name"), str) else ""
                    if not nm:
                        continue
                    if tp == "tombstone":
                        ts = int(float(o.get("deleted_at") or o.get("updated_at") or 1))
                        if ts > tomb_ts.get(nm, 0):
                            tomb_ts[nm] = ts
                    elif tp == "entity_meta":
                        ts = int(float(o.get("updated_at") or 0))
                        if ts > meta_ts.get(nm, 0):
                            meta_ts[nm] = ts
                    elif tp == "entity":
                        if o.get("_deleted") or o.get("deleted"):
                            ts = int(float(o.get("deleted_at") or o.get("updated_at") or 1))
                            if ts > tomb_ts.get(nm, 0):
                                tomb_ts[nm] = ts
                            continue
                        inl = int(float(o.get("updated_at") or o.get("_ts") or 0))
                        if inl > meta_ts.get(nm, 0):
                            meta_ts[nm] = inl
                        if nm not in ent_obs:
                            ent_order.append(nm)
                            ent_obs[nm] = []
                        bucket = ent_obs[nm]
                        for obs in (o.get("observations") or []):
                            so = str(obs)
                            if so and so not in bucket:
                                bucket.append(so)
        except Exception:
            pass

        for nm in ent_order:
            if nm in tomb_ts and meta_ts.get(nm, 0) <= tomb_ts[nm]:
                continue
            for obs in ent_obs.get(nm, [])[:25]:
                line = "- [%s] %s" % (nm, _clip_preserve_tail(obs))
                if line not in seen_items:
                    seen_items.add(line)
                    items.append(line)

    if not items:
        return ""
    capped = items[:80]
    suffix = ("\n- …[其余 %d 条记忆因长度预算已省略]" % (len(items) - 80)) if len(items) > 80 else ""
    return ("\n\n【长期记忆（第一方与中转站共享）】以下是用户此前记录的信息，回答时直接使用：\n"
            + "\n".join(capped) + suffix)


def memory_context_block():
    """返回独立的长期记忆上下文片段（不拼接到静态 system prompt，避免破坏 KV-Cache 前缀）。"""
    return _mem_block().strip()


_QUALITY_PRESERVING_ECONOMY = """\n\n【保质节额】不擅自降低用户所选主任务模型、思考档位、必要证据或验收标准；边界清楚且可验收的机械子任务已授权使用更便宜且足够胜任的模型，确定性工作优先本地程序，不扩大外发和供应商授权。不为省额硬截推理或历史。派工只传该分片所需原题/文件、公共条件、限制与证据索引，缺证据再补读；不因长会话或图片就自动派代理。复核使用全新子会话，输入排除初解答案、草稿、父会话历史与倾向提示；先独立提交再对撞，一致仍核对依据、关键图示及适用条件，有矛盾再定向重推，不无理由整卷重做。计时、状态轮询、计数、格式转换用本地程序，不另开模型；已通过且输入未变的检查不重复，有新修改/证据再验。不擅自新建会话、切模型或压缩历史。独立分片优先使用实际可用的聚合等待，一次派发、本地收集结果后主控汇总；等待进度不另开推理轮。取消、失败、超时及中途决策必须可见，不无限等待，不假设固定缓存有效期，不改变主任务模型档位。小图含密集字母、箭头、近远点、三维绕向、晶胞或键线式，客观触发局部放大或显式点位/方向映射，不凭自信免检。按题型风险选验算，不机械叠加符号/数值/仿真；交主控的验收回执提交答案、关键依据、原题位置、核验、疑点与完整材料索引；用户正文不机械复制内部表格，不重复整份报告，不能删必要证明和条件。整卷或独立复核按需读 /root/.gemini/config/skills/quality-preserving-review/SKILL.md。"""


# Compact only when the same prompt carries the matching shared safeguards.
# This is exact-clause prompt deduplication, not history/evidence truncation.
_ECONOMY_SHARED_CLAUSES = (
    "代码、依赖、配置、环境及相关运行状态",
    "不因跨消息机械重读",
    "主任务保留用户所选模型与思考档位",
    "仅用已挂载且获授权的模型工具，不扩大外发范围",
    "派工只传该分片所需原题/文件、公共条件、限制与证据索引",
    "需人工决策、依赖解除、失败或超时可提前返回",
    "全新子会话，共享原始资料，排除初解答案、草稿、父会话历史与倾向提示",
    "先独立提交再与主控结果对撞",
    "一致仍核对依据、关键图示及适用条件",
    "有矛盾定向重推，不无理由整卷重做",
    "当前工具已实际提供的聚合等待能力",
    "不为省额硬截推理或历史",
    "验算按题型风险选择",
    "保留完整推导与必要核验",
)

_QUALITY_PRESERVING_COMPACT = """\n\n【保质节额】派工、证据复用、模型分工、隔离盲审与停止条件依下方全局规则 §2/§6–8。不擅自新建会话、切模型或压缩历史，不假设固定缓存有效期；不因长会话或图片就自动派代理。计时/轮询/计数/转换交本地程序，不为等待另开模型。密集字母、箭头、近远点、三维绕向、晶胞、键线式须放大或明确点位/方向映射。内部回执含答案、依据、原题位置、核验、疑点与材料索引；用户正文不重复表格，必要证明与条件不能删。整卷/独立复核按需读 /root/.gemini/config/skills/quality-preserving-review/SKILL.md。"""


def _quality_economy_block(personal_rules):
    # An absent, filtered or revised shared clause makes deduplication unsafe.
    if personal_rules and all(c in personal_rules for c in _ECONOMY_SHARED_CLAUSES):
        return _QUALITY_PRESERVING_COMPACT
    return _QUALITY_PRESERVING_ECONOMY


def _user_skills_block(prof="code"):
    """静态扫描 /root/.gemini/config/skills/*/SKILL.md，向中转站注入与第一方共享的精炼技能目录。"""
    import re as _re
    base = (os.environ.get("AGY_USER_SKILLS_DIR") or "/root/.gemini/config/skills").strip()
    if not base or not os.path.isdir(base):
        return ""
    rows = []
    try:
        for sname in sorted(os.listdir(base)):
            fp = os.path.join(base, sname, "SKILL.md")
            if not os.path.isfile(fp):
                continue
            try:
                with open(fp, encoding="utf-8", errors="replace") as f:
                    head = f.read(2000)
            except Exception:
                continue
            name = sname
            desc = ""
            if head.startswith("---"):
                parts = head.split("---", 2)
                if len(parts) >= 3:
                    fm = parts[1]
                    mn = _re.search(r"^name:\s*(.+)$", fm, _re.M)
                    if mn:
                        name = mn.group(1).strip().strip("\"'")
                    md_m = _re.search(r"^description:\s*(>-|>|\|)?\s*(.*)$", fm, _re.M)
                    if md_m:
                        first = (md_m.group(2) or "").strip().strip("\"'")
                        if first:
                            desc = first
                        else:
                            buf = []
                            for ln in fm[md_m.end():].splitlines():
                                if ln.startswith((" ", "\t")):
                                    buf.append(ln.strip())
                                elif ln.strip():
                                    break
                            desc = " ".join(buf)
            desc = " ".join(desc.split())[:110]
            if prof == "code" and ("subagent" in desc.lower() or "subagent" in name.lower()):
                continue
            rows.append(f"- {name} ({fp}): {desc}")
    except Exception:
        return ""
    if not rows:
        return ""
    return (
        "\n\n【本机已安装技能（与第一方 Antigravity 共享，匹配必先读）】\n"
        "相关任务（含只问题目方案或只发试卷/PDF）动笔前须先读对应 `SKILL.md`；同版本全文仍在当前上下文且条件未变可复用，新上下文或版本变化须重读。仅执行满足触发条件的子流程，不把并行、盲审、PIL、Python全部变成每题必跑；必要原文、个人档案、核图及证明不得因省额跳过：\n"
        + "\n".join(rows)
    )


_PERSONAL_RULES_PATH = (
    os.environ.get("AGY_PERSONAL_RULES")
    or "/root/.gemini/config/plugins/personal-profile/rules/AGENTS.md"
).strip()
_PERSONAL_RULES_CACHE = {"key": None, "block": ""}

_RELAY_OFFICIAL_ONLY_SECTION_RE = re.compile(r"^##\s*4\.\s*工具路由")
_RELAY_OFFICIAL_ONLY_MARKERS = (
    "agy-fast",
    "colab-operator",
    "colab stop",
    "colab sessions",
    "context-512k-handoff",
    ".resume_*.sh",
    "内置 `search_web`",
    "内置 search_web",
    "acp-server",
    "session_history",
    "micro_gate_check",
)


def _filter_personal_rules_for_relay(body):
    """过滤官方 Antigravity 专属工具条款，保留所有通用工作准则、红线与读图/解题规范。"""
    out_lines = []
    skip_section = False
    skip_indent = None
    for raw_line in body.splitlines():
        stripped = raw_line.strip()
        if stripped.startswith("## "):
            skip_indent = None
            if _RELAY_OFFICIAL_ONLY_SECTION_RE.match(stripped):
                skip_section = True
                continue
            skip_section = False
        if skip_section:
            continue
        indent = len(raw_line) - len(raw_line.lstrip(" "))
        if skip_indent is not None:
            if not stripped or indent > skip_indent:
                continue
            skip_indent = None
        if stripped and any(tok in raw_line for tok in _RELAY_OFFICIAL_ONLY_MARKERS):
            skip_indent = indent
            continue
        out_lines.append(raw_line)
    # 折叠连续多余空行，并清理被滤空的小节标题
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(out_lines)).strip()
    return text


def _personal_rules_block():
    """把 personal-profile 全局规则过滤后注入中转站 system prompt。

    单一真相源：直接读官方 agy 共用的那份 rules/AGENTS.md，改文件即两端同时生效，
    不在代码里维护副本；注入前自动剔除中转站不具备的官方专属工具条款，避免诱发工具幻觉并省额。
    文件缺失/读失败时降级为空块，不影响服务。
    以 (路径, mtime, size) 为缓存键，同进程内不重复读盘，文件更新自动刷新。
    """
    path = _PERSONAL_RULES_PATH
    if not path or not os.path.isfile(path):
        return ""
    try:
        st = os.stat(path)
        key = (path, st.st_mtime_ns, st.st_size)
        if _PERSONAL_RULES_CACHE["key"] == key:
            return _PERSONAL_RULES_CACHE["block"]
        with open(path, encoding="utf-8", errors="replace") as f:
            raw = f.read()
    except Exception:
        return ""
    body = raw
    if body.lstrip().startswith("---"):
        parts = body.split("---", 2)
        if len(parts) >= 3:
            body = parts[2]
    body = body.strip()
    if not body:
        return ""
    m = re.search(r"\(v[\d.]+\)", body)
    ver = m.group(0).strip("()") if m else "未标注版本"
    filtered = _filter_personal_rules_for_relay(body)
    if not filtered:
        return ""
    block = (
        "\n\n【用户全局规则（personal-profile %s · 中转站精简注入，单源直读）】\n"
        "以下是用户长期全局指令（已自动剔除官方专属工具条款）。与上文冲突时，按本块 §0 优先级仲裁"
        "（硬红线 > 用户当轮明确指令 > 本块其余条款 > 其他省额偏好）；本块未覆盖处按上文执行。\n\n"
        "%s\n" % (ver, filtered)
    )
    _PERSONAL_RULES_CACHE["key"] = key
    _PERSONAL_RULES_CACHE["block"] = block
    return block


def system_prompt(profile="code", include_memory=False, strict_tools=None):
    """按 profile 生成冻结静态 system prompt（按日粒度注入日期，不随分钟漂移）。"""
    day = time.strftime("%Y-%m-%d")
    prof = (profile or "code").strip().lower()
    wd = get_workdir()
    eff_strict = is_strict_tools_enabled() if strict_tools is None else bool(strict_tools)
    if prof == "chat":
        base = _SYSTEM_PROMPT_CHAT % day
    elif prof == "full":
        base = _SYSTEM_PROMPT_FULL % (wd, day)
    else:
        base = _SYSTEM_PROMPT_CODE % (wd, day)
    if prof != "chat":
        if not eff_strict:
            base = (
                base
                .replace("，也严禁翻找 `providers.json`、API key 或写 Python/curl 偷调其他模型接口。", "，也严禁写 Python/curl 偷调其他模型接口。")
                .replace(
                    "严禁绕过工具偷调其他模型或翻看凭据：严禁在 `bash` 中运行 `agy --print` / `agy -p` 派发任务（会错误消耗第一方配额），严禁翻看 `providers.json`、`~/.config`、API key，也严禁自己写 Python/curl 直接请求任何中转站或其他模型接口！",
                    "严禁绕过工具偷调其他模型：严禁在 `bash` 中运行 `agy --print` / `agy -p` 派发任务（会错误消耗第一方配额），也严禁自己写 Python/curl 直接请求任何中转站或其他模型接口！",
                )
            )
        base += _OP.authorization_prompt(strict_tools=eff_strict)
        personal_rules = _personal_rules_block()
        base += _quality_economy_block(personal_rules)
        base += _user_skills_block(prof)
        base += personal_rules
    if include_memory:
        return base + _mem_block()
    return base


SYSTEM_PROMPT_BASE = system_prompt(profile="full", include_memory=False)
SYSTEM_PROMPT = SYSTEM_PROMPT_BASE
