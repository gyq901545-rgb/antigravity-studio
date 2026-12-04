"""Chat, streaming SSE, sessions, transcripts, checkpoints, interactions & relay prompt routes (Phase 3b).

Strictly zero import-time side effects. Never imports ``server``.
Preserves 39ddaab subagent keepalive and B4 turn-ownership / safe-takeover invariants.
"""
import json
import os
import queue
import time
import traceback
import uuid
from urllib.parse import parse_qs, urlparse

from session_titles import safe_session_title

from routes import UNHANDLED


def _check_admission(ctx):
    app = ctx.get("APP")
    if app is not None and hasattr(app, "check_chat_admission"):
        return app.check_chat_admission()
    return True, ""


def handle_prompt(h, ctx):
    b = h._body()
    ok_admit, admit_err = _check_admission(ctx)
    if not ok_admit:
        return h._json(503, {"error": admit_err, "reloading": True})
    sid = b.get("session")
    if sid and ctx.trans_load_meta(sid).get("taskSpaceId"):
        return h._json(409, {"error": "独立子空间只允许已选中转路由，未调用官方模型"})
    text = b.get("text") or ""
    files = b.get("files") or []
    chat_mode = (b.get("mode") or "agent").strip().lower()
    use_council = bool(b.get("council"))
    if not sid:
        return h._json(400, {"error": "缺少 session"})
    _rtctl = ctx.get("rtctl")
    acp = ctx.ACP
    live_req_id = "p" + uuid.uuid4().hex[:10]
    if _rtctl is not None:
        _rtctl.wait_session_stopped_idle(sid, timeout=2.5)
        ev_acp_stop, busy_acp_rid = _rtctl.try_register_exclusive(live_req_id, sid)
        if ev_acp_stop is None:
            return h._json(409, {
                "error": "当前会话已有任务正在运行中（%s），请等待完成或先点击停止" % busy_acp_rid,
                "activeReqId": busy_acp_rid,
                "session": sid,
            })
    if hasattr(acp, "active_lock") and hasattr(acp, "active_prompts"):
        with acp.active_lock:
            if sid in acp.active_prompts:
                if _rtctl is not None:
                    _rtctl.unregister(live_req_id)
                return h._json(409, {"error": "当前会话官方任务仍在运行中，请等待完成或先点击停止", "session": sid})
    original_user_text = text
    try:
        attachment_turn = ctx.attachments_mod.assemble(
            ctx.trans_messages_for_ui(sid), files, text, upload_dir=ctx.UPLOAD_DIR,
            allowed=ctx._is_allowed_attachment_path, vision=True, chat_only=chat_mode == "chat",
        )
        user_files = attachment_turn["user_files"]
        blocks = ctx.attachments_mod.acp_blocks(attachment_turn)
        text = ctx.attachments_mod.prompt_text(text, attachment_turn)
    except Exception as exc:
        if _rtctl is not None:
            _rtctl.unregister(live_req_id)
        return h._json(400, {"error": "附件装配失败，未发送请求，请重试：%s" % type(exc).__name__})
    auto_compacted_info = None
    try:
        td_pre = ctx.trans_load(sid)
        if td_pre.get("acpAutoCompactArmed"):
            raw_pre = ctx._clean_history_for_compact(sid)
            rec_pre = ctx.compress_mod.get_valid_record(sid, raw_pre)
            if rec_pre and float(rec_pre.get("at") or 0) > float(td_pre.get("acpLastCompactedAt") or 0):
                ctx._rebind_acp_with_compacted(
                    sid,
                    rec_pre["summary"],
                    rec_pre.get("archive") or "",
                    rec_pre["covered"],
                    max(0, len(raw_pre) - int(rec_pre["covered"])),
                    model=b.get("model") or td_pre.get("preferredModel"),
                    compacted_at=rec_pre.get("at"),
                    active_req_id=live_req_id,
                )
                auto_compacted_info = {
                    "chars": len(rec_pre["summary"]),
                    "dropped": int(rec_pre["covered"]),
                    "kept": max(0, len(raw_pre) - int(rec_pre["covered"])),
                    "archive": rec_pre.get("archive") or "",
                    "mode": "acp_auto",
                }
    except Exception as exc:
        reason = str(exc) if isinstance(exc, ValueError) else "官方交接预检未通过，保留原会话"
        with ctx._TRANS_LOCK:
            td_def = ctx.trans_load(sid)
            if td_def.get("acpCompactDeferred") != reason:
                auto_compacted_info = {"deferred": True, "reason": reason}
            td_def["acpCompactDeferred"] = reason
            ctx.trans_save(sid, td_def)

    try:
        req_model = (b.get("model") or "").strip()
        acp_sid, just_bridged = ctx._ensure_or_bridge_acp_session(sid, model=req_model or None)
        if req_model and not req_model.startswith("relay:") and not just_bridged:
            acp.set_model(acp_sid, req_model)
        if req_model and not req_model.startswith("relay:"):
            ctx._save_session_model_meta(sid, req_model, "")
        cur_acp_mode = (acp.modes or {}).get("currentModeId") or ""
        if chat_mode == "plan" and cur_acp_mode != "plan":
            try:
                acp.set_mode(acp_sid, "plan")
            except Exception:
                pass
        elif chat_mode == "agent" and cur_acp_mode == "plan":
            try:
                acp.set_mode(acp_sid, "default")
            except Exception:
                pass
    except Exception as e:
        if _rtctl is not None:
            _rtctl.unregister(live_req_id)
        emsg = str(e)[:200]
        return h._json(409, {"error": "恢复官方会话失败：%s" % emsg})

    try:
        relay_sync_prefix, relay_sync_target = (
            ctx._build_relay_sync_prefix(sid, include_all=True)
            if just_bridged
            else ctx._build_relay_sync_prefix(sid)
        )
    except ValueError as exc:
        if _rtctl is not None:
            _rtctl.unregister(live_req_id)
        return h._json(409, {"error": str(exc)})
    recovery_prefix, recovery_step_idx = (
        ("", 0) if just_bridged else ctx._build_interrupted_recovery_prefix(sid, acp_sid)
    )
    decorated_text = ctx._apply_mode_prefix(text, mode=chat_mode, council=use_council)
    prompt_text = (relay_sync_prefix or "") + (recovery_prefix or "") + decorated_text
    if relay_sync_prefix and len(prompt_text.encode("utf-8")) > 128_000:
        if _rtctl is not None:
            _rtctl.unregister(live_req_id)
        return h._json(413, {"error": "完整交接与本轮新消息合计超限；未发送或截断，请分批提供本轮大附件"})
    if prompt_text.strip():
        blocks.insert(0, {"type": "text", "text": prompt_text})

    _scwd_fn = ctx.get("_session_cwd")
    sess_cwd = _scwd_fn(sid) if callable(_scwd_fn) else ctx.WORKDIR
    checkpoints = ctx.CHECKPOINTS
    ckpt_snap = (
        checkpoints.begin(sid, extra_root=sess_cwd)
        if (sess_cwd and sess_cwd != ctx.WORKDIR)
        else checkpoints.begin(sid)
    )
    ctx.trans_add(
        sid, "user", original_user_text or ("[附件 %d 个]" % len(files)),
        files=user_files or None,
    )
    acc_text = []
    acc_think = []
    acc_tools = {}
    last_acp_ctx_used = [0]
    last_acp_ctx_size = [0]
    req_t0 = time.monotonic()
    t_state = {"seg_start": None, "seg_chars": 0, "acc": 0.0, "saw_other": False}
    generation_meter = ctx._new_generation_meter()

    def _close_think_seg(now_ts):
        if t_state["seg_start"] is not None:
            dt = max(0.0, now_ts - t_state["seg_start"])
            if dt < 0.25 and t_state["seg_chars"] >= 80 and not t_state["saw_other"] and t_state["acc"] == 0.0:
                dt = max(dt, now_ts - req_t0)
            t_state["acc"] += max(0.1, dt)
            t_state["seg_start"] = None
            t_state["seg_chars"] = 0

    def _cur_think_sec():
        if t_state["seg_start"] is not None:
            return round(t_state["acc"] + max(0.0, time.monotonic() - t_state["seg_start"]), 1)
        return round(t_state["acc"], 1)

    h._sse_head()
    if attachment_turn["reports"]:
        h._ev({"attachments": attachment_turn["reports"]})
    if auto_compacted_info:
        h._ev({"compress": auto_compacted_info})

    _flush_ckpt = ctx.get("_live_checkpoint_flush")

    def on_update(d):
        u = (d.get("params") or {}).get("update") or {}
        k = u.get("sessionUpdate")
        if k == "agent_message_chunk":
            t = (u.get("content") or {}).get("text")
            if t:
                ctx._mark_generation_chunk(generation_meter)
                _close_think_seg(time.monotonic())
                t_state["saw_other"] = True
                acc_text.append(t)
                if callable(_flush_ckpt):
                    _flush_ckpt(sid)
                h._ev({"x": t})
        elif k == "agent_thought_chunk":
            t = (u.get("content") or {}).get("text")
            if t:
                ctx._mark_generation_chunk(generation_meter)
                if t_state["seg_start"] is None:
                    t_state["seg_start"] = time.monotonic()
                    t_state["seg_chars"] = 0
                t_state["seg_chars"] += len(t)
                acc_think.append(t)
                if callable(_flush_ckpt):
                    _flush_ckpt(sid)
                h._ev({"think": t})
        elif k in ("tool_call", "tool_call_update"):
            ctx._pause_generation_meter(generation_meter)
            _close_think_seg(time.monotonic())
            t_state["saw_other"] = True
            tid = u.get("toolCallId") or ("t%d" % len(acc_tools))
            cur_t = acc_tools.get(tid) or {"id": tid, "tool_call_id": tid, "title": "", "kind": "", "status": ""}
            if u.get("title"):
                cur_t["title"] = u.get("title")
            if u.get("kind"):
                cur_t["kind"] = u.get("kind")
            if u.get("status"):
                cur_t["status"] = u.get("status")
            acc_tools[tid] = cur_t
            if callable(_flush_ckpt):
                _flush_ckpt(sid, force=(str(u.get("status") or "").lower() in ("completed", "failed", "error")))
            h._ev({"tool": {
                "id": u.get("toolCallId"),
                "tool_call_id": u.get("toolCallId"),
                "title": u.get("title"),
                "kind": u.get("kind"),
                "status": u.get("status"),
            }})
        elif k == "session_info_update" and u.get("title"):
            h._ev({"title": safe_session_title(u["title"])})
        elif k == "usage_update":
            used_v = int(u.get("used") or 0)
            size_v = int(u.get("size") or 0)
            if size_v > 0:
                last_acp_ctx_size[0] = size_v
            if used_v > 0:
                last_acp_ctx_used[0] = used_v
                h._ev({"ctx": {"used": used_v, "size": last_acp_ctx_size[0], "source": "acp"}})
        elif k == "available_commands_update":
            acp.commands = u.get("availableCommands") or []
            h._ev({"commands": acp.commands})

    on_update._on_idle = getattr(h, "_sse_ping", None)
    _has_sub_act = ctx.get("has_active_subagent_activity")
    if _has_sub_act is not None:
        on_update._is_alive = lambda: _has_sub_act(sid, acp_sid)
    turn_model = (getattr(acp, "confirmed_session_models", {}) or {}).get(acp_sid) or ""
    turn_model_info = {
        "requested": req_model,
        "accepted": turn_model,
        "source": "acp_session" if turn_model else "unknown",
        "upstreamVerified": False,
    }
    ctx._live_begin(
        sid, turn_model, live_req_id, acc_text, acc_think, acc_tools,
        think_sec_fn=_cur_think_sec, relay=False, acp_sid=acp_sid,
    )
    acp.mark_prompt_active(sid, True)
    if acp_sid != sid:
        acp.mark_prompt_active(acp_sid, True)
    try:
        _p404 = ctx.get("_acp_prompt_with_404_retry")
        _usage_context = {
            "role": "recovery" if recovery_step_idx else "main",
            "web_sid": sid,
            "task_id": live_req_id,
        }
        if _p404 is not None:
            r = _p404(acp, acp_sid, blocks, on_update, lambda: bool(acc_text), usage_context=_usage_context)
        else:
            r = acp.request(
                "session/prompt",
                {"sessionId": acp_sid, "prompt": blocks},
                timeout=ctx.get("ACP_PROMPT_IDLE_TIMEOUT", 3600.0),
                max_total_timeout=ctx.get("ACP_PROMPT_MAX_TOTAL_TIMEOUT", 28800.0),
                on_update=on_update, usage_context=_usage_context,
            )
        _close_think_seg(time.monotonic())
        think_sec = round(t_state["acc"], 1) if (acc_think and t_state["acc"] > 0) else 0.0
        elapsed_sec = max(0.0, time.monotonic() - req_t0)
        if relay_sync_target or just_bridged:
            ctx._mark_relay_synced(sid, relay_sync_target)
        if recovery_step_idx:
            ctx._mark_interrupted_recovered(sid, recovery_step_idx)
        ru = (r or {}).get("usage") or {}
        ru_has_cache = ("cachedReadTokens" in ru) or ("cachedWriteTokens" in ru)
        ru_norm = {
            "in": ru.get("inputTokens", 0),
            "out": ru.get("outputTokens", 0),
            "cacheRead": ru.get("cachedReadTokens", 0),
            "cacheWrite": ru.get("cachedWriteTokens", 0),
            "cacheReported": ru_has_cache,
            "think": ru.get("thoughtTokens", 0),
            "total": ru.get("totalTokens", 0),
        } if ru else {}
        turn_usage_record = ctx._build_turn_usage_record(
            "official", turn_model, ru_norm, elapsed_sec,
            first_content_sec=(generation_meter["first"] - req_t0)
            if generation_meter["first"] is not None else None,
        )
        full_text = "".join(acc_text)
        ckpt = checkpoints.finish(ckpt_snap, sid)
        if ckpt:
            h._ev({"checkpoint": ckpt})
        if acc_text or acc_think or acc_tools or ckpt:
            ctx.trans_add(
                sid, "assistant", full_text, ru_norm, turn_model,
                model_info=turn_model_info,
                think="".join(acc_think) or None,
                tools=list(acc_tools.values()) or None,
                checkpoint=ckpt,
                think_sec=think_sec or None,
                elapsed_sec=elapsed_sec or None,
                usage_record=turn_usage_record,
            )
        if last_acp_ctx_used[0] > 0:
            ctx._save_session_ctx_meta(sid, last_acp_ctx_used[0], last_acp_ctx_size[0], source="acp")
        else:
            ctx_meta = ctx._save_session_ctx_meta(sid, 0, force=True, source="unreported")
            if ctx_meta:
                h._ev({"ctx": ctx_meta})
        try:
            if last_acp_ctx_used[0] >= ctx.compress_mod.trigger_threshold(last_acp_ctx_size[0]):
                raw_post = ctx._clean_history_for_compact(sid)
                if ctx.compress_mod.trigger_async(
                    sid, raw_post, effective_tokens=last_acp_ctx_used[0],
                    context_window=last_acp_ctx_size[0], route={"kind": "official"},
                    handoff_max_bytes=ctx._MAX_ACP_SYNC_UTF8_BYTES,
                    usage_context={
                        "role": "summary", "web_sid": sid,
                        "parent_task_id": live_req_id,
                        "parent_native_sid": acp_sid,
                    },
                ):
                    with ctx._TRANS_LOCK:
                        td_post = ctx.trans_load(sid)
                        td_post["acpAutoCompactArmed"] = True
                        ctx.trans_save(sid, td_post)
                else:
                    reason = (ctx.compress_mod.info(sid) or {}).get("deferredReason")
                    if reason:
                        with ctx._TRANS_LOCK:
                            td_post = ctx.trans_load(sid)
                            notify_defer = td_post.get("acpCompactDeferred") != reason
                            td_post["acpCompactDeferred"] = reason
                            ctx.trans_save(sid, td_post)
                        if notify_defer:
                            h._ev({"compress": {"deferred": True, "reason": reason}})
        except Exception:
            pass
        if "Verification Required" in full_text or "Verify your account" in full_text:
            vurl = ctx._agy_verification_url()
            if vurl:
                h._ev({"verifyUrl": vurl})
        if ru or think_sec:
            u_ev = {
                "in": ru.get("inputTokens", 0),
                "out": ru.get("outputTokens", 0),
                "cacheRead": ru.get("cachedReadTokens", 0),
                "cacheWrite": ru.get("cachedWriteTokens", 0),
                "cacheReported": ru_has_cache,
                "think": ru.get("thoughtTokens", 0),
                "total": ru.get("totalTokens", 0),
            } if ru else {}
            if think_sec:
                u_ev["thinkSec"] = think_sec
            h._ev({"u": u_ev})
        h._ev({
            "done": 1, "stop": (r or {}).get("stopReason"),
            "thinkSec": think_sec, "sec": elapsed_sec,
            "usageRecord": turn_usage_record,
        })
    except Exception as e:
        emsg = str(e)[:250]
        try:
            _close_think_seg(time.monotonic())
            p_think_sec = round(t_state["acc"], 1) if (acc_think and t_state["acc"] > 0) else 0.0
            p_elapsed = round(max(0.0, time.monotonic() - req_t0), 1)
            if acc_text or acc_think or acc_tools:
                p_txt = "".join(acc_text).strip()
                p_think = "".join(acc_think).strip()
                p_tools = list(acc_tools.values())
                r_draft = ctx._build_partial_resume_draft(p_txt, p_think, p_tools)
                has_prog = bool(r_draft)
                stats_bits = []
                if p_think:
                    stats_bits.append("思考 %d 字" % len(p_think))
                if p_tools:
                    stats_bits.append("工具 %d 次" % len(p_tools))
                if p_txt:
                    stats_bits.append("正文 %d 字" % len(p_txt))
                if has_prog:
                    notice = (
                        ((p_txt + "\n\n") if p_txt else "")
                        + "> ⚠️ 请求在中途中断（" + emsg + "），已自动保留中断前进度（"
                        + (" · ".join(stats_bits) or "已保存上下文")
                        + "）。\n> 直接回复「继续」即可承接进度接着推进，不会从头重算。"
                    )
                else:
                    notice = ((p_txt + "\n\n") if p_txt else "") + "> ⚠️ 请求未完成：" + emsg
                ctx.trans_add(
                    sid, "assistant", notice, {}, turn_model,
                    model_info=turn_model_info,
                    think=p_think or None,
                    tools=p_tools or None,
                    aborted=has_prog,
                    is_error=(not has_prog),
                    resume_draft=(r_draft or None),
                    crash_salvaged=has_prog,
                    think_sec=p_think_sec or None,
                    elapsed_sec=p_elapsed or None,
                )
        except Exception:
            pass
        h._ev({"error": emsg})
        if "Verification Required" in emsg or "Verify your account" in emsg or "403" in emsg:
            vurl = ctx._agy_verification_url()
            if vurl:
                h._ev({"verifyUrl": vurl})
    finally:
        try:
            ctx.EVENTS.mark_delivered(sid, "".join(acc_text))
        except Exception:
            pass
        try:
            ctx._live_end(sid, live_req_id)
        except Exception:
            pass
        try:
            acp.mark_prompt_active(sid, False)
            if acp_sid != sid:
                acp.mark_prompt_active(acp_sid, False)
        except Exception:
            pass
        try:
            h._end()
        except Exception:
            pass
        if _rtctl is not None:
            _rtctl.unregister(live_req_id)


