"""定时任务：按 cron 式简写周期执行命令或提示词。"""
import json
import os
import subprocess
import threading
import time
import uuid

from state_paths import resolve_state_dir as _resolve_state_dir

STATE = os.path.join(_resolve_state_dir(), "tasks.json")
LOCK = threading.Lock()
TASKS = {}
TICK = 20          # 每 20 秒检查一次

_DISPATCH_LOCK = threading.Lock()
_PAUSED = False
_INFLIGHT = 0


def pause_dispatch():
    """Atomically stop dispatching new scheduled tasks and return current inflight count."""
    global _PAUSED
    with _DISPATCH_LOCK:
        _PAUSED = True
        return _INFLIGHT


def resume_dispatch():
    """Resume dispatching scheduled tasks."""
    global _PAUSED
    with _DISPATCH_LOCK:
        _PAUSED = False
        return True


def is_paused():
    with _DISPATCH_LOCK:
        return bool(_PAUSED)


def inflight_count():
    with _DISPATCH_LOCK:
        return int(_INFLIGHT)


def _load():
    try:
        with open(STATE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _save(d):
    try:
        os.makedirs(os.path.dirname(STATE), exist_ok=True)
        tmp = "%s.%d.tmp" % (STATE, threading.get_ident())
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
        os.replace(tmp, STATE)
        return True
    except Exception:
        return False


def parse_every(s):
    """支持 30s / 5m / 2h / 1d。"""
    s = (s or "").strip().lower()
    if not s:
        return 0
    unit = s[-1]
    try:
        n = int(s[:-1])
    except Exception:
        return 0
    mult = {"s": 1, "m": 60, "h": 3600, "d": 86400}.get(unit)
    return n * mult if mult else 0


def add(name, kind, payload, every, session="", provider="", model=""):
    sec = parse_every(every)
    if sec < 20:
        return None, "周期至少 20s"
    if kind not in ("bash", "prompt"):
        return None, "kind 只能是 bash 或 prompt"
    tid = "t" + uuid.uuid4().hex[:8]
    with LOCK:
        d = _load()
        rec = {
            "id": tid, "name": (name or payload)[:40], "kind": kind,
            "payload": payload, "every": sec, "everyText": every,
            "session": session, "provider": provider, "model": model,
            "enabled": True, "rev": 1,
            "next": time.time() + sec, "last": 0, "runs": 0,
            "lastResult": "",
        }
        d[tid] = rec
        if not _save(d):
            return None, "保存定时任务失败"
        TASKS[tid] = rec
    return tid, ""


def remove(tid):
    with LOCK:
        d = _load()
        if tid in d:
            d.pop(tid)
            if not _save(d):
                return False
            TASKS.pop(tid, None)
            return True
    return False


def toggle(tid, on=None):
    with LOCK:
        d = _load()
        t = d.get(tid)
        if not t:
            return False
        t["enabled"] = (not t["enabled"]) if on is None else bool(on)
        t["rev"] = int(t.get("rev") or 0) + 1
        if t["enabled"]:
            t["next"] = time.time() + t["every"]
        if not _save(d):
            return False
        TASKS[tid] = t
        return True


def list_tasks():
    d = _load()
    out = []
    for t in d.values():
        out.append({"id": t["id"], "name": t["name"], "kind": t["kind"],
                    "payload": t["payload"][:120], "every": t.get("everyText"),
                    "enabled": t.get("enabled"), "runs": t.get("runs", 0),
                    "nextIn": max(0, int(t.get("next", 0) - time.time())),
                    "lastResult": (t.get("lastResult") or "")[:120]})
    out.sort(key=lambda x: x["id"])
    return out


def _run(t):
    kind = t.get("kind")
    payload = t.get("payload") or ""
    res = ""
    try:
        if kind == "bash":
            import agent_tools as AT
            if AT._broker_enforced():
                return AT._run_bash_via_broker(payload, 90)
            p = subprocess.run(["/bin/bash", "-lc", payload],
                               capture_output=True, text=True, timeout=300)
            res = ("exit=%d\n" % p.returncode +
                   (p.stdout or "")[-800:] + (p.stderr or "")[-400:])
        else:
            import agent_tools as AT
            import providers as P
            pid = (t.get("provider") or "").strip()
            mdl = (t.get("model") or "").strip()
            pr = P.get_provider(pid) if pid else None
            if not pr:
                provs = [p for p in P.load_providers() if p.get("key") and p.get("base") and p.get("models")]
                provs.sort(key=lambda p: 0 if p.get("trust") == "trusted" else 1)
                pr = provs[0] if provs else None
            if not pr:
                res = "无可用上游"
            else:
                mdl = mdl if (mdl and mdl in (pr.get("models") or [])) else (pr.get("models") or [""])[0]
                acc = []
                pv, strict_t = AT._build_privacy_for_provider(pr, session_id=t.get("session") or t.get("id") or "sched")
                api_m = (pr.get("api") or "chat").lower()
                if (pr.get("kind") or "openai").lower() == "openai" and api_m == "responses":
                    P.agent_run_responses(
                        pr, mdl, [{"role": "user", "content": payload}],
                        lambda x: acc.append(x), lambda x: None, lambda x: None,
                        max_rounds=6, privacy_vault=pv, privacy_strict_tools=strict_t)
                elif api_m == "anthropic" or (pr.get("kind") or "").lower() == "anthropic":
                    P.agent_run_anthropic(
                        pr, mdl, [{"role": "user", "content": payload}],
                        lambda x: acc.append(x), lambda x: None, lambda x: None,
                        max_rounds=6, privacy_vault=pv, privacy_strict_tools=strict_t)
                else:
                    P.agent_run(
                        pr, mdl, [{"role": "user", "content": payload}],
                        lambda x: acc.append(x), lambda x: None, lambda x: None,
                        max_rounds=6, privacy_vault=pv, privacy_strict_tools=strict_t)
                res = "".join(acc)[:1000]
    except Exception as e:
        res = "执行失败：%s" % str(e)[:200]
    return res


def _loop():
    global _INFLIGHT
    while True:
        try:
            if not is_paused():
                now = time.time()
                with LOCK:
                    d_snap = _load()
                    due_items = [
                        (tid, dict(t))
                        for tid, t in d_snap.items()
                        if t.get("enabled") and now >= t.get("next", 0)
                    ]
                for tid, snap_t in due_items:
                    with _DISPATCH_LOCK:
                        if _PAUSED:
                            break
                        _INFLIGHT += 1
                    try:
                        run_ts = time.time()
                        res = _run(snap_t)
                        with LOCK:
                            fresh = _load()
                            cur = fresh.get(tid)
                            # 执行期间若任务已被 remove 删除，严禁将旧快照写回复活！
                            if not cur:
                                TASKS.pop(tid, None)
                                continue
                            cur["last"] = int(run_ts)
                            cur["runs"] = int(cur.get("runs") or 0) + 1
                            cur["next"] = time.time() + int(cur.get("every") or snap_t.get("every") or 60)
                            cur["lastResult"] = res
                            _save(fresh)
                            TASKS[tid] = cur
                    finally:
                        with _DISPATCH_LOCK:
                            _INFLIGHT = max(0, _INFLIGHT - 1)
        except Exception:
            pass
        time.sleep(TICK)


_started = False


def start():
    global _started
    if _started:
        return
    _started = True
    threading.Thread(target=_loop, daemon=True).start()
