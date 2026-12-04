"""Relay OpenAI Chat Completions agent loop (default agent_run entry)."""
import json

import continuation_engine as CE

from . import messages as _msgs, metrics, proto_xml, runtime_support, tools_runtime, transport, wire
from .contracts import (
    StopRequested,
    UA,
    UpstreamHTTPError,
    _PLAN_BLOCKED_TOOLS,
    _PRIVACY_SYSTEM_HINT,
)


def agent_run(provider, model, messages, on_text, on_think, on_tool,
              max_rounds=40, timeout=300, on_confirm=None, effort=None,
              should_stop=None, no_tools=False, plan_mode=False,
              session_id=None, max_tokens=None, on_stage=None,
              confirm_enabled=True, ping_cb=None, profile=None,
              on_progress=None, on_seam=None, should_converge=None,
              privacy_vault=None, privacy_strict_tools=False):
    """带工具调用的多轮循环。支持原生 Function Calling 与 XML 零格式税引擎双轨。"""
    if (provider.get("toolMode") == "xml") and not no_tools:
        return proto_xml.agent_run_xml(
            provider, model, messages, on_text, on_think, on_tool,
            max_rounds=max_rounds, timeout=max(timeout, 660), on_confirm=on_confirm,
            effort=effort, should_stop=should_stop, no_tools=False,
            plan_mode=plan_mode, session_id=session_id, max_tokens=max_tokens,
            on_stage=on_stage, confirm_enabled=confirm_enabled, ping_cb=ping_cb,
            profile=profile, on_progress=on_progress, on_seam=on_seam,
            should_converge=should_converge,
            privacy_vault=privacy_vault, privacy_strict_tools=privacy_strict_tools,
        )
    import agent_tools as AT
    return runtime_support._call_with_run_ctx(
        AT, session_id, provider, model,
        lambda: _agent_run_chat_impl(
            provider, model, messages, on_text, on_think, on_tool,
            max_rounds=max_rounds, timeout=timeout, on_confirm=on_confirm,
            effort=effort, should_stop=should_stop, no_tools=no_tools,
            plan_mode=plan_mode, session_id=session_id, max_tokens=max_tokens,
            on_stage=on_stage, confirm_enabled=confirm_enabled, ping_cb=ping_cb,
            profile=profile, on_progress=on_progress, on_seam=on_seam,
            should_converge=should_converge,
            privacy_vault=privacy_vault, privacy_strict_tools=privacy_strict_tools,
        ),
    )


