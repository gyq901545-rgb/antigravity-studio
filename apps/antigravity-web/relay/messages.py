"""Relay payload construction, image trimming, history elision and effort mapping."""
import base64
import json
import os
import re

from . import transport
from .contracts import MAX_IMAGES_KEEP, UA, _ERR_HINTS


def _detect_image_mime(path):
    try:
        with open(path, "rb") as f:
            head = f.read(16)
        if head.startswith(b"\xff\xd8\xff"):
            return "image/jpeg"
        if head.startswith(b"\x89PNG\r\n\x1a\n"):
            return "image/png"
        if head.startswith((b"GIF87a", b"GIF89a")):
            return "image/gif"
        if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
            return "image/webp"
    except Exception:
        pass
    low = (path or "").lower()
    if low.endswith((".jpg", ".jpeg")):
        return "image/jpeg"
    if low.endswith(".webp"):
        return "image/webp"
    if low.endswith(".gif"):
        return "image/gif"
    return "image/png"


def _inject_memory_into_messages(messages, mem_block):
    """把长期记忆注入首条用户消息前（不拼接到静态 system prompt，保住静态前缀缓存）。"""
    if not mem_block:
        return messages
    out = list(messages)
    tag = "[共享长期记忆]\n" + mem_block
    for i, m in enumerate(out):
        if m.get("role") == "user":
            c = m.get("content")
            if isinstance(c, list):
                out[i] = {"role": "user", "content": [{"type": "text", "text": tag + "\n\n"}] + list(c)}
            else:
                out[i] = {"role": "user", "content": tag + "\n\n" + str(c or "")}
            return out
    return [{"role": "user", "content": tag}] + out


def _make_trace_item(tool_name, args_json, res, *, receipt=None):
    """生成跨轮/跨厂商可回放的紧凑工具执行记录（保留关键首尾证据摘要与结构化回执）。"""
    target = ""
    try:
        a = json.loads(args_json or "{}")
        if isinstance(a, dict):
            for k in ("path", "command", "query", "url", "pattern", "id", "action", "kind"):
                if a.get(k):
                    target = str(a[k]).replace("\n", " ")[:60]
                    break
    except Exception:
        pass
    s = res if isinstance(res, str) else str(res)
    non_empty = [ln.strip() for ln in s.strip().splitlines() if ln.strip()]
    first_ln = (" | ".join(non_empty[:3]))[:220] if non_empty else ""
    low = s[:300].lower()
    is_err = any(h in low for h in _ERR_HINTS) or s.startswith(("安全策略禁止", "用户拒绝", "当前无用户交互", "[Plan 只读"))
    art_id = ""
    import re as _re
    m = _re.search(r'read_artifact\(id="([A-Za-z0-9_-]{4,48})"', s)
    if m:
        art_id = m.group(1)
    item = {
        "tool": tool_name,
        "target": target,
        "status": "failed" if is_err else "ok",
        "summary": first_ln,
    }
    if isinstance(receipt, dict):
        if receipt.get("tool_call_id"):
            item["tool_call_id"] = receipt["tool_call_id"]
        if receipt.get("duration_ms") is not None:
            item["duration_ms"] = int(receipt["duration_ms"])
        if "exit_code" in receipt:
            item["exit_code"] = receipt["exit_code"]
        if receipt.get("output_ref") and not art_id:
            art_id = receipt["output_ref"]
        if receipt.get("output_url"):
            item["output_url"] = receipt["output_url"]
        if isinstance(receipt.get("diff"), dict):
            item["diff"] = receipt["diff"]
    if art_id:
        item["art_id"] = art_id
        item["output_ref"] = art_id
    return item



def _is_surplus_provider(provider):
    return isinstance(provider, dict) and ("surplusintelligence.ai" in (provider.get("base") or "").lower())


def _clean_providers_blocked(raw):
    """规范化 Surplus providers_blocked 列表（去重、限 32 项）。"""
    if isinstance(raw, str):
        items = [x.strip() for x in raw.replace(";", ",").split(",")]
    elif isinstance(raw, (list, tuple, set)):
        items = [str(x).strip() for x in raw]
    else:
        return []
    out, seen = [], set()
    for it in items:
        if it and it not in seen:
            seen.add(it)
            out.append(it)
            if len(out) >= 32:
                break
    return out


