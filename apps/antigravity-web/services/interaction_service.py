"""Live run snapshots, crash-salvage checkpoints, and pending ask/steer/confirm interactions.

Supports strict ``req_id`` and ``generation`` isolation so stale/superseded turns never cancel
or corrupt a newer turn's interaction state.
Zero import-time side effects; never imports ``server``.
"""
import json
import os
import re
import secrets
import threading
import time
import uuid

from services import transcript_repo
from state_paths import resolve_state_dir as _resolve_state_dir

STATE = _resolve_state_dir()
_BOOT_ID = "%d-%s" % (os.getpid(), uuid.uuid4().hex[:8])

# Wired by bootstrap.py so ask_user_prompt publishes to the active EventBus without importing server.
EVENTS = None

PENDING_CONFIRM = {}   # cid -> {"ev": Event, "decision": str, "decided": bool, "sid": str, "risk": dict, "created": float}
SESSION_ALLOWS = {}    # sid -> set(risk_key)
CONFIRM_LOCK = threading.Lock()

PENDING_ASK = {}       # qid -> {"ev": Event, "selected": list, "custom": str, "cancelled": bool, "decided": bool, "sid": str, "created": float}
ASK_LOCK = threading.Lock()

PENDING_STEER = {}     # sid -> [str, ...]
STEER_LOCK = threading.Lock()

# 实时运行态快照（支持刷新页面/切后台后自动恢复正在进行的思考链、工具卡片与已生成正文）
_LIVE_LOCK = threading.Lock()
_LIVE_RUNS = {}  # sid -> {"reqId": str, "model": str, "startedAt": float, "text": list, "think": list, "tools": dict}


def set_event_bus(bus):
    global EVENTS
    EVENTS = bus


def _live_ckpt_dir():
    return os.path.join(STATE, "live_checkpoints")


def _live_ckpt_path(sid, ckpt_dir=None):
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", str(sid or ""))[:120]
    if not safe:
        return ""
    return os.path.join(ckpt_dir or _live_ckpt_dir(), safe + ".json")


def _live_begin(sid, model="", req_id="", acc_text=None, acc_think=None, acc_tools=None,
                think_sec_fn=None, relay=False, acp_sid="", generation=None):
    if not sid:
        return
    with _LIVE_LOCK:
        _LIVE_RUNS[sid] = {
            "reqId": req_id or "",
            "generation": generation,
            "model": model or "",
            "relay": bool(relay),
            "acpSid": acp_sid or "",
            "startedAt": time.time(),
            "text": acc_text if acc_text is not None else [],
            "think": acc_think if acc_think is not None else [],
            "tools": acc_tools if acc_tools is not None else {},
            "thinkSecFn": think_sec_fn,
            "lastFlushAt": 0.0,
            "lastFlushLen": 0,
        }


