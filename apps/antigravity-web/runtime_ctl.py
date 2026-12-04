"""运行中请求注册表：支持真中断。"""
import threading
import time

LOCK = threading.Lock()
_COND = threading.Condition(LOCK)
RUNNING = {}          # req_id -> {"sid","created","stop","thread","gen"}
STOPPED = set()       # 已请求停止的 req_id
CONVERGING = set()    # 已请求立即收口的 req_id
_SESSION_GEN = {}     # sid -> monotonically increasing turn generation
_SESSION_OWNER = {}   # sid -> (req_id, gen)


class Cancel(Exception):
    """请求被用户中断。"""


def _alloc_generation_locked(req_id, sid):
    if not sid:
        return 0
    gen = int(_SESSION_GEN.get(sid, 0)) + 1
    _SESSION_GEN[sid] = gen
    _SESSION_OWNER[sid] = (req_id, gen)
    return gen


def register(req_id, sid=""):
    with _COND:
        ev = threading.Event()
        gen = _alloc_generation_locked(req_id, sid)
        RUNNING[req_id] = {"sid": sid, "created": time.time(), "stop": ev, "gen": gen}
        STOPPED.discard(req_id)
        CONVERGING.discard(req_id)
        return ev


def try_register_exclusive(req_id, sid=""):
    """按会话原子互斥注册：若同一 sid 已有未请求停止的活跃运行，返回 (None, existing_req_id)。"""
    with _COND:
        if sid:
            for rid, rec in RUNNING.items():
                if rid != req_id and rec.get("sid") == sid and not (rid in STOPPED or rec["stop"].is_set()):
                    return None, rid
        ev = threading.Event()
        gen = _alloc_generation_locked(req_id, sid)
        RUNNING[req_id] = {"sid": sid, "created": time.time(), "stop": ev, "gen": gen}
        STOPPED.discard(req_id)
        CONVERGING.discard(req_id)
        return ev, ""


def current_generation(sid):
    if not sid:
        return 0
    with LOCK:
        return int(_SESSION_GEN.get(sid, 0))


def req_generation(req_id):
    with LOCK:
        rec = RUNNING.get(req_id)
        return int(rec.get("gen", 0)) if rec else 0


def is_current_owner(sid, req_id, gen=None):
    """判断 (req_id, gen) 是否仍是该会话的最新归属轮次（防止超时接管后旧请求污染新轮次）。"""
    if not sid:
        return True
    with LOCK:
        owner = _SESSION_OWNER.get(sid)
        if owner is None:
            return True
        o_rid, o_gen = owner
        if o_rid != req_id:
            return False
        if gen is not None and int(gen) > 0 and o_gen != int(gen):
            return False
        return True


def unregister(req_id):
    with _COND:
        RUNNING.pop(req_id, None)
        STOPPED.discard(req_id)
        CONVERGING.discard(req_id)
        _COND.notify_all()


def request_stop(req_id):
    with LOCK:
        STOPPED.add(req_id)
        rec = RUNNING.get(req_id)
        if rec:
            rec["stop"].set()
            return True
    return False


def stop_by_session(sid):
    """按会话停止（前端只知道 session）。"""
    hit = []
    with _COND:
        for rid, rec in list(RUNNING.items()):
            if rec.get("sid") == sid:
                STOPPED.add(rid)
                rec["stop"].set()
                hit.append(rid)
    return hit


def wait_session_stopped_idle(sid, timeout=2.5):
    """等待该会话中所有已标记停止的旧请求完成落盘并注销，防止 [已手动中断] 倒插在新消息之后。"""
    if not sid:
        return True
    deadline = time.monotonic() + max(0.0, float(timeout or 0.0))
    with _COND:
        while True:
            still_stopping = any(
                rec.get("sid") == sid and (rid in STOPPED or rec["stop"].is_set())
                for rid, rec in RUNNING.items()
            )
            if not still_stopping:
                return True
            rem = deadline - time.monotonic()
            if rem <= 0:
                return False
            _COND.wait(min(rem, 0.2))


def stop_all():
    with LOCK:
        n = 0
        for rid, rec in RUNNING.items():
            STOPPED.add(rid)
            rec["stop"].set()
            n += 1
        return n


def is_stopped(req_id):
    with LOCK:
        if req_id in STOPPED:
            return True
        rec = RUNNING.get(req_id)
        return bool(rec and rec["stop"].is_set())


def request_converge(req_id):
    with LOCK:
        if req_id in RUNNING:
            CONVERGING.add(req_id)
            return True
    return False


def converge_by_session(sid):
    """按会话触发立即收口（不丢弃当前进度，进入 L3 强制出结论）。"""
    hit = []
    with LOCK:
        for rid, rec in list(RUNNING.items()):
            if rec.get("sid") == sid:
                CONVERGING.add(rid)
                hit.append(rid)
    return hit


def is_converging(req_id):
    with LOCK:
        return req_id in CONVERGING


def check(req_id):
    """被中断就抛 Cancel。"""
    if is_stopped(req_id):
        raise Cancel("已停止")


def list_running():
    with LOCK:
        return [{"id": k, "sid": v["sid"],
                 "elapsed": round(time.time() - v["created"], 1)}
                for k, v in RUNNING.items()]