def handle_relay_prompt(h, ctx, replay=None):
    h._req_id = "q" + uuid.uuid4().hex[:10]
    b = replay if replay is not None else h._body()
    ok_admit, admit_err = _check_admission(ctx)
    if not ok_admit:
        return h._json(503, {"error": admit_err, "reloading": True})
    child_meta = ctx.trans_load_meta(b.get("session") or "")
    if child_meta.get("taskSpaceId"):
        try:
            pinned = ctx.TASK_SPACES.route_for_session(b.get("session"))
            if not pinned or any(str(b.get(k) or "") != str(pinned.get(k) or "") for k in ("provider", "model", "effort")):
                return h._json(409, {"error": "子空间路由或思考档位不匹配，未自动切换模型"})
            if b.get("council"):
                return h._json(409, {"error": "子空间不自动追加多供应商议会，请另行明确授权"})
        except ctx.task_spaces_mod.SpaceError as exc:
            return h._json(exc.status, {"error": str(exc)})
    pm = ctx.providers_mod
    pr = pm.get_provider(b.get("provider") or "")
    model = b.get("model") or (pr.get("models") or [None])[0] if pr else None
    sid = b.get("session") or ("r" + uuid.uuid4().hex[:12])
    text = (b.get("text") or "").strip()
    chat_mode = (b.get("mode") or "agent").strip().lower()
    use_council = bool(b.get("council"))
    if not pr:
        return h._json(400, {"error": "上游不存在"})
    # B4 安全接管：等待与互斥准入先于读历史/构造上下文/创建检查点，杜绝新旧轮次顺序倒挂，
    # 且对已停止旧请求保留超时兜底放行（绝不永久 409 锁死会话）。
    rtctl = ctx.rtctl
    rtctl.wait_session_stopped_idle(sid, timeout=2.5)
    req_id = h._req_id
    _try_reg = getattr(rtctl, "try_register_exclusive", None)
    if callable(_try_reg):
        ev_stop, busy_rid = _try_reg(req_id, sid)
        if ev_stop is None:
            return h._json(409, {
                "error": "当前会话已有任务正在运行中（%s），请等待完成或先点击停止" % busy_rid,
                "activeReqId": busy_rid,
                "session": sid,
            })
    else:
        ev_stop = rtctl.register(req_id, sid)
    turn_gen = getattr(rtctl, "req_generation", lambda _r: 0)(req_id)

    def _is_turn_owner():
        fn = getattr(rtctl, "is_current_owner", None)
        return True if not callable(fn) else bool(fn(sid, req_id, turn_gen))

    def _save_superseded_recovery(status, text_val, think_val="", tools_val=None, error_msg=""):
        try:
            st_root = ctx.get("STATE") or os.path.join(ctx.WORKDIR, ".state")
            rec_dir = os.path.join(st_root, "superseded_turns")
            os.makedirs(rec_dir, exist_ok=True)
            safe_sid = "".join(c if (c.isalnum() or c in "_-.") else "_" for c in str(sid or ""))[:80] or "unknown"
            fp = os.path.join(rec_dir, "%s_%s.json" % (safe_sid, req_id))
            payload = {
                "sid": sid, "turnId": req_id, "generation": turn_gen,
                "status": status, "ts": int(time.time()),
                "text": text_val, "think": think_val or "",
                "tools": tools_val or [], "error": error_msg or "",
            }
            with open(fp, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False)
        except Exception:
            pass

    agent_tools = ctx.agent_tools
    compress_mod = ctx.compress_mod
    checkpoints = ctx.CHECKPOINTS
    _entered_stream = False
    try:
        if sid and model:
            ctx._save_session_model_meta(
                sid,
                "relay:%s:%s" % (pr.get("id") or b.get("provider") or "", model),
                str(b.get("effort") or ""),
            )
        sess_cwd = ctx._session_cwd(sid)
        ckpt_snap = (
            (checkpoints.begin(sid, extra_root=sess_cwd) if (sess_cwd and sess_cwd != ctx.WORKDIR) else checkpoints.begin(sid))
            if chat_mode == "agent"
            else None
        )
        unified = ctx.trans_messages_for_ui(sid)
        allow_vision = bool(pr.get("vision", True))
        try:
            attachment_turn = ctx.attachments_mod.assemble(
                unified, b.get("files") or [], text, upload_dir=ctx.UPLOAD_DIR,
                allowed=ctx._is_allowed_attachment_path, vision=allow_vision, chat_only=chat_mode == "chat",
            )
        except Exception as exc:
            return h._json(400, {"error": "附件装配失败，未发送请求，请重试：%s" % type(exc).__name__})
        recent_used_tools = []
        for um in reversed(unified):
            if um.get("role") == "assistant" and um.get("turnTrace"):
                for tr in (um.get("turnTrace") or []):
                    if isinstance(tr, dict) and tr.get("tool"):
                        recent_used_tools.append(tr.get("tool"))
                if len(recent_used_tools) >= 24:
                    break
        raw = ctx._extract_clean_raw_history(unified, rescue_err_draft=True, new_user_text=text)
        if not raw:
            raw = pm.get_msgs(sid)
        _att_hints = " ".join(
            f"{(f.get('name') or f.get('path') or '')} {(f.get('mime') or '')}"
            if isinstance(f, dict) else str(f or "")
            for f in (b.get("files") or [])
        ).strip()
        _profile_text = (text + "\n" + _att_hints).strip() if _att_hints else text
        _recent_user_texts = [m["text"] for m in raw if m.get("role") == "user" and m.get("text")][-12:]
        profile = (
            "chat" if chat_mode == "chat"
            else (pr.get("toolProfile") or agent_tools.select_profile(
                chat_mode, _profile_text, council=use_council, session_id=sid,
                recent_tools=recent_used_tools, history_texts=_recent_user_texts,
            ))
        )
        cur_settings = ctx.load_settings()
        shield_enabled = bool(cur_settings.get("privacyShield", True)) and (pr.get("trust") != "trusted")
        strict_tools = bool(cur_settings.get("privacyStrictTools", True)) and shield_enabled
        overhead = {
            "system": agent_tools.system_prompt(profile=profile, strict_tools=strict_tools),
            "tools": agent_tools.get_tools_for_profile(profile, plan_mode=chat_mode == "plan"),
            "new_user": ctx.attachments_mod.prompt_text(text, attachment_turn),
        }
        try:
            summary, kept, compressed = compress_mod.build(
                sid, raw, request_overhead=overhead, context_window=int(pr.get("contextWindow") or 0),
                route={"kind": "relay", "provider": pr["id"], "model": model, "effort": b.get("effort") or ""},
            )
        except ImportError:
            return h._json(503, {"error": "缺少tiktoken：无法可靠计数，未压缩或删除历史"})
        msgs = []
        if summary:
            msgs.append({"role": "user", "content": "[早期对话摘要]\n" + summary})
            msgs.append({"role": "assistant", "content": "收到，我已了解之前的对话内容。"})
        for m in kept:
            msgs.append({"role": m["role"], "content": m["text"]})
        user_files = attachment_turn["user_files"]
        full_user_text = ctx.attachments_mod.prompt_text(text, attachment_turn)
        if use_council and chat_mode != "chat" and full_user_text:
            full_user_text = "【多模型议会模式】请先调用 council 工具让多个模型并发给出方案并交叉评审，再综合输出你的最终结论。\n\n" + full_user_text
        if full_user_text or attachment_turn["images"]:
            try:
                msgs.append({"role": "user", "content": ctx.attachments_mod.relay_content(full_user_text, attachment_turn)})
            except OSError:
                return h._json(400, {"error": "附件在发送前不可读，未发送请求，请重试"})
        if not msgs:
            return h._json(400, {"error": "空消息"})
        visual_estimated = ctx.attachments_mod.image_budget(attachment_turn)
        estimated = (
            compress_mod.count_tokens(ctx.attachments_mod.counting_messages(msgs))
            + visual_estimated
            + compress_mod.count_tokens({"system": overhead["system"], "tools": overhead["tools"]})
        )
        capacity = int(pr.get("contextWindow") or 0)
        raw_max_tok = int(pr.get("maxTokens") or 0)
        reserve = min(raw_max_tok if raw_max_tok > 0 else 8192, 16384, max(1024, capacity // 4)) if capacity > 0 else 0
        if capacity and estimated + reserve > capacity:
            return h._json(409, {
                "error": "上下文容量不足（当前约 %d + 预留 %d > 窗口上限 %d）；不会静默删历史或提前压缩。若已达 256k，后台摘要就绪后请重试。"
                % (estimated, reserve, capacity),
                "estimatedInputTokens": estimated,
                "reservedOutputTokens": reserve,
                "contextWindow": capacity,
                "compressionThreshold": compress_mod.TRIGGER_TOKENS,
            })
        if replay is None or (isinstance(replay, dict) and replay.get("_save_user_on_replay")):
            saved_user_text = text or ("[附件 %d 个]" % len(user_files))
            pm.append_msg(sid, "user", saved_user_text)
            ctx.trans_add(sid, "user", saved_user_text, files=user_files or None, relay=True)
        h._sse_head()
        if attachment_turn["reports"]:
            h._ev({"attachments": attachment_turn["reports"]})
        if compressed:
            h._ev({"compress": {"chars": len(summary), "kept": len(kept), "dropped": len(raw) - len(kept)}})
        _entered_stream = True
    finally:
        if not _entered_stream:
            rtctl.unregister(req_id)

    acc, acc_think, acc_tools, t0 = [], [], {}, time.time()
    rt_t0 = time.monotonic()
    rt_state = {"seg_start": None, "seg_chars": 0, "acc": 0.0, "saw_other": False}
    generation_meter = ctx._new_generation_meter()

    def _close_rt_think(now_ts):
        if rt_state["seg_start"] is not None:
            dt = max(0.0, now_ts - rt_state["seg_start"])
            if dt < 0.25 and rt_state["seg_chars"] >= 80 and not rt_state["saw_other"] and rt_state["acc"] == 0.0:
                dt = max(dt, now_ts - rt_t0)
            rt_state["acc"] += max(0.1, dt)
            rt_state["seg_start"] = None
            rt_state["seg_chars"] = 0

    def _cur_rt_think_sec():
        if rt_state["seg_start"] is not None:
            return round(rt_state["acc"] + max(0.0, time.monotonic() - rt_state["seg_start"]), 1)
        return round(rt_state["acc"], 1)

    def _flush_ckpt(force=False):
        try:
            ctx._live_checkpoint_flush(sid, force=force, req_id=req_id)
        except TypeError:
            ctx._live_checkpoint_flush(sid, force=force) if force else ctx._live_checkpoint_flush(sid)

    def on_text(t):
        if t:
            ctx._mark_generation_chunk(generation_meter)
            _close_rt_think(time.monotonic())
            rt_state["saw_other"] = True
        acc.append(t)
        _flush_ckpt(False)
        h._ev({"x": t})

    def on_think(t):
        if t:
            ctx._mark_generation_chunk(generation_meter)
            if rt_state["seg_start"] is None:
                rt_state["seg_start"] = time.monotonic()
                rt_state["seg_chars"] = 0
            rt_state["seg_chars"] += len(t)
        acc_think.append(t)
        _flush_ckpt(False)
        h._ev({"think": t})

    def on_tool(t):
        ctx._pause_generation_meter(generation_meter)
        _close_rt_think(time.monotonic())
        rt_state["saw_other"] = True
        if isinstance(t, dict):
            tid = t.get("tool_call_id") or t.get("id") or ("rt%d" % len(acc_tools))
            cur_t = acc_tools.get(tid) or {"id": tid, "tool_call_id": tid, "title": "", "status": ""}
            if t.get("title"):
                cur_t["title"] = t["title"]
            if t.get("status"):
                cur_t["status"] = t["status"]
            for fld in ("duration_ms", "exit_code", "result", "output_ref", "output_url", "output_chars", "output_truncated", "diff"):
                if fld in t and t[fld] is not None:
                    cur_t[fld] = t[fld]
            acc_tools[tid] = cur_t
        _flush_ckpt(True)
        h._ev({"tool": t})

    model_label = "%s · %s" % (pr.get("name") or pr.get("id"), model)
    ctx._live_begin(
        sid, model_label, req_id, acc, acc_think, acc_tools,
        think_sec_fn=_cur_rt_think_sec, relay=True,
    )
    try:
        api = (pr.get("api") or "").strip()
        if not api:
            api = "anthropic" if pr.get("kind") == "anthropic" else (
                "responses" if pr.get("id") == "vulcan-gpt" else "chat"
            )
        if api == "responses":
            runner = pm.agent_run_responses
        elif api == "anthropic":
            runner = pm.agent_run_anthropic
        else:
            runner = pm.agent_run
        agent_tools.set_workdir(sess_cwd if sess_cwd != ctx.WORKDIR else None)
        agent_tools.set_stoptest(lambda: rtctl.is_stopped(req_id))
        agent_tools.set_ask_handler(lambda req: ctx.ask_user_prompt(
            h._ev, req, sid=sid,
            should_stop=lambda: rtctl.is_stopped(req_id),
            is_dead=lambda: getattr(h, "_dead", False),
            ping_cb=h._sse_ping,
            req_id=req_id,
        ))
        agent_tools.set_steer_drainer(lambda: (ctx.drain_steer(sid) if _is_turn_owner() else []))
        pv_obj = (
            ctx.privacy_vault_mod.PrivacyVault(
                session_id=sid,
                provider_id=pr.get("id") or "relay",
                watchlist=cur_settings.get("privacyWatchlist") or [],
            )
            if shield_enabled else None
        )
        run_kw = dict(
            on_confirm=None,
            effort=b.get("effort"),
            should_stop=lambda: rtctl.is_stopped(req_id),
            no_tools=(chat_mode == "chat"),
            plan_mode=(chat_mode == "plan"),
            session_id=sid,
            max_tokens=(int(pr.get("maxTokens") or 0) or None),
            on_stage=lambda st: h._ev({"stage": st}),
            on_progress=lambda ev: h._ev(ev),
            on_seam=lambda sm: h._ev({"seam": sm}),
            should_converge=lambda: rtctl.is_converging(req_id),
            confirm_enabled=ctx.operation_permissions_mod.approvals_enabled(),
            ping_cb=h._sse_ping,
            profile=profile,
            privacy_vault=pv_obj,
            privacy_strict_tools=strict_tools,
        )
        prev_run = agent_tools.set_run_context(
            session_id=sid, provider=pr, model=model, effort=run_kw["effort"],
            privacy_strict_tools=strict_tools,
        )
        prev_confirm = agent_tools.set_confirmation_context(
            confirm_enabled=run_kw["confirm_enabled"], on_confirm=run_kw["on_confirm"],
        )
        try:
            usage = runner(pr, model, msgs, on_text, on_think, on_tool, **run_kw)
        finally:
            agent_tools.restore_confirmation_context(prev_confirm)
            agent_tools.restore_run_context(prev_run)
        _close_rt_think(time.monotonic())
        think_sec = round(rt_state["acc"], 1) if (acc_think and rt_state["acc"] > 0) else 0.0
        elapsed_sec = max(0.0, time.monotonic() - rt_t0)
        turn_usage_record = ctx._build_turn_usage_record(
            "relay", model_label, usage, elapsed_sec,
            first_content_sec=(generation_meter["first"] - rt_t0)
            if generation_meter["first"] is not None else None,
        )
        trunc_think = usage.pop("_truncated_think", None)
        empty_reason = usage.pop("_empty_reason", None)
        usage.pop("_finish_reason", None)
        usage.pop("_saw_done", None)
        usage.pop("llmCalls", None)
        full_think = trunc_think or "".join(acc_think)
        resume_draft = None
        if (not "".join(acc).strip()) and full_think.strip():
            ft_s = full_think.strip()
            resume_draft = (ft_s[:2500] + "\n……（中间省略）……\n" + ft_s[-13500:]) if len(ft_s) > 16500 else ft_s
            out_tok = int(usage.get("out") or usage.get("think") or 0)
            if empty_reason == "length":
                lim_txt = ("%d" % out_tok) if out_tok else str(run_kw.get("max_tokens") or "上游")
                notice = (
                    "\n> ⚠️ **本轮思考已耗尽最大输出上限（%s tokens）被截断，尚未输出正文。**\n"
                    "> 直接回复「继续」即可自动带入刚才的后半段推导进度接着收尾（不会从头重算），也可调低推理深度。"
                ) % lim_txt
            elif empty_reason == "stream_eof":
                notice = (
                    "\n> ⚠️ **上游流在思考中途提前断开（未收到结束标记），尚未输出正文。**\n"
                    "> 直接回复「继续」即可自动带入刚才的后半段推导进度接着算（不会从头重算）。"
                )
            else:
                notice = (
                    "\n> ⚠️ **本轮仅输出了思考过程，尚未生成正文。**\n"
                    "> 直接回复「继续」即可自动带入刚才的推导进度直接给出结论。"
                )
            on_text(notice)
        note_health = getattr(pm, "note_provider_result", None)
        if callable(note_health):
            note_health(pr, True)
        if _is_turn_owner():
            ckpt = checkpoints.finish(ckpt_snap, sid) if ckpt_snap else None
            if ckpt:
                h._ev({"checkpoint": ckpt})
            ctx_win = int(pr.get("contextWindow") or 0)
            relay_ctx_used = int(usage.get("lastCtxIn") or 0)
            ctx_meta = ctx._save_session_ctx_meta(
                sid, relay_ctx_used, ctx_win if relay_ctx_used > 0 else 0,
                force=(relay_ctx_used <= 0),
                source="reported" if relay_ctx_used > 0 else "unreported",
                model="relay:%s:%s" % (pr.get("id") or b.get("provider") or "", model),
            )
            if ctx_meta:
                h._ev({"ctx": ctx_meta})
            pm.append_msg(sid, "assistant", "".join(acc), {"model": model_label, "usage": usage})
            ctx.trans_add(
                sid, "assistant", "".join(acc), usage, model_label,
                think=full_think or None,
                tools=list(acc_tools.values()) or None, relay=True,
                checkpoint=ckpt, turn_trace=usage.get("turn_trace"),
                resume_draft=resume_draft,
                think_sec=think_sec or None,
                elapsed_sec=elapsed_sec or None,
                usage_record=turn_usage_record,
            )
        else:
            _save_superseded_recovery("completed", "".join(acc), full_think, list(acc_tools.values()))
        u_ev = dict(usage or {})
        if think_sec:
            u_ev["thinkSec"] = think_sec
        h._ev({
            "u": u_ev, "sec": elapsed_sec, "thinkSec": think_sec,
            "done": 1, "session": sid, "model": model,
            "usageRecord": turn_usage_record,
        })
    except pm.StopRequested:
        _close_rt_think(time.monotonic())
        think_sec = round(rt_state["acc"], 1) if (acc_think and rt_state["acc"] > 0) else 0.0
        elapsed_sec = round(max(0.0, time.time() - t0), 1)
        partial_txt = "".join(acc).strip()
        partial_think = "".join(acc_think).strip()
        partial_tools = list(acc_tools.values())
        r_draft = ctx._build_partial_resume_draft(partial_txt, partial_think, partial_tools)
        ckpt = None
        if _is_turn_owner():
            try:
                ckpt = checkpoints.finish(ckpt_snap, sid) if ckpt_snap else None
                if ckpt:
                    h._ev({"checkpoint": ckpt})
            except Exception:
                ckpt = None
            pm.append_msg(sid, "assistant", partial_txt or "[已手动中断]")
            try:
                ctx.trans_add(
                    sid, "assistant", partial_txt or "[已手动中断]", {}, model_label,
                    think=partial_think or None,
                    tools=partial_tools or None,
                    relay=True, aborted=True,
                    checkpoint=ckpt,
                    resume_draft=(r_draft or None),
                    think_sec=think_sec or None,
                    elapsed_sec=elapsed_sec or None,
                )
            except Exception:
                pass
        else:
            _save_superseded_recovery("stopped", partial_txt or "[已手动中断]", partial_think, partial_tools)
        try:
            h._ev({
                "u": {"thinkSec": think_sec} if think_sec else {},
                "thinkSec": think_sec, "sec": elapsed_sec, "stopped": 1, "done": 1,
            })
        except Exception:
            pass
    except Exception as e:
        _close_rt_think(time.monotonic())
        think_sec = round(rt_state["acc"], 1) if (acc_think and rt_state["acc"] > 0) else 0.0
        elapsed_sec = round(max(0.0, time.time() - t0), 1)
        emsg = str(e)[:320]
        note_health = getattr(pm, "note_provider_result", None)
        if callable(note_health):
            note_health(pr, False, status=getattr(e, "status", None))
        try:
            with open("/tmp/agweb-err.log", "a", encoding="utf-8") as f:
                f.write("[%s] %s\n%s\n" % (
                    time.strftime("%H:%M:%S"), str(e)[:600],
                    traceback.format_exc()[-1200:],
                ))
        except Exception:
            pass
        try:
            partial_txt = "".join(acc).strip()
            partial_think = "".join(acc_think).strip()
            partial_tools = list(acc_tools.values())
            r_draft = ctx._build_partial_resume_draft(partial_txt, partial_think, partial_tools)
            has_prog = bool(r_draft)
            ckpt = None
            if _is_turn_owner():
                if has_prog and ckpt_snap:
                    try:
                        ckpt = checkpoints.finish(ckpt_snap, sid)
                        if ckpt:
                            h._ev({"checkpoint": ckpt})
                    except Exception:
                        ckpt = None
                if has_prog:
                    stats_bits = []
                    if partial_think:
                        stats_bits.append("思考 %d 字" % len(partial_think))
                    if partial_tools:
                        stats_bits.append("工具 %d 次" % len(partial_tools))
                    if partial_txt:
                        stats_bits.append("正文 %d 字" % len(partial_txt))
                    err_md = (
                        ((partial_txt + "\n\n") if partial_txt else "")
                        + "> ⚠️ 请求在中途中断（" + emsg + "），已自动保留中断前进度（"
                        + (" · ".join(stats_bits) or "已保存上下文")
                        + "）。\n> 直接回复「继续」即可承接上次进度接着推进，不会从头重算。"
                    )
                    pm.append_msg(sid, "assistant", partial_txt or err_md, {"model": model_label})
                else:
                    err_md = (("".join(acc) + "\n\n") if acc else "") + "> ⚠️ 请求未完成：" + emsg
                ctx.trans_add(
                    sid, "assistant", err_md, {}, model_label,
                    think=partial_think or None,
                    tools=partial_tools or None,
                    relay=True,
                    aborted=has_prog,
                    is_error=(not has_prog),
                    checkpoint=ckpt,
                    resume_draft=(r_draft or None),
                    think_sec=think_sec or None,
                    elapsed_sec=elapsed_sec or None,
                )
            else:
                _save_superseded_recovery("error", partial_txt, partial_think, partial_tools, error_msg=emsg)
        except Exception:
            pass
        try:
            h._ev({"error": emsg, "thinkSec": think_sec, "sec": elapsed_sec})
        except Exception:
            pass
    finally:
        try:
            if _is_turn_owner():
                ctx.EVENTS.mark_delivered(sid, "".join(acc))
        except Exception:
            pass
        try:
            ctx._live_end(sid, req_id)
        except Exception:
            pass
        try:
            ctx.cancel_pending_asks(sid, req_id=req_id)
        except TypeError:
            if _is_turn_owner():
                ctx.cancel_pending_asks(sid)
        except Exception:
            pass
        try:
            if _is_turn_owner():
                ctx.drain_steer(sid)
        except Exception:
            pass
        try:
            agent_tools.set_stoptest(None)
            agent_tools.set_ask_handler(None)
            agent_tools.set_steer_drainer(None)
            agent_tools.set_workdir(None)
        except Exception:
            pass
        try:
            h._end()
        except Exception:
            pass
        rtctl.unregister(req_id)


def handle_relay_btw(h, ctx):
    """忙时旁路快问（BTW）：只读快照当前进度与近期上下文，快速单轮作答，不中断主循环、不污染主历史。"""
    b = h._body()
    sid = (b.get("session") or "").strip()
    question = (b.get("text") or "").strip()
    pid = (b.get("provider") or "").strip()
    model = (b.get("model") or "").strip()
    if not question:
        return h._json(400, {"error": "问题不能为空"})
    pm = ctx.providers_mod
    pr = pm.get(pid) if pid else None
    if not pr:
        return h._json(400, {"error": "未指定可用的中转站模型"})
    if not model:
        ms = pr.get("models") or []
        model = ms[0] if ms else ""
    if not model:
        return h._json(400, {"error": "中转站未配置模型"})

    snap = ctx._live_snapshot(sid) if sid else None
    hist_lines = []
    if sid:
        try:
            for m in (ctx.trans_load(sid).get("messages") or [])[-6:]:
                role = m.get("role") or ""
                txt = str(m.get("text") or "").strip()
                if txt:
                    hist_lines.append("[%s] %s" % (role, txt[:500]))
        except Exception:
            pass
    live_desc = "主任务当前未在运行。"
    if snap:
        tools_brief = ", ".join(
            "%s(%s)" % (t.get("title") or "tool", t.get("status") or "")
            for t in (snap.get("tools") or [])[-8:]
        )
        live_desc = (
            "主任务正在运行中：模型=%s，已耗时=%.1fs，最近工具=[%s]，已输出正文末尾：\n%s"
            % (
                snap.get("model") or model,
                float(snap.get("elapsed") or 0),
                tools_brief or "暂无",
                (snap.get("text") or "")[-1200:] or "（尚未输出正文）",
            )
        )
    sys_p = (
        "你是旁路快问助手（BTW 模式）。用户正在等待一个进行中的长任务，顺便向你提了一个问题或询问当前进度。"
        "请仅基于提供的只读上下文与实时运行状态，用简洁、直接的中文快速回答（无需调用任何工具，绝不编造未发生的进展）。"
    )
    user_p = (
        "【实时任务状态】\n%s\n\n【近期对话摘要】\n%s\n\n【用户顺便提问】\n%s"
        % (live_desc, "\n".join(hist_lines) or "（无历史）", question[:1500])
    )
    cur_settings = ctx.load_settings()
    shield_enabled = bool(cur_settings.get("privacyShield", True)) and (pr.get("trust") != "trusted")
    pv_obj = (
        ctx.privacy_vault_mod.PrivacyVault(
            session_id=sid or "btw",
            provider_id=pr.get("id") or "relay",
            watchlist=cur_settings.get("privacyWatchlist") or [],
        )
        if shield_enabled else None
    )
    btw_msgs = [
        {"role": "system", "content": sys_p},
        {"role": "user", "content": user_p},
    ]
    out_chunks = []
    try:
        api = (pr.get("api") or "").strip()
        if not api:
            api = "anthropic" if pr.get("kind") == "anthropic" else (
                "responses" if pr.get("id") == "vulcan-gpt" else "chat"
            )
        runner = (
            pm.agent_run_responses if api == "responses"
            else (pm.agent_run_anthropic if api == "anthropic" else pm.agent_run)
        )
        runner(
            pr, model, btw_msgs,
            on_text=lambda s: out_chunks.append(s),
            on_think=lambda _s: None,
            on_tool=lambda _t: None,
            max_rounds=1, timeout=60, no_tools=True,
            session_id=(sid or "btw") + "_btw",
            max_tokens=1024,
            privacy_vault=pv_obj,
            privacy_strict_tools=False,
        )
        ans = "".join(out_chunks).strip() or "（模型未返回内容）"
        return h._json(200, {"ok": True, "answer": ans, "live": bool(snap)})
    except Exception as e:
        return h._json(500, {"error": "旁路快问失败：" + str(e)[:200]})


def handle_get(h, ctx, p):
    """Handle authenticated GET routes owned by chat_stream. Returns True if matched."""
    if p == "/api/task-spaces":
        q = parse_qs(urlparse(h.path).query)
        try:
            space_id = (q.get("id") or [""])[0]
            if space_id:
                return h._json(200, {
                    "space": ctx.TASK_SPACES.get(space_id),
                    "providers": ctx.providers_mod.public_view(ctx.providers_mod.load_providers()),
                })
            return h._json(200, {"spaces": ctx.TASK_SPACES.list((q.get("parent") or [""])[0])})
        except ctx.task_spaces_mod.SpaceError as exc:
            return h._json(exc.status, {"error": str(exc)})
        return None

    if p == "/api/sessions":
        q = parse_qs(urlparse(h.path).query)
        force = (q.get("refresh") or [""])[0] in ("1", "true", "yes")
        return h._json(200, {"sessions": ctx.ACP.list_sessions(force_refresh=force)})

    if p == "/api/transcript":
        q = parse_qs(urlparse(h.path).query)
        sid = (q.get("session") or [""])[0]
        if not sid:
            return h._json(400, {"error": "缺少 session"})
        d = ctx.trans_load_meta(sid)
        limit = (q.get("limit") or ["0"])[0]
        before = (q.get("before") or [None])[0]
        page, pinfo = ctx._paginate_messages(ctx.trans_messages_for_ui(sid), limit=limit, before=before)
        page = ctx._slim_messages_for_ui(page)
        return h._json(200, {
            "session": sid,
            "messages": page,
            "total": pinfo["total"],
            "start": pinfo["start"],
            "end": pinfo["end"],
            "hasMore": pinfo["hasMore"],
            "userBefore": pinfo["userBefore"],
            "usage": d.get("usage") or {},
        })

    if p == "/api/export":
        q = parse_qs(urlparse(h.path).query)
        sid = (q.get("session") or [""])[0]
        fmt = (q.get("fmt") or ["md"])[0]
        if not sid:
            return h._json(400, {"error": "缺少 session"})
        body = ctx.trans_export(sid, fmt)
        ct = ("application/json; charset=utf-8" if fmt == "json" else "text/markdown; charset=utf-8")
        h.send_response(200)
        data = body.encode()
        h.send_header("content-type", ct)
        h.send_header("content-length", str(len(data)))
        fn = "antigravity-%s.%s" % (sid[:8], "json" if fmt == "json" else "md")
        h.send_header("content-disposition", 'attachment; filename="%s"' % fn)
        h.end_headers()
        h.wfile.write(data)
        return None

    if p == "/api/running":
        q = parse_qs(urlparse(h.path).query)
        qsid = (q.get("session") or [""])[0].strip()
        rt_list = ctx.rtctl.list_running()
        with ctx.ACP.active_lock:
            acp_active = set(ctx.ACP.active_prompts)
        with ctx._LIVE_LOCK:
            live_sids = set(ctx._LIVE_RUNS.keys())
        rt_sids = {r.get("sid") or r.get("session") for r in rt_list if (r.get("sid") or r.get("session"))}
        active_sids = sorted(acp_active | rt_sids | live_sids)
        payload = {"running": rt_list, "activeSessions": active_sids}
        if qsid:
            acp_qsid = ctx._resolve_acp_sid(qsid)
            payload["session"] = qsid
            payload["active"] = (qsid in active_sids) or (acp_qsid in active_sids)
            snap = ctx._live_snapshot(qsid) or (acp_qsid and ctx._live_snapshot(acp_qsid))
            if snap:
                payload["live"] = snap
            try:
                payload["msgCount"] = len(ctx.trans_messages_for_ui(qsid))
            except Exception:
                payload["msgCount"] = 0
        return h._json(200, payload)

    if p == "/api/search":
        q = parse_qs(urlparse(h.path).query)
        return h._json(200, {"hits": ctx.trans_search((q.get("q") or [""])[0])})

    if p == "/api/approval/pending":
        q = parse_qs(urlparse(h.path).query)
        return h._json(200, ctx.list_pending_interactions(
            sid=(q.get("session") or [""])[0],
            approval_id=(q.get("approval") or [""])[0],
            otk=(q.get("otk") or [""])[0],
        ))

    if p == "/api/checkpoint/status":
        q = parse_qs(urlparse(h.path).query)
        cid = (q.get("id") or [""])[0]
        return h._json(200, {"id": cid, "revertedHunks": ctx.CHECKPOINTS.get_reverted_hunks(cid)})

    if p == "/api/session/events":
        q = parse_qs(urlparse(h.path).query)
        sid = (q.get("session") or [""])[0]
        after_seq = int((q.get("after_seq") or ["0"])[0] or 0)
        try:
            evs = ctx._get_trans_db().get_turn_events(sid, after_seq=after_seq)
        except Exception:
            evs = []
        return h._json(200, {"session": sid, "events": evs})

    if p == "/api/commands":
        return h._json(200, {"commands": ctx.COMMANDS})

    if p == "/api/events":
        q_params = parse_qs(urlparse(h.path).query)
        sid = (q_params.get("session") or [""])[0]
        acp = ctx.ACP
        if not acp.models and not acp.logged_out and acp.ready:
            acp.ensure_models_async()
        eq = ctx.EVENTS.subscribe(sid)
        h._sse_head()
        h._ev({
            "hello": 1,
            "session": sid,
            "bootId": ctx._BOOT_ID,
            "models": list(acp.models) if acp.models else None,
            "loggedOut": bool(acp.logged_out),
        })
        try:
            while not getattr(h, "_dead", False):
                try:
                    ev = eq.get(timeout=20)
                    h._ev(ev)
                except queue.Empty:
                    try:
                        b = b": ping\n\n"
                        h.wfile.write(("%x\r\n" % len(b)).encode() + b + b"\r\n")
                        h.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError, OSError):
                        h._dead = True
        finally:
            ctx.EVENTS.unsubscribe(eq)
            h._end()
        return None

    return UNHANDLED


def handle_post(h, ctx, p):
    """Handle authenticated POST routes owned by chat_stream. Returns True if matched."""
    if p in ("/api/task-spaces/create", "/api/task-spaces/apply", "/api/task-spaces/rollback"):
        body = h._body()
        try:
            space = (
                ctx.TASK_SPACES.create(body) if p.endswith("/create")
                else ctx.TASK_SPACES.change(body.get("id"), rollback=p.endswith("/rollback"))
            )
            return h._json(200, {"space": space})
        except ctx.task_spaces_mod.SpaceError as exc:
            return h._json(exc.status, {"error": str(exc)})
        except Exception as exc:
            return h._json(500, {"error": "子空间操作失败，未请求模型：" + type(exc).__name__})
        return None

    if p == "/api/session/new":
        b = h._body()
        try:
            req_cwd = (b.get("cwd") or "").strip()
            req_mdl = (b.get("model") or "").strip()
            acp = ctx.ACP
            sid = acp.new_session(req_cwd or None, req_mdl or None)
            if req_cwd and os.path.isdir(req_cwd):
                with ctx._TRANS_LOCK:
                    td_new = ctx.trans_load(sid)
                    td_new["cwd"] = os.path.realpath(req_cwd)
                    if req_mdl and not req_mdl.startswith("relay:"):
                        td_new["preferredModel"] = req_mdl
                        td_new["lastModel"] = req_mdl
                    ctx.trans_save(sid, td_new)
            elif req_mdl:
                ctx._save_session_model_meta(sid, req_mdl, "")
            return h._json(200, {
                "session": sid,
                "models": list(acp.models) if acp.models else None,
                "loggedOut": bool(acp.logged_out),
                "bootId": ctx._BOOT_ID,
                "cwd": req_cwd or ctx.WORKDIR,
            })
        except Exception as e:
            return h._json(500, {"error": str(e)[:200]})
        return None

    if p == "/api/session/load":
        b = h._body()
        sid = b.get("session")
        try:
            acp = ctx.ACP
            if not acp.models and not acp.logged_out and acp.ready:
                acp.ensure_models_async()
            acp_sid = ctx._resolve_acp_sid(sid)
            is_active = acp.is_prompt_active(sid) or acp.is_prompt_active(acp_sid)
            td_meta = ctx.trans_load_meta(sid)
            page, pinfo = ctx._paginate_messages(
                ctx.trans_messages_for_ui(sid),
                limit=b.get("limit"),
                before=b.get("before"),
            )
            page = ctx._slim_messages_for_ui(page)
            snap = ctx._live_snapshot(sid) or (acp_sid and ctx._live_snapshot(acp_sid))
            with ctx._LIVE_LOCK:
                live_active = (sid in ctx._LIVE_RUNS) or (bool(acp_sid) and acp_sid in ctx._LIVE_RUNS)
            run_active = bool(is_active or live_active or snap)
            running_info = {"active": run_active, "msgCount": pinfo["total"]}
            if snap:
                running_info["live"] = snap
            last_model = (td_meta.get("lastModel") or td_meta.get("preferredModel") or "").strip()
            last_effort = (td_meta.get("lastEffort") or "").strip()
            return h._json(200, {
                "session": sid,
                "models": list(acp.models) if acp.models else None,
                "loggedOut": bool(acp.logged_out),
                "bootId": ctx._BOOT_ID,
                "active": run_active,
                "cwd": td_meta.get("cwd") or ctx.WORKDIR,
                "worktree": td_meta.get("worktree"),
                "lastModel": last_model,
                "lastEffort": last_effort,
                "ctx": ctx._resolve_session_ctx(sid, td_meta),
                "usage": ctx._format_usage_payload(td_meta.get("usage")),
                "running": running_info,
                "messages": page,
                "total": pinfo["total"],
                "start": pinfo["start"],
                "end": pinfo["end"],
                "hasMore": pinfo["hasMore"],
                "userBefore": pinfo["userBefore"],
            })
        except Exception as e:
            return h._json(500, {"error": str(e)[:200]})
        return None

    if p == "/api/session/close":
        sid = h._body().get("session")
        acp_sid = ctx._resolve_acp_sid(sid)
        ctx.ACP.close_session(sid)
        if acp_sid and acp_sid != sid:
            ctx.ACP.close_session(acp_sid)
        return h._json(200, {"ok": True})

    if p == "/api/session/compact":
        b = h._body()
        sid = (b.get("session") or "").strip()
        if not sid:
            return h._json(400, {"error": "缺少 session"})
        if any(x.get("sid") == sid for x in ctx.rtctl.list_running()):
            return h._json(409, {"error": "该会话仍在运行，暂不压缩或换底以保护任务"})
        td_comp = ctx.trans_load_meta(sid)
        mdl_comp = (b.get("model") or td_comp.get("lastModel") or td_comp.get("preferredModel") or "").strip()
        try:
            route_comp = ctx.compress_mod.summary_route(
                mdl_comp, b.get("effort") if b.get("effort") is not None else (td_comp.get("lastEffort") or ""),
            )
        except ValueError as exc:
            return h._json(400, {"error": str(exc)})
        keep_recent = max(4, min(int(b.get("keepRecent") or ctx.compress_mod.KEEP_RECENT), 20))
        raw = ctx._clean_history_for_compact(sid)
        try:
            res = ctx.compress_mod.compact_now(
                sid, raw, keep_recent=keep_recent, route=route_comp,
                usage_context={
                    "role": "summary", "web_sid": sid,
                    "parent_native_sid": ctx._resolve_acp_sid(sid),
                },
            )
        except Exception as e:
            return h._json(400, {"error": str(e)[:240]})
        acp_rebound = False
        deferred_reason = "官方 ACP 暂未就绪，摘要尚未接管，保留原会话" if route_comp.get("kind") == "official" and not ctx.ACP.ready else ""
        if ctx.ACP.ready and route_comp.get("kind") == "official":
            try:
                mdl = (b.get("model") or "").strip()
                if mdl.startswith("relay:"):
                    mdl = ""
                ctx._rebind_acp_with_compacted(
                    sid, res["summary"], res["archive"],
                    res["covered"], res["kept"], model=mdl or None,
                )
                acp_rebound = True
            except Exception as exc:
                deferred_reason = str(exc) if isinstance(exc, ValueError) else "官方交接预检未通过，保留原会话"
        if int(res.get("afterTokens") or 0) > 0 and (acp_rebound or route_comp.get("kind") == "relay"):
            ctx._save_session_ctx_meta(sid, int(res["afterTokens"]), 0, force=True, source="estimate")
        return h._json(200, {
            "ok": True,
            "session": sid,
            "acpRebound": acp_rebound,
            "deferredReason": deferred_reason,
            "billingRoute": route_comp.get("kind"),
            "archive": res["archive"],
            "covered": res["covered"],
            "kept": res["kept"],
            "chars": res["chars"],
            "beforeTokens": res["beforeTokens"],
            "afterTokens": res["afterTokens"],
            "summarizer": res.get("summarizer") or "",
            "handoffSummary": res.get("summary") or "",
        })

    if p == "/api/model":
        b = h._body()
        sid = b.get("session")
        mdl = b.get("model")
        try:
            acp_sid, _ = ctx._ensure_or_bridge_acp_session(sid, model=mdl)
            ctx.ACP.set_model(acp_sid, mdl)
            if sid and mdl:
                ctx._save_session_model_meta(sid, mdl, "")
            return h._json(200, {"ok": True})
        except Exception as e:
            return h._json(500, {"error": str(e)[:150]})
        return None

    if p == "/api/prompt":
        return handle_prompt(h, ctx)

    if p == "/api/session/rename":
        b = h._body()
        ok = ctx.rename_session(b.get("session") or "", b.get("title") or "")
        return h._json(200 if ok else 404, {"ok": ok})

    if p == "/api/session/pin":
        b = h._body()
        sid = b.get("session") or ""
        if not sid:
            return h._json(400, {"error": "缺少 session"})
        m = ctx._meta()
        m.setdefault(sid, {})["pinned"] = bool(b.get("pinned"))
        ctx._save_meta(m)
        return h._json(200, {"ok": True})

    if p == "/api/session/delete":
        b = h._body()
        sid = b.get("session") or ""
        purge = bool(b.get("purge"))
        ctx.ACP.close_session(sid)
        ok = ctx.delete_session(sid, purge=purge)
        return h._json(200 if ok else 404, {"ok": ok, "purged": purge})

    if p == "/api/regenerate":
        b = h._body()
        sid = b.get("session") or ""
        pm = ctx.providers_mod
        pr = pm.get_provider(b.get("provider") or "")
        if not pr:
            return h._json(400, {"error": "上游不存在"})
        if not pm.pop_last(sid):
            return h._json(400, {"error": "没有可重生成的回复"})
        msgs = pm.get_msgs(sid)
        text = ""
        for m in reversed(msgs):
            if m.get("role") == "user":
                text = m.get("text") or ""
                pm.truncate(sid, len(msgs) - 1)
                break
        if not text:
            return h._json(400, {"error": "找不到上一条用户消息"})
        with ctx._TRANS_LOCK:
            td = ctx.trans_load(sid)
            tm = td.get("messages") or []
            for i in range(len(tm) - 1, -1, -1):
                if tm[i].get("role") == "user":
                    td["messages"] = tm[:i]
                    ctx.trans_save(sid, td)
                    break
        ctx.compress_mod.reset(sid)
        b["text"] = text
        b["_save_user_on_replay"] = True
        h._replay = b
        return handle_relay_prompt(h, ctx, replay=b)

    if p == "/api/edit":
        b = h._body()
        sid = b.get("session") or ""
        idx = int(b.get("index") or -1)
        mdl = (b.get("model") or "").strip()
        if mdl.startswith("relay:"):
            mdl = ""
        if idx < 0:
            return h._json(400, {"error": "缺少 index"})
        ctx.providers_mod.truncate(sid, idx)
        rebind_info = {"acpRebound": False, "acpPendingRebind": False, "keptMessages": 0}
        try:
            unified = ctx.trans_messages_for_ui(sid)
            if not unified:
                unified = list(ctx.trans_load(sid).get("messages") or [])
            u_cnt = 0
            cut_at = None
            for mi, m in enumerate(unified):
                if m.get("role") == "user":
                    if u_cnt == idx:
                        cut_at = mi
                        break
                    u_cnt += 1
            if cut_at is not None:
                rebind_info = ctx._rebind_acp_after_truncate(sid, cut_at, model=mdl or None)
            else:
                ctx.compress_mod.reset(sid)
        except Exception:
            pass
        return h._json(200, {
            "ok": True,
            "acpRebound": bool(rebind_info.get("acpRebound")),
            "acpPendingRebind": bool(rebind_info.get("acpPendingRebind")),
            "keptMessages": int(rebind_info.get("keptMessages") or 0),
            "messages": ctx.providers_mod.get_msgs(sid),
        })

    if p == "/api/branch":
        b = h._body()
        sid = b.get("session") or ""
        at = int(b.get("at") or 0)
        new_sid = b.get("newSession") or ("b" + uuid.uuid4().hex[:10])
        ok = ctx.providers_mod.fork(sid, at, new_sid)
        if not ok:
            return h._json(400, {"error": "分支失败"})
        return h._json(200, {"ok": True, "session": new_sid, "messages": ctx.providers_mod.get_msgs(new_sid)})

    if p == "/api/stop":
        b = h._body()
        sid = b.get("session") or ""
        rid = b.get("id") or ""
        ok = False
        if rid:
            ok = bool(ctx.rtctl.request_stop(rid))
        else:
            hit = ctx.rtctl.stop_by_session(sid)
            ok = bool(hit)
            if sid:
                ctx.cancel_pending_confirms(sid)
                ctx.cancel_pending_asks(sid)
                ctx.drain_steer(sid)
            if sid:
                acp_sid = ctx._resolve_acp_sid(sid)
                if ctx.ACP.is_prompt_active(acp_sid):
                    ok = ctx.ACP.cancel_session(acp_sid) or ok
                elif ctx.ACP.is_prompt_active(sid):
                    ok = ctx.ACP.cancel_session(sid) or ok
            if hit and sid:
                ctx.rtctl.wait_session_stopped_idle(sid, timeout=2.0)
        return h._json(200, {"ok": bool(ok), "running": ctx.rtctl.list_running()})

    if p == "/api/converge":
        b = h._body()
        sid = b.get("session") or ""
        rid = b.get("id") or ""
        if rid:
            ok = bool(ctx.rtctl.request_converge(rid))
        else:
            ok = bool(ctx.rtctl.converge_by_session(sid))
        return h._json(200, {"ok": bool(ok), "running": ctx.rtctl.list_running()})

    if p in ("/api/confirm", "/api/approval/respond"):
        b = h._body()
        cid = b.get("cid") or b.get("id") or ""
        req_sid = b.get("sid") or b.get("session") or ""
        dec = (b.get("decision") or "").strip().lower()
        if dec not in ("once", "deny", "session_allow"):
            dec = "once" if bool(b.get("allow")) else "deny"
        with ctx.CONFIRM_LOCK:
            box = ctx.PENDING_CONFIRM.get(cid)
            if not box or box.get("decided"):
                h._json(410, {"error": "确认已过期或已处理"})
                return None
            if req_sid and box.get("sid") and req_sid != box.get("sid"):
                h._json(403, {"error": "会话不匹配"})
                return None
            if dec == "session_allow" and (
                (box.get("risk") or {}).get("unallowable")
                or (box.get("risk") or {}).get("requires_confirmation")
            ):
                dec = "once"
            box["decision"] = dec
            box["decided"] = True
            box["ev"].set()
        return h._json(200, {"ok": True, "decision": dec, "allow": dec != "deny"})

    if p == "/api/ask/respond":
        b = h._body()
        qid = b.get("qid") or b.get("id") or ""
        req_sid = b.get("sid") or b.get("session") or ""
        cancelled = bool(b.get("cancelled") or b.get("skip"))
        selected = b.get("selected") or []
        if isinstance(selected, str):
            selected = [selected]
        selected = [str(x).strip()[:200] for x in selected if str(x).strip()][:8]
        custom = str(b.get("custom") or "").strip()[:1500]
        with ctx.ASK_LOCK:
            box = ctx.PENDING_ASK.get(qid)
            if not box or box.get("decided"):
                h._json(410, {"error": "提问已过期或已提交"})
                return None
            if req_sid and box.get("sid") and req_sid != box.get("sid"):
                h._json(403, {"error": "会话不匹配"})
                return None
            box["selected"] = selected
            box["custom"] = custom
            box["cancelled"] = cancelled
            box["decided"] = True
            box["ev"].set()
        return h._json(200, {"ok": True})

    if p == "/api/relay/steer":
        b = h._body()
        sid = (b.get("session") or "").strip()
        txt = (b.get("text") or "").strip()
        if not sid or not txt:
            return h._json(400, {"error": "缺少 session 或纠偏内容"})
        n = ctx.push_steer(sid, txt)
        return h._json(200, {"ok": True, "queued": n})

    if p == "/api/relay/btw":
        return handle_relay_btw(h, ctx)

    if p == "/api/checkpoint/rollback":
        b = h._body()
        cid = b.get("id") or ""
        do_rewind = bool(b.get("rewind"))
        force_rb = bool(b.get("force"))
        req_sid = (b.get("session") or "").strip()
        mdl = (b.get("model") or "").strip()
        if mdl.startswith("relay:"):
            mdl = ""
        try:
            res = ctx.CHECKPOINTS.rollback(cid, force=force_rb)
            if res.get("conflicts") and not res.get("restored") and not force_rb:
                return h._json(409, {
                    "error": "检测到后续新修改冲突，已阻止自动覆盖：" + "、".join(res["conflicts"]),
                    **res,
                })
            if do_rewind:
                target_sid = req_sid or res.get("sid") or ""
                rewound_prompt = ""
                rebind_info = None
                if target_sid:
                    unified = ctx.trans_messages_for_ui(target_sid)
                    if not unified:
                        unified = list(ctx.trans_load(target_sid).get("messages") or [])
                    hit_idx = None
                    for mi, m in enumerate(unified):
                        ck = m.get("checkpoint")
                        if isinstance(ck, dict) and ck.get("id") == cid:
                            hit_idx = mi
                            break
                    if hit_idx is None and res.get("ts"):
                        cts = int(res["ts"])
                        for mi in range(len(unified) - 1, -1, -1):
                            m = unified[mi]
                            if m.get("role") == "assistant" and abs(int(m.get("ts") or 0) - cts) <= 45:
                                hit_idx = mi
                                break
                    if hit_idx is not None:
                        cut_at = hit_idx
                        if hit_idx > 0 and unified[hit_idx - 1].get("role") == "user":
                            cut_at = hit_idx - 1
                            rewound_prompt = (unified[cut_at].get("text") or "").strip()
                        rebind_info = ctx._rebind_acp_after_truncate(target_sid, cut_at, model=mdl or None)
                res["rewound"] = bool(rebind_info)
                res["acpRebound"] = bool((rebind_info or {}).get("acpRebound"))
                res["acpPendingRebind"] = bool((rebind_info or {}).get("acpPendingRebind"))
                res["keptMessages"] = int((rebind_info or {}).get("keptMessages") or 0)
                res["rewoundPrompt"] = rewound_prompt
            return h._json(200, res)
        except Exception as e:
            return h._json(400, {"error": str(e)[:200]})
        return None

    if p == "/api/checkpoint/revert_hunk":
        b = h._body()
        try:
            res = ctx.CHECKPOINTS.revert_hunk(b.get("id") or "", b.get("file") or "", b.get("patch") or "")
            return h._json(200, res)
        except Exception as e:
            return h._json(400, {"error": str(e)[:200]})
        return None

    if p == "/api/relay/prompt":
        return handle_relay_prompt(h, ctx)

    return UNHANDLED
