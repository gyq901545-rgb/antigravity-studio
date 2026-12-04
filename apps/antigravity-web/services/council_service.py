"""Live Multi-Model Council Room service (AG-UI-aligned JSONL event stream + runner).

- Zero import-time side effects; never imports ``server``.
- Persists each council as append-only JSONL under ``<STATE_DIR>/councils/<id>.jsonl`` so both
  web-initiated councils and MCP ``relay_council`` runs stream identically over SSE and replay
  cleanly across reloads or device switches.
"""
from concurrent.futures import ThreadPoolExecutor
import json
import os
import re
import threading
import time
import uuid

import providers as providers_mod

_VALID_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")

_ACTIVE_LOCK = threading.Lock()
_ACTIVE_STOP_EVENTS = {}  # council_id -> threading.Event
_FILE_LOCKS_GUARD = threading.Lock()
_FILE_LOCKS = {}  # council_id -> threading.Lock

ROLE_PRESETS = {
    "balanced": [
        "核心分析员",
        "批判评审员",
        "方案综合员",
        "边界检查员",
        "用户体验官",
    ],
    "redblue": [
        "正方主建派（提出最优方案）",
        "红队挑刺官（专找漏洞与反例）",
        "务实落地派（权衡成本与可维护性）",
        "安全与边界审查员",
        "终审裁判",
    ],
    "arch": [
        "系统架构师",
        "性能与并发专家",
        "代码审查与测试专家",
        "安全与运维专家",
        "产品体验评审",
    ],
}


def councils_dir(state_dir):
    base = state_dir or "/root/.antigravity-web"
    d = os.path.join(base, "councils")
    os.makedirs(d, exist_ok=True)
    return d


def _council_path(state_dir, council_id):
    cid = str(council_id or "").strip()
    if not _VALID_ID_RE.fullmatch(cid):
        raise ValueError("无效议会 ID")
    root = os.path.realpath(councils_dir(state_dir))
    fp = os.path.realpath(os.path.join(root, cid + ".jsonl"))
    if not fp.startswith(root + os.sep):
        raise ValueError("非法议会路径")
    return fp


def _get_file_lock(council_id):
    with _FILE_LOCKS_GUARD:
        lk = _FILE_LOCKS.get(council_id)
        if lk is None:
            lk = threading.Lock()
            _FILE_LOCKS[council_id] = lk
        return lk


def _next_seq_unlocked(fp):
    if not os.path.isfile(fp):
        return 1
    cnt = 0
    try:
        with open(fp, "rb") as f:
            for _ in f:
                cnt += 1
    except OSError:
        return 1
    return cnt + 1


def append_event(state_dir, council_id, event_type, payload=None):
    """Thread-safe append of a single AG-UI-style event to a council JSONL log."""
    fp = _council_path(state_dir, council_id)
    lk = _get_file_lock(council_id)
    with lk:
        seq = _next_seq_unlocked(fp)
        ev = {
            "seq": seq,
            "ts": round(time.time(), 3),
            "type": str(event_type),
        }
        if isinstance(payload, dict):
            ev.update(payload)
        line = json.dumps(ev, ensure_ascii=False) + "\n"
        with open(fp, "a", encoding="utf-8") as f:
            f.write(line)
            f.flush()
        return ev


def read_events(state_dir, council_id, since_seq=0):
    """Read all events with ``seq > since_seq`` from a council JSONL file."""
    fp = _council_path(state_dir, council_id)
    if not os.path.isfile(fp):
        return []
    out = []
    try:
        with open(fp, "r", encoding="utf-8", errors="replace") as f:
            for raw in f:
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    ev = json.loads(raw)
                except Exception:
                    continue
                if isinstance(ev, dict) and int(ev.get("seq") or 0) > since_seq:
                    out.append(ev)
    except OSError:
        return []
    return out


def _usage_total_tokens(usage):
    if not isinstance(usage, dict):
        return 0
    tot = usage.get("total_tokens")
    if isinstance(tot, (int, float)) and tot > 0:
        return int(tot)
    inp = usage.get("prompt_tokens") or usage.get("input_tokens") or 0
    out = usage.get("completion_tokens") or usage.get("output_tokens") or 0
    try:
        return int(inp) + int(out)
    except Exception:
        return 0


