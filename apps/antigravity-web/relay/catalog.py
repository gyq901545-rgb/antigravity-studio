"""Relay upstream model catalog, bridge stats and channel probes."""
import json
import time
import urllib.error
import urllib.request

import tool_engine as TE

from . import messages as _msgs, transport, wire
from .contracts import UA


def fetch_models_detail(provider, timeout=20):
    """自动从上游拉取可用模型列表及元数据（含名称、中文描述与 reasoning_modes）。"""
    base = transport._norm_base(provider.get("base"))
    key = (provider.get("key") or "").strip()
    if not base:
        return False, [], "请先填写 API 地址", {}, False
    kind = provider.get("kind") or "openai"
    api = provider.get("api") or ("anthropic" if kind == "anthropic" else "chat")
    ua = provider.get("ua") or UA

    hdr_oai = {"authorization": "Bearer " + key, "user-agent": ua, "accept": "application/json"}
    hdr_ant = {"x-api-key": key, "anthropic-version": "2023-06-01",
               "user-agent": ua, "accept": "application/json"}
    if api == "anthropic" or kind == "anthropic":
        attempts = [(base + "/v1/models", hdr_ant), (base + "/v1/models", hdr_oai), (base + "/models", hdr_oai)]
    else:
        attempts = [(base + "/v1/models", hdr_oai), (base + "/models", hdr_oai)]

    last_err = "无法获取模型列表"
    for url, hdr in attempts:
        try:
            req = urllib.request.Request(url, headers=hdr, method="GET")
            with transport._safe_urlopen(req, timeout=timeout,
                               context=transport._SSL_CTX) as resp:
                raw = resp.read().decode("utf-8", "ignore")
            d = json.loads(raw)
            items = d.get("data") if isinstance(d, dict) else d
            if not isinstance(items, list) and isinstance(d, dict):
                items = d.get("models") or []
            is_bridge = bool(isinstance(d, dict) and (
                d.get("reasoning_modes") or d.get("source") == "live_account_registry"
            ))
            models = []
            meta = {}
            seen = set()
            for it in (items or []):
                if isinstance(it, dict):
                    mid = (it.get("id") or it.get("name") or "").strip()
                    if mid.startswith("models/"):
                        mid = mid[7:]
                    if mid and mid not in seen:
                        seen.add(mid)
                        models.append(mid)
                        m_info = {}
                        if it.get("name") and it.get("name") != mid:
                            m_info["name"] = str(it["name"])[:80]
                        if it.get("description"):
                            m_info["description"] = str(it["description"])[:160]
                        if it.get("web_model_id"):
                            m_info["web_model_id"] = str(it["web_model_id"])
                            is_bridge = True
                        if it.get("reasoning_modes"):
                            m_info["reasoning_modes"] = list(it["reasoning_modes"])
                            is_bridge = True
                        if m_info:
                            meta[mid] = m_info
                else:
                    mid = str(it).strip()
                    if mid and mid not in seen:
                        seen.add(mid)
                        models.append(mid)
            if models:
                if not is_bridge:
                    models.sort()
                return True, models, "检测到 %d 个可用模型" % len(models), meta, is_bridge
            last_err = "接口返回成功但模型列表为空"
        except urllib.error.HTTPError as e:
            body_err = e.read()[:240].decode("utf-8", "ignore")
            last_err = "HTTP %d %s" % (e.code, body_err)
            # 若 /v1/models 已返回结构化 JSON 错误（如 Bridge 503 model_catalog_unavailable），直接停止回落，避免被 /models 的 Nginx 401 掩盖真实报错
            if url.endswith("/v1/models") and '"error"' in body_err:
                break
        except Exception as e:
            last_err = str(e)[:160]
    return False, [], last_err, {}, False


def fetch_models(provider, timeout=20):
    ok, models, msg, _meta, _is_bridge = fetch_models_detail(provider, timeout=timeout)
    return ok, models, msg


def fetch_bridge_stats(provider, timeout=15):
    """只读查询 Gemini Bridge 的 /api/stats 账号池健康与本地用量（绝不返回任何密钥或 Cookie）。"""
    base = transport._norm_base(provider.get("base"))
    key = (provider.get("key") or "").strip()
    if not base:
        return {"ok": False, "error": "缺少 API 地址"}
    candidates = [base + "/api/stats"]
    if base.endswith("/gemini-bridge"):
        candidates.append(base[:-len("/gemini-bridge")] + "/api/stats")
    hdr = {"authorization": "Bearer " + key, "user-agent": provider.get("ua") or UA, "accept": "application/json"}
    last_err = "无法连接桥状态接口"
    for url in candidates:
        try:
            req = urllib.request.Request(url, headers=hdr, method="GET")
            with transport._safe_urlopen(req, timeout=timeout, context=transport._SSL_CTX) as r:
                d = json.loads(r.read().decode("utf-8", "ignore"))
            if isinstance(d, dict) and isinstance(d.get("accounts"), list):
                accts = [{
                    "name": a.get("name"),
                    "ready": bool(a.get("ready")),
                    "busy": bool(a.get("busy")),
                    "disabled": bool(a.get("disabled")),
                    "cooldown_s": int(a.get("cooldown_s") or 0),
                    "last_error": a.get("last_error"),
                    "attempts_today": int(a.get("attempts_today") or 0),
                } for a in d["accounts"] if isinstance(a, dict)]
                return {
                    "ok": True,
                    "accounts": accts,
                    "ready_count": sum(1 for a in accts if a["ready"]),
                    "total_count": len(accts),
                    "limits": d.get("limits") or {},
                    "pending": int(d.get("pending") or 0),
                }
        except urllib.error.HTTPError as e:
            if e.code == 401:
                last_err = "HTTP 401（VPS Nginx 仅放行 /v1/，未对外开放 /api/stats，不影响正常对话与工具调用）"
            else:
                last_err = "HTTP %d（若 Nginx 未反代 /api/stats 则无法远程查看账号池）" % e.code
        except Exception as e:
            last_err = str(e)[:160]
    return {"ok": False, "error": last_err}


