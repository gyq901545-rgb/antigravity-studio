"""Official ACP client (AcpClient), OAuth LoginFlow, 404 retry, and runtime settings.

Zero import-time side effects:
- Never spawns ``agy acp`` or threads on import.
- ``AcpClient(auto_start=False)`` defers subprocess launch until explicit ``start()`` (or first RPC).
- Never imports ``server``.
"""
try:
    import fcntl
except ImportError:
    fcntl = None
import glob
import hashlib
import json
import os
from pathlib import Path
try:
    import pty
except ImportError:
    pty = None
import queue
import re
import select
import shutil
import struct
import subprocess
try:
    import termios
except ImportError:
    termios = None
import threading
import time
import urllib.request
from urllib.parse import parse_qs, urlparse
import uuid

import compress as compress_mod
import operation_permissions as operation_permissions_mod
from services import acp_slots, transcript_repo, workbench_service
from session_titles import safe_session_title
from state_paths import resolve_state_dir as _resolve_state_dir

STATE = _resolve_state_dir()
AGY = os.environ.get("AGY_BIN") or shutil.which("agy") or "/root/.local/bin/agy"
WORKDIR = os.environ.get("AGY_WORKDIR") or "/root"
_BOOT_ID = "%d-%s" % (os.getpid(), uuid.uuid4().hex[:8])

RUNTIME_DEFAULT = {"sandbox": False, "addDirs": [], "effort": ""}
RUNTIME_FILE = os.path.join(STATE, "runtime.json")

_ACP_OBSERVATION_LOCK = threading.RLock()
_ACP_OBSERVATION_PREVIOUS = {}

_EMAIL_LOG_RE = acp_slots._EMAIL_LOG_RE
_ANSI_CLEAN_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07|\r")
# Google 授权码有效期约 10 分钟；留 1 分钟余量，超时后强制换新链接
_LOGIN_URL_TTL = 540.0
_OAUTH_URL_RE = re.compile(r"https://accounts\.google\.com/[^\s\"'<>)\]]+")
_FALLBACK_AUTH_URL_RE = re.compile(
    r"https://[^\s\"'<>)\]]*(?:oauth|accounts\.google|login)[^\s\"'<>)\]]*"
)
_VALIDATION_URL_RE = re.compile(
    r'"validation_url"\s*:\s*"(https://accounts\.google\.com/[^"]+)"'
)

def _env_timeout_sec(name, default):
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


# Long-running turn timeout policy (supports multi-hour unattended /goal + subagent runs):
# - ACP_PROMPT_IDLE_TIMEOUT: idle timeout when neither session updates nor subagents are active (<=0 disables).
# - ACP_PROMPT_MAX_TOTAL_TIMEOUT: hard turn wall-clock cap (default 8h; <=0 disables).
ACP_PROMPT_IDLE_TIMEOUT = _env_timeout_sec("AGY_PROMPT_IDLE_TIMEOUT", 3600.0)
ACP_PROMPT_MAX_TOTAL_TIMEOUT = _env_timeout_sec("AGY_PROMPT_MAX_TOTAL_TIMEOUT", 28800.0)


# Shared references wired by bootstrap.py (or server facade); None until bound.
EVENTS = None
ACP = None
_TRANS_LOCK = transcript_repo._TRANS_LOCK


def get_active_agy_slot():
    return acp_slots.get_active_agy_slot()


def get_active_agy_data_dir():
    return acp_slots.get_active_agy_data_dir()


def get_agy_slots_public():
    return acp_slots.get_agy_slots_public()


def _ensure_slot_dir(slot):
    return acp_slots._ensure_slot_dir(slot)


def _slot_has_token(app_data_dir):
    return acp_slots._slot_has_token(app_data_dir)


def _slot_last_email(app_data_dir):
    return acp_slots._slot_last_email(app_data_dir)


def _agy_subprocess_env(*args, **kwargs):
    return acp_slots._agy_subprocess_env(*args, **kwargs)


def _sanitize_add_dirs(raw_dirs):
    return workbench_service._sanitize_add_dirs(raw_dirs)


def _file_stat_sig(fp):
    return transcript_repo._file_stat_sig(fp)


def _meta():
    return transcript_repo._meta()


def _save_meta(d):
    return transcript_repo._save_meta(d)


def _scan_local_transcript_index(meta_map=None):
    return transcript_repo._scan_local_transcript_index(meta_map)


def load_runtime():
    try:
        with open(RUNTIME_FILE, encoding="utf-8") as f:
            d = json.load(f)
        out = dict(RUNTIME_DEFAULT)
        if isinstance(d, dict):
            out.update({k: v for k, v in d.items() if k in RUNTIME_DEFAULT})
        return out
    except Exception:
        return dict(RUNTIME_DEFAULT)


def save_runtime(d):
    os.makedirs(STATE, exist_ok=True)
    tmp = RUNTIME_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(tmp, RUNTIME_FILE)


def _cache_prefix_fingerprints():
    """Hash rule/skill files only; never persist their contents."""
    roots = [Path(WORKDIR) / "AGENTS.md", Path("/root/.gemini/config/AGENTS.md"),
             Path("/root/.gemini/AGENTS.md")]
    skills = []
    skill_root = Path("/root/.gemini/config/skills")
    if skill_root.is_dir():
        try:
            skills = sorted(skill_root.glob("*/SKILL.md"))
        except OSError:
            skills = []

    def digest(paths, *, frontmatter_only=False):
        rows = []
        for path in paths:
            try:
                raw = path.read_bytes()
                if len(raw) <= 2_000_000:
                    if frontmatter_only:
                        text = raw.decode("utf-8", "replace")
                        lines = text.splitlines()
                        if not lines or lines[0].strip() != "---":
                            continue
                        end = next((i for i, line in enumerate(lines[1:], 1) if line.strip() in ("---", "...")), None)
                        if end is None:
                            continue
                        raw = "\n".join(lines[:end + 1]).encode("utf-8")
                    rows.append((str(path), hashlib.sha256(raw).hexdigest()))
            except OSError:
                continue
        if not rows:
            return None
        return hashlib.sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()

    return digest(roots), digest(skills, frontmatter_only=True)


def _is_transient_acp_404(err):
    s = str(err or "")
    return ("Requested entity was not found" in s
            or "NOT_FOUND (code 404)" in s)


