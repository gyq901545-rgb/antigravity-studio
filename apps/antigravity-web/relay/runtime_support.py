"""Relay runtime helpers: continuation factory, streaming privacy unmask, run context & bridge refresh."""
import json
import urllib.error
import urllib.request

import continuation_engine as CE
import privacy_vault as PV

from . import catalog, messages as _msgs, store, transport


def _make_unmask_callbacks(text_cb, think_cb, vault):
    """为单段流构造流式增量 Unmask 回调包装器；vault 为 None 时零开销直通。"""
    if vault is None:
        return text_cb, think_cb, (lambda: None)
    u_txt = PV.StreamingUnmasker(vault)
    u_thk = PV.StreamingUnmasker(vault)

    def _cb_txt(chunk):
        if not chunk:
            return
        out = u_txt.feed(chunk)
        if out and text_cb:
            text_cb(out)

    def _cb_thk(chunk):
        if not chunk:
            return
        out = u_thk.feed(chunk)
        if out and think_cb:
            think_cb(out)

    def _flush():
        r_thk = u_thk.flush()
        if r_thk and think_cb:
            think_cb(r_thk)
        r_txt = u_txt.flush()
        if r_txt and text_cb:
            text_cb(r_txt)

    return _cb_txt, _cb_thk, _flush



def _call_with_run_ctx(AT, session_id, provider, model, fn):
    prev = (
        AT.set_run_context(session_id=session_id, provider=provider, model=model)
        if hasattr(AT, "set_run_context") else None
    )
    try:
        return fn()
    finally:
        if hasattr(AT, "restore_run_context"):
            AT.restore_run_context(prev)



def _refresh_rotated_bridge_model(provider, old_model):
    """Gemini Bridge 模型的 16 位十六进制 ID 会随账号目录轮换；自动刷新并按名称匹配新 ID。

    返回 (new_model_or_None, err_msg)。
    """
    ok, new_models, msg, new_meta, _is_bridge = catalog.fetch_models_detail(provider, timeout=20)
    if not ok or not new_models:
        return None, msg or "无法刷新模型目录"
    old_meta = (provider.get("modelMeta") or {}).get(old_model) or {}
    old_name = (old_meta.get("name") or "").strip().lower()
    old_desc = (old_meta.get("description") or "").strip().lower()
    picked = None
    if old_model in new_models:
        picked = old_model
    if not picked and (old_name or old_desc):
        for mid in new_models:
            nm = ((new_meta.get(mid) or {}).get("name") or "").strip().lower()
            ds = ((new_meta.get(mid) or {}).get("description") or "").strip().lower()
            if old_name and old_desc and nm == old_name and ds == old_desc:
                picked = mid
                break
        if not picked and old_name:
            name_hits = [mid for mid in new_models if ((new_meta.get(mid) or {}).get("name") or "").strip().lower() == old_name]
            if len(name_hits) == 1:
                picked = name_hits[0]
    if not picked:
        for mid in new_models:
            if (new_meta.get(mid) or {}).get("web_model_id") == old_model:
                picked = mid
                break
    if not picked:
        return None, "原模型 %s 不在最新目录中（当前可用: %s），请手动选择模型。" % (old_model, ", ".join(new_models[:6]))
    # 原子持久化刷新后的目录与元数据，避免下次再 404
    pid = provider.get("id")
    if pid:
        try:
            with store._PROVIDERS_LOCK:
                lst = store.load_providers(strict=True)
                changed = False
                for p in lst:
                    if p.get("id") == pid:
                        p["models"] = list(new_models)
                        if new_meta:
                            p["modelMeta"] = dict(new_meta)
                        changed = True
                        break
                if changed:
                    store.save_providers(lst)
        except Exception:
            pass
    provider["models"] = list(new_models)
    if new_meta:
        provider["modelMeta"] = dict(new_meta)
    return picked, ""



def _make_continuation(provider, model, api, *, on_text, on_think, on_stage, on_progress, on_seam,
                       should_converge, tools_available, session_id, max_tokens, distill_fn=None):
    """构造 ContinuationController（续算/收敛/缝合/交接的统一运行时）。"""
    import agent_tools as AT
    prof = CE.get_profile(provider, model, api)
    hooks = {
        "abs": AT._abs,
        "risk_ok": lambda p: not AT.assess_risk_info("begin_write", {"path": p}).get("high_risk"),
    }
    try:
        budget = int(provider.get("contBudget") or 400000)
    except Exception:
        budget = 400000
    try:
        max_seg = int(provider.get("contMaxSegments") or 8)
    except Exception:
        max_seg = 8
    return CE.ContinuationController(
        on_text=on_text, on_think=on_think, on_stage=on_stage,
        on_progress=on_progress, on_seam=on_seam, should_converge=should_converge,
        budget_tokens=budget, max_segments=max_seg, profile=prof,
        tools_available=tools_available,
        enable_monitor=bool(provider.get("stallMonitor", True)),
        distill_fn=distill_fn, staging_hooks=hooks, session=str(session_id or ""),
        user_max_tokens=(int(max_tokens) if max_tokens else None))


def _make_distill_fn(url, hdr, model, provider=None):
    """Layer B 旁路蒸馏：独立前缀、关思考、非流式；失败由 WMSDistiller 静默降级。"""
    def fn(system, user):
        body = {"model": model, "stream": False, "max_tokens": 1800, "reasoning_effort": "none",
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        h = {k: v for k, v in hdr.items() if k.lower() != "accept"}
        h["accept"] = "application/json"
        _msgs._apply_surplus_controls(provider, body=body, hdr=h)
        for attempt in (0, 1):
            req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=h, method="POST")
            try:
                with transport._safe_urlopen(req, timeout=20, context=transport._SSL_CTX) as r:
                    d = json.loads(r.read().decode("utf-8", "ignore"))
                return ((d.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
            except urllib.error.HTTPError as e:
                if attempt == 0 and e.code in (400, 422) and "reasoning_effort" in body:
                    body.pop("reasoning_effort", None)
                    continue
                raise
    return fn