def build_snapshot(events, council_id=""):
    """Fold an append-only event list into a structured Council snapshot."""
    snap = {
        "councilId": council_id,
        "topic": "",
        "context": "",
        "sessionId": "",
        "preset": "balanced",
        "roundsPlanned": 2,
        "members": [],
        "status": "running",
        "currentRound": 0,
        "rounds": [],
        "interjections": [],
        "createdAt": 0,
        "updatedAt": 0,
        "totalTokens": 0,
        "totalDurationMs": 0,
        "lastSeq": 0,
    }
    rounds_map = {}

    def _ensure_round(rnum):
        rnum = int(rnum or 1)
        r = rounds_map.get(rnum)
        if r is None:
            r = {
                "round": rnum,
                "kind": "independent",
                "label": f"第 {rnum} 轮",
                "prompt": "",
                "startedAt": 0,
                "finishedAt": 0,
                "members": {},
            }
            rounds_map[rnum] = r
            snap["rounds"].append(r)
        return r

    def _ensure_member(r_obj, mid):
        k = str(mid)
        m = r_obj["members"].get(k)
        if m is None:
            m = {
                "memberId": k,
                "status": "pending",
                "text": "",
                "think": "",
                "durationMs": 0,
                "usage": {},
                "tokens": 0,
                "error": "",
            }
            r_obj["members"][k] = m
        return m

    for ev in events:
        seq = int(ev.get("seq") or 0)
        ts = float(ev.get("ts") or 0)
        if seq > snap["lastSeq"]:
            snap["lastSeq"] = seq
        if ts > snap["updatedAt"]:
            snap["updatedAt"] = ts
        et = ev.get("type")
        if et == "COUNCIL_CREATED":
            snap["councilId"] = ev.get("councilId") or snap["councilId"]
            snap["topic"] = ev.get("topic") or ""
            snap["context"] = ev.get("context") or ""
            snap["sessionId"] = ev.get("sessionId") or ""
            snap["preset"] = ev.get("preset") or "balanced"
            snap["roundsPlanned"] = int(ev.get("roundsPlanned") or 1)
            snap["members"] = list(ev.get("members") or [])
            snap["createdAt"] = float(ev.get("createdAt") or ts)
            snap["status"] = "running"
        elif et == "ROUND_STARTED":
            r = _ensure_round(ev.get("round"))
            r["kind"] = ev.get("kind") or r["kind"]
            r["label"] = ev.get("label") or r["label"]
            if ev.get("prompt"):
                r["prompt"] = ev.get("prompt")
            r["startedAt"] = ts
            snap["currentRound"] = max(snap["currentRound"], r["round"])
            snap["status"] = "running"
        elif et == "MEMBER_STATUS":
            r = _ensure_round(ev.get("round"))
            m = _ensure_member(r, ev.get("memberId"))
            if ev.get("status"):
                m["status"] = ev["status"]
            if ev.get("error"):
                m["error"] = ev["error"]
            if ev.get("durationMs"):
                m["durationMs"] = int(ev["durationMs"])
        elif et == "TEXT_DELTA":
            r = _ensure_round(ev.get("round"))
            m = _ensure_member(r, ev.get("memberId"))
            if m["status"] in ("pending", "thinking"):
                m["status"] = "streaming"
            delta = str(ev.get("delta") or "")
            if ev.get("kind") == "think":
                m["think"] += delta
            else:
                m["text"] += delta
        elif et == "MEMBER_DONE":
            r = _ensure_round(ev.get("round"))
            m = _ensure_member(r, ev.get("memberId"))
            ok = bool(ev.get("ok", True))
            m["status"] = "done" if ok else "error"
            if ev.get("text"):
                m["text"] = str(ev["text"])
            if ev.get("think"):
                m["think"] = str(ev["think"])
            if ev.get("error"):
                m["error"] = str(ev["error"])
            m["durationMs"] = int(ev.get("durationMs") or m["durationMs"] or 0)
            usage = ev.get("usage") if isinstance(ev.get("usage"), dict) else {}
            m["usage"] = usage
            toks = _usage_total_tokens(usage)
            if toks > m["tokens"]:
                snap["totalTokens"] += (toks - m["tokens"])
                m["tokens"] = toks
        elif et == "ROUND_DONE":
            r = _ensure_round(ev.get("round"))
            r["finishedAt"] = ts
        elif et == "USER_INTERJECTION":
            snap["interjections"].append({
                "seq": seq,
                "ts": ts,
                "text": str(ev.get("text") or ""),
                "targetIds": list(ev.get("targetIds") or []),
                "mode": str(ev.get("mode") or "queue"),
                "afterRound": int(ev.get("afterRound") or snap["currentRound"] or 0),
            })
        elif et == "COUNCIL_DONE":
            snap["status"] = ev.get("status") or "done"
            if ev.get("totalDurationMs"):
                snap["totalDurationMs"] = int(ev["totalDurationMs"])
            if ev.get("totalTokens"):
                snap["totalTokens"] = max(snap["totalTokens"], int(ev["totalTokens"]))

    # Mark stale orphan runs (>15 min with no updates and not tracked in-process) as done/interrupted
    if snap["status"] == "running" and snap["updatedAt"] > 0:
        with _ACTIVE_LOCK:
            in_proc = snap["councilId"] in _ACTIVE_STOP_EVENTS
        if not in_proc and (time.time() - snap["updatedAt"]) > 900:
            snap["status"] = "interrupted"

    snap["rounds"].sort(key=lambda x: x["round"])
    return snap