def _acp_prompt_with_404_retry(acp_client, acp_sid, blocks, on_update, has_text_fn,
                               usage_context=None):
    try:
        return acp_client.request(
            "session/prompt",
            {"sessionId": acp_sid, "prompt": blocks},
            timeout=ACP_PROMPT_IDLE_TIMEOUT,
            max_total_timeout=ACP_PROMPT_MAX_TOTAL_TIMEOUT,
            on_update=on_update, usage_context=usage_context,
        )
    except Exception as _acp_e:
        if _is_transient_acp_404(_acp_e) and not has_text_fn():
            time.sleep(1.0)
            _resume_blocks = [{"type": "text", "text": (
                "刚才上游偶发返回 404 中断，请直接基于上一拍已有的上下文和工具结果"
                "继续完成回复，不要重复执行已经完成的工具调用。"
            )}]
            _retry_context = dict(usage_context or {})
            if _retry_context:
                _retry_context["role"] = "recovery"
            return acp_client.request(
                "session/prompt",
                {"sessionId": acp_sid, "prompt": _resume_blocks},
                timeout=ACP_PROMPT_IDLE_TIMEOUT,
                max_total_timeout=ACP_PROMPT_MAX_TOTAL_TIMEOUT,
                on_update=on_update, usage_context=_retry_context or None,
            )
        raise