def _agent_run_chat_impl(provider, model, messages, on_text, on_think, on_tool,
              max_rounds=40, timeout=300, on_confirm=None, effort=None,
              should_stop=None, no_tools=False, plan_mode=False,
              session_id=None, max_tokens=None, on_stage=None,
              confirm_enabled=True, ping_cb=None, profile=None,
              on_progress=None, on_seam=None, should_converge=None,
              privacy_vault=None, privacy_strict_tools=False):
    import agent_tools as AT

    if privacy_vault is not None:
        privacy_vault.reset_turn_stats()

    base = transport._norm_base(provider.get("base"))
    key = provider.get("key") or ""
    url = base + "/v1/chat/completions"
    hdr = {"content-type": "application/json",
           "authorization": "Bearer " + key,
           "user-agent": provider.get("ua") or UA,
           "accept": "text/event-stream"}
    if provider.get("originator"):
        hdr["originator"] = provider["originator"]
    _msgs._apply_surplus_controls(provider, hdr=hdr)

    eff_profile = "chat" if no_tools else (profile or provider.get("toolProfile") or "code")
    if no_tools:
        sys_txt = AT.system_prompt(profile="chat", include_memory=False)
        ctools = []
    elif plan_mode:
        sys_txt = AT.system_prompt(profile=eff_profile, include_memory=False) + "\n\n【Plan 规划模式】当前处于只读规划模式：可以阅读和调研文件，但严禁修改文件或执行写命令，请输出清晰分步计划等待用户确认。"
        ctools = AT.get_tools_for_profile(eff_profile, plan_mode=True, blocked=_PLAN_BLOCKED_TOOLS)
    else:
        sys_txt = AT.system_prompt(profile=eff_profile, include_memory=False)
        ctools = AT.get_tools_for_profile(eff_profile, plan_mode=False)
    if privacy_vault is not None:
        sys_txt = sys_txt + _PRIVACY_SYSTEM_HINT
    allowed_set = {(t.get("function") or {}).get("name") for t in ctools if (t.get("function") or {}).get("name")}

    mem_blk = AT.memory_context_block() if hasattr(AT, "memory_context_block") else ""
    base_msgs = _msgs._inject_memory_into_messages(_msgs._trim_images(list(messages)), mem_blk)
    msgs = [{"role": "system", "content": sys_txt}] + base_msgs
    total = {"in": 0, "out": 0, "rounds": 0, "turn_trace": []}
    last_shot = ""
    tracker = tools_runtime._DoomLoopTracker()
    try:
        if hasattr(AT, "set_last_shot"):
            AT.set_last_shot("")
        else:
            AT.LAST_SHOT = ""
        if hasattr(AT, "reset_pending_images"):
            AT.reset_pending_images()
    except Exception:
        pass
    allow_vision = bool(provider.get("vision", True))

    use_cache_key = bool(session_id) and ("gpt" in (model or "").lower())
    use_stream_opts = True
    use_tool_choice = "surplusintelligence.ai" not in base.lower()
    eff_val = _msgs._map_effort_for_chat(effort)
    strict_params = bool(provider.get("strictParams"))
    total.update({
        "apiProtocol": "chat",
        "requestedModel": model,
        "requestedEffort": (effort or "default"),
        "effectiveEffort": (eff_val or "default"),
    })
    cur_max_tokens = int(max_tokens) if (max_tokens and int(max_tokens) > 0) else 0
    ctl = runtime_support._make_continuation(
        provider, model, "chat", on_text=on_text, on_think=on_think, on_stage=on_stage,
        on_progress=on_progress, on_seam=on_seam, should_converge=should_converge,
        tools_available=bool(ctools), session_id=session_id, max_tokens=max_tokens,
        distill_fn=(runtime_support._make_distill_fn(url, hdr, model, provider=provider) if provider.get("distill", True) else None))
    loop_limit = (ctl.max_segments + 3) if no_tools else (max_rounds + ctl.max_segments + 3)
    for rnd in range(loop_limit):
        if should_stop and should_stop():
            raise StopRequested("用户已停止")
        send_msgs = _msgs._mask_old_tool_outputs(msgs, kind="chat")
        if privacy_vault is not None:
            send_msgs = privacy_vault.mask_obj(send_msgs)
        body = {"model": model, "messages": send_msgs, "stream": True}
        if use_stream_opts:
            body["stream_options"] = {"include_usage": True}
        if use_cache_key:
            body["prompt_cache_key"] = "agweb-" + str(session_id)[:48]
        if cur_max_tokens > 0:
            body["max_tokens"] = cur_max_tokens
        if ctools:
            body["tools"] = ctools
            if use_tool_choice:
                body["tool_choice"] = "auto"
        if eff_val:
            body["reasoning_effort"] = eff_val
        _msgs._apply_surplus_controls(provider, body=body)
        opt_cands = ("prompt_cache_key", "reasoning_effort", "stream_options", "tool_choice")
        ctl.begin_segment()
        seg_text_cb, seg_think_cb, flush_unmask = runtime_support._make_unmask_callbacks(ctl.text_cb, ctl.think_cb, privacy_vault)
        for _retry in range(5):
            try:
                text, tcs, usage = wire._oai_stream(url, hdr, body, seg_text_cb,
                                               seg_think_cb, timeout,
                                               should_stop=should_stop, ping_cb=ping_cb,
                                               stop_pred=ctl.stop_pred)
                break
            except UpstreamHTTPError as exc:
                # 仅精确撤除上游明确拒绝的可选参数；永不静默删 tools
                bad = transport._match_optional_param(exc, opt_cands)
                if not bad and "tool_choice" in body and exc.status in (400, 403, 422) and "provider_not_in_key_scope" in (exc.body or ""):
                    bad = "tool_choice"
                if bad and bad in body:
                    if bad == "reasoning_effort" and strict_params:
                        raise RuntimeError("严格参数模式：上游拒绝思考参数 reasoning_effort=%s，已停止请求" % (eff_val or effort))
                    body.pop(bad, None)
                    if bad == "prompt_cache_key":
                        use_cache_key = False
                    elif bad == "reasoning_effort":
                        _msgs._note_effort_fallback(total, effort or eff_val, "reasoning_effort", on_stage=on_stage, rnd=rnd + 1)
                        eff_val = None
                    elif bad == "stream_options":
                        use_stream_opts = False
                    elif bad == "tool_choice":
                        use_tool_choice = False
                    continue
                raise
        flush_unmask()
        if privacy_vault is not None:
            text = privacy_vault.unmask_text(text)
            if usage.get("_reasoning_content"):
                usage["_reasoning_content"] = privacy_vault.unmask_text(usage["_reasoning_content"])
            if privacy_vault.turn_masked_count:
                total["privacyMasked"] = privacy_vault.turn_masked_count
        metrics._record_round_context(total, usage)
        total["in"] += usage.get("in", 0)
        total["out"] += usage.get("out", 0)
        for k in ("think", "cacheRead", "cacheWrite"):
            if usage.get(k):
                total[k] = total.get(k, 0) + usage[k]
        if usage.get("cacheReported"):
            total["cacheReported"] = True
        total["rounds"] = rnd + 1
        if usage.get("_finish_reason"):
            total["_finish_reason"] = usage["_finish_reason"]
        total["_saw_done"] = bool(usage.get("_saw_done"))
        metrics._record_llm_call(total, rnd + 1, "chat", model, usage, tools_count=len([] if no_tools else tcs))

        if usage.get("_adapted_params") and "messages" in str(usage.get("_adapted_params")):
            CE.profile_writeback(provider, model, "reasoning_roundtrip", False)
        plan = ctl.finish_segment(
            finish_reason=usage.get("_finish_reason"), saw_done=bool(usage.get("_saw_done")),
            text=text, tcs=([] if no_tools else tcs), reasoning=usage.get("_reasoning_content") or "",
            usage=usage)
        act = plan["action"]
        if act == "retry":
            if on_stage and plan.get("notice"):
                on_stage({"phase": "waiting", "round": rnd + 2, "label": plan["notice"]})
            if usage.get("_stream_incomplete") and transport._TRANSIENT_RETRY_DELAYS:
                transport._sleep_with_stop(min(1.5, transport._TRANSIENT_RETRY_DELAYS[0]), should_stop=should_stop, ping_cb=ping_cb)
            continue
        if act == "fail":
            raise RuntimeError(plan.get("notice") or "上游返回异常")
        if act == "continue":
            drop = int(plan.get("drop_tail") or 0)
            if drop:
                del msgs[-drop:]
            msgs.extend(plan["append"])
            if plan.get("effort"):
                eff_val = plan["effort"]
            if plan.get("max_tokens"):
                cur_max_tokens = int(plan["max_tokens"])
            if plan.get("degraded"):
                total["degraded"] = plan["degraded"]
            continue
        if act == "done":
            fr = usage.get("_finish_reason")
            rc = usage.get("_reasoning_content") or ""
            saw_done = bool(usage.get("_saw_done"))
            has_text = bool(ctl.stitcher.canonical.strip())
            if plan.get("notice"):
                ctl.stitcher.close_open_fence()
                on_text("\n\n> ⚠️ %s" % plan["notice"])
            if not has_text and rc:
                total["_truncated_think"] = rc
                if fr == "length":
                    total["_empty_reason"] = "length"
                elif (not fr) and (not saw_done):
                    total["_empty_reason"] = "stream_eof"
                else:
                    total["_empty_reason"] = "empty"
            total.update(ctl.summary())
            if plan.get("degraded"):
                total["degraded"] = plan["degraded"]
            return total
        # act == "run_tools" → 继续往下执行工具

        asst_msg = {
            "role": "assistant",
            "content": (ctl.stitcher.seg_text or None),
            "tool_calls": [
                {"id": t["id"] or ("call_%d_%d" % (rnd, i)),
                 "type": "function",
                 "function": {"name": t["name"], "arguments": t["args"] or "{}"}}
                for i, t in enumerate(tcs)
            ],
        }
        # 轮内保留原生 reasoning_content（DeepSeek/Kimi/GLM/Qwen/MiniMax 必需），跨用户轮不持久回灌
        if usage.get("_reasoning_content") and any(
            x in (model or "").lower() for x in ("deepseek", "kimi", "glm", "qwen", "minimax", "r1")
        ):
            asst_msg["reasoning_content"] = usage["_reasoning_content"]
        msgs.append(asst_msg)

        receipts = {}
        results = tools_runtime._run_tools_parallel(
            tcs, rnd, AT, on_tool, on_confirm,
            plan_mode=plan_mode, tracker=tracker, confirm_enabled=confirm_enabled,
            allowed_tools=allowed_set, should_stop=should_stop,
            privacy_vault=privacy_vault, privacy_strict_tools=privacy_strict_tools,
            receipts_out=receipts,
        )
        was_len_trunc = (usage.get("_finish_reason") == "length")
        tc_map = {(t["id"] or ("call_%d_%d" % (rnd, i))): t for i, t in enumerate(tcs)}
        for tid, res in results:
            if was_len_trunc and "[参数 JSON 解析失败" in res:
                res += "\n[提示：本轮输出触发 max_tokens 截断导致工具参数不完整；请拆分为更小的 patch_file 或分步写入。]"
            msgs.append({"role": "tool", "tool_call_id": tid, "content": res})
            tc_obj = tc_map.get(tid) or {}
            ctl.note_tool_result(tc_obj.get("name") or "tool", res)
            total["turn_trace"].append(_msgs._make_trace_item(
                tc_obj.get("name") or "tool", tc_obj.get("args") or "{}", res,
                receipt=receipts.get(tid),
            ))

        round_imgs, last_shot = _msgs._collect_round_images(AT, last_shot)
        if round_imgs:
            if allow_vision:
                parts = []
                for img_p, img_lbl in round_imgs:
                    try:
                        mime, b64, im_w, im_h = _msgs._encode_image_item(img_p)
                        parts.append({"type": "text", "text": "本地图片 [%s]：" % img_lbl})
                        parts.append({"type": "image_url", "image_url": {"url": "data:%s;base64,%s" % (mime, b64)}})
                        total["images"] = total.get("images", 0) + 1
                        total["visionTokens"] = total.get("visionTokens", 0) + (im_w * im_h) // 750
                    except Exception:
                        pass
                if parts:
                    msgs.append({"role": "user", "content": parts})
                    msgs = _msgs._trim_images(msgs)
            else:
                msgs.append({"role": "user", "content": "[提示] 当前上游未启用视觉输入，无法直接查看图片；请勿去翻配置文件或偷调其他模型，改用文本/OCR/坐标数据继续或向用户说明。"})
    return total