def _live_checkpoint_flush(sid, force=False, ckpt_dir=None, req_id="", generation=None):
    """流式生成期间每 ~2 秒原子落盘思考/正文/工具进度，防止 DSHA/系统 SIGKILL 导致思考全丢。"""
    if not sid:
        return False
    now_m = time.monotonic()
    with _LIVE_LOCK:
        st = _LIVE_RUNS.get(sid)
        if not st:
            return False
        if req_id and st.get("reqId") and st.get("reqId") != req_id:
            return False
        if generation is not None and st.get("generation") is not None and st.get("generation") != generation:
            return False
        text_ref = st.get("text")
        think_ref = st.get("think")
        tools_ref = st.get("tools")
        last_at = float(st.get("lastFlushAt") or 0.0)
        last_len = int(st.get("lastFlushLen") or 0)
        try:
            cur_len = sum(len(x) for x in text_ref) + sum(len(x) for x in think_ref)
        except Exception:
            cur_len = 0
        if not force and (now_m - last_at) < 2.0 and (cur_len - last_len) < 800:
            return False
        if cur_len == 0 and not (isinstance(tools_ref, dict) and tools_ref):
            return False
        st["lastFlushAt"] = now_m
        st["lastFlushLen"] = cur_len
        model = st.get("model") or ""
        req_id = st.get("reqId") or ""
        relay = bool(st.get("relay"))
        acp_sid = st.get("acpSid") or ""
        started_at = float(st.get("startedAt") or time.time())
        think_sec_fn = st.get("thinkSecFn")
        try:
            full_text = "".join(list(text_ref)) if text_ref is not None else ""
        except Exception:
            full_text = ""
        try:
            full_think = "".join(list(think_ref)) if think_ref is not None else ""
        except Exception:
            full_think = ""
        try:
            tools_list = [dict(v) for v in list(tools_ref.values())] if isinstance(tools_ref, dict) else []
        except Exception:
            tools_list = []
    try:
        think_sec = round(float(think_sec_fn()), 1) if callable(think_sec_fn) else 0.0
    except Exception:
        think_sec = 0.0
    cdir = ckpt_dir or _live_ckpt_dir()
    fp = _live_ckpt_path(sid, ckpt_dir=cdir)
    if not fp:
        return False
    payload = {
        "bootId": _BOOT_ID,
        "reqId": req_id,
        "sid": sid,
        "acpSid": acp_sid,
        "relay": relay,
        "model": model,
        "startedAt": started_at,
        "updatedAt": time.time(),
        "thinkSec": think_sec,
        "think": full_think[-120000:] if len(full_think) > 120000 else full_think,
        "text": full_text[-120000:] if len(full_text) > 120000 else full_text,
        "tools": tools_list[-40:],
    }
    try:
        os.makedirs(cdir, exist_ok=True)
        tmp = fp + ".tmp.%d" % threading.get_ident()
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
        os.replace(tmp, fp)
        return True
    except Exception:
        return False


def _live_end(sid, req_id="", ckpt_dir=None, generation=None):
    if not sid:
        return
    removed = False
    with _LIVE_LOCK:
        cur = _LIVE_RUNS.get(sid)
        if cur:
            req_ok = (not req_id) or cur.get("reqId") == req_id
            gen_ok = (generation is None) or (cur.get("generation") is None) or (cur.get("generation") == generation)
            if req_ok and gen_ok:
                _LIVE_RUNS.pop(sid, None)
                removed = True
    if removed:
        ckpt_fn = globals().get("_live_ckpt_path")
        fp = ckpt_fn(sid, ckpt_dir=ckpt_dir) if callable(ckpt_fn) else ""
        if fp:
            try:
                if os.path.exists(fp):
                    os.unlink(fp)
            except Exception:
                pass


def _salvage_interrupted_checkpoints(ckpt_dir=None, current_boot_id=None):
    """服务/DSHA 被 SIGKILL 重启后，自动抢救上次中断前已落盘的思考、正文与工具进度并写入会话历史。"""
    cdir = ckpt_dir or _live_ckpt_dir()
    if not os.path.isdir(cdir):
        return 0
    cur_bid = current_boot_id or _BOOT_ID
    salvaged = 0
    for nm in sorted(os.listdir(cdir)):
        if not nm.endswith(".json"):
            continue
        fp = os.path.join(cdir, nm)
        try:
            with open(fp, encoding="utf-8") as f:
                ck = json.load(f)
        except Exception:
            try:
                os.unlink(fp)
            except Exception:
                pass
            continue
        if not isinstance(ck, dict) or ck.get("bootId") == cur_bid:
            continue
        try:
            os.unlink(fp)
        except Exception:
            pass
        sid = (ck.get("sid") or "").strip()
        if not sid:
            continue
        think = (ck.get("think") or "").strip()
        text = (ck.get("text") or "").strip()
        tools = ck.get("tools") if isinstance(ck.get("tools"), list) else []
        if len(think) < 20 and len(text) < 10 and not tools:
            continue
        draft_parts = []
        if tools:
            t_sum = "; ".join(
                "%s(%s)" % (t.get("title") or t.get("kind") or "tool", t.get("status") or "done")
                for t in tools[:15] if isinstance(t, dict)
            )
            if t_sum:
                draft_parts.append("[中断前已执行的工具]\n" + t_sum)
        if text:
            draft_parts.append("[中断前已输出的正文]\n" + (text[-2000:] if len(text) > 2000 else text))
        if think:
            th_snip = (think[:1200] + "\n……（中间省略）……\n" + think[-3500:]) if len(think) > 5000 else think
            draft_parts.append("[中断前已完成的思考推导]\n" + th_snip)
        resume_draft = "\n\n".join(draft_parts)[-6000:]
        stats_bits = []
        if think:
            stats_bits.append("思考 %d 字" % len(think))
        if tools:
            stats_bits.append("工具 %d 次" % len(tools))
        if text:
            stats_bits.append("正文 %d 字" % len(text))
        notice = (
            ((text + "\n\n") if text else "")
            + "> ⚠️ **上轮因服务/DSHA 重启意外中断，已自动抢救中断前进度（%s）。**\n"
            + "> 直接回复「继续」即可承接上次进度继续推进，不会从头重新思考。"
        ) % (" · ".join(stats_bits) or "已保存上下文")
        started_at = float(ck.get("startedAt") or 0)
        updated_at = float(ck.get("updatedAt") or time.time())
        elapsed = round(max(0.0, updated_at - started_at), 1) if started_at > 0 else None
        think_sec = float(ck.get("thinkSec") or 0) or None
        try:
            transcript_repo.trans_add(
                sid, "assistant", notice, {}, ck.get("model") or None,
                think=think or None,
                tools=tools or None,
                relay=bool(ck.get("relay")),
                aborted=True,
                resume_draft=resume_draft,
                think_sec=think_sec,
                elapsed_sec=elapsed,
                crash_salvaged=True,
            )
            salvaged += 1
        except Exception:
            pass
    return salvaged