class AcpClient:
    """常驻 agy acp 进程，负责 JSON-RPC 收发。"""

    def __init__(self, *, auto_start=False, events=None):
        self.proc = None
        self.lock = threading.Lock()
        self.pending = {}
        self.subs = {}
        self.route_lock = threading.RLock()
        self.prompt_routes = {}  # sid -> request id; updates share the RPC FIFO
        self.agent_capabilities = {}
        self.loaded_sessions = set()
        self.internal_sessions = set()
        self.confirmed_session_models = {}
        self.session_load_lock = threading.RLock()
        self.active_prompts = set()
        self.active_lock = threading.Lock()
        self.models = []
        self._models_lock = threading.Lock()
        self._models_warming = False
        self.modes = []
        self.config_options = []
        self.tier = {}
        self.auth_methods = []
        self.last_auth_url = ""
        self.logged_out = False
        self.boot_sid = None
        self.commands = []
        self.ready = False
        self.last_error = ""
        self._acp_sessions_cache = None
        self._acp_sessions_ts = 0.0
        self._acp_sessions_lock = threading.Lock()
        self._acp_sessions_refreshing = False
        self._local_acp_index_cache = (None, [])
        self._events = events
        if auto_start:
            self._start()

    def start(self):
        if not self.proc or self.proc.poll() is not None:
            self._start()
        return self.ready

    def close(self):
        """Gracefully terminate the resident ACP subprocess (idempotent)."""
        proc = self.proc
        self.proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except Exception:
                    proc.kill()
            except Exception:
                pass
        with self.route_lock:
            self.ready = False
            self.loaded_sessions.clear()
            self.prompt_routes.clear()
            waiting = list(self.pending.values())
            self.pending.clear()
        for q in waiting:
            try:
                q.put({"error": {"message": "ACP 客户端已关闭"}})
            except Exception:
                pass
        with self.active_lock:
            self.active_prompts.clear()

    def _start(self):
        self.confirmed_session_models = {}
        self.loaded_sessions.clear()
        self.agent_capabilities = {}
        with self.route_lock:
            self.prompt_routes.clear()
        with self.active_lock:
            self.active_prompts.clear()
        self.logged_out = False
        rt = load_runtime()
        # 生产 VPS 隔离模式：显式设 AGY_SKIP_PERMISSIONS=0 或启用 TOOL_BROKER_REQUIRED=1（且未显式覆写 AGY_SKIP_PERMISSIONS=1）时，
        # 禁止传递 --dangerously-skip-permissions；AGY_FORCE_SANDBOX=1 可强制开启 --sandbox。
        _skip_env = (os.environ.get("AGY_SKIP_PERMISSIONS") or "").strip().lower()
        _broker_req = (os.environ.get("TOOL_BROKER_REQUIRED") or "").strip().lower() in ("1", "true", "yes")
        if _skip_env in ("0", "false", "no"):
            _allow_skip_perms = False
        elif _skip_env in ("1", "true", "yes"):
            _allow_skip_perms = True
        else:
            _allow_skip_perms = not _broker_req
        slot = get_active_agy_slot()
        _ensure_slot_dir(slot)
        argv = [AGY, "acp"]
        if (slot.get("appDataDir") or "antigravity-cli") != "antigravity-cli":
            argv += ["--app-data-dir", slot["appDataDir"]]
        if _allow_skip_perms:
            argv.append("--dangerously-skip-permissions")
        _force_sb = (os.environ.get("AGY_FORCE_SANDBOX") or "").strip().lower() in ("1", "true", "yes")
        if rt.get("sandbox") or _force_sb:
            argv.append("--sandbox")
        # Opus P1-D + 疑点修复：生产隔离模式下禁止 addDirs 越出工作区，并严格白名单校验 effort
        for d in _sanitize_add_dirs(rt.get("addDirs") or []):
            argv += ["--add-dir", d]
        # V17-1 修复：agy 1.5.16 的 `agy acp` 不支持 `--effort` CLI 参数，不再拼入以免启动即崩；
        # runtime.effort 仍保留存储供前端与中转/agy -p 通道读取。
        # This ACP channel uses the user's saved official Google login.
        # Keep unrelated inherited Gemini proxy settings out of its process,
        # and route Google API calls through the active slot's regional proxy (fail-closed on country lock).
        acp_env = _agy_subprocess_env()
        try:
            self.proc = subprocess.Popen(
                argv,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, bufsize=1, cwd=WORKDIR, env=acp_env,
                start_new_session=(os.name != "nt"))
        except Exception as e:
            self.last_error = "启动 agy acp 失败: %s" % str(e)[:150]
            return
        proc = self.proc
        threading.Thread(target=self._reader, args=(proc,), daemon=True).start()
        threading.Thread(target=self._err_reader, args=(proc,), daemon=True).start()
        try:
            init_res = self.request("initialize", {
                "protocolVersion": 1,
                "clientCapabilities": {"fs": {"readTextFile": True,
                                              "writeTextFile": True},
                                       "terminal": True}}, timeout=40) or {}
            self.auth_methods = init_res.get("authMethods") or []
            self.agent_capabilities = init_res.get("agentCapabilities") or {}
            self.ready = True
        except Exception as e:
            self.last_error = str(e)[:150]

    def _err_reader(self, proc=None):
        proc = proc or self.proc
        try:
            for line in proc.stderr:
                if self.proc is not proc:
                    return
                line = line.strip()
                if line:
                    self.last_error = line[:200]
                    m = re.search(r"https://accounts\.google\.com/\S+", line)
                    if m:
                        self.last_auth_url = m.group(0).rstrip(").,;\"'")
        except Exception:
            pass

    def _reader(self, proc=None):
        proc = proc or self.proc
        try:
            for line in proc.stdout:
                if self.proc is not proc:
                    return
                line = line.strip()
                if not line:
                    continue
                try:
                    d = json.loads(line)
                except Exception:
                    continue
                if "id" in d and ("result" in d or "error" in d):
                    with self.route_lock:
                        rid = d["id"]
                        q = self.pending.pop(rid, None)
                        # Close this prompt's route at the RPC response, not
                        # after a sleep in the HTTP handler. Queue order keeps
                        # every preceding update and excludes all later ones.
                        for sid, prompt_id in list(self.prompt_routes.items()):
                            if prompt_id == rid:
                                self.prompt_routes.pop(sid, None)
                        if q is not None:
                            q.put(d)
                elif d.get("method") == "session/update":
                    sid = (d.get("params") or {}).get("sessionId")
                    with self.route_lock:
                        rid = self.prompt_routes.get(sid)
                        prompt_q = self.pending.get(rid) if rid else None
                        if prompt_q is not None:
                            prompt_q.put(d)
                        for q in tuple(self.subs.get(sid, ())):
                            q.put(d)
                elif "id" in d and d.get("method"):
                    self._answer(d)
        except Exception:
            pass
        finally:
            # An old reader must never drain requests from a replacement ACP.
            with self.route_lock:
                if self.proc is proc:
                    self.ready = False
                    self.loaded_sessions.clear()
                    self.prompt_routes.clear()
                    waiting = list(self.pending.values())
                    self.pending.clear()
                else:
                    waiting = []
            for q in waiting:
                q.put({"error": {"message": "ACP 进程已断开或重启"}})

    def _answer(self, d):
        mid, method = d["id"], d["method"]
        res = {"jsonrpc": "2.0", "id": mid, "result": {}}
        try:
            if method == "fs/read_text_file":
                with open((d.get("params") or {}).get("path"),
                          encoding="utf-8", errors="replace") as f:
                    res["result"] = {"content": f.read()}
            elif method == "fs/write_text_file":
                p = d.get("params") or {}
                dp = p.get("path") or ""
                os.makedirs(os.path.dirname(dp) or "/tmp", exist_ok=True)
                with open(dp, "w", encoding="utf-8") as f:
                    f.write(p.get("content") or "")
            elif method == "session/request_permission":
                opts = (d.get("params") or {}).get("options") or []
                res["result"] = {"outcome": operation_permissions_mod.acp_permission_outcome(opts)}
        except Exception as e:
            res = {"jsonrpc": "2.0", "id": mid,
                   "error": {"code": -32000, "message": str(e)[:150]}}
        with self.lock:
            try:
                self.proc.stdin.write(json.dumps(res) + "\n")
                self.proc.stdin.flush()
            except Exception:
                pass

    def request(self, method, params, timeout=120, on_update=None, max_total_timeout=None,
                usage_context=None, keepalive_fn=None):
        if not self.proc or self.proc.poll() is not None:
            self._start()
        # Restore persisted context without replaying old UI messages. Register
        # the prompt stream only AFTER restoration and configuration complete.
        if (method in {"session/prompt", "session/set_model", "session/set_mode",
                       "session/set_config_option"} and params.get("sessionId")):
            self.ensure_session(params["sessionId"])
        rid = str(uuid.uuid4())
        sid = params.get("sessionId") if method == "session/prompt" else None
        usage_ctx = dict(usage_context) if isinstance(usage_context, dict) else None
        observation = None
        if sid and usage_ctx:
            try:
                agents_hash, skills_hash = _cache_prefix_fingerprints()
                slot_id = (get_active_agy_slot() or {}).get("id")
                model_id = (getattr(self, "confirmed_session_models", {}) or {}).get(sid)
                pid = getattr(getattr(self, "proc", None), "pid", None)
                previous = _ACP_OBSERVATION_PREVIOUS.get(sid)
                now_wall = time.time()
                if previous is None:
                    try:
                        from usage_ledger import get_ledger
                        previous = get_ledger(STATE).latest_native_observation(sid)
                    except Exception:
                        previous = None
                prefix_changed = None
                model_or_slot_changed = None
                idle = None
                restarted = None
                if previous:
                    idle = max(0.0, now_wall - float(previous.get("at", previous.get("observed_at", now_wall))))
                    restarted = previous.get("boot") != _BOOT_ID or previous.get("pid", previous.get("acp_pid")) != pid
                    model_or_slot_changed = (previous.get("model") != model_id or previous.get("slot") != slot_id)
                    prefix_changed = (previous.get("agents", previous.get("agents_hash")) != agents_hash or
                                      previous.get("skills", previous.get("skills_hash")) != skills_hash)
                prefix_hash = hashlib.sha256((str(agents_hash or "") + ":" + str(skills_hash or "")).encode()).hexdigest() if agents_hash or skills_hash else None
                observation = {"session_id": usage_ctx.get("web_sid"), "native_sid": sid,
                    "role": usage_ctx.get("role"), "slot": slot_id, "model": model_id,
                    "acp_pid": pid, "acp_boot_id": _BOOT_ID, "idle_seconds": idle,
                    "acp_restarted": restarted, "model_or_slot_changed": model_or_slot_changed,
                    "prefix_hash": prefix_hash, "agents_hash": agents_hash, "skills_hash": skills_hash,
                    "prefix_changed": prefix_changed}
                usage_ctx["observation"] = observation
                usage_ctx["observation_at"] = now_wall
            except Exception as exc:
                print("[usage-ledger] observation metadata unavailable: %s" % type(exc).__name__, flush=True)
        usage_recorded = False
        q = queue.Queue()
        with self.route_lock:
            if sid and sid in self.prompt_routes:
                raise RuntimeError("该会话正在回复，请先等待完成或停止")
            if sid and usage_ctx:
                try:
                    from usage_ledger import get_ledger
                    slot_id = (get_active_agy_slot() or {}).get("id")
                    if slot_id:
                        get_ledger(STATE).begin_request(
                            rid, sid, slot_id,
                            role=usage_ctx.get("role"), web_sid=usage_ctx.get("web_sid"),
                            task_id=usage_ctx.get("task_id"),
                            parent_request_id=usage_ctx.get("parent_request_id"),
                            parent_task_id=usage_ctx.get("parent_task_id"),
                            parent_native_sid=usage_ctx.get("parent_native_sid"),
                        )
                        usage_recorded = True
                except Exception as exc:
                    print("[usage-ledger] request start unavailable: %s" % type(exc).__name__, flush=True)
            self.pending[rid] = q
            if sid:
                self.prompt_routes[sid] = rid
        request_status = "failed"
        now = time.monotonic()
        if max_total_timeout is not None:
            hard_deadline = (now + max_total_timeout) if max_total_timeout > 0 else None
            idle_timeout = timeout if (timeout is not None and timeout > 0) else None
            idle_deadline = (now + idle_timeout) if idle_timeout is not None else None
            if hard_deadline is not None and idle_deadline is not None:
                idle_deadline = min(hard_deadline, idle_deadline)
        else:
            hard_deadline = (now + timeout) if (timeout is not None and timeout > 0) else None
            idle_timeout = None
            idle_deadline = hard_deadline
        ka_fn = keepalive_fn if keepalive_fn is not None else getattr(on_update, "_is_alive", None)

        def _next_deadline():
            cands = [d for d in (hard_deadline, idle_deadline) if d is not None]
            return min(cands) if cands else None

        try:
            with self.lock:
                self.proc.stdin.write(json.dumps(
                    {"jsonrpc": "2.0", "id": rid, "method": method,
                     "params": params}) + "\n")
                self.proc.stdin.flush()
            while True:
                now = time.monotonic()
                deadline = _next_deadline()
                remaining = None if deadline is None else (deadline - now)
                if remaining is not None and remaining <= 0:
                    raise TimeoutError("%s 超时" % method)
                idle_cb = getattr(on_update, "_on_idle", None)
                need_poll = (idle_cb is not None) or (ka_fn is not None) or (remaining is None)
                if need_poll:
                    poll_cap = 15.0
                    if ka_fn is not None and idle_timeout is not None and idle_timeout < poll_cap:
                        poll_cap = max(0.01, idle_timeout / 3.0)
                    wait_sec = poll_cap if remaining is None else min(remaining, poll_cap)
                else:
                    wait_sec = remaining
                try:
                    d = q.get(timeout=wait_sec)
                except queue.Empty:
                    proc = self.proc
                    if proc is not None and hasattr(proc, "poll") and proc.poll() is not None:
                        raise RuntimeError("ACP 进程已退出") from None
                    if idle_cb is not None:
                        try:
                            idle_cb()
                        except Exception:
                            pass
                    if ka_fn is not None:
                        try:
                            if ka_fn() and idle_timeout is not None:
                                refreshed = time.monotonic() + idle_timeout
                                idle_deadline = min(hard_deadline, refreshed) if hard_deadline is not None else refreshed
                        except Exception:
                            pass
                    next_dl = _next_deadline()
                    if next_dl is None or (next_dl - time.monotonic()) > 0:
                        continue
                    raise TimeoutError("%s 超时" % method) from None
                if d.get("method") == "session/update":
                    if idle_timeout is not None:
                        refreshed = time.monotonic() + idle_timeout
                        idle_deadline = min(hard_deadline, refreshed) if hard_deadline is not None else refreshed
                    if on_update is not None:
                        on_update(d)
                    continue
                if "error" in d:
                    raise RuntimeError((d["error"] or {}).get("message") or "ACP 错误")
                request_status = "completed"
                result = d.get("result")
                if sid and usage_ctx and observation:
                    try:
                        usage = result.get("usage") if isinstance(result, dict) else None
                        usage = usage if isinstance(usage, dict) else {}
                        input_value = usage.get("inputTokens")
                        cache_value = usage.get("cachedReadTokens")
                        output_value = usage.get("outputTokens")
                        def _obs_count(value):
                            return value if type(value) is int and value >= 0 else None
                        from usage_ledger import get_ledger
                        get_ledger(STATE).record_observation(
                            rid, **observation,
                            input_uncached=_obs_count(input_value), cache_read=_obs_count(cache_value),
                            output=_obs_count(output_value))
                        _ACP_OBSERVATION_PREVIOUS[sid] = {
                            "at": time.time(), "boot": _BOOT_ID, "pid": observation.get("acp_pid"),
                            "model": observation.get("model"), "slot": observation.get("slot"),
                            "agents": observation.get("agents_hash"), "skills": observation.get("skills_hash")}
                    except Exception as exc:
                        print("[usage-ledger] observation write unavailable: %s" % type(exc).__name__, flush=True)
                return result
        finally:
            with self.route_lock:
                self.pending.pop(rid, None)
                if sid and self.prompt_routes.get(sid) == rid:
                    self.prompt_routes.pop(sid, None)
            if usage_recorded:
                try:
                    from usage_ledger import get_ledger
                    get_ledger(STATE).end_request(rid, status=request_status)
                except Exception as exc:
                    print("[usage-ledger] request end unavailable: %s" % type(exc).__name__, flush=True)

    def subscribe(self, sid):
        q = queue.Queue()
        with self.route_lock:
            self.subs.setdefault(sid, []).append(q)
        return q

    def unsubscribe(self, sid, q):
        with self.route_lock:
            lst = self.subs.get(sid) or []
            if q in lst:
                lst.remove(q)
            if not lst:
                self.subs.pop(sid, None)

    def new_session(self, cwd=None, model=None):
        r = self.request("session/new", {"cwd": cwd or WORKDIR,
                                         "mcpServers": []})
        sid = r.get("sessionId")
        if sid:
            self.loaded_sessions.add(sid)
            self._acp_sessions_ts = 0.0
        avail = ((r.get("models") or {}).get("availableModels")) or []
        if avail:
            self.models = [{"id": x.get("modelId"),
                            "name": x.get("name") or x.get("modelId")}
                           for x in avail]
        if r.get("modes"):
            self.modes = r["modes"]
        if r.get("configOptions"):
            self.config_options = r["configOptions"]
        tier = ((r.get("_meta") or {}).get("antigravity") or {}).get("tier")
        if tier:
            self.tier = tier
        current_model = (r.get("models") or {}).get("currentModelId")
        if sid and current_model:
            self.confirmed_session_models[sid] = current_model
        if model:
            if not sid:
                raise RuntimeError("官方未创建会话，无法确认所选模型")
            self.set_model(sid, model, force=True)
        return sid

    def restart(self):
        """重启 ACP 进程，让 --sandbox / --add-dir / --effort 生效"""
        try:
            if self.proc and self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=6)
                except Exception:
                    self.proc.kill()
        except Exception:
            pass
        self.ready = False
        self.models = []
        self.modes = []
        self.config_options = []
        self.tier = {}
        self.last_error = ""
        with self._acp_sessions_lock:
            self._acp_sessions_cache = None
            self._acp_sessions_ts = 0.0
        self._start()
        return self.ready

    def cancel_session(self, sid):
        """向官方 ACP 发送 session/cancel 通知，真正中止后端正在生成的对话。"""
        if not sid or not self.proc or self.proc.poll() is not None:
            return False
        try:
            with self.lock:
                self.proc.stdin.write(json.dumps({
                    "jsonrpc": "2.0",
                    "method": "session/cancel",
                    "params": {"sessionId": sid},
                }) + "\n")
                self.proc.stdin.flush()
            return True
        except Exception:
            return False

    def set_config(self, sid, config_id, value):
        r = self.request("session/set_config_option",
                         {"sessionId": sid, "configId": config_id,
                          "value": value}, timeout=30) or {}
        if r.get("configOptions"):
            self.config_options = r["configOptions"]
        return r

    def set_mode(self, sid, mode_id):
        r = self.request("session/set_mode",
                         {"sessionId": sid, "modeId": mode_id}, timeout=30) or {}
        if r.get("configOptions"):
            self.config_options = r["configOptions"]
        # set_mode 可能不回配置，本地同步一份
        for c in self.config_options:
            if c.get("id") == "mode":
                c["currentValue"] = mode_id
        if self.modes:
            self.modes["currentModeId"] = mode_id
        return r

    def current_config(self):
        """返回当前 configOptions 的简洁视图"""
        out = []
        for c in self.config_options:
            out.append({"id": c.get("id"), "name": c.get("name"),
                        "current": c.get("currentValue"),
                        "options": [{"value": o.get("value"),
                                     "name": o.get("name"),
                                     "desc": o.get("description") or ""}
                                    for o in (c.get("options") or [])]})
        return out

    def ensure_models(self):
        """模型列表只在 session/new 返回里有，首次访问或冷启动时线程安全补拉。"""
        if self.models or self.logged_out:
            return self.models
        with self._models_lock:
            if self.models or self.logged_out:
                return self.models
            if not self.proc or self.proc.poll() is not None:
                self._start()
            if not self.ready or self.logged_out:
                return self.models
            for attempt in range(2):
                try:
                    sid = self.new_session()
                    self.boot_sid = sid
                    if self.models:
                        ev_bus = getattr(self, "_events", None) or globals().get("EVENTS")
                        if ev_bus is not None:
                            try:
                                ev_bus.publish({"modelsReady": list(self.models), "bootId": _BOOT_ID})
                            except Exception:
                                pass
                        break
                except Exception as e:
                    self.last_error = str(e)[:200]
                    if attempt == 0:
                        time.sleep(0.5)
        return self.models

    def ensure_models_async(self):
        """非阻塞后台预热官方模型列表，避免 DSHA/服务重启后首请求返回空列表。"""
        if self.models or self.logged_out or self._models_warming:
            return
        self._models_warming = True

        def _warm():
            try:
                self.ensure_models()
            finally:
                self._models_warming = False

        threading.Thread(target=_warm, daemon=True).start()

    def _read_local_acp_index(self):
        fp = os.path.join(get_active_agy_data_dir(), 'cache', 'conversation_metadata.json')
        sig = _file_stat_sig(fp)
        with self._acp_sessions_lock:
            if sig is not None and self._local_acp_index_cache[0] == sig:
                return [dict(x) for x in self._local_acp_index_cache[1]]
        out = []
        try:
            with open(fp, encoding='utf-8') as f:
                cached = json.load(f).get('conversations') or {}
            for sid, record in cached.items():
                summary = record.get('summary') or {}
                if record.get('is_internal') or summary.get('Internal'):
                    continue
                if not summary.get('Title') and not summary.get('NumSteps'):
                    continue
                out.append({
                    'sessionId': sid,
                    'title': summary.get('Title') or summary.get('Preview') or '会话',
                    'updatedAt': record.get('last_modified_time') or summary.get('UpdatedAt') or '',
                    'cwd': WORKDIR,
                })
        except Exception:
            pass
        with self._acp_sessions_lock:
            self._local_acp_index_cache = (sig, [dict(x) for x in out])
        return out

    def _refresh_acp_sessions_bg(self):
        with self._acp_sessions_lock:
            if self._acp_sessions_refreshing or not self.ready:
                return
            self._acp_sessions_refreshing = True

        def _worker():
            try:
                raw = (self.request("session/list", {}, timeout=15)
                       .get("sessions") or [])
                with self._acp_sessions_lock:
                    if raw or self._acp_sessions_cache is None:
                        self._acp_sessions_cache = [dict(x) for x in raw]
                    self._acp_sessions_ts = time.time()
            except Exception as e:
                self.last_error = str(e)[:200]
            finally:
                with self._acp_sessions_lock:
                    self._acp_sessions_refreshing = False

        threading.Thread(target=_worker, daemon=True).start()

    def list_sessions(self, force_refresh=False):
        now = time.time()
        raw = None
        need_bg = False
        with self._acp_sessions_lock:
            cached = self._acp_sessions_cache
            age = now - self._acp_sessions_ts
        if not force_refresh and cached is not None:
            raw = [dict(x) for x in cached]
            if age >= 30.0:
                need_bg = True
        else:
            local_raw = self._read_local_acp_index()
            if not force_refresh and local_raw:
                raw = local_raw
                need_bg = True
            elif self.ready:
                try:
                    fetched = (self.request("session/list", {}, timeout=15)
                               .get("sessions") or [])
                    raw = [dict(x) for x in fetched]
                    with self._acp_sessions_lock:
                        self._acp_sessions_cache = [dict(x) for x in fetched]
                        self._acp_sessions_ts = time.time()
                except Exception as e:
                    self.last_error = str(e)[:200]
                    raw = local_raw
            else:
                raw = local_raw
        if need_bg and self.ready:
            self._refresh_acp_sessions_bg()
        if not raw:
            raw = self._read_local_acp_index()
        m = _meta()
        by_sid = {}
        for s in raw:
            sid = s.get("sessionId")
            if not sid:
                continue
            by_sid[sid] = dict(s)
        # 合并本地 transcripts（基于 mtime/size 增量索引缓存，避免每次全量 json.load 大文件）
        bridged_acp_sids = set()
        for sid, info in _scan_local_transcript_index(m):
            alias_acp = info.get("alias_acp")
            if alias_acp and alias_acp != sid:
                bridged_acp_sids.add(alias_acp)
            for hist_acp in (info.get("hist_acp") or ()):
                if hist_acp and hist_acp != sid:
                    bridged_acp_sids.add(hist_acp)
            if not info.get("has_msgs") and not info.get("worktree"):
                continue
            iso_ts = info.get("iso_ts") or ""
            if sid in by_sid:
                if iso_ts and iso_ts > str(by_sid[sid].get("updatedAt") or ""):
                    by_sid[sid]["updatedAt"] = iso_ts
                if info.get("cwd"):
                    by_sid[sid]["cwd"] = info["cwd"]
                if info.get("worktree"):
                    by_sid[sid]["worktree"] = info["worktree"]
                continue
            by_sid[sid] = {
                "sessionId": sid,
                "cwd": info.get("cwd") or WORKDIR,
                "worktree": info.get("worktree"),
                "title": info.get("title") or (
                    ("🌿 " + info["worktree"].get("branch", "")) if info.get("worktree") else "新对话"
                ),
                "updatedAt": iso_ts,
                "relay": bool(info.get("relay")),
            }
        out = []
        for sid, s in by_sid.items():
            if sid in bridged_acp_sids or sid in self.internal_sessions:
                continue
            meta = m.get(sid) or {}
            if meta.get("deleted"):
                continue
            item = dict(s)
            if meta.get("title"):
                item["title"] = meta["title"]
            if item.get("title"):
                item["title"] = safe_session_title(item["title"])
            item["pinned"] = bool(meta.get("pinned"))
            out.append(item)
        out.sort(key=lambda x: (x.get("pinned") is True,
                                str(x.get("updatedAt") or "")), reverse=True)
        return out

    def mark_prompt_active(self, sid, active=True):
        if not sid:
            return
        with self.active_lock:
            if active:
                self.active_prompts.add(sid)
            else:
                self.active_prompts.discard(sid)

    def is_prompt_active(self, sid):
        if not sid:
            return False
        with self.active_lock:
            return sid in self.active_prompts

    def ensure_session(self, sid):
        with self.session_load_lock:
            if sid not in self.loaded_sessions:
                self.load_session(sid)

    def load_session(self, sid, cwd=None):
        if not sid:
            raise ValueError("缺少 session")
        # session/load replays history even after its RPC response. History is
        # rendered from disk; restoration MUST use the non-replaying resume API.
        if self.is_prompt_active(sid):
            return {"skipped": True, "active": True}
        with self.session_load_lock:
            if not self.proc or self.proc.poll() is not None:
                self._start()
            if sid in self.loaded_sessions:
                return {"skipped": True, "loaded": True}
            caps = (self.agent_capabilities.get("sessionCapabilities") or
                    self.agent_capabilities.get("session_capabilities") or {})
            if "resume" not in caps:
                raise RuntimeError("当前 agy 不支持无回放会话恢复，请升级 CLI；未回退到 session/load，以免重播旧回复")
            result = self.request("session/resume", {"sessionId": sid,
                                                     "cwd": cwd or WORKDIR,
                                                     "mcpServers": []})
            self.loaded_sessions.add(sid)
            return result

    def close_session(self, sid):
        try:
            self.request("session/close", {"sessionId": sid}, timeout=15)
        except Exception:
            pass
        self.loaded_sessions.discard(sid)

    def set_model(self, sid, model, *, force=False):
        if not sid or not model:
            raise RuntimeError("缺少官方会话或目标模型，无法切换")
        confirmed = (getattr(self, "confirmed_session_models", {}) or {}).get(sid)
        if not force and confirmed == model:
            return {"models": {"currentModelId": confirmed}, "skipped": True}
        result = self.request("session/set_model", {"sessionId": sid, "modelId": model})
        if not isinstance(result, dict) or result.get("error"):
            raise RuntimeError("官方未接受模型切换")
        reported = ((result.get("models") or {}).get("currentModelId"))
        if reported and reported != model:
            raise RuntimeError("官方模型切换返回了不同型号")
        # 成功的 session/set_model RPC 本身确认了请求目标；若服务端明确报告型号则以上述值核验。
        actual = reported or model
        if not hasattr(self, "confirmed_session_models"):
            self.confirmed_session_models = {}
        self.confirmed_session_models[sid] = actual
        return result

    def _pick_official_summary_model(self, preferred=None):
        avail = {m.get("id") for m in (self.models or []) if m.get("id")}
        order = [
            preferred,
            "gemini-4-neon-medium",
            "gemini-4-neon-high",
            "gemini-4-neon-low",
            "gemini-4-neon-xhigh",
        ]
        if avail:
            for mid in order:
                if mid and mid in avail:
                    return mid
            for m in (self.models or []):
                mid = m.get("id") or ""
                if "neon" in mid:
                    return mid
        return preferred or "gemini-4-neon-medium"

    def summarize_text(self, messages, model=None, timeout=180, usage_context=None):
        """使用官方 ACP（默认 Gemini 4 Neon）在隐藏临时会话中生成高保真纯文本摘要，用完即关。"""
        if not self.ready or self.logged_out:
            raise RuntimeError("官方 ACP 未就绪或未登录")
        chosen = self._pick_official_summary_model(model)
        tmp_sid = self.new_session(model=chosen)
        if not tmp_sid:
            raise RuntimeError("创建官方临时摘要会话失败")
        self.internal_sessions.add(tmp_sid)
        try:
            with _TRANS_LOCK:
                m = _meta()
                m[tmp_sid] = {"deleted": True, "internal": True}
                _save_meta(m)
        except Exception:
            pass
        sys_parts = [str(x.get("content") or "").strip() for x in (messages or []) if x.get("role") == "system"]
        usr_parts = [str(x.get("content") or "").strip() for x in (messages or []) if x.get("role") != "system"]
        prompt_text = (
            "【纯文本高保真摘要任务｜严禁调用任何工具、严禁读写文件或执行命令，仅基于下方对话原文直接输出完整详尽的高保真摘要正文】\n\n"
            + ("\n\n".join(p for p in sys_parts if p) + "\n\n---\n\n" if sys_parts else "")
            + "\n\n".join(p for p in usr_parts if p)
        )
        chunks = []

        def _on_upd(d):
            u = (d.get("params") or {}).get("update") or {}
            if u.get("sessionUpdate") == "agent_message_chunk":
                t = (u.get("content") or {}).get("text")
                if t:
                    chunks.append(t)

        try:
            result = self.request(
                "session/prompt",
                {"sessionId": tmp_sid, "prompt": [{"type": "text", "text": prompt_text}]},
                timeout=timeout,
                on_update=_on_upd,
                usage_context=usage_context,
            )
            if (not isinstance(result, dict) or result.get("error")
                    or result.get("stopReason") not in ("end_turn", "stop")):
                raise RuntimeError("官方摘要未完整结束，保留原文")
            return compress_mod._require_summary("".join(chunks)), chosen
        finally:
            try:
                self.close_session(tmp_sid)
            except Exception:
                pass

    def logout(self):
        r = self.request("logout", {}, timeout=20)
        self.tier = {}
        self.models = []
        self.last_auth_url = ""
        self.logged_out = True
        return r

    def authenticate(self, method_id="oauth-personal"):
        self.last_auth_url = ""
        box = {"done": False, "result": None, "error": None}

        def _run():
            try:
                box["result"] = self.request(
                    "authenticate", {"methodId": method_id}, timeout=120)
                self.logged_out = False
                self.models = []
                self.ensure_models()
            except Exception as e:
                box["error"] = str(e)[:250]
            finally:
                box["done"] = True

        threading.Thread(target=_run, daemon=True).start()
        deadline = time.time() + 5.0
        while time.time() < deadline:
            if box["done"] or self.last_auth_url:
                break
            time.sleep(0.15)
        if box["error"]:
            raise RuntimeError(box["error"])
        return {"done": box["done"], "authUrl": self.last_auth_url,
                "result": box["result"]}


