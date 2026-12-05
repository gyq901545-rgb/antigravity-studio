"""后台任务管理器：启动、查询、读输出、终止、列出。"""
import json
import os
import signal
import subprocess
import threading
import time
import uuid

from state_paths import resolve_state_dir as _resolve_state_dir

JOBS = {}
LOCK = threading.Lock()
_STATE_DIR = _resolve_state_dir()
STATE = os.path.join(_STATE_DIR, "jobs.json")
LOG_DIR = os.path.join(_STATE_DIR, "job_logs") if (os.environ.get("AGY_STATE_DIR") or os.environ.get("STATE_DIRECTORY")) else "/tmp/agweb-jobs"
os.makedirs(LOG_DIR, exist_ok=True)


class Job:
    def __init__(self, cmd, cwd=None, name=None):
        self.id = "j" + uuid.uuid4().hex[:8]
        self.cmd = cmd
        self.name = name or cmd[:40]
        self.cwd = cwd or os.environ.get("AGY_WORKDIR") or "/root"
        self.log = os.path.join(LOG_DIR, self.id + ".log")
        self.started = time.time()
        self.ended = None
        self.proc = None
        self._open()
        argv = ["cmd", "/c", cmd] if os.name == "nt" else ["/bin/bash", "-lc", cmd]
        self.proc = subprocess.Popen(
            argv,
            cwd=self.cwd,
            stdout=self._fh, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            start_new_session=(os.name != "nt"))
        self.pid = self.proc.pid

    def _open(self):
        self._fh = open(self.log, "wb", buffering=0)

    def status(self):
        if self.ended:
            return "ended"
        rc = self.proc.poll()
        if rc is None:
            return "running"
        self.ended = time.time()
        try:
            self._fh.close()
        except Exception:
            pass
        return "exited(%d)" % rc

    def tail(self, n=120):
        try:
            with open(self.log, "rb") as f:
                data = f.read()
            txt = data.decode("utf-8", "replace")
            lines = txt.splitlines()
            return "\n".join(lines[-n:]), len(lines)
        except Exception as e:
            return "(读不到日志: %s)" % str(e)[:80], 0

    def kill(self):
        try:
            if self.proc.poll() is None:
                if os.name == "nt":
                    self.proc.terminate()
                else:
                    os.killpg(os.getpgid(self.pid), signal.SIGTERM)
                for _ in range(30):
                    if self.proc.poll() is not None:
                        break
                    time.sleep(0.1)
                if self.proc.poll() is None:
                    if os.name == "nt":
                        self.proc.kill()
                    else:
                        os.killpg(os.getpgid(self.pid), signal.SIGKILL)
            self.ended = time.time()
            return True
        except Exception:
            return False


def _save():
    try:
        os.makedirs(os.path.dirname(STATE), exist_ok=True)
        rows = []
        with LOCK:
            for j in JOBS.values():
                rows.append({"id": j.id, "cmd": j.cmd, "name": j.name,
                             "cwd": j.cwd, "log": j.log, "pid": j.pid,
                             "started": j.started, "ended": j.ended})
        tmp = STATE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(rows, f, ensure_ascii=False, indent=1)
        os.replace(tmp, STATE)
    except Exception:
        pass


def _alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except Exception:
        return False


class DiskJob:
    """从磁盘恢复的任务，只读状态和日志。"""
    def __init__(self, d):
        self.id = d["id"]
        self.cmd = d.get("cmd") or ""
        self.name = d.get("name") or self.cmd[:40]
        self.cwd = d.get("cwd") or "/root"
        self.log = d.get("log") or ""
        self.pid = d.get("pid") or 0
        self.started = d.get("started") or 0
        self.ended = d.get("ended")
        self.proc = None

    def status(self):
        if self.ended:
            return "ended"
        if self.pid and _alive(self.pid):
            return "running"
        self.ended = self.ended or time.time()
        return "ended"

    def tail(self, n=120):
        try:
            with open(self.log, "rb") as f:
                txt = f.read().decode("utf-8", "replace")
            lines = txt.splitlines()
            return "\n".join(lines[-n:]), len(lines)
        except Exception as e:
            return "(读不到日志: %s)" % str(e)[:80], 0

    def kill(self):
        try:
            if self.pid and _alive(self.pid):
                os.killpg(os.getpgid(self.pid), signal.SIGTERM)
                time.sleep(0.5)
                if _alive(self.pid):
                    os.killpg(os.getpgid(self.pid), signal.SIGKILL)
            self.ended = time.time()
            return True
        except Exception:
            return False


def _load():
    try:
        with open(STATE, encoding="utf-8") as f:
            rows = json.load(f)
        with LOCK:
            for d in rows:
                if d.get("id") and d["id"] not in JOBS:
                    JOBS[d["id"]] = DiskJob(d)
    except Exception:
        pass


_load()


def _broker_enforced():
    return bool(
        (os.environ.get("TOOL_BROKER_SOCK") or "").strip()
        or (os.environ.get("TOOL_BROKER_REQUIRED") or "").strip().lower() in ("1", "true", "yes")
    )


def start(cmd, cwd=None, name=None):
    # 4C P0-3 / v1.6：启用 tool-broker 强隔离时禁止在控制面直接启动宿主机后台 Shell 旁路（先于参数校验，fail-closed）
    if _broker_enforced():
        return None, "安全策略拒绝：生产沙箱模式（tool-broker，TOOL_BROKER_REQUIRED）下禁止在控制面启动宿主机后台 Shell 任务"
    if not (cmd or "").strip():
        return None, "命令为空"
    try:
        j = Job(cmd, cwd, name)
        with LOCK:
            JOBS[j.id] = j
        _save()
        return j, ""
    except Exception as e:
        return None, str(e)[:200]


def clean_ended():
    n = 0
    with LOCK:
        for k in list(JOBS.keys()):
            if JOBS[k].status() != "running":
                JOBS.pop(k, None)
                n += 1
    _save()
    return n


def get(jid):
    with LOCK:
        return JOBS.get(jid)


def list_jobs():
    with LOCK:
        items = list(JOBS.values())
    out = []
    for j in items:
        st = j.status()
        out.append({"id": j.id, "name": j.name, "cmd": j.cmd,
                    "status": st, "pid": j.pid,
                    "started": j.started,
                    "elapsed": round((j.ended or time.time()) - j.started, 1)})
    out.sort(key=lambda x: x["started"], reverse=True)
    return out