def _apply_surplus_controls(provider, body=None, hdr=None):
    """为 Surplus Intelligence 注入事前硬拦截黑名单与密钥自动脱敏头（Fail-Closed）。"""
    if not _is_surplus_provider(provider):
        return
    if isinstance(body, dict):
        blocked = _clean_providers_blocked(provider.get("providersBlocked"))
        if blocked:
            body["providers_blocked"] = blocked
    if isinstance(hdr, dict) and provider.get("maskSecrets"):
        for k in list(hdr.keys()):
            if k.lower() == "x-si-mask-secrets":
                hdr.pop(k, None)
        hdr["X-SI-Mask-Secrets"] = "on"


def build_payload(provider, model, messages, max_tokens=None):
    kind = provider.get("kind") or "openai"
    if kind == "anthropic":
        sys_t = "\n".join(m["content"] for m in messages
                          if m["role"] == "system")
        msgs = [m for m in messages if m["role"] != "system"]
        body = {"model": model, "messages": msgs,
                "max_tokens": max_tokens or 8192, "stream": True}
        if sys_t:
            body["system"] = sys_t
        _apply_surplus_controls(provider, body=body)
        return body
    body = {"model": model, "messages": messages, "stream": True}
    if max_tokens:
        body["max_tokens"] = max_tokens
    _apply_surplus_controls(provider, body=body)
    return body


def endpoint_and_headers(provider):
    kind = provider.get("kind") or "openai"
    base = transport._norm_base(provider.get("base"))
    key = provider.get("key") or ""
    if kind == "anthropic":
        hdr = {"content-type": "application/json", "x-api-key": key,
               "anthropic-version": "2023-06-01", "user-agent": UA}
        _apply_surplus_controls(provider, hdr=hdr)
        return (base + "/v1/messages", hdr)
    hdr = {"content-type": "application/json",
           "authorization": "Bearer " + key, "user-agent": UA,
           "accept": "text/event-stream"}
    _apply_surplus_controls(provider, hdr=hdr)
    return (base + "/v1/chat/completions", hdr)



def _trim_images(msgs):
    """把历史里过多的图片换成文字占位，避免每轮重复上传与重复计费（兼容 chat/responses/anthropic）。"""
    img_types = ("image", "image_url", "input_image")
    idx = []
    for i, m in enumerate(msgs):
        c = m.get("content")
        if isinstance(c, list) and any(
                isinstance(x, dict) and x.get("type") in img_types
                for x in c):
            idx.append(i)
    drop = idx[:-MAX_IMAGES_KEEP] if len(idx) > MAX_IMAGES_KEEP else []
    for i in drop:
        c = msgs[i]["content"]
        is_resp = any(isinstance(x, dict) and x.get("type") in ("input_image", "input_text") for x in c)
        keep = [x for x in c if not (isinstance(x, dict) and x.get("type") in img_types)]
        keep.append({"type": "input_text" if is_resp else "text", "text": "[之前的图片已省略以省时省 token]"})
        msgs[i] = {"role": msgs[i]["role"], "content": keep}
    return msgs


def _trim_canonical_images(canonical):
    """裁剪 XML canonical 消息列表里的历史旧图，仅保留最近 MAX_IMAGES_KEEP 轮。"""
    idx = []
    for i, m in enumerate(canonical):
        ps = m.get("parts")
        if isinstance(ps, list) and any(isinstance(x, dict) and x.get("type") == "image" for x in ps):
            idx.append(i)
    drop = idx[:-MAX_IMAGES_KEEP] if len(idx) > MAX_IMAGES_KEEP else []
    for i in drop:
        ps = [x for x in canonical[i]["parts"] if not (isinstance(x, dict) and x.get("type") == "image")]
        ps.append({"type": "text", "text": "[之前的图片已省略以省时省 token]"})
        canonical[i] = {"role": canonical[i]["role"], "parts": ps}
    return canonical



_ELIDE_WATERMARK = {}
_ELIDE_WATERMARK_MAX = 128