def get_council_snapshot(state_dir, council_id):
    fp = _council_path(state_dir, council_id)
    if not os.path.isfile(fp):
        return None
    events = read_events(state_dir, council_id, since_seq=0)
    return build_snapshot(events, council_id=council_id)


def list_councils(state_dir, limit=30):
    d = councils_dir(state_dir)
    entries = []
    try:
        for fn in os.listdir(d):
            if not fn.endswith(".jsonl"):
                continue
            cid = fn[:-6]
            if not _VALID_ID_RE.fullmatch(cid):
                continue
            fp = os.path.join(d, fn)
            try:
                mt = os.path.getmtime(fp)
            except OSError:
                continue
            entries.append((mt, cid))
    except OSError:
        return []
    entries.sort(key=lambda x: x[0], reverse=True)
    out = []
    for _mt, cid in entries[: max(1, min(int(limit or 30), 100))]:
        snap = get_council_snapshot(state_dir, cid)
        if not snap:
            continue
        cur_r = snap["rounds"][-1] if snap["rounds"] else None
        done_cnt = 0
        total_cnt = len(snap["members"])
        if cur_r:
            done_cnt = sum(
                1 for mv in cur_r["members"].values()
                if mv.get("status") in ("done", "error")
            )
            if cur_r.get("kind") == "synthesis":
                total_cnt = 1
        out.append({
            "councilId": snap["councilId"],
            "topic": snap["topic"],
            "sessionId": snap["sessionId"],
            "preset": snap["preset"],
            "status": snap["status"],
            "currentRound": snap["currentRound"],
            "roundsPlanned": snap["roundsPlanned"],
            "doneCount": done_cnt,
            "memberCount": total_cnt,
            "members": snap["members"],
            "totalTokens": snap["totalTokens"],
            "createdAt": snap["createdAt"],
            "updatedAt": snap["updatedAt"],
        })
    return out


def is_council_running(council_id):
    with _ACTIVE_LOCK:
        return council_id in _ACTIVE_STOP_EVENTS


def stop_council(council_id):
    with _ACTIVE_LOCK:
        ev = _ACTIVE_STOP_EVENTS.get(council_id)
    if ev is not None:
        ev.set()
        return True
    return False


def _read_unconsumed_interjections(state_dir, council_id, after_seq=0):
    evs = read_events(state_dir, council_id, since_seq=after_seq)
    out = []
    max_seq = after_seq
    for ev in evs:
        s = int(ev.get("seq") or 0)
        if s > max_seq:
            max_seq = s
        if ev.get("type") == "USER_INTERJECTION" and str(ev.get("text") or "").strip():
            out.append({
                "seq": s,
                "text": str(ev.get("text") or "").strip(),
                "targetIds": list(ev.get("targetIds") or []),
                "mode": str(ev.get("mode") or "queue"),
            })
    return out, max_seq


