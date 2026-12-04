"""Relay Anthropic Messages API agent loop (with thinking/signature history & error gate)."""
import json
import threading
import time
import urllib.error
import urllib.request

from . import messages as _msgs, metrics, runtime_support, tools_runtime, transport
from .contracts import (
    StopRequested,
    UA,
    UpstreamHTTPError,
    _PLAN_BLOCKED_TOOLS,
    _PRIVACY_SYSTEM_HINT,
)


def agent_run_anthropic(provider, model, messages, on_text, on_think, on_tool,
                        max_rounds=40, timeout=300, on_confirm=None, effort=None,
                        should_stop=None, no_tools=False, plan_mode=False,
                        session_id=None, max_tokens=None, on_stage=None,
                        confirm_enabled=True, ping_cb=None, profile=None,
                        on_progress=None, on_seam=None, should_converge=None,
                        privacy_vault=None, privacy_strict_tools=False):
    import agent_tools as AT
    return runtime_support._call_with_run_ctx(
        AT, session_id, provider, model,
        lambda: _agent_run_anthropic_impl(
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


def _agent_run_anthropic_impl(provider, model, messages, on_text, on_think, on_tool,
                        max_rounds=40, timeout=300, on_confirm=None, effort=None,
                        should_stop=None, no_tools=False, plan_mode=False,
                        session_id=None, max_tokens=None, on_stage=None,
                        confirm_enabled=True, ping_cb=None, profile=None,
                        on_progress=None, on_seam=None, should_converge=None,
                        privacy_vault=None, privacy_strict_tools=False):
    """原生 Anthropic /v1/messages 流式 + 工具调用循环（httpx 连接池 + prompt caching + 三档工具）。"""
    import agent_tools as AT

    if privacy_vault is not None:
        privacy_vault.reset_turn_stats()

    base = transport._norm_base(provider.get("base"))
    url = base + "/v1/messages"
    hdr = {"content-type": "application/json",
           "x-api-key": provider.get("key") or "",
           "anthropic-version": "2023-06-01",
           "user-agent": provider.get("ua") or UA,
           "accept": "text/event-stream"}
    _msgs._apply_surplus_controls(provider, hdr=hdr)

    eff_profile = "chat" if no_tools else (profile or provider.get("toolProfile") or "code")
    prof_tools = AT.get_tools_for_profile(
        eff_profile, plan_mode=plan_mode,
        blocked=_PLAN_BLOCKED_TOOLS if plan_mode else None,
    )
    atools = []
    allowed_set = set()
    for t in prof_tools:
        f = t.get("function") or {}
        nm = f.get("name")
        if not nm:
            continue
        allowed_set.add(nm)
        atools.append({"name": nm, "description": f.get("description") or "",
                       "input_schema": f.get("parameters") or {"type": "object", "properties": {}}})
    if no_tools:
        sys_txt = AT.system_prompt(profile="chat", include_memory=False)
    elif plan_mode:
        sys_txt = AT.system_prompt(profile=eff_profile, include_memory=False) + "\n\n【Plan 规划模式】只做调研与方案规划，严禁修改文件或执行写命令。"
    else:
        sys_txt = AT.system_prompt(profile=eff_profile, include_memory=False)
    if privacy_vault is not None:
        sys_txt = sys_txt + _PRIVACY_SYSTEM_HINT

    mem_blk = AT.memory_context_block() if hasattr(AT, "memory_context_block") else ""
    base_msgs = _msgs._inject_memory_into_messages(_msgs._trim_images(list(messages)), mem_blk)
    amsgs = _msgs._to_anthropic_messages(base_msgs)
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
    explicit_max_tok = bool(max_tokens and int(max_tokens) > 0)
    max_tok = int(max_tokens) if explicit_max_tok else 8192
    ant_thinking, max_tok, eff_ant_label = _msgs._map_effort_for_anthropic(effort, max_tok=max_tok, explicit_max_tok=explicit_max_tok)
    use_ant_thinking = ant_thinking is not None
    strict_params = bool(provider.get("strictParams"))
    total.update({
        "apiProtocol": "anthropic",
        "requestedModel": model,
        "requestedEffort": (effort or "default"),
        "effectiveEffort": eff_ant_label,
    })
    ctl = runtime_support._make_continuation(
        provider, model, "anthropic", on_text=on_text, on_think=on_think, on_stage=on_stage,
        on_progress=on_progress, on_seam=on_seam, should_converge=should_converge,
        tools_available=bool(atools), session_id=session_id, max_tokens=max_tok)
    loop_limit = (ctl.max_segments + 3) if no_tools else (max_rounds + ctl.max_segments + 3)

    for rnd in range(loop_limit):
        if should_stop and should_stop():
            raise StopRequested("用户已停止")
        ctl.begin_segment()
        seg_text_cb, seg_think_cb, flush_unmask = runtime_support._make_unmask_callbacks(ctl.text_cb, ctl.think_cb, privacy_vault)
        send_amsgs = privacy_vault.mask_obj(amsgs) if privacy_vault is not None else amsgs
        body = {
            "model": model,
            "max_tokens": max_tok,
            "stream": True,
            "system": [{"type": "text", "text": sys_txt, "cache_control": {"type": "ephemeral"}}],
            "messages": send_amsgs,
        }
        if use_ant_thinking and ant_thinking is not None:
            body["thinking"] = dict(ant_thinking)
        if atools:
            tools_copy = [dict(x) for x in atools]
            tools_copy[-1]["cache_control"] = {"type": "ephemeral"}
            body["tools"] = tools_copy
        _msgs._apply_surplus_controls(provider, body=body)

        text_parts = []
        think_parts = []
        blocks_map = {}
        usage = {}
        ant_req_t0 = [time.monotonic()]
        ant_first_tok_t = [None]

        def _mark_ant_first_tok():
            if ant_first_tok_t[0] is None:
                ant_first_tok_t[0] = time.monotonic()

        def _consume_ant_line(line):
            if not line or not line.startswith("data:"):
                return False
            payload = line[5:].strip()
            if should_stop and should_stop():
                raise StopRequested("用户已停止")
            if ctl.stop_pred():
                return True
            if payload == "[DONE]":
                usage["_saw_done"] = True
                return True
            try:
                ev = json.loads(payload)
            except Exception:
                return False
            tp = ev.get("type")
            if tp == "message_start":
                u = (ev.get("message") or {}).get("usage") or {}
                usage["in"] = u.get("input_tokens", 0)
                usage["cacheRead"] = u.get("cache_read_input_tokens", 0)
                usage["cacheWrite"] = u.get("cache_creation_input_tokens", 0)
                if "input_tokens" in u:
                    usage["_ctx_input"] = metrics._context_input(usage, "cacheRead", "cacheWrite")
                if ("cache_read_input_tokens" in u) or ("cache_creation_input_tokens" in u):
                    usage["cacheReported"] = True
            elif tp == "content_block_start":
                idx = ev.get("index", 0)
                cb = ev.get("content_block") or {}
                if cb.get("type") in ("thinking", "redacted_thinking", "tool_use"):
                    _mark_ant_first_tok()
                blocks_map[idx] = {
                    "type": cb.get("type"),
                    "id": cb.get("id") or "",
                    "name": cb.get("name") or "",
                    "text": cb.get("text") or "",
                    "thinking": cb.get("thinking") or "",
                    "signature": cb.get("signature") or "",
                    "data": cb.get("data") or "",
                    "args": "",
                }
            elif tp == "content_block_delta":
                idx = ev.get("index", 0)
                dl = ev.get("delta") or {}
                blk = blocks_map.setdefault(idx, {"type": "text", "text": "", "args": ""})
                if dl.get("type") == "text_delta" and dl.get("text"):
                    _mark_ant_first_tok()
                    blk["text"] += dl["text"]
                    text_parts.append(dl["text"])
                    seg_text_cb(dl["text"])
                elif dl.get("type") == "thinking_delta" and dl.get("thinking"):
                    _mark_ant_first_tok()
                    blk["thinking"] = blk.get("thinking", "") + dl["thinking"]
                    think_parts.append(dl["thinking"])
                    seg_think_cb(dl["thinking"])
                elif dl.get("type") == "signature_delta" and dl.get("signature"):
                    blk["signature"] = blk.get("signature", "") + dl["signature"]
                elif dl.get("type") == "input_json_delta" and dl.get("partial_json"):
                    _mark_ant_first_tok()
                    blk["args"] += dl["partial_json"]
            elif tp == "message_delta":
                dl = ev.get("delta") or {}
                sr = dl.get("stop_reason")
                if sr == "max_tokens":
                    usage["_finish_reason"] = "length"
                elif sr:
                    usage["_finish_reason"] = "stop"
                u = ev.get("usage") or {}
                for wire, mapped in (("input_tokens", "in"), ("cache_read_input_tokens", "cacheRead"),
                                     ("cache_creation_input_tokens", "cacheWrite"), ("output_tokens", "out")):
                    if wire in u:
                        usage[mapped] = u[wire]
                if "input_tokens" in u or "cacheRead" in usage or "cacheWrite" in usage:
                    usage["_ctx_input"] = metrics._context_input(usage, "cacheRead", "cacheWrite")
                if "cache_read_input_tokens" in u or "cache_creation_input_tokens" in u:
                    usage["cacheReported"] = True
            elif tp == "message_stop":
                usage["_saw_done"] = True
            elif tp == "error":
                err_obj = ev.get("error") if isinstance(ev.get("error"), dict) else {}
                ecode = str(err_obj.get("type") or err_obj.get("code") or ev.get("code") or "anthropic_error")
                emsg = str(err_obj.get("message") or ev.get("message") or str(ev))[:240]
                usage.pop("_finish_reason", None)
                usage["_saw_done"] = False
                usage["_stream_error"] = True
                usage["_stream_error_code"] = ecode
                usage["_stream_error_msg"] = emsg
                usage["_stream_error_full"] = "Anthropic 流错误: [%s] %s" % (ecode, emsg)
                if transport._is_transient_stream_err(ecode, emsg) or ecode.lower() in (
                    "overloaded_error", "api_error", "rate_limit_error"
                ):
                    usage["_stream_incomplete"] = True
                else:
                    usage["_finish_reason"] = "error"
                return True
            return False

        client = transport._get_httpx_client()
        if client is not None:
            done_ev = threading.Event()
            active = [None]

            def _watch_ant():
                last = time.monotonic()
                while not done_ev.wait(.25):
                    if should_stop and should_stop():
                        if active[0] is not None:
                            try:
                                active[0].close()
                            except Exception:
                                pass
                        return
                    if ping_cb and time.monotonic() - last >= 15:
                        last = time.monotonic()
                        try:
                            ping_cb()
                        except Exception:
                            pass

            if should_stop or ping_cb:
                threading.Thread(target=_watch_ant, daemon=True).start()
            tm = transport._httpx.Timeout(connect=10, read=float(timeout), write=30, pool=10)
            retryable_types = transport._httpx_retryable_exc_types()
            http_retries = 0
            net_retries = 0
            try:
                while True:
                    if should_stop and should_stop():
                        raise StopRequested("用户已停止")
                    ant_req_t0[0] = time.monotonic()
                    ant_first_tok_t[0] = None
                    try:
                        with client.stream("POST", url, headers=hdr, json=body, timeout=tm) as resp:
                            active[0] = resp
                            if resp.status_code >= 400:
                                raise transport._parse_http_err(resp.status_code, transport._read_httpx_err(resp), prefix="Anthropic")
                            for ln in resp.iter_lines():
                                if _consume_ant_line((ln or "").strip()):
                                    break
                        break
                    except StopRequested:
                        raise
                    except UpstreamHTTPError as exc:
                        if "thinking" in body and transport._match_optional_param(exc, ("thinking",)) == "thinking":
                            if strict_params:
                                raise RuntimeError("严格参数模式：上游拒绝 Anthropic thinking=%s，已停止请求" % (effort or ""))
                            body.pop("thinking", None)
                            use_ant_thinking = False
                            _msgs._note_effort_fallback(total, effort or eff_ant_label, "thinking", on_stage=on_stage, rnd=rnd + 1)
                            continue
                        if (not text_parts) and (not think_parts) and (not blocks_map) and transport._is_transient_http_err(exc):
                            if http_retries < len(transport._TRANSIENT_RETRY_DELAYS):
                                delay = transport._TRANSIENT_RETRY_DELAYS[http_retries]
                                http_retries += 1
                                transport._sleep_with_stop(delay, should_stop=should_stop, ping_cb=ping_cb)
                                continue
                            raise transport._with_retry_exhausted_note(exc, http_retries)
                        raise
                    except Exception as e:
                        if should_stop and should_stop():
                            raise StopRequested("用户已停止")
                        if (not text_parts) and (not think_parts) and (not blocks_map) and retryable_types and isinstance(e, retryable_types) and net_retries < 2:
                            delay = 0.25 if net_retries == 0 else 1.5
                            net_retries += 1
                            transport._sleep_with_stop(delay, should_stop=should_stop, ping_cb=ping_cb)
                            continue
                        raise RuntimeError("Anthropic 连接失败: %s" % str(e)[:200])
                    finally:
                        active[0] = None
            finally:
                done_ev.set()
                active[0] = None
        else:
            ant_req_t0[0] = time.monotonic()
            ant_first_tok_t[0] = None
            req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=hdr, method="POST")
            try:
                resp = transport._safe_urlopen(req, timeout=timeout, context=transport._SSL_CTX)
            except urllib.error.HTTPError as e:
                raise transport._parse_http_err(e.code, e.read(4096), prefix="Anthropic")
            except Exception as e:
                raise RuntimeError("Anthropic 连接失败: %s" % str(e)[:200])
            with resp:
                for raw in resp:
                    if _consume_ant_line(raw.decode("utf-8", "ignore").strip()):
                        break

        ant_end_t = time.monotonic()
        usage["_call_timing"] = {
            "ts": int(time.time()),
            "ttftSec": round(max(0.0, ant_first_tok_t[0] - ant_req_t0[0]), 3) if ant_first_tok_t[0] is not None else None,
            "streamSec": round(max(0.0, ant_end_t - ant_first_tok_t[0]), 3) if ant_first_tok_t[0] is not None else None,
            "elapsedSec": round(max(0.0, ant_end_t - ant_req_t0[0]), 3),
        }
        flush_unmask()
        joined_text = "".join(text_parts)
        joined_think = "".join(think_parts)
        if privacy_vault is not None:
            joined_text = privacy_vault.unmask_text(joined_text)
            joined_think = privacy_vault.unmask_text(joined_think)
            if privacy_vault.turn_masked_count:
                total["privacyMasked"] = privacy_vault.turn_masked_count

        metrics._record_round_context(total, usage)
        total["in"] += usage.get("in", 0)
        total["out"] += usage.get("out", 0)
        for k in ("cacheRead", "cacheWrite"):
            if usage.get(k):
                total[k] = total.get(k, 0) + usage[k]
        if usage.get("cacheReported"):
            total["cacheReported"] = True
        total["rounds"] = rnd + 1

        tcs = [
            {"id": b["id"] or ("tu_%d_%d" % (rnd, idx)), "name": b["name"], "args": b["args"] or "{}"}
            for idx, b in sorted(blocks_map.items()) if b.get("type") == "tool_use" and b.get("name")
        ]
        if usage.get("_stream_error") and not usage.get("_stream_incomplete"):
            raise RuntimeError(usage.get("_stream_error_full") or "Anthropic 流错误")
        if tcs and (not no_tools) and (not usage.get("_finish_reason")) and (not usage.get("_saw_done")):
            usage["_stream_incomplete"] = True
        metrics._record_llm_call(total, rnd + 1, "anthropic", model, usage, tools_count=len([] if no_tools else tcs))
        plan = ctl.finish_segment(
            finish_reason=usage.get("_finish_reason"), saw_done=bool(usage.get("_saw_done")),
            text=joined_text, tcs=([] if no_tools else tcs), reasoning=joined_think, usage=usage)
        act = plan["action"]
        if act == "retry":
            if usage.get("_stream_incomplete") and transport._TRANSIENT_RETRY_DELAYS:
                transport._sleep_with_stop(min(1.5, transport._TRANSIENT_RETRY_DELAYS[0]), should_stop=should_stop, ping_cb=ping_cb)
            continue
        if act == "fail":
            raise RuntimeError(plan.get("notice") or "Anthropic 返回异常")
        if act == "continue":
            drop = int(plan.get("drop_tail") or 0)
            if drop:
                del amsgs[-drop:]
            amsgs.extend(_msgs._to_anthropic_messages(plan["append"]))
            if plan.get("max_tokens"):
                max_tok = int(plan["max_tokens"])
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

        asst_blocks = []
        for _idx, _blk in sorted(blocks_map.items()):
            _bt = _blk.get("type")
            if _bt == "thinking" and _blk.get("signature"):
                asst_blocks.append({
                    "type": "thinking",
                    "thinking": _blk.get("thinking") or "",
                    "signature": _blk.get("signature"),
                })
            elif _bt == "redacted_thinking" and _blk.get("data"):
                asst_blocks.append({
                    "type": "redacted_thinking",
                    "data": _blk.get("data"),
                })
        if ctl.stitcher.seg_text:
            asst_blocks.append({"type": "text", "text": ctl.stitcher.seg_text})
        for t in tcs:
            try:
                inp_obj = json.loads(t["args"]) if t["args"].strip() else {}
            except Exception:
                inp_obj = {}
            asst_blocks.append({"type": "tool_use", "id": t["id"], "name": t["name"], "input": inp_obj})
        amsgs.append({"role": "assistant", "content": asst_blocks})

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
            tc_obj = tc_map.get(tid) or {}
            total["turn_trace"].append(_msgs._make_trace_item(
                tc_obj.get("name") or "tool", tc_obj.get("args") or "{}", res,
                receipt=receipts.get(tid),
            ))
        user_blocks = [
            {"type": "tool_result", "tool_use_id": tid, "content": res} for tid, res in results
        ]
        round_imgs, last_shot = _msgs._collect_round_images(AT, last_shot)
        if round_imgs:
            if allow_vision:
                for img_p, img_lbl in round_imgs:
                    try:
                        mime, b64, im_w, im_h = _msgs._encode_image_item(img_p)
                        user_blocks.append({"type": "text", "text": "本地图片 [%s]：" % img_lbl})
                        user_blocks.append({"type": "image", "source": {
                            "type": "base64", "media_type": mime, "data": b64}})
                        total["images"] = total.get("images", 0) + 1
                        total["visionTokens"] = total.get("visionTokens", 0) + (im_w * im_h) // 750
                    except Exception:
                        pass
            else:
                user_blocks.append({"type": "text", "text": "[提示] 当前上游未启用视觉输入，无法直接查看图片；请勿去翻配置文件或偷调其他模型，改用文本/OCR/坐标数据继续或向用户说明。"})
        amsgs.append({"role": "user", "content": user_blocks})
        if round_imgs and allow_vision:
            amsgs = _msgs._trim_images(amsgs)
    return total