def clear_elide_watermark(session_id=None):
    """清理指定会话或全部 Stale-Read Elision 水位记录，防止跨会话残留。"""
    if session_id is None:
        _ELIDE_WATERMARK.clear()
    else:
        _ELIDE_WATERMARK.pop(str(session_id), None)


def _set_elide_watermark(wm_key, value):
    if not wm_key:
        return
    _ELIDE_WATERMARK.pop(wm_key, None)
    _ELIDE_WATERMARK[wm_key] = value
    while len(_ELIDE_WATERMARK) > _ELIDE_WATERMARK_MAX:
        _ELIDE_WATERMARK.pop(next(iter(_ELIDE_WATERMARK)), None)


def _mask_old_tool_outputs(seq, **kwargs):
    """高低水位阶梯 Stale-Read Elision：平时死保 Prompt Cache；仅跨过高水位（默认 95k）时一次性压缩，并将下次水位上推 30k 冻结前缀。

    生命周期收口：仅对显式字符串 session_id 持久化水位（上限 128 有界淘汰），不再以 id(seq) 作为全局 key 防止地址复用跨会话污染。
    """
    if not isinstance(seq, list) or len(seq) < 4:
        return seq
    force = bool(kwargs.get("force_elide", False))
    base_threshold = int(kwargs.get("elide_threshold_chars", 95000) or 95000)
    step_chars = int(kwargs.get("elide_step_chars", 30000) or 30000)
    raw_sid = kwargs.get("session_id")
    wm_key = str(raw_sid).strip() if isinstance(raw_sid, str) and raw_sid.strip() else None
    eff_threshold = max(base_threshold, _ELIDE_WATERMARK.get(wm_key, base_threshold)) if wm_key else base_threshold
    total_chars = 0
    for m in seq:
        if isinstance(m, dict):
            c = m.get("content")
            if isinstance(c, str):
                total_chars += len(c)
    if not force and total_chars < eff_threshold:
        return seq
    try:
        from v2.ledger.handoff import elide_stale_reads
        elided, _stats = elide_stale_reads(seq, min_chars=int(kwargs.get("min_chars", 800) or 800))
        if _stats and _stats.get("elided_count", 0) > 0:
            new_total = sum(
                len(m.get("content") or "")
                for m in elided if isinstance(m, dict) and isinstance(m.get("content"), str)
            )
            _set_elide_watermark(wm_key, max(base_threshold, new_total + step_chars))
            return elided
        if not force:
            _set_elide_watermark(wm_key, max(base_threshold, total_chars + step_chars))
        return seq
    except Exception:
        return seq



def _collect_round_images(AT, last_shot, max_n=6):
    """汇总本轮工具产生的待看图片（含 phone 截屏与 read_file 加载的本地图片），保持顺序与去重。"""
    imgs = []
    seen = set()
    new_last_shot = last_shot
    shot = AT.get_last_shot() if hasattr(AT, "get_last_shot") else getattr(AT, "LAST_SHOT", "")
    if shot and os.path.exists(shot) and shot != last_shot:
        new_last_shot = shot
        imgs.append((shot, "刚才截屏的画面"))
        seen.add(shot)
    pending = AT.pop_pending_images(max_n=max_n) if hasattr(AT, "pop_pending_images") else []
    for p, lbl in pending:
        if p and os.path.exists(p) and p not in seen:
            seen.add(p)
            imgs.append((p, lbl or os.path.basename(p)))
            if len(imgs) >= max_n:
                break
    return imgs, new_last_shot


def _encode_image_item(path):
    im_w, im_h = 1024, 724
    try:
        from PIL import Image as _I
        with _I.open(path) as _im:
            im_w, im_h = _im.size
    except Exception:
        pass
    mime = _detect_image_mime(path)
    b64 = base64.b64encode(open(path, "rb").read()).decode()
    return mime, b64, im_w, im_h