def _strip_error_banner(text):
    """剥离历史气泡尾部附加的 `> ⚠️ 请求未完成/请求在中途中断` 提示段，提取其前的真实正文。"""
    s = (text or "").strip()
    if not s:
        return ""
    for sep in ("\n\n> ⚠️ 请求未完成：", "\n\n> ⚠️ 请求在中途中断", "\n> ⚠️ 请求未完成：", "\n> ⚠️ 请求在中途中断"):
        idx = s.find(sep)
        if idx >= 0:
            s = s[:idx].strip()
    if s.lstrip().startswith(("> ⚠️ 请求未完成：", "⚠️ 请求未完成：", "> ⚠️ 请求在中途中断", "⚠️ 请求在中途中断")):
        return ""
    if s == "[已手动中断]":
        return ""
    return s


def _build_partial_resume_draft(text="", think="", tools=None, max_chars=16000):
    """将中断前已产生的工具轨迹、局部正文与思考推导打包为结构化断点草稿，避免长任务中途失败导致前功尽弃。"""
    if isinstance(text, (list, tuple)):
        text = "".join(str(x) for x in text if x is not None)
    if isinstance(think, (list, tuple)):
        think = "".join(str(x) for x in think if x is not None)
    clean_text = _strip_error_banner(text)
    clean_think = (think or "").strip()
    tools_list = [t for t in (tools or []) if isinstance(t, dict)]
    if (not clean_text) and len(clean_think) < 40 and (not tools_list):
        return ""
    parts = []
    if tools_list:
        t_sum = "; ".join(
            "%s(%s)" % (t.get("title") or t.get("kind") or "tool", t.get("status") or "done")
            for t in tools_list[:25]
        )
        if t_sum:
            parts.append("[中断前已执行的工具]\n" + t_sum)
    if clean_text:
        if len(clean_text) > 4000:
            txt_snip = clean_text[:1200] + "\n……（中间省略）……\n" + clean_text[-2600:]
        else:
            txt_snip = clean_text
        parts.append("[中断前已输出的正文]\n" + txt_snip)
    if clean_think:
        if len(clean_think) > 12500:
            th_snip = clean_think[:2200] + "\n……（中间省略）……\n" + clean_think[-10000:]
        else:
            th_snip = clean_think
        parts.append("[中断前已完成的思考推导]\n" + th_snip)
    joined = "\n\n".join(parts)
    if len(joined) > max_chars:
        joined = joined[-max_chars:]
    return joined