def interject_council(state_dir, providers_list, council_id, *, text, target_ids=None, mode="queue"):
    """Allow the user to interject mid-discussion (queue for next round or interrupt & steer).

    If the council is already idle, immediately launches a follow-up round.
    """
    text = str(text or "").strip()
    if not text:
        raise ValueError("请输入插话内容")
    snap = get_council_snapshot(state_dir, council_id)
    if not snap:
        raise ValueError("议会记录不存在")
    clean_mode = "interrupt" if str(mode or "").lower() == "interrupt" else "queue"
    tids = [str(x) for x in (target_ids or []) if x]

    if not is_council_running(council_id):
        rnd = followup_council(state_dir, providers_list, council_id, prompt=text, target_ids=tids)
        return {"ok": True, "action": "followup", "round": rnd}

    ev = append_event(state_dir, council_id, "USER_INTERJECTION", {
        "text": text[:2000],
        "targetIds": tids,
        "mode": clean_mode,
        "afterRound": int(snap.get("currentRound") or 1),
    })

    if clean_mode == "interrupt":
        stop_council(council_id)

        def _restart_after_stop():
            deadline = time.monotonic() + 8.0
            while is_council_running(council_id) and time.monotonic() < deadline:
                time.sleep(0.1)
            if not is_council_running(council_id):
                try:
                    followup_council(state_dir, providers_list, council_id, prompt=text, target_ids=tids)
                except Exception:
                    pass

        threading.Thread(target=_restart_after_stop, daemon=True, name=f"council-int-{council_id}").start()
        return {"ok": True, "action": "interrupted", "seq": ev["seq"]}

    return {"ok": True, "action": "queued", "seq": ev["seq"]}


def _call_provider_streaming(provider, model, messages, *, effort=None, timeout=150, should_stop=None, on_delta=None, on_think=None):
    """Stream a single completion across OpenAI Chat / Responses / Anthropic with delta callbacks."""
    kind = (provider.get("kind") or "openai").lower()
    api_mode = (provider.get("api") or "chat").lower()
    base = providers_mod._norm_base(provider.get("base")) if hasattr(providers_mod, "_norm_base") else (provider.get("base") or "").rstrip("/")
    key = provider.get("key") or ""
    acc_text, acc_think = [], []

    def _emit_t(chunk):
        if not chunk:
            return
        acc_text.append(chunk)
        if on_delta:
            try:
                on_delta(chunk)
            except Exception:
                pass

    def _emit_th(chunk):
        if not chunk:
            return
        acc_think.append(chunk)
        if on_think:
            try:
                on_think(chunk)
            except Exception:
                pass

    if kind == "openai" and api_mode == "responses":
        url = base + "/v1/responses"
        hdr = {
            "content-type": "application/json",
            "authorization": "Bearer " + key,
            "user-agent": provider.get("ua") or providers_mod.UA,
            "accept": "text/event-stream",
        }
        if provider.get("originator"):
            hdr["originator"] = provider["originator"]
        sys_parts = [m["content"] for m in messages if m.get("role") == "system" and m.get("content")]
        inp = []
        for m in messages:
            if m.get("role") == "system":
                continue
            role = m.get("role")
            txt_type = "output_text" if role == "assistant" else "input_text"
            inp.append({"role": role, "content": [{"type": txt_type, "text": str(m.get("content") or "")}]})
        body = {"model": model, "input": inp, "stream": True, "store": False}
        if sys_parts:
            body["instructions"] = "\n\n".join(sys_parts)
        if effort and effort not in ("standard", "none"):
            body["reasoning"] = {"effort": effort}
        if hasattr(providers_mod, "_apply_surplus_controls"):
            providers_mod._apply_surplus_controls(provider, body=body, hdr=hdr)
        text, _calls, usage = providers_mod._responses_stream(
            url, hdr, body, _emit_t, _emit_th, timeout=timeout, should_stop=should_stop,
        )
        return (text or "".join(acc_text)), "".join(acc_think), (usage or {})

    body = providers_mod.build_payload(provider, model, messages)
    if kind == "openai":
        body["stream_options"] = {"include_usage": True}
        if effort and effort not in ("standard", "none"):
            body["reasoning_effort"] = effort
    usage = providers_mod.stream_upstream(
        provider, body, _emit_t, _emit_th, timeout=timeout, should_stop=should_stop,
    )
    return "".join(acc_text), "".join(acc_think), (usage or {})


def _make_coalesced_emitter(state_dir, council_id, round_num, member_id, kind="text", interval=0.08):
    buf = []
    last_flush = [time.monotonic()]
    lock = threading.Lock()

    def _flush(force=False):
        with lock:
            if not buf:
                return
            now = time.monotonic()
            if not force and (now - last_flush[0]) < interval and sum(len(x) for x in buf) < 120:
                return
            chunk = "".join(buf)
            buf.clear()
            last_flush[0] = now
        append_event(state_dir, council_id, "TEXT_DELTA", {
            "round": round_num,
            "memberId": member_id,
            "kind": kind,
            "delta": chunk,
        })

    def emit(piece):
        if not piece:
            return
        with lock:
            buf.append(piece)
        _flush(force=False)

    return emit, lambda: _flush(force=True)