def _agy_project_id():
    try:
        with open(os.path.join(get_active_agy_data_dir(), "project_id"),
                  encoding="utf-8") as f:
            return f.read().strip()
    except Exception:
        return ""


def _agy_current_email():
    """从当前激活槽位的官方 acp-server 明文运行日志中读取已登录的 Google 邮箱（不触碰任何令牌文件）。"""
    acp = ACP
    if acp is not None and getattr(acp, "logged_out", False):
        return ""
    slot = get_active_agy_slot()
    if not _slot_has_token(slot.get("appDataDir")):
        return ""
    return _slot_last_email(slot.get("appDataDir"))


def _agy_verification_url():
    """从最新 acp-server 日志中提取当前账号触发 Google 403 验证时的官方 validation_url。

    仅检索最后一次 OAuth 登录成功之后的日志；若之后已有成功的 streamGenerateContent ResponseID，
    说明账号已通过验证，返回空字符串。
    """
    acp = ACP
    if acp is not None and getattr(acp, "logged_out", False):
        return ""
    try:
        files = sorted(
            glob.glob(os.path.join(get_active_agy_data_dir(), "log", "acp-server-*.log")),
            key=os.path.getmtime,
            reverse=True,
        )[:2]
        for fp in files:
            try:
                sz = os.path.getsize(fp)
                with open(fp, "rb") as f:
                    if sz > 131072:
                        f.seek(sz - 131072)
                    txt = f.read().decode("utf-8", errors="ignore")
                # 只看最近一次成功登录之后的片段，避免串到上一个账号
                auth_hits = list(_EMAIL_LOG_RE.finditer(txt))
                seg = txt[auth_hits[-1].end():] if auth_hits else txt
                vhits = list(_VALIDATION_URL_RE.finditer(seg))
                if not vhits:
                    if auth_hits:
                        return ""
                    continue
                last_v = vhits[-1]
                after = seg[last_v.end():]
                if "ResponseID:" in after:
                    return ""
                return last_v.group(1).replace("\\u0026", "&")
            except Exception:
                continue
    except Exception:
        pass
    return ""