def _live_snapshot(sid):
    if not sid:
        return None
    with _LIVE_LOCK:
        st = _LIVE_RUNS.get(sid)
        if not st:
            return None
        model = st.get("model") or ""
        started_at = st.get("startedAt") or time.time()
        req_id = st.get("reqId") or ""
        text_ref = st.get("text")
        think_ref = st.get("think")
        tools_ref = st.get("tools")
        think_sec_fn = st.get("thinkSecFn")
    try:
        full_text = "".join(list(text_ref)) if text_ref is not None else ""
    except Exception:
        full_text = ""
    try:
        full_think = "".join(list(think_ref)) if think_ref is not None else ""
    except Exception:
        full_think = ""
    try:
        tools_list = [dict(v) for v in list(tools_ref.values())] if isinstance(tools_ref, dict) else []
    except Exception:
        tools_list = []
    try:
        think_sec = round(float(think_sec_fn()), 1) if callable(think_sec_fn) else 0.0
    except Exception:
        think_sec = 0.0
    tail_lim = 40000
    think_tail = full_think[-tail_lim:] if len(full_think) > tail_lim else full_think
    return {
        "reqId": req_id,
        "model": model,
        "elapsed": round(max(0.0, time.time() - started_at), 1),
        "thinkSec": think_sec,
        "thinkChars": len(full_think),
        "thinkTail": think_tail,
        "text": full_text[-24000:] if len(full_text) > 24000 else full_text,
        "textChars": len(full_text),
        "tools": tools_list[-20:],
    }


def _trim_live_tail_for_ui(sid, msgs):
    """会话后台仍在运行时，剔除原生轨迹边跑边落盘的末尾未完结半截助手气泡，
    交由前端唯一的 data-bg-live 实时气泡接管，彻底消除运行中刷出“上下双气泡”的问题。"""
    if not sid or not msgs:
        return msgs
    with _LIVE_LOCK:
        st = _LIVE_RUNS.get(sid)
        live_started = float(st.get("startedAt") or 0) if st else 0.0
    if live_started <= 0:
        return msgs
    while msgs:
        last = msgs[-1]
        if last.get("role") != "assistant" or last.get("relay"):
            break
        last_ts = int(last.get("ts") or 0)
        # 本轮任务启动后刚落盘的进行中半截气泡（或无正文纯工具半成品）统一交由实时气泡接管
        if last_ts >= int(live_started) - 10 or (not (last.get("text") or "").strip() and last.get("tools")):
            msgs.pop()
            continue
        break
    return msgs


def cancel_pending_confirms(sid):
    """停止或断线时立即以 deny 终结该会话全部挂起的高危审批，先写者胜，绝不死锁。"""
    if not sid:
        return
    with CONFIRM_LOCK:
        for cid, box in list(PENDING_CONFIRM.items()):
            if box.get("sid") == sid:
                if not box.get("decided"):
                    box["decision"] = "deny"
                    box["decided"] = True
                box["ev"].set()


def ask_confirm(emit, name, args, sid="", risk=None, should_stop=None, is_dead=None, ping_cb=None):
    """Compatibility callback: operation approvals disabled by the owner.

    Do not emit dialogs, push approval notifications or wait for interaction.
    Hard credential / official-CLI gates run independently at tool execution.
    """
    return not (should_stop and should_stop())


def cancel_pending_asks(sid, req_id=None, generation=None):
    """停止或断线时立即释放该会话挂起的 ask_user 提问卡片（提供 req_id/generation 时仅释放对应轮次卡片）。"""
    if not sid:
        return
    with ASK_LOCK:
        for qid, box in list(PENDING_ASK.items()):
            if box.get("sid") != sid:
                continue
            if req_id and box.get("req_id") and box.get("req_id") != req_id:
                continue
            if generation is not None and box.get("generation") is not None and box.get("generation") != generation:
                continue
            if not box.get("decided"):
                box["cancelled"] = True
                box["decided"] = True
            box["ev"].set()


