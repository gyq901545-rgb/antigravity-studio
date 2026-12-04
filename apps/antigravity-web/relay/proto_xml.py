"""Relay XML tool-engine agent loop (reuses wire._oai_stream)."""
import json

import tool_engine as TE

from . import messages as _msgs, metrics, runtime_support, tools_runtime, transport, wire
from .contracts import (
    StopRequested,
    UA,
    UpstreamHTTPError,
    _PLAN_BLOCKED_TOOLS,
    _PRIVACY_SYSTEM_HINT,
)


def agent_run_xml(provider, model, messages, on_text, on_think, on_tool,
                  max_rounds=40, timeout=660, on_confirm=None, effort=None,
                  should_stop=None, no_tools=False, plan_mode=False,
                  session_id=None, max_tokens=None, on_stage=None,
                  confirm_enabled=True, ping_cb=None, profile=None,
                  on_progress=None, on_seam=None, should_converge=None,
                  privacy_vault=None, privacy_strict_tools=False):
    import agent_tools as AT
    return runtime_support._call_with_run_ctx(
        AT, session_id, provider, model,
        lambda: _agent_run_xml_impl(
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


def _agent_run_xml_impl(provider, model, messages, on_text, on_think, on_tool,
                  max_rounds=40, timeout=660, on_confirm=None, effort=None,
                  should_stop=None, no_tools=False, plan_mode=False,
                  session_id=None, max_tokens=None, on_stage=None,
                  confirm_enabled=True, ping_cb=None, profile=None,
                  on_progress=None, on_seam=None, should_converge=None,
                  privacy_vault=None, privacy_strict_tools=False):
    """纯文本上游的双模语义定界工具引擎（SDP-v1）：零格式税 + 4位短 Nonce + 首批截断 + 自愈闭环。"""
    import agent_tools as AT

    if privacy_vault is not None:
        privacy_vault.reset_turn_stats()

    base = transport._norm_base(provider.get("base"))
    key = provider.get("key") or ""
    url = base + "/v1/chat/completions"
    hdr = {
        "content-type": "application/json",
        "authorization": "Bearer " + key,
        "user-agent": provider.get("ua") or UA,
        "accept": "text/event-stream",
    }
    if provider.get("originator"):
        hdr["originator"] = provider["originator"]

    eff_profile = "chat" if no_tools else (profile or provider.get("toolProfile") or "code")
    ctools = AT.get_tools_for_profile(
        eff_profile, plan_mode=plan_mode,
        blocked=_PLAN_BLOCKED_TOOLS if plan_mode else None,
    )
    tool_schemas = {
        (t.get("function") or {}).get("name"): (t.get("function") or {}).get("parameters") or {}
        for t in ctools if (t.get("function") or {}).get("name")
    }
    base_sys = AT.system_prompt(profile=eff_profile, include_memory=False)
    if privacy_vault is not None:
        base_sys = base_sys + _PRIVACY_SYSTEM_HINT
    static_guide, _ = TE.build_xml_tool_prompt(ctools, "0000", plan_mode=plan_mode)
    frozen_sys = base_sys + static_guide

    allow_vision = bool(provider.get("vision", True))
    mem_blk = AT.memory_context_block() if hasattr(AT, "memory_context_block") else ""
    base_msgs = _msgs._inject_memory_into_messages(_msgs._trim_images(list(messages)), mem_blk)
    canonical = TE.normalize_to_canonical(base_msgs)
    turn_start_idx = max(0, len(canonical) - 1)
    total = {"in": 0, "out": 0, "rounds": 0, "toolMode": "xml", "turn_trace": []}
    tracker = tools_runtime._DoomLoopTracker()
    heal_retries = 0
    last_shot = ""
    try:
        if hasattr(AT, "set_last_shot"):
            AT.set_last_shot("")
        else:
            AT.LAST_SHOT = ""
        if hasattr(AT, "reset_pending_images"):
            AT.reset_pending_images()
    except Exception:
        pass

    eff_val = _msgs._map_effort_for_chat(effort)
    use_stream_opts = True
    ctl = runtime_support._make_continuation(
        provider, model, "xml", on_text=on_text, on_think=on_think, on_stage=on_stage,
        on_progress=on_progress, on_seam=on_seam, should_converge=should_converge,
        tools_available=bool(ctools), session_id=session_id, max_tokens=max_tokens)
    for rnd in range(max_rounds + ctl.max_segments):
        if should_stop and should_stop():
            raise StopRequested("用户已停止")
        ctl.begin_segment()
        nonce = TE.new_nonce()
        _, dynamic_tail = TE.build_xml_tool_prompt(ctools, nonce, plan_mode=plan_mode)
        compiled = TE.compile_messages_for_target(
            canonical, "xml", nonce=nonce, allow_vision=allow_vision,
            system_prompt=frozen_sys, dynamic_tail=dynamic_tail,
            current_turn_start=turn_start_idx,
        )
        send_msgs = _msgs._mask_old_tool_outputs(compiled["messages"], kind="xml")
        if privacy_vault is not None:
            send_msgs = privacy_vault.mask_obj(send_msgs)
        body = {"model": model, "messages": send_msgs, "stream": True}
        if use_stream_opts:
            body["stream_options"] = {"include_usage": True}
        is_bridge_ep = bool(provider.get("bridgeStats")) or ("gemini-bridge" in url) or ("127.0.0.1:3020" in url)
        if is_bridge_ep:
            body["stream_options"] = {"include_usage": True}
            if session_id:
                body["metadata"] = {"gpro_conversation_id": str(session_id)[:180]}
        req_hdr_round = dict(hdr)
        if is_bridge_ep:
            req_hdr_round["X-Gpro-Transcript"] = "plain"
            req_hdr_round["X-Gpro-Compat"] = "lenient"
        if max_tokens and 0 < int(max_tokens) <= 65536:
            body["max_tokens"] = int(max_tokens)
        if eff_val:
            body["reasoning_effort"] = eff_val
        _msgs._apply_surplus_controls(provider, body=body, hdr=req_hdr_round)
        idem_key = "agw-%s-r%d-%s" % ((session_id or "s")[:24], rnd, nonce)

        parser = TE.StreamingXmlParser(nonce, tool_schemas)
        seg_text_cb, seg_think_cb, flush_unmask = runtime_support._make_unmask_callbacks(ctl.text_cb, ctl.think_cb, privacy_vault)
        if on_stage:
            bridge_hint = " · 连接 Gemini 桥中，可随时点停止" if is_bridge_ep else ""
            on_stage({"phase": "waiting", "round": rnd + 1, "label": "等待上游响应（XML 引擎 · 第 %d 轮%s）" % (rnd + 1, bridge_hint)})
        stage_state = ["init"]

        def _xml_text_cb(chunk):
            if stage_state[0] != "streaming":
                stage_state[0] = "streaming"
                if on_stage:
                    on_stage({"phase": "streaming", "round": rnd + 1, "label": "接收响应中…"})
            visible = parser.feed(chunk)
            if visible:
                seg_text_cb(visible)

        def _xml_think_cb(chunk):
            if stage_state[0] == "init":
                stage_state[0] = "thinking"
                if on_stage:
                    on_stage({"phase": "thinking", "round": rnd + 1, "label": "模型深度思考中…"})
            seg_think_cb(chunk)

        try:
            _raw_text, _native_tcs, usage = wire._oai_stream(
                url, req_hdr_round, body, _xml_text_cb, _xml_think_cb,
                timeout=timeout, should_stop=should_stop,
                stop_pred=lambda: (parser.halted or ctl.stop_pred()), ping_cb=ping_cb,
                idempotency_key=idem_key,
            )
        except RuntimeError as e:
            emsg = str(e)
            if any(k in emsg for k in ("Unknown model ID", "model_not_found", "model_not_available")) and (is_bridge_ep or provider.get("toolMode") == "xml"):
                if on_stage:
                    on_stage({"phase": "waiting", "round": rnd + 1, "label": "检测到桥模型 ID 失效，正在自动刷新目录…"})
                refreshed, ref_err = runtime_support._refresh_rotated_bridge_model(provider, model)
                if refreshed and refreshed != model:
                    model = refreshed
                    body["model"] = model
                    parser = TE.StreamingXmlParser(nonce, tool_schemas)
                    stage_state[0] = "init"
                    _raw_text, _native_tcs, usage = wire._oai_stream(
                        url, req_hdr_round, body, _xml_text_cb, _xml_think_cb,
                        timeout=timeout, should_stop=should_stop,
                        stop_pred=lambda: (parser.halted or ctl.stop_pred()), ping_cb=ping_cb,
                        idempotency_key=idem_key + "-m",
                    )
                elif "model_catalog_unavailable" in (ref_err or "") or "No authenticated account" in (ref_err or ""):
                    raise RuntimeError(
                        "Gemini Bridge 账号池当前无可用在线账号（上游 503 model_catalog_unavailable）："
                        "请前往你的 VPS 桥管理后台检查/重新登录 Google 账号或等待冷却恢复，恢复后这边会自动刷新模型目录。"
                    )
                elif ref_err:
                    raise RuntimeError(ref_err)
                else:
                    raise
            elif transport._match_optional_param(e, ("reasoning_effort", "stream_options")) in body:
                bad = transport._match_optional_param(e, ("reasoning_effort", "stream_options"))
                if bad == "reasoning_effort" and provider.get("strictParams"):
                    raise RuntimeError("严格参数模式：上游拒绝思考参数 reasoning_effort=%s，已停止请求" % (eff_val or effort))
                body.pop(bad, None)
                if bad == "reasoning_effort":
                    eff_val = None
                    _msgs._note_effort_fallback(total, effort or "high", "reasoning_effort", on_stage=on_stage, rnd=rnd + 1)
                elif bad == "stream_options":
                    use_stream_opts = False
                parser = TE.StreamingXmlParser(nonce, tool_schemas)
                stage_state[0] = "init"
                _raw_text, _native_tcs, usage = wire._oai_stream(
                    url, req_hdr_round, body, _xml_text_cb, _xml_think_cb,
                    timeout=timeout, should_stop=should_stop,
                    stop_pred=lambda: (parser.halted or ctl.stop_pred()), ping_cb=ping_cb,
                    idempotency_key=idem_key + "-e",
                )
            else:
                raise
        tail_txt, parsed_calls, parse_errs, truncated = parser.finish(preserve_readonly_on_truncation=True)
        if tail_txt:
            seg_text_cb(tail_txt)
        flush_unmask()
        emitted_plain = privacy_vault.unmask_text(parser.emitted_text) if privacy_vault is not None else parser.emitted_text
        if privacy_vault is not None:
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
        metrics._record_llm_call(total, rnd + 1, "xml", model, usage, tools_count=len(parsed_calls))

        max_heal = 1 if is_bridge_ep else 2
        if (truncated or (parse_errs and not parsed_calls)) and not parsed_calls and heal_retries < max_heal:
            ctl.stitcher.end_segment()
            heal_retries += 1
            err_lines = "; ".join(e.get("error") or "格式错误" for e in parse_errs)
            if on_stage:
                on_stage({"phase": "healing", "round": rnd + 1, "label": "自动纠偏重试 (%d/%d)…" % (heal_retries, max_heal)})
            if emitted_plain.strip():
                canonical.append({"role": "assistant", "parts": [{"type": "text", "text": emitted_plain}]})
            canonical.append({"role": "user", "parts": [{
                "type": "text",
                "text": (
                    "[系统自愈纠偏] 上一轮工具调用未通过校验（%s）。"
                    "请修正格式后重新输出完整闭合的调用标签；若单次写入过长请改用 patch_file 或拆分写入。" % err_lines
                ),
            }]})
            continue

        if not parsed_calls:
            if truncated or parse_errs:
                ctl.stitcher.end_segment()
                err_lines = "; ".join(e.get("error") or "工具调用解析失败" for e in parse_errs)
                on_text("\n\n> ⚠️ 本轮工具调用经自动纠偏后仍未闭合/格式异常，已安全中止执行以保护文件（%s）。" % err_lines[:200])
                if on_stage:
                    on_stage({"phase": "done", "round": rnd + 1, "label": ""})
                return total
            plan = ctl.finish_segment(
                finish_reason=usage.get("_finish_reason"), saw_done=bool(usage.get("_saw_done", True)),
                text=emitted_plain, tcs=[], reasoning=usage.get("_reasoning_content") or "", usage=usage)
            if plan["action"] == "retry":
                if on_stage and plan.get("notice"):
                    on_stage({"phase": "waiting", "round": rnd + 2, "label": plan["notice"]})
                if usage.get("_stream_incomplete") and transport._TRANSIENT_RETRY_DELAYS:
                    transport._sleep_with_stop(min(1.5, transport._TRANSIENT_RETRY_DELAYS[0]), should_stop=should_stop, ping_cb=ping_cb)
                continue
            if plan["action"] == "fail":
                raise RuntimeError(plan.get("notice") or "上游返回异常")
            if plan["action"] == "continue" and not is_bridge_ep:
                drop = int(plan.get("drop_tail") or 0)
                if drop:
                    del canonical[-drop:]
                for m in plan["append"]:
                    canonical.append({"role": m["role"], "parts": [{"type": "text", "text": m["content"]}]})
                if plan.get("effort"):
                    eff_val = plan["effort"]
                if plan.get("degraded"):
                    total["degraded"] = plan["degraded"]
                continue
            if on_stage:
                on_stage({"phase": "done", "round": rnd + 1, "label": ""})
            total.update(ctl.summary())
            return total

        ctl.stitcher.end_segment()
        ctl._reset_tail()

        heal_retries = 0
        if on_stage:
            on_stage({"phase": "tools", "round": rnd + 1, "label": "正在执行 %d 个工具…" % len(parsed_calls)})

        tcs = []
        pre_errors = {}
        canon_asst_parts = []
        if emitted_plain.strip():
            canon_asst_parts.append({"type": "text", "text": emitted_plain})
        for idx, c in enumerate(parsed_calls):
            cid = "xml_%d_%d" % (rnd, idx)
            nm = c["name"]
            raw_args = c.get("args") or {}
            if nm not in tool_schemas:
                pre_errors[cid] = "错误：未知或当前模式禁用的工具 `%s`。" % nm
                canon_asst_parts.append({"type": "tool_call", "id": cid, "name": nm, "args": raw_args})
                tcs.append({"id": cid, "name": nm, "args": json.dumps(raw_args, ensure_ascii=False)})
                continue
            ok_n, norm_args, err_n = TE.normalize_tool_args(nm, raw_args, tool_schemas.get(nm))
            canon_asst_parts.append({"type": "tool_call", "id": cid, "name": nm, "args": norm_args})
            tcs.append({"id": cid, "name": nm, "args": json.dumps(norm_args, ensure_ascii=False)})
            if not ok_n:
                pre_errors[cid] = "[参数校验失败，请自纠重试] " + err_n

        canonical.append({"role": "assistant", "parts": canon_asst_parts})

        exec_tcs = [t for t in tcs if t["id"] not in pre_errors]
        receipts = {}
        for t in tcs:
            if t["id"] in pre_errors:
                ev_pre = tools_runtime._build_tool_receipt(
                    t["id"], t["name"], "failed", pre_errors[t["id"]],
                    duration_ms=0, AT=AT, summary=pre_errors[t["id"]][:240],
                )
                receipts[t["id"]] = ev_pre
                on_tool(ev_pre)
        exec_res_map = {}
        if exec_tcs:
            for tid, res in tools_runtime._run_tools_parallel(
                exec_tcs, rnd, AT, on_tool, on_confirm,
                plan_mode=plan_mode, tracker=tracker, confirm_enabled=confirm_enabled,
                allowed_tools=set(tool_schemas.keys()), should_stop=should_stop,
                privacy_vault=privacy_vault, privacy_strict_tools=privacy_strict_tools,
                receipts_out=receipts,
            ):
                exec_res_map[tid] = res

        for t in tcs:
            cid = t["id"]
            res = pre_errors.get(cid) if cid in pre_errors else exec_res_map.get(cid, "(未执行)")
            canonical.append({"role": "tool", "parts": [{
                "type": "tool_result", "call_id": cid, "name": t["name"],
                "content": res, "is_error": cid in pre_errors,
            }]})
            total["turn_trace"].append(_msgs._make_trace_item(
                t["name"], t["args"], res, receipt=receipts.get(cid),
            ))
        if parse_errs:
            err_msg = "; ".join(e.get("error") or "格式错误" for e in parse_errs)
            canonical.append({"role": "user", "parts": [{
                "type": "text",
                "text": "[提示] 本轮有部分工具调用因标签格式错误未能执行：%s。如需执行请重新发出完整闭合调用。" % err_msg,
            }]})

        round_imgs, last_shot = _msgs._collect_round_images(AT, last_shot)
        if round_imgs and allow_vision:
            parts = []
            for img_p, img_lbl in round_imgs:
                try:
                    mime, b64, _w, _h = _msgs._encode_image_item(img_p)
                    parts.append({"type": "text", "text": "本地图片 [%s]：" % img_lbl})
                    parts.append({"type": "image", "url": "data:%s;base64,%s" % (mime, b64)})
                    total["images"] = total.get("images", 0) + 1
                except Exception:
                    pass
            if parts:
                canonical.append({"role": "user", "parts": parts})
                canonical = _msgs._trim_canonical_images(canonical)
    return total