def _resolve_targets(providers_list, raw_targets, preset="balanced"):
    roles = ROLE_PRESETS.get(preset) or ROLE_PRESETS["balanced"]
    by_id = {p.get("id"): p for p in (providers_list or []) if isinstance(p, dict) and p.get("id")}
    resolved = []
    for idx, t in enumerate((raw_targets or [])[:5]):
        if not isinstance(t, dict):
            continue
        pid = str(t.get("provider") or "").strip()
        mdl = str(t.get("model") or "").strip()
        pr = by_id.get(pid)
        if not pr or not mdl:
            continue
        mm = (pr.get("modelMeta") or {}).get(mdl) or {}
        label = mm.get("name") or mdl
        role = str(t.get("role") or "").strip() or roles[idx % len(roles)]
        resolved.append({
            "id": f"m{idx + 1}",
            "idx": idx + 1,
            "provider": pr,
            "providerId": pid,
            "providerName": pr.get("displayName") or pr.get("name") or pid,
            "model": mdl,
            "label": label,
            "role": role,
            "effort": t.get("effort") or None,
        })
    return resolved


def _run_member_turn(state_dir, council_id, round_num, item, messages, stop_ev, timeout=150):
    mid = item["id"]
    t0 = time.monotonic()
    append_event(state_dir, council_id, "MEMBER_STATUS", {
        "round": round_num,
        "memberId": mid,
        "status": "thinking",
    })
    emit_t, flush_t = _make_coalesced_emitter(state_dir, council_id, round_num, mid, kind="text")
    emit_th, flush_th = _make_coalesced_emitter(state_dir, council_id, round_num, mid, kind="think")
    try:
        text, think, usage = _call_provider_streaming(
            item["provider"], item["model"], messages,
            effort=item.get("effort"),
            timeout=timeout,
            should_stop=lambda: stop_ev.is_set(),
            on_delta=emit_t,
            on_think=emit_th,
        )
        flush_th()
        flush_t()
        dur_ms = int((time.monotonic() - t0) * 1000)
        append_event(state_dir, council_id, "MEMBER_DONE", {
            "round": round_num,
            "memberId": mid,
            "ok": True,
            "text": text[:12000],
            "think": think[:4000] if think else "",
            "durationMs": dur_ms,
            "usage": usage or {},
        })
        return {"id": mid, "ok": True, "text": text, "usage": usage or {}, "durationMs": dur_ms}
    except Exception as exc:
        flush_th()
        flush_t()
        dur_ms = int((time.monotonic() - t0) * 1000)
        err_msg = "已手动停止" if stop_ev.is_set() else str(exc)[:260]
        append_event(state_dir, council_id, "MEMBER_DONE", {
            "round": round_num,
            "memberId": mid,
            "ok": False,
            "error": err_msg,
            "durationMs": dur_ms,
            "usage": {},
        })
        return {"id": mid, "ok": False, "text": "", "error": err_msg, "usage": {}, "durationMs": dur_ms}


