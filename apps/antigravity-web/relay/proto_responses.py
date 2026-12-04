"""Relay OpenAI Responses API agent loop."""
import json

import continuation_engine as CE

from . import messages as _msgs, metrics, runtime_support, tools_runtime, transport, wire
from .contracts import (
    StopRequested,
    UA,
    UpstreamHTTPError,
    _PLAN_BLOCKED_TOOLS,
    _PRIVACY_SYSTEM_HINT,
)


def agent_run_responses(provider, model, messages, on_text, on_think, on_tool,
                        max_rounds=40, timeout=300, on_confirm=None,
                        effort=None, should_stop=None, no_tools=False,
                        plan_mode=False, session_id=None, max_tokens=None,
                        on_stage=None, confirm_enabled=True, ping_cb=None,
                        profile=None,
                        on_progress=None, on_seam=None, should_converge=None,
                        privacy_vault=None, privacy_strict_tools=False):
    import agent_tools as AT
    return runtime_support._call_with_run_ctx(
        AT, session_id, provider, model,
        lambda: _agent_run_responses_impl(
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


def _agent_run_responses_impl(provider, model, messages, on_text, on_think, on_tool,
                        max_rounds=40, timeout=300, on_confirm=None,
                        effort=None, should_stop=None, no_tools=False,
                        plan_mode=False, session_id=None, max_tokens=None,
                        on_stage=None, confirm_enabled=True, ping_cb=None,
                        profile=None,
                        on_progress=None, on_seam=None, should_converge=None,
                        privacy_vault=None, privacy_strict_tools=False):
    """用 Responses API 跑 agent 循环（无状态，手动回灌历史 + 轮内原生 CoT 透传 + 跨轮记忆）。"""
    import agent_tools as AT

    if privacy_vault is not None:
        privacy_vault.reset_turn_stats()

    base = transport._norm_base(provider.get("base"))
    key = provider.get("key") or ""
    url = base + "/v1/responses"
    hdr = {"content-type": "application/json",
           "authorization": "Bearer " + key,
           "user-agent": provider.get("ua") or UA,
           "accept": "text/event-stream"}
    if provider.get("originator"):
        hdr["originator"] = provider["originator"]
    _msgs._apply_surplus_controls(provider, hdr=hdr)

    eff_profile = "chat" if no_tools else (profile or provider.get("toolProfile") or "code")
    prof_tools = AT.get_tools_for_profile(
        eff_profile, plan_mode=plan_mode,
        blocked=_PLAN_BLOCKED_TOOLS if plan_mode else None,
    )
    rtools = []
    allowed_set = set()
    for t in prof_tools:
        f = t.get("function") or {}
        nm = f.get("name")
        if not nm:
            continue
        allowed_set.add(nm)
        rtools.append({"type": "function", "name": nm,
                       "description": f.get("description") or "",
                       "parameters": f.get("parameters") or {}})

    mem_blk = AT.memory_context_block() if hasattr(AT, "memory_context_block") else ""
    base_msgs = _msgs._inject_memory_into_messages(_msgs._trim_images(list(messages)), mem_blk)
    inp = _msgs._to_responses_input(base_msgs)
    if no_tools:
        instructions = AT.system_prompt(profile="chat", include_memory=False)
    elif plan_mode:
        instructions = AT.system_prompt(profile=eff_profile, include_memory=False) + "\n\n【Plan 规划模式】当前处于只读规划模式：可以阅读和调研文件，但严禁修改文件或执行写命令，请输出清晰分步计划等待用户确认。"
    else:
        instructions = AT.system_prompt(profile=eff_profile, include_memory=False)
    if privacy_vault is not None:
        instructions = instructions + _PRIVACY_SYSTEM_HINT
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

    use_cache_key = bool(session_id)
    use_include = True
    use_store = True
    use_tool_choice = "surplusintelligence.ai" not in base.lower()
    cur_effort = _msgs._map_effort_for_responses(effort)
    use_effort = bool(cur_effort)
    strict_params = bool(provider.get("strictParams"))
    total.update({
        "apiProtocol": "responses",
        "requestedModel": model,
        "requestedEffort": (effort or "default"),
        "effectiveEffort": (cur_effort or "default"),
    })
    cur_max_tok = int(max_tokens) if (max_tokens and int(max_tokens) > 0) else 0
    ctl = runtime_support._make_continuation(
        provider, model, "responses", on_text=on_text, on_think=on_think, on_stage=on_stage,
        on_progress=on_progress, on_seam=on_seam, should_converge=should_converge,
        tools_available=bool(rtools), session_id=session_id, max_tokens=max_tokens)
    loop_limit = (ctl.max_segments + 3) if no_tools else (max_rounds + ctl.max_segments + 3)
    for rnd in range(loop_limit):
        if should_stop and should_stop():
            raise StopRequested("用户已停止")
        send_inp = _msgs._mask_old_tool_outputs(inp, kind="responses")
        if privacy_vault is not None:
            send_inp = privacy_vault.mask_obj(send_inp)
        body = {"model": model, "input": send_inp, "stream": True,
                "instructions": instructions}
        if use_store:
            body["store"] = False
        if use_include:
            body["include"] = ["reasoning.encrypted_content"]
        if use_cache_key:
            body["prompt_cache_key"] = "agweb-" + str(session_id)[:48]
        if cur_max_tok > 0:
            body["max_output_tokens"] = cur_max_tok
        if rtools:
            body["tools"] = rtools
            if use_tool_choice:
                body["tool_choice"] = "auto"
        if use_effort and cur_effort:
            if cur_effort == "none":
                body["reasoning"] = {"effort": "none"}
            else:
                body["reasoning"] = {"effort": cur_effort, "summary": "auto"}
        _msgs._apply_surplus_controls(provider, body=body)
        opt_cands = ("prompt_cache_key", "include", "store", "reasoning", "tool_choice")
        ctl.begin_segment()
        seg_text_cb, seg_think_cb, flush_unmask = runtime_support._make_unmask_callbacks(ctl.text_cb, ctl.think_cb, privacy_vault)
        for _retry in range(5):
            try:
                text, calls, usage = wire._responses_stream(
                    url, hdr, body, seg_text_cb, seg_think_cb, timeout,
                    should_stop=should_stop, ping_cb=ping_cb, stop_pred=ctl.stop_pred,
                )
                break
            except UpstreamHTTPError as exc:
                bad = transport._match_optional_param(exc, opt_cands)
                if not bad and "tool_choice" in body and exc.code in (400, 403, 422) and "provider_not_in_key_scope" in (exc.body or ""):
                    bad = "tool_choice"
                if bad and bad in body:
                    if bad == "reasoning" and strict_params:
                        raise RuntimeError("严格参数模式：上游拒绝思考参数 reasoning=%s，已停止请求" % (cur_effort or effort))
                    body.pop(bad, None)
                    if bad == "prompt_cache_key":
                        use_cache_key = False
                    elif bad == "include":
                        use_include = False
                    elif bad == "store":
                        use_store = False
                    elif bad == "reasoning":
                        use_effort = False
                        _msgs._note_effort_fallback(total, effort or cur_effort, "reasoning", on_stage=on_stage, rnd=rnd + 1)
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

        tcs = [] if no_tools else [{"id": c["call_id"], "name": c["name"], "args": c["args"] or "{}"} for c in calls]
        metrics._record_llm_call(total, rnd + 1, "responses", model, usage, tools_count=len(tcs))
        if usage.get("_adapted_params") and "messages" in str(usage.get("_adapted_params")):
            CE.profile_writeback(provider, model, "reasoning_roundtrip", False)
        plan = ctl.finish_segment(
            finish_reason=usage.get("_finish_reason"), saw_done=bool(usage.get("_saw_done")),
            text=text, tcs=tcs, reasoning=usage.get("_reasoning_content") or "", usage=usage)
        act = plan["action"]
        if act == "retry":
            if usage.get("_stream_incomplete") and transport._TRANSIENT_RETRY_DELAYS:
                transport._sleep_with_stop(min(1.5, transport._TRANSIENT_RETRY_DELAYS[0]), should_stop=should_stop, ping_cb=ping_cb)
            continue
        if act == "fail":
            raise RuntimeError(plan.get("notice") or "Responses 返回异常")
        if act == "continue":
            drop = int(plan.get("drop_tail") or 0)
            if drop:
                del inp[-drop:]
            inp.extend(_msgs._to_responses_input(plan["append"]))
            if plan.get("effort") in ("low", "medium", "high"):
                cur_effort = plan["effort"]
            elif plan.get("effort") == "none":
                use_effort = False
            if plan.get("max_tokens"):
                cur_max_tok = int(plan["max_tokens"])
            if plan.get("degraded"):
                total["degraded"] = plan["degraded"]
            continue
        if act == "done":
            if plan.get("notice"):
                ctl.stitcher.close_open_fence()
                on_text("\n\n> ⚠️ %s" % plan["notice"])
            total.update(ctl.summary())
            if plan.get("degraded"):
                total["degraded"] = plan["degraded"]
            return total
        if usage.get("_native_items"):
            inp.extend(usage["_native_items"])
        else:
            for c in calls:
                inp.append({"type": "function_call", "call_id": c["call_id"],
                            "name": c["name"], "arguments": c["args"] or "{}"})

        receipts = {}
        results = tools_runtime._run_tools_parallel(
            tcs, rnd, AT, on_tool, on_confirm,
            plan_mode=plan_mode, tracker=tracker, confirm_enabled=confirm_enabled,
            allowed_tools=allowed_set, should_stop=should_stop,
            privacy_vault=privacy_vault, privacy_strict_tools=privacy_strict_tools,
            receipts_out=receipts,
        )
        tc_map = {t["id"]: t for t in tcs}
        for tid, res in results:
            inp.append({"type": "function_call_output",
                        "call_id": tid, "output": res})
            tc_obj = tc_map.get(tid) or {}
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
                        parts.append({"type": "input_text", "text": "本地图片 [%s]：" % img_lbl})
                        parts.append({"type": "input_image", "image_url": "data:%s;base64,%s" % (mime, b64)})
                        total["images"] = total.get("images", 0) + 1
                        total["visionTokens"] = total.get("visionTokens", 0) + (im_w * im_h) // 750
                    except Exception:
                        pass
                if parts:
                    inp.append({"role": "user", "content": parts})
                    inp = _msgs._trim_images(inp)
            else:
                inp.append({"role": "user", "content": [
                    {"type": "input_text", "text": "[提示] 当前上游未启用视觉输入，无法直接查看图片；请勿去翻配置文件或偷调其他模型，改用文本/OCR/坐标数据继续或向用户说明。"}
                ]})
    return total