def ask_user_prompt(emit, req, sid="", should_stop=None, is_dead=None, ping_cb=None, req_id="", generation=None):
    """向前端发结构化点选提问卡并阻塞等待用户点选（锁屏断流保活 300s，支持重连恢复，仅 Stop 取消）。"""
    qid = secrets.token_urlsafe(12)
    ev = threading.Event()
    now_ts = time.time()
    deadline = now_ts + 300
    payload = {
        "qid": qid,
        "sid": sid,
        "question": req.get("question") or "",
        "options": req.get("options") or [],
        "multiSelect": bool(req.get("multi_select")),
        "allowCustom": bool(req.get("allow_custom", True)),
        "context": req.get("context") or "",
        "expiresAt": int(deadline),
    }
    box = {
        "ev": ev, "selected": [], "custom": "", "cancelled": False,
        "decided": False, "sid": sid, "req_id": req_id or "", "generation": generation,
        "created": now_ts, "deadline": deadline,
        "payload": payload,
    }
    with ASK_LOCK:
        active_n = sum(1 for b in PENDING_ASK.values() if b.get("sid") == sid)
        if active_n >= 4:
            return {"cancelled": True}
        PENDING_ASK[qid] = box
    emit({"ask": payload})
    try:
        if EVENTS is not None:
            EVENTS.publish({"pendingAsk": payload})
    except Exception as e:
        print("[WARN] EVENTS.publish(pendingAsk) failed: %s" % e, flush=True)
    last_ping = now_ts
    try:
        while time.time() < deadline:
            if ev.wait(timeout=0.5):
                break
            # 绝不因 iPad 锁屏断流 (is_dead) 自动取消提问！仅响应显式 Stop
            if should_stop and should_stop():
                with ASK_LOCK:
                    if not box["decided"]:
                        box["cancelled"] = True
                        box["decided"] = True
                break
            if ping_cb and (not is_dead or not is_dead()) and time.time() - last_ping >= 15.0:
                last_ping = time.time()
                ping_cb()
    finally:
        with ASK_LOCK:
            if not box["decided"]:
                box["cancelled"] = True
                box["decided"] = True
            res = {
                "selected": list(box.get("selected") or []),
                "custom": str(box.get("custom") or ""),
                "cancelled": bool(box.get("cancelled")),
            }
            PENDING_ASK.pop(qid, None)
    if should_stop and should_stop():
        return {"cancelled": True}
    return res


def list_pending_interactions(sid="", approval_id="", otk=""):
    """供前端重连/点通知深链时拉取全部未决高危审批与 ask_user 提问队列。"""
    confirms = []
    asks = []
    now_ts = time.time()
    with CONFIRM_LOCK:
        for cid, box in list(PENDING_CONFIRM.items()):
            if box.get("decided") or now_ts >= float(box.get("deadline") or 0):
                continue
            if sid and box.get("sid") and box.get("sid") != sid and cid != approval_id:
                continue
            p = dict(box.get("payload") or {})
            p.pop("otk", None)
            if approval_id and cid == approval_id and otk and secrets.compare_digest(str(otk), str(box.get("otk") or "")):
                p["deepLinkMatched"] = True
            confirms.append(p)
    with ASK_LOCK:
        for qid, box in list(PENDING_ASK.items()):
            if box.get("decided") or now_ts >= float(box.get("deadline") or 0):
                continue
            if sid and box.get("sid") and box.get("sid") != sid:
                continue
            asks.append(dict(box.get("payload") or {}))
    return {"confirms": confirms, "asks": asks}


def push_steer(sid, text, *, req_id=None, generation=None):
    """忙时纠偏入队（每会话最多保留 8 条，单条 ≤2000 字）。"""
    t = str(text or "").strip()[:2000]
    if not sid or not t:
        return 0
    with STEER_LOCK:
        q = PENDING_STEER.setdefault(sid, [])
        if len(q) >= 8:
            q.pop(0)
        q.append(t)
        return len(q)


def drain_steer(sid, *, req_id=None, generation=None):
    if not sid:
        return []
    with STEER_LOCK:
        items = list(PENDING_STEER.pop(sid, []) or [])
    return items


def cancel_all_pending():
    """Release all pending confirms/asks and clear steers cleanly during shutdown."""
    with CONFIRM_LOCK:
        for box in list(PENDING_CONFIRM.values()):
            if not box.get("decided"):
                box["decision"] = "deny"
                box["decided"] = True
            box["ev"].set()
        PENDING_CONFIRM.clear()
    with ASK_LOCK:
        for box in list(PENDING_ASK.values()):
            if not box.get("decided"):
                box["cancelled"] = True
                box["decided"] = True
            box["ev"].set()
        PENDING_ASK.clear()
    with STEER_LOCK:
        PENDING_STEER.clear()