def start_council(state_dir, providers_list, *, topic, targets, rounds=2, preset="balanced", context="", session_id="", synthesize=True):
    """Create a council record and execute its streaming rounds in a background thread."""
    topic = str(topic or "").strip()
    if not topic:
        raise ValueError("请输入讨论议题")
    resolved = _resolve_targets(providers_list, targets, preset=preset)
    if len(resolved) < 1:
        raise ValueError("请至少选择 1 个可用中转站模型")
    rounds_planned = 2 if int(rounds or 1) >= 2 else 1
    council_id = "c_" + time.strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6]

    members_meta = [
        {
            "id": x["id"],
            "provider": x["providerId"],
            "providerName": x["providerName"],
            "model": x["model"],
            "label": x["label"],
            "role": x["role"],
        }
        for x in resolved
    ]
    append_event(state_dir, council_id, "COUNCIL_CREATED", {
        "councilId": council_id,
        "topic": topic[:4000],
        "context": str(context or "")[:12000],
        "sessionId": str(session_id or ""),
        "preset": preset if preset in ROLE_PRESETS else "balanced",
        "roundsPlanned": rounds_planned,
        "members": members_meta,
        "createdAt": round(time.time(), 3),
    })

    stop_ev = threading.Event()
    with _ACTIVE_LOCK:
        _ACTIVE_STOP_EVENTS[council_id] = stop_ev

    def _worker():
        t_all = time.monotonic()
        total_tokens = 0
        consumed_seq = 0
        try:
            base_user = topic + (("\n\n=== 背景上下文 ===\n" + str(context or "")[:12000]) if context else "")
            # Round 1: parallel independent first opinions
            append_event(state_dir, council_id, "ROUND_STARTED", {
                "round": 1,
                "kind": "independent",
                "label": "第 1 轮 · 独立初见",
                "prompt": topic[:2000],
            })
            with ThreadPoolExecutor(max_workers=len(resolved)) as ex:
                futs = []
                for item in resolved:
                    sys_p = f"你的角色是「{item['role']}」。请独立、犀利、务实地给出你的分析与建议（简体中文，条理清晰，直击重点）。"
                    msgs = [{"role": "system", "content": sys_p}, {"role": "user", "content": base_user}]
                    futs.append((item, ex.submit(_run_member_turn, state_dir, council_id, 1, item, msgs, stop_ev)))
                r1_results = {}
                for item, fut in futs:
                    res = fut.result()
                    r1_results[item["id"]] = res
                    total_tokens += _usage_total_tokens(res.get("usage"))
            append_event(state_dir, council_id, "ROUND_DONE", {"round": 1})

            r2_results = {}
            ok_r1 = [item for item in resolved if (r1_results.get(item["id"]) or {}).get("ok")]
            if not stop_ev.is_set() and rounds_planned >= 2 and len(ok_r1) >= 2:
                queued_r1, consumed_seq = _read_unconsumed_interjections(state_dir, council_id, consumed_seq)
                interject_note = ""
                if queued_r1:
                    interject_note = "\n\n=== 用户在讨论中实时插话补充（请务必优先回应） ===\n" + "\n".join(
                        "- " + x["text"] for x in queued_r1
                    )
                append_event(state_dir, council_id, "ROUND_STARTED", {
                    "round": 2,
                    "kind": "critique",
                    "label": "第 2 轮 · 匿名交叉评审" + ("（已融入用户插话）" if queued_r1 else ""),
                })
                labels_anon = ["候选 A", "候选 B", "候选 C", "候选 D", "候选 E"]
                with ThreadPoolExecutor(max_workers=len(ok_r1)) as ex:
                    futs = []
                    for item in ok_r1:
                        peers = []
                        for j, peer in enumerate(ok_r1):
                            if peer["id"] == item["id"]:
                                continue
                            ptxt = (r1_results[peer["id"]].get("text") or "")[:3000]
                            peers.append(f"【{labels_anon[j % len(labels_anon)]}（{peer['role']}）】\n{ptxt}")
                        r2_user = (
                            "以下是其他匿名模型对同一议题的第 1 轮意见：\n\n" +
                            "\n\n---\n\n".join(peers) +
                            interject_note +
                            "\n\n请基于你自己的第 1 轮结论：\n1. 指出同行的盲区、错误或更优视角；\n2. 修正你自己的不足；\n3. 给出收敛后的精炼结论。"
                        )
                        sys_p = f"你的角色是「{item['role']}」。现在进入第 2 轮匿名交叉评审，请客观锋利、实事求是。"
                        msgs = [
                            {"role": "system", "content": sys_p},
                            {"role": "user", "content": base_user},
                            {"role": "assistant", "content": (r1_results[item["id"]].get("text") or "")[:4000]},
                            {"role": "user", "content": r2_user},
                        ]
                        futs.append((item, ex.submit(_run_member_turn, state_dir, council_id, 2, item, msgs, stop_ev)))
                    for item, fut in futs:
                        res = fut.result()
                        r2_results[item["id"]] = res
                        total_tokens += _usage_total_tokens(res.get("usage"))
                append_event(state_dir, council_id, "ROUND_DONE", {"round": 2})

            # Synthesis round (Chairman) when >= 2 models participated and not stopped
            if synthesize and not stop_ev.is_set() and len(ok_r1) >= 2:
                queued_syn, consumed_seq = _read_unconsumed_interjections(state_dir, council_id, consumed_seq)
                syn_interject = ""
                if queued_syn:
                    syn_interject = "\n\n=== 用户最新插话要求 ===\n" + "\n".join("- " + x["text"] for x in queued_syn)
                chair = ok_r1[0]
                syn_round = 3 if r2_results else 2
                append_event(state_dir, council_id, "ROUND_STARTED", {
                    "round": syn_round,
                    "kind": "synthesis",
                    "label": f"主席裁决 · {chair['label']}",
                })
                final_pool = r2_results if r2_results else r1_results
                summary_blocks = []
                for item in ok_r1:
                    txt = ((final_pool.get(item["id"]) or r1_results.get(item["id"]) or {}).get("text") or "")[:3200]
                    summary_blocks.append(f"### {item['label']}（{item['role']}）\n{txt}")
                syn_prompt = (
                    f"原始议题：{topic}\n\n"
                    "以下是各方模型最终陈述：\n\n" + "\n\n".join(summary_blocks) +
                    syn_interject +
                    "\n\n请作为议会主席输出结构化裁决（简体中文）：\n"
                    "1. **核心共识**（各方一致认同的要点）\n"
                    "2. **关键分歧**（谁和谁有分歧，各自依据是什么）\n"
                    "3. **最终拍板建议**（清晰可执行的结论）"
                )
                syn_msgs = [
                    {"role": "system", "content": "你是多模型议会主席，请公正、凝练地汇总共识、分歧与最终建议。"},
                    {"role": "user", "content": syn_prompt},
                ]
                res_syn = _run_member_turn(state_dir, council_id, syn_round, chair, syn_msgs, stop_ev)
                total_tokens += _usage_total_tokens(res_syn.get("usage"))
                append_event(state_dir, council_id, "ROUND_DONE", {"round": syn_round})

            # If the user queued an interjection during the final round, automatically run a follow-up round!
            if not stop_ev.is_set():
                tail_q, consumed_seq = _read_unconsumed_interjections(state_dir, council_id, consumed_seq)
                tail_q = [x for x in tail_q if x.get("mode") != "interrupt"]
                if tail_q:
                    tail_prompt = "\n".join(x["text"] for x in tail_q)
                    want_ids = set()
                    for x in tail_q:
                        want_ids.update(x.get("targetIds") or [])
                    tail_targets = [it for it in resolved if (not want_ids or it["id"] in want_ids)] or resolved
                    next_r = (3 if r2_results else 2) + (1 if (synthesize and len(ok_r1) >= 2) else 0)
                    append_event(state_dir, council_id, "ROUND_STARTED", {
                        "round": next_r,
                        "kind": "followup",
                        "label": f"第 {next_r} 轮 · 回应用户插话",
                        "prompt": tail_prompt[:2000],
                    })
                    final_pool = r2_results if r2_results else r1_results
                    brief = "\n\n".join(
                        f"- {it['label']}: {((final_pool.get(it['id']) or {}).get('text') or '')[:1200]}"
                        for it in ok_r1
                    )
                    with ThreadPoolExecutor(max_workers=len(tail_targets)) as ex:
                        futs = []
                        for it in tail_targets:
                            msgs = [
                                {"role": "system", "content": f"你的角色是「{it['role']}」。用户刚刚在讨论室中插话，请结合前序讨论直接回应（简体中文）。"},
                                {"role": "user", "content": f"原始议题：{topic}\n\n前序要点：\n{brief}\n\n用户最新插话：\n{tail_prompt}"},
                            ]
                            futs.append((it, ex.submit(_run_member_turn, state_dir, council_id, next_r, it, msgs, stop_ev)))
                        for _it, fut in futs:
                            res = fut.result()
                            total_tokens += _usage_total_tokens(res.get("usage"))
                    append_event(state_dir, council_id, "ROUND_DONE", {"round": next_r})

            status = "stopped" if stop_ev.is_set() else "done"
            append_event(state_dir, council_id, "COUNCIL_DONE", {
                "status": status,
                "totalDurationMs": int((time.monotonic() - t_all) * 1000),
                "totalTokens": total_tokens,
            })
        except Exception as exc:
            append_event(state_dir, council_id, "COUNCIL_DONE", {
                "status": "error",
                "error": str(exc)[:260],
                "totalDurationMs": int((time.monotonic() - t_all) * 1000),
                "totalTokens": total_tokens,
            })
        finally:
            with _ACTIVE_LOCK:
                _ACTIVE_STOP_EVENTS.pop(council_id, None)

    threading.Thread(target=_worker, daemon=True, name=f"council-{council_id}").start()
    return council_id