def _to_responses_input(messages):
    """把 chat 格式的 messages 转成 Responses 的 input 数组。

    注意：用户消息用 input_text，助手历史消息必须用 output_text，
    否则上游报 invalid_value。
    """
    out = []
    for m in messages:
        role = m.get("role")
        c = m.get("content")
        txt_type = "output_text" if role == "assistant" else "input_text"
        if isinstance(c, list):
            parts = []
            for x in c:
                if not isinstance(x, dict):
                    continue
                if x.get("type") == "text":
                    parts.append({"type": txt_type, "text": x.get("text") or ""})
                elif x.get("type") == "image_url":
                    u = (x.get("image_url") or {}).get("url") or ""
                    parts.append({"type": "input_image", "image_url": u})
            out.append({"role": role, "content": parts or
                        [{"type": txt_type, "text": ""}]})
        else:
            out.append({"role": role,
                        "content": [{"type": txt_type, "text": str(c or "")}]})
    return out


def _map_effort_for_chat(effort, is_bridge=False):
    e = (effort or "").strip().lower()
    if e == "none":
        return "off" if is_bridge else "none"
    if e in ("off", "standard"):
        return "off"
    if e in ("extended_thinking", "extended"):
        return "high"
    if e in ("minimal", "low", "medium", "high", "xhigh", "max"):
        return e
    return None


def _map_effort_for_responses(effort):
    e = (effort or "").strip().lower()
    if e in ("none", "off", "standard"):
        return "none"
    if e in ("extended_thinking", "extended"):
        return "high"
    if e in ("minimal", "low", "medium", "high", "xhigh", "max"):
        return e
    return None


def _map_effort_for_anthropic(effort, max_tok=8192, explicit_max_tok=False):
    """把通用思考档位映射为原生 Anthropic /v1/messages 的 thinking 配置与安全 max_tokens。"""
    e = (effort or "").strip().lower()
    if not e:
        return None, max_tok, "default"
    if e in ("none", "off", "standard"):
        return {"type": "disabled"}, max_tok, "disabled"
    budgets = {
        "minimal": 2048,
        "low": 2048,
        "medium": 4096,
        "high": 8192,
        "extended_thinking": 8192,
        "extended": 8192,
        "xhigh": 16384,
        "max": 16384,
    }
    b = budgets.get(e)
    if not b:
        return None, max_tok, "default"
    eff_max = int(max_tok or 8192)
    if not explicit_max_tok:
        eff_max = max(eff_max, b + 4096)
    elif eff_max <= b:
        if eff_max >= 2048:
            b = max(1024, eff_max - 1024)
        else:
            eff_max = b + 1024
    return {"type": "enabled", "budget_tokens": b}, eff_max, e


def _note_effort_fallback(total, req_eff, param_name, on_stage=None, rnd=1):
    """记录思考档位参数被上游拒绝后的显式降级回执与实时阶段通知（绝不静默吞掉）。"""
    tag = "effort_removed(%s->default)" % (req_eff or param_name)
    prev = total.get("degraded")
    if prev and tag not in str(prev):
        total["degraded"] = "%s,%s" % (prev, tag)
    elif not prev:
        total["degraded"] = tag
    total["effectiveEffort"] = "unknown(upstream_default)"
    dropped = total.setdefault("droppedParams", [])
    if param_name not in dropped:
        dropped.append(param_name)
    if on_stage:
        try:
            on_stage({
                "phase": "compat_fallback",
                "round": rnd,
                "param": param_name,
                "requested_effort": req_eff,
                "effective_effort": "unknown",
                "label": "⚠️ 上游不支持思考档位参数 %s=%s，已兼容回退为上游默认" % (param_name, req_eff or ""),
            })
        except Exception:
            pass



def _to_anthropic_messages(messages):
    out = []
    for m in messages:
        role = m.get("role")
        if role not in ("user", "assistant"):
            continue
        c = m.get("content")
        if isinstance(c, list):
            parts = []
            for x in c:
                if not isinstance(x, dict):
                    continue
                if x.get("type") == "text":
                    parts.append({"type": "text", "text": x.get("text") or ""})
                elif x.get("type") == "image_url":
                    u = (x.get("image_url") or {}).get("url") or ""
                    if u.startswith("data:") and ";base64," in u:
                        head, b64 = u.split(";base64,", 1)
                        mt = head[5:] or "image/png"
                        parts.append({"type": "image", "source": {
                            "type": "base64", "media_type": mt, "data": b64}})
            out.append({"role": role, "content": parts or [{"type": "text", "text": ""}]})
        else:
            out.append({"role": role, "content": str(c or "")})
    return out