class LoginFlow:
    """基于官方 `agy acp --login` 的交互式 Google OAuth 换号/登录管理器。"""

    def __init__(self, *, acp_getter=None):
        self.lock = threading.Lock()
        self.start_lock = threading.Lock()
        self._acp_getter = acp_getter
        self.proc = None
        self.master_fd = None
        self.run_id = 0
        self.active = False
        self.done = False
        self.auth_url = ""
        self.email = ""
        self.error = ""
        self.buf = ""
        self.started_at = 0.0

    def _acp(self):
        if callable(self._acp_getter):
            return self._acp_getter()
        return ACP

    def _close_fd(self, fd):
        if fd is not None:
            try:
                os.close(fd)
            except Exception:
                pass

    def cancel(self):
        with self.lock:
            self.run_id += 1
            proc, fd = self.proc, self.master_fd
            self.proc = None
            self.master_fd = None
            self.active = False
            self.auth_url = ""
            self.error = ""
            self.started_at = 0.0
        if proc and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        self._close_fd(fd)

    def start(self, logout_first=False, force=False):
        with self.start_lock:
            # 复用仍有效的现有授权链接：重复点击/多入口不再重启进程，
            # 否则旧链接的 PKCE 立即作废，用户拿到的授权码会被 Google 判为 invalid_grant。
            with self.lock:
                reusable = bool(
                    not force
                    and not logout_first
                    and self.active
                    and not self.done
                    and self.auth_url
                    and (time.time() - self.started_at) < _LOGIN_URL_TTL
                )
                expires_in = max(0, int(_LOGIN_URL_TTL - (time.time() - self.started_at)))
            if reusable:
                # status() 内部会取 self.lock（threading.Lock 不可重入），
                # 必须在锁外调用，否则两线程互等造成死锁，后续 status/cancel 全部挂起。
                st = self.status()
                st["reused"] = True
                st["expiresIn"] = expires_in
                return st
            self.cancel()
            acp = self._acp()
            if logout_first and acp is not None and not getattr(acp, "logged_out", False):
                try:
                    acp.logout()
                except Exception:
                    pass
            if pty is None:
                with self.lock:
                    self.error = "原生 Windows 不支持内置 PTY OAuth 授权，请在终端运行 agy 登录或使用 WSL2 / Docker / 中转站模式"
                return self.status()
            master_fd, slave_fd = pty.openpty()
            try:
                # 设宽列数避免长 OAuth URL 在 PTY 中被自动折行
                if fcntl is not None and termios is not None:
                    fcntl.ioctl(slave_fd, termios.TIOCSWINSZ,
                                struct.pack("HHHH", 24, 1024, 0, 0))
            except Exception:
                pass
            slot = get_active_agy_slot()
            _ensure_slot_dir(slot)
            login_argv = [AGY, "acp", "--login"]
            if (slot.get("appDataDir") or "antigravity-cli") != "antigravity-cli":
                login_argv += ["--app-data-dir", slot["appDataDir"]]
            env = _agy_subprocess_env({"BROWSER": "true", "NO_COLOR": "1"})
            env.pop("DISPLAY", None)
            env.pop("WAYLAND_DISPLAY", None)
            try:
                proc = subprocess.Popen(
                    login_argv,
                    stdin=slave_fd, stdout=slave_fd, stderr=slave_fd,
                    env=env, close_fds=True,
                )
            except Exception as e:
                self._close_fd(slave_fd)
                self._close_fd(master_fd)
                raise RuntimeError("无法启动 agy acp --login: %s" % e)
            self._close_fd(slave_fd)

            with self.lock:
                self.run_id += 1
                rid = self.run_id
                self.proc = proc
                self.master_fd = master_fd
                self.active = True
                self.done = False
                self.auth_url = ""
                self.email = ""
                self.error = ""
                self.buf = ""
                self.started_at = time.time()

            threading.Thread(
                target=self._reader, args=(proc, master_fd, rid), daemon=True
            ).start()

            deadline = time.time() + 8.0
            while time.time() < deadline:
                with self.lock:
                    if self.auth_url or self.done or not self.active:
                        break
                time.sleep(0.15)
            return self.status()

    def _reader(self, proc, fd, rid):
        deadline = time.time() + 600.0
        try:
            while time.time() < deadline:
                with self.lock:
                    if rid != self.run_id:
                        return
                try:
                    rlist, _, _ = select.select([fd], [], [], 0.25)
                except Exception:
                    break
                if rlist:
                    try:
                        chunk = os.read(fd, 8192)
                    except OSError:
                        break
                    if not chunk:
                        break
                    txt = _ANSI_CLEAN_RE.sub("", chunk.decode("utf-8", errors="ignore"))
                    with self.lock:
                        if rid != self.run_id:
                            return
                        self.buf = (self.buf + txt)[-16384:]
                        if not self.auth_url:
                            m = (_OAUTH_URL_RE.search(self.buf)
                                 or _FALLBACK_AUTH_URL_RE.search(self.buf))
                            if m:
                                self.auth_url = m.group(0).rstrip(").,;\"'")
                if proc.poll() is not None:
                    # 再排空一次缓冲
                    try:
                        while select.select([fd], [], [], 0.05)[0]:
                            chunk = os.read(fd, 8192)
                            if not chunk:
                                break
                            txt = _ANSI_CLEAN_RE.sub("", chunk.decode("utf-8", errors="ignore"))
                            with self.lock:
                                self.buf = (self.buf + txt)[-16384:]
                    except Exception:
                        pass
                    break
            if proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=3)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
            rc = proc.poll()
            with self.lock:
                if rid != self.run_id:
                    return
                self.proc = None
                self.master_fd = None
            if rc == 0:
                restart_err = ""
                acp = self._acp()
                try:
                    if acp is not None:
                        acp.restart()
                        acp.ensure_models()
                except Exception as e:
                    restart_err = str(e)[:180]
                time.sleep(0.3)
                em = _agy_current_email()
                with self.lock:
                    if rid == self.run_id:
                        self.email = em
                        self.done = True
                        self.active = False
                        self.auth_url = ""
                        self.error = restart_err
            else:
                with self.lock:
                    if rid == self.run_id:
                        lines = [ln.strip() for ln in self.buf.splitlines() if ln.strip()]
                        tail = lines[-1][:200] if lines else ("登录未完成（退出码 %s）" % rc)
                        if "invalid_grant" in tail:
                            tail += "（授权码已失效或与当前登录链接不匹配，请重新点「切换 Google 账号」并打开新生成的蓝色链接）"
                        self.error = tail
                        self.auth_url = ""
                        self.active = False
        except Exception as e:
            with self.lock:
                if rid == self.run_id:
                    self.error = "登录后台异常：%s" % str(e)[:180]
                    self.auth_url = ""
                    self.active = False
        finally:
            self._close_fd(fd)

    @staticmethod
    def _validate_local_callback_url(raw_url):
        u = urlparse(raw_url)
        if u.scheme != "http":
            raise ValueError("安全限制：仅允许提交 http://localhost:<端口>/... 本机回调地址")
        if u.hostname not in ("localhost", "127.0.0.1"):
            raise ValueError("安全限制：仅允许 localhost 或 127.0.0.1 回调地址")
        if not u.port or not (1024 <= u.port <= 65535):
            raise ValueError("回调地址缺少有效的本地监听端口")
        path = u.path or "/"
        return "http://127.0.0.1:%d%s%s" % (
            u.port, path, ("?" + u.query) if u.query else ""
        )

    def submit_callback(self, raw_input, expected_run_id=None):
        s = (raw_input or "").strip()
        if not s:
            raise ValueError("请粘贴 Google 页面显示的授权码（以 4/ 开头）或完整回调网址")
        with self.lock:
            active = self.active
            fd = self.master_fd
            cur_rid = self.run_id
        if not active:
            raise RuntimeError("当前登录会话已结束，请重新点「🔄 切换 Google 账号」生成新的蓝色链接")
        if expected_run_id and int(expected_run_id) != cur_rid:
            raise RuntimeError("这个登录链接已被新一次点击覆盖，请打开最新生成的蓝色链接重新授权")

        detail = ""
        if s.startswith("https://antigravity.google/oauth-callback"):
            parsed = urlparse(s)
            if parsed.hostname != "antigravity.google" or parsed.path != "/oauth-callback":
                raise ValueError("不是官方授权回调页面")
            code = re.sub(r"\s+", "", (parse_qs(parsed.query).get("code") or [""])[0])
            if not code or fd is None:
                raise ValueError("官方回调网址中缺少授权码")
            os.write(fd, (code + "\n").encode("utf-8"))
            detail = "已提交官方授权码"
        elif s.startswith(("http://", "https://")):
            local_url = self._validate_local_callback_url(s)
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            req = urllib.request.Request(
                local_url, headers={"User-Agent": "antigravity-web-local-callback"}
            )
            try:
                with opener.open(req, timeout=15) as resp:
                    detail = "本机回调已送达（HTTP %s）" % resp.status
            except Exception as e:
                qs = parse_qs(urlparse(s).query)
                code = re.sub(r"\s+", "", (qs.get("code") or [""])[0])
                if code and fd is not None:
                    os.write(fd, (code + "\n").encode("utf-8"))
                    detail = "已提取授权码提交到登录终端"
                else:
                    raise RuntimeError("无法连接到本机回调端口：%s" % str(e)[:180])
        else:
            if fd is None:
                raise RuntimeError("登录终端已关闭，请重新发起登录")
            # 去掉手动复制长授权码时可能带入的换行或空格
            clean_code = re.sub(r"\s+", "", s)
            os.write(fd, (clean_code + "\n").encode("utf-8"))
            detail = "已提交授权码，正在验证并重启 ACP…"

        deadline = time.time() + 25.0
        while time.time() < deadline:
            with self.lock:
                if self.done or not self.active:
                    break
            time.sleep(0.2)
        st = self.status()
        st["detail"] = detail
        return st

    def status(self):
        with self.lock:
            active = self.active
            done = self.done
            auth_url = self.auth_url if active else ""
            email = self.email
            err = self.error
            tail = self.buf[-600:]
            rid = self.run_id if active else 0
        acp = self._acp()
        logged_out = bool(getattr(acp, "logged_out", False)) if acp is not None else False
        if not email and not logged_out:
            email = _agy_current_email()
        return {
            "active": active,
            "done": done,
            "runId": rid,
            "authUrl": auth_url,
            "email": email,
            "verifyUrl": _agy_verification_url() if not active else "",
            "tier": getattr(acp, "tier", {}) if acp is not None else {},
            "projectId": _agy_project_id(),
            "models": getattr(acp, "models", None) if (done and acp is not None) else None,
            "error": err,
            "outputTail": tail,
            "expiresIn": (max(0, int(_LOGIN_URL_TTL - (time.time() - self.started_at)))
                          if active and self.started_at else 0),
            "slotsInfo": get_agy_slots_public(),
        }