def followup_council(state_dir, providers_list, council_id, *, prompt, target_ids=None):
    """Run a user interjection / follow-up round in an existing council."""
    prompt = str(prompt or "").strip()
    if not prompt:
        raise ValueError("请输入追问内容")
    if is_council_running(council_id):
        raise ValueError("当前议会仍在发言中，请等待本轮结束或先停止")
    snap = get_council_snapshot(state_dir, council_id)
    if not snap:
        raise ValueError("议会记录不存在")

    want_ids = set(str(x) for x in (target_ids or []) if x)
    raw_targets = []
    for m in snap.get("members") or []:
        if want_ids and m.get("id") not in want_ids:
            continue
        raw_targets.append({
            "provider": m.get("provider"),
            "model": m.get("model"),
            "role": m.get("role"),
            "origId": m.get("id"),
        })
    by_id = {p.get("id"): p for p in (providers_list or []) if isinstance(p, dict) and p.get("id")}
    resolved = []
    for t in raw_targets:
        pr = by_id.get(t["provider"])
        if not pr:
            continue
        mm = (pr.get("modelMeta") or {}).get(t["model"]) or {}
        resolved.append({
            "id": t["origId"],
            "provider": pr,
            "providerId": t["provider"],
            "providerName": pr.get("displayName") or pr.get("name") or t["provider"],
            "model": t["model"],
            "label": mm.get("name") or t["model"],
            "role": t["role"],
            "effort": None,
        })
    if not resolved:
        raise ValueError("找不到可用的原参会模型（请检查中转站配置）")

    next_round = (snap["rounds"][-1]["round"] + 1) if snap["rounds"] else 1
    prior_digest = []
    for r in snap["rounds"][-2:]:
        lines = [f"【{r.get('label') or ('第 ' + str(r['round']) + ' 轮')}】"]
        for mid, mv in (r.get("members") or {}).items():
            m_meta = next((x for x in snap["members"] if x["id"] == mid), {})
            if mv.get("text"):
                lines.append(f"- {m_meta.get('label') or mid}: {mv['text'][:1400]}")
        prior_digest.append("\n".join(lines))
    history_blob = "\n\n".join(prior_digest)

    stop_ev = threading.Event()
    with _ACTIVE_LOCK:
        _ACTIVE_STOP_EVENTS[council_id] = stop_ev

    def _worker():
        t_all = time.monotonic()
        total_tokens = int(snap.get("totalTokens") or 0)
        try:
            label = f"第 {next_round} 轮 · 用户插话追问"
            if want_ids:
                names = [x["label"] for x in resolved]
                label += "（@" + ", ".join(names[:3]) + "）"
            append_event(state_dir, council_id, "ROUND_STARTED", {
                "round": next_round,
                "kind": "followup",
                "label": label,
                "prompt": prompt[:2000],
            })
            with ThreadPoolExecutor(max_workers=len(resolved)) as ex:
                futs = []
                for item in resolved:
                    sys_p = f"你的角色是「{item['role']}」。用户刚刚在多模型讨论室中插话追问，请结合之前的讨论记录直接回应用户的新问题（简体中文，简洁有力）。"
                    user_msg = (
                        f"原始议题：{snap.get('topic') or ''}\n\n"
                        f"=== 前序讨论纪要 ===\n{history_blob[:12000]}\n\n"
                        f"=== 用户最新追问 ===\n{prompt}"
                    )
                    msgs = [{"role": "system", "content": sys_p}, {"role": "user", "content": user_msg}]
                    futs.append((item, ex.submit(_run_member_turn, state_dir, council_id, next_round, item, msgs, stop_ev)))
                for _item, fut in futs:
                    res = fut.result()
                    total_tokens += _usage_total_tokens(res.get("usage"))
            append_event(state_dir, council_id, "ROUND_DONE", {"round": next_round})
            append_event(state_dir, council_id, "COUNCIL_DONE", {
                "status": "stopped" if stop_ev.is_set() else "done",
                "totalDurationMs": int((time.monotonic() - t_all) * 1000),
                "totalTokens": total_tokens,
            })
        except Exception as exc:
            append_event(state_dir, council_id, "COUNCIL_DONE", {
                "status": "error",
                "error": str(exc)[:260],
                "totalDurationMs": int((time.monotonic() - t_all) * 1000),
                "totalTokens": total_tokens,
            })
        finally:
            with _ACTIVE_LOCK:
                _ACTIVE_STOP_EVENTS.pop(council_id, None)

    threading.Thread(target=_worker, daemon=True, name=f"council-fu-{council_id}").start()
    return next_round