def probe_channel_fidelity(provider, model, timeout=75):
    """一键通道保真探针（流式保活）：实测上游是否保真透传 XML 标签、尖括号与原始 URL。"""
    base = transport._norm_base(provider.get("base"))
    if not base:
        return {"ok": False, "error": "请先填写 API 地址"}
    nonce = TE.new_nonce()
    url = base + "/v1/chat/completions"
    hdr = {
        "content-type": "application/json",
        "authorization": "Bearer " + (provider.get("key") or ""),
        "user-agent": provider.get("ua") or UA,
        "accept": "text/event-stream",
    }
    if provider.get("originator"):
        hdr["originator"] = provider["originator"]
    expected_url = "https://example.com/a/b?x=1"
    prompt = (
        "这是一次通道保真探针测试。请**严格原样**只输出下面这一段 XML，不要加代码块，不要解释：\n"
        f'<call_{nonce} name="ping"><text>a < b & {expected_url}</text></call_{nonce}>'
    )
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": "严格遵守用户的输出格式要求，直接输出要求的文本，不加多余解释。"},
            {"role": "user", "content": prompt},
        ],
        "stream": True,
    }
    t0 = time.time()
    raw_chunks = []
    try:
        text, _tcs, _usage = wire._oai_stream(url, hdr, body, raw_chunks.append, lambda _: None, timeout=timeout)
    except Exception as e:
        return {"ok": False, "latency_ms": round((time.time() - t0) * 1000), "error": str(e)[:220]}
    ms = round((time.time() - t0) * 1000)
    full = text or "".join(raw_chunks)
    parser = TE.StreamingXmlParser(nonce, {"ping": {"properties": {"text": {"type": "string"}}, "required": ["text"]}})
    parser.feed(full)
    _tail, calls, errs, truncated = parser.finish()
    xml_ok = len(calls) == 1 and calls[0].get("name") == "ping"
    got_val = (calls[0].get("args") or {}).get("text", "") if xml_ok else full
    angle_ok = ("a < b" in got_val) and ("&lt;" not in got_val)
    url_raw = (expected_url in full) and (f"[{expected_url}](" not in full)
    url_healed = (expected_url in got_val) and (f"[{expected_url}](" not in got_val)
    advice = []
    if xml_ok and angle_ok and url_raw:
        advice.append("通道保真完美，可直接启用 XML 智能工具引擎！")
    else:
        if not xml_ok:
            advice.append("未检测到完整 XML 调用块（若为 Gemini Bridge，请检查上游是否屏蔽了 XML 标签）")
        if not angle_ok:
            advice.append("检测到尖括号被转义或吞掉")
        if not url_raw and url_healed:
            advice.append("上游将裸 URL 改写为 [url](url)，SDP-v1 引擎已自动无损还原，工具调用（含 fetch_url / bash / 写代码）完全不受影响！")
        elif not url_healed:
            advice.append("检测到裸 URL 被上游改写且未能自动还原")
    return {
        "ok": xml_ok and angle_ok and url_healed,
        "latency_ms": ms,
        "xml_ok": xml_ok,
        "angle_ok": angle_ok,
        "url_raw": url_raw,
        "url_healed": url_healed,
        "truncated": truncated,
        "detected_calls": len(calls),
        "sample": full[:240],
        "advice": "；".join(advice),
    }


def probe(provider, model, timeout=45):
    base = transport._norm_base(provider.get("base"))
    if not base:
        return False, "请先填写 API 地址"
    pr = dict(provider)
    pr["base"] = base
    api = (pr.get("api") or "").strip()
    if not api:
        api = "anthropic" if pr.get("kind") == "anthropic" else (
            "responses" if pr.get("id") == "vulcan-gpt" else "chat"
        )
    if api == "responses":
        url = base + "/v1/responses"
        hdr = {"content-type": "application/json",
               "authorization": "Bearer " + (pr.get("key") or ""),
               "user-agent": pr.get("ua") or UA,
               "accept": "text/event-stream"}
        if pr.get("originator"):
            hdr["originator"] = pr["originator"]
        body = {"model": model,
                "input": [{"role": "user", "content": [{"type": "input_text", "text": "只回两个字：可以"}]}],
                "stream": True, "max_output_tokens": 64}
        _msgs._apply_surplus_controls(pr, body=body, hdr=hdr)
        try:
            acc = []
            wire._responses_stream(url, hdr, body, acc.append, lambda _: None, timeout=timeout)
            return True, ("".join(acc) or "OK")[:60]
        except Exception as e:
            return False, str(e)[:160]

    body = _msgs.build_payload(pr, model,
                         [{"role": "user", "content": "只回两个字：可以"}], 64)
    body["stream"] = False
    url, hdr = _msgs.endpoint_and_headers(pr)
    hdr.pop("accept", None)
    try:
        req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                     headers=hdr)
        with transport._safe_urlopen(req, timeout=timeout,
                           context=transport._SSL_CTX) as f:
            d = json.loads(f.read())
        if api == "anthropic" or pr.get("kind") == "anthropic":
            txt = "".join(x.get("text", "") for x in (d.get("content") or []))
        else:
            txt = ((d.get("choices") or [{}])[0].get("message") or {}
                   ).get("content") or ""
        return True, (txt or "OK")[:60]
    except urllib.error.HTTPError as e:
        return False, "HTTP %d %s" % (e.code,
                                      e.read()[:160].decode("utf-8", "ignore"))
    except Exception as e:
        return False, str(e)[:160]

