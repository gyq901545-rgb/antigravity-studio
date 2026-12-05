"""Admin, account slots, quota, usage, providers, settings, runtime (with redacted Colab status) & reload drain routes (Phase 3b).

Strictly zero import-time side effects. Never imports ``server``.
"""
import os
import py_compile
import re
import shutil
import subprocess
import threading
import time
from urllib.parse import parse_qs, urlparse

from routes import UNHANDLED


def detect_standalone_relay(ctx=None):
    """Detect whether Antigravity CLI is unavailable or explicitly disabled for standalone relay mode."""
    forced = (os.environ.get("AGY_STANDALONE_RELAY") or "").strip().lower()
    if forced in ("1", "true", "yes", "on"):
        return False, True
    if forced in ("0", "false", "no", "off"):
        return True, False
    agy_bin = ""
    if ctx is not None:
        try:
            agy_bin = str(ctx.get("AGY") or getattr(ctx, "AGY", "") or "").strip()
        except Exception:
            agy_bin = ""
    if not agy_bin:
        agy_bin = (os.environ.get("AGY_BIN") or shutil.which("agy") or "").strip()
    cli_ok = bool(agy_bin and os.path.isfile(agy_bin) and os.access(agy_bin, os.X_OK))
    return cli_ok, (not cli_ok)


def handle_get(h, ctx, p):
    """Handle authenticated GET routes owned by admin_quota. Returns True if matched."""
    if p == "/api/bootstrap":
        acp = ctx.ACP
        login_flow = ctx.LOGIN_FLOW
        acp.ensure_models()
        _s = ctx.get_active_agy_slot()
        _r = ctx.AGY_REGIONS.get(_s.get("region") or "direct", ctx.AGY_REGIONS["direct"])
        _si = ctx.get_agy_slots_public()
        _cli_ok, _standalone = detect_standalone_relay(ctx)
        return h._json(200, {
            "bootId": ctx._BOOT_ID,
            "cliAvailable": _cli_ok,
            "standaloneRelay": _standalone,
            "loggedOut": bool(acp.logged_out),
            "models": acp.models,
            "config": acp.current_config(),
            "modes": acp.modes,
            "tier": acp.tier,
            "authMethods": acp.auth_methods,
            "account": {
                "projectId": ctx._agy_project_id(),
                "email": ctx._agy_current_email(),
                "verifyUrl": ctx._agy_verification_url(),
                "authUrl": login_flow.auth_url if login_flow.active else "",
                "loginActive": login_flow.active,
                "loginRunId": login_flow.run_id if login_flow.active else 0,
                "loginError": login_flow.error if not login_flow.active else "",
                "slotId": _s["id"],
                "slotName": _s["name"],
                "lockedCountry": _s.get("lockedCountry") or _r["country"],
                "lockedCountryLabel": ctx._country_label(_s.get("lockedCountry") or _r["country"]),
                "region": _r["id"],
                "regionLabel": _r["label"],
                "regionShort": _r["short"],
                "installationIdShort": ctx._slot_installation_id(_s["appDataDir"])[:8],
                "countryAlert": _si.get("activeAlert"),
                "slotsInfo": _si,
            },
            "mcp": ctx.mcp_list(allow_stale=True),
            "plugins": ctx.plugin_list(allow_stale=True),
            "commands": acp.commands,
            "slashCommands": ctx.COMMANDS,
            "settings": ctx.load_settings(),
            "runtime": ctx.load_runtime(),
            "sessions": acp.list_sessions(),
            "workdir": ctx.WORKDIR,
            "ready": acp.ready,
            "error": acp.last_error,
            "providers": ctx.providers_mod.public_view(ctx.providers_mod.load_providers()),
        })

    if p == "/api/account/slots":
        return h._json(200, {"ok": True, **ctx.get_agy_slots_public()})

    if p == "/api/account/status":
        acp = ctx.ACP
        login_flow = ctx.LOGIN_FLOW
        _s = ctx.get_active_agy_slot()
        _r = ctx.AGY_REGIONS.get(_s.get("region") or "direct", ctx.AGY_REGIONS["direct"])
        _si = ctx.get_agy_slots_public()
        return h._json(200, {
            "ready": acp.ready,
            "tier": acp.tier,
            "email": ctx._agy_current_email(),
            "verifyUrl": ctx._agy_verification_url(),
            "authMethods": acp.auth_methods,
            "projectId": ctx._agy_project_id(),
            "authUrl": login_flow.auth_url or acp.last_auth_url,
            "login": login_flow.status(),
            "lastError": acp.last_error,
            "slotId": _s["id"],
            "slotName": _s["name"],
            "lockedCountry": _s.get("lockedCountry") or _r["country"],
            "lockedCountryLabel": ctx._country_label(_s.get("lockedCountry") or _r["country"]),
            "region": _r["id"],
            "regionLabel": _r["label"],
            "regionShort": _r["short"],
            "installationIdShort": ctx._slot_installation_id(_s["appDataDir"])[:8],
            "countryAlert": _si.get("activeAlert"),
            "slotsInfo": _si,
        })

    if p == "/api/account/login_status":
        q = parse_qs(urlparse(h.path).query)
        sid = (q.get("slotId") or [""])[0].strip() or None
        return h._json(200, ctx.LOGIN_FLOW.status(slot_id=sid))

    if p == "/api/account/recommend":
        q = parse_qs(urlparse(h.path).query)
        country = (q.get("country") or [""])[0].strip().upper() or None
        si = ctx.get_agy_slots_public()
        rec = ctx.QUOTA_DASHBOARD.recommend_best_slot(
            country_filter=country,
            threshold_pct=si.get("lowQuotaThreshold", 10),
        )
        rec["cooldownLeft"] = si.get("cooldownLeft", 0)
        rec["cooldownSec"] = si.get("cooldownSec", 60)
        return h._json(200, rec)

    if p == "/api/account/audit":
        from services.slot_vault import read_audit
        q = parse_qs(urlparse(h.path).query)
        try:
            limit = max(1, min(500, int((q.get("limit") or ["200"])[0])))
        except (TypeError, ValueError):
            limit = 200
        only_err = (q.get("errors") or [""])[0].lower() in ("1", "true", "yes")
        return h._json(200, {"ok": True, "entries": read_audit(ctx.STATE, limit=limit, only_errors=only_err)})

    if p == "/api/usage/official":
        q = parse_qs(urlparse(h.path).query)
        try:
            hours = max(1, min(24, int((q.get("hours") or ["6"])[0])))
        except (ValueError, TypeError):
            return h._json(400, {"error": "hours 必须是1至24的整数"})
        sid = (q.get("session") or [""])[0].strip()
        if len(sid) > 128 or (sid and not re.fullmatch(r"[A-Za-z0-9_.-]+", sid)):
            return h._json(400, {"error": "session 格式错误"})
        roots = None
        if sid:
            meta = ctx.trans_load_meta(sid)
            roots = [sid, meta.get("acpSessionId")]
            roots.extend(meta.get("acpSessionHistory") or [])
            roots = [str(x) for x in roots if x]
        try:
            from usage_ledger import get_ledger
            return h._json(200, get_ledger(ctx.STATE).report(hours=hours, root_cids=roots))
        except Exception as exc:
            return h._json(503, {"error": "本地用量账本暂不可用：%s" % type(exc).__name__})
        return None

    if p == "/api/usage/one":
        q = parse_qs(urlparse(h.path).query)
        sid = (q.get("session") or [""])[0]
        d = ctx.trans_load_meta(sid)
        ctx_payload = ctx._resolve_session_ctx(sid, d)
        cache_hint = None
        if sid:
            try:
                from usage_ledger import get_ledger
                latest = get_ledger(ctx.STATE).latest_observation(sid)
                if latest:
                    agents_now, skills_now = ctx._cache_prefix_fingerprints()
                    prefix_changed = bool(latest.get("prefix_changed")) or any(
                        old is not None and new is not None and old != new
                        for old, new in (
                            (latest.get("agents_hash"), agents_now),
                            (latest.get("skills_hash"), skills_now),
                        )
                    )
                    idle_seconds = max(0.0, time.time() - float(latest.get("observed_at") or time.time()))
                    eligible_ctx = (ctx_payload or {}).get("source") == "acp" and int((ctx_payload or {}).get("used") or 0) >= 100000
                    reasons = []
                    if idle_seconds >= 3600:
                        reasons.append("idle")
                    if prefix_changed:
                        reasons.append("prefix")
                    cache_hint = {
                        "session": sid,
                        "eligible": bool(eligible_ctx and reasons),
                        "contextTokens": int((ctx_payload or {}).get("used") or 0),
                        "idleSeconds": int(idle_seconds),
                        "prefixChanged": bool(prefix_changed),
                        "reasons": reasons,
                    }
            except Exception:
                cache_hint = None
        return h._json(200, {
            "usage": ctx._format_usage_payload(d.get("usage")),
            "ctx": ctx_payload,
            "cacheHint": cache_hint,
            "session": sid,
        })

    if p == "/api/usage":
        return h._json(200, ctx.usage_all())

    if p == "/api/quota/accounts":
        try:
            return h._json(200, ctx.QUOTA_DASHBOARD.snapshot())
        except Exception as exc:
            return h._json(503, {"error": "账号额度总览暂不可用：" + type(exc).__name__})
        return None

    if p == "/api/quota":
        # Compatibility adapter: reuse the dashboard single-flight/cooldown and
        # readonly usage command; never fall back to assistant-generation -p.
        try:
            q = parse_qs(urlparse(h.path).query)
            force = (q.get("refresh") or [""])[0] in ("1", "true", "yes")
            qd = ctx.QUOTA_DASHBOARD
            snapshot = qd.snapshot()
            rows = [row for row in snapshot.get("slots", []) if row.get("active")]
            active = rows[0] if rows else {}
            target_id = active.get("id") or (ctx.get_active_agy_slot() or {}).get("id")
            target = active or next((x for x in snapshot.get("slots", [])
                                     if x.get("id") == target_id), {})
            if target_id and (force or not target.get("fetchedAt") or target.get("stale")):
                try:
                    snapshot = qd.refresh(slot_id=target_id, manual=force)
                except TypeError:
                    snapshot = qd.refresh(slot_id=target_id)
            rows = [row for row in snapshot.get("slots", []) if row.get("active")]
            row = rows[0] if rows else next((x for x in snapshot.get("slots", [])
                                             if x.get("id") == target_id), target)
            quotas = list(row.get("quotas") or [])
            known = bool(row.get("fetchedAt") and quotas)
            row_status = row.get("status") or ("ready" if known else "unknown")
            is_refreshing = bool(snapshot.get("refreshing") or row_status == "querying")
            return h._json(200, {
                "ok": known,
                "slot": row.get("id") or "",
                "quotas": quotas,
                "credits": {"remaining": "", "upgradeUrl": ""},
                "fetchedAt": row.get("fetchedAt") or 0,
                "rawError": "" if known else (row.get("error") or "额度查询已排队、账号未登录或暂无可用快照"),
                "refreshing": is_refreshing,
                "status": row_status,
                "queryGen": int(snapshot.get("queryGen") or 0),
                "retryAfter": int(row.get("retryAfter") or 0),
                "manualRetryAfter": int(row.get("manualRetryAfter") or 0),
            })
        except Exception as exc:
            return h._json(503, {
                "ok": False, "slot": "", "quotas": [],
                "credits": {"remaining": "", "upgradeUrl": ""},
                "fetchedAt": 0, "rawError": "额度查询暂不可用：" + type(exc).__name__,
            })
        return None

    if p == "/api/verify-model/meta":
        return h._json(200, ctx.verify_mod.get_meta(slots_public=ctx.get_agy_slots_public()))

    if p == "/api/verify-model/status":
        q = parse_qs(urlparse(h.path).query)
        rid = (q.get("id") or [""])[0].strip()
        st = ctx.verify_mod.get_status(rid) if rid else None
        if not st:
            return h._json(404, {"error": "未找到对应的验真任务"})
        return h._json(200, st)

    if p == "/api/runtime":
        colab_snap = None
        try:
            tracker = ctx.get("COLAB_STATUS")
            if tracker is not None and hasattr(tracker, "snapshot"):
                colab_snap = tracker.snapshot()
        except Exception:
            colab_snap = {
                "sessions": [],
                "activeCount": 0,
                "localRecordedCount": 0,
                "lastExecutionAt": None,
                "localFilesFound": 0,
                "parseErrors": 1,
                "sources": [],
                "cloudCalibration": {
                    "calibrated": False,
                    "status": "local_only_uncalibrated",
                    "localFilesMissing": True,
                    "note": "读取本机 Colab 会话状态失败，未向云端校准。",
                },
            }
        return h._json(200, {
            "runtime": ctx.load_runtime(),
            "workdir": ctx.WORKDIR,
            "colab": colab_snap,
        })

    if p == "/api/config":
        return h._json(200, {"config": ctx.ACP.current_config(), "modes": ctx.ACP.modes})

    if p == "/api/settings":
        return h._json(200, {"settings": ctx.load_settings()})

    if p == "/api/notify/config":
        try:
            from v2.engine.notify import load_notify_config, public_notify_view
            return h._json(200, public_notify_view(load_notify_config()))
        except Exception as e:
            return h._json(500, {"error": str(e)[:200]})
        return None

    if p == "/api/providers":
        return h._json(200, {"providers": ctx.providers_mod.public_view(ctx.providers_mod.load_providers())})

    return UNHANDLED


def handle_post(h, ctx, p):
    """Handle authenticated POST routes owned by admin_quota. Returns True if matched."""
    if p == "/api/quota/accounts/refresh":
        body = h._body()
        if not isinstance(body, dict):
            return h._json(400, {"error": "请求必须是对象"})
        try:
            slot_arg = body.get("slot")
            try:
                snap = ctx.QUOTA_DASHBOARD.refresh(slot_arg, manual=True)
            except TypeError:
                snap = ctx.QUOTA_DASHBOARD.refresh(slot_arg)
            return h._json(202, snap)
        except ValueError as exc:
            return h._json(400, {"error": str(exc)})
        except Exception as exc:
            return h._json(503, {"error": "额度刷新未启动：" + type(exc).__name__})
        return None

    if p == "/api/verify-model/start":
        b = h._body()
        try:
            res = ctx.verify_mod.start_verify(
                model_value=(b.get("model") or "").strip(),
                model_label=(b.get("modelLabel") or "").strip(),
                slot_id=(b.get("slot") or "").strip(),
                effort=(b.get("effort") or "").strip(),
                rounds=int(b.get("rounds") or 1),
                agy_bin=ctx.AGY,
                resolve_agy_env_fn=ctx._resolve_agy_verify_env,
                get_provider_fn=ctx.providers_mod.get_provider,
            )
            return h._json(200, res)
        except Exception as e:
            return h._json(400, {"error": str(e)[:260]})
        return None

    if p == "/api/account/logout":
        h._drain_body()
        try:
            ctx.LOGIN_FLOW.cancel()
            r = ctx.ACP.logout()
            return h._json(200, {"ok": True, "result": r, "slotsInfo": ctx.get_agy_slots_public()})
        except Exception as e:
            return h._json(500, {"error": str(e)[:200]})
        return None

    if p == "/api/account/auth":
        b = h._body()
        if not isinstance(b, dict):
            b = {}
        mid = b.get("methodId") or "oauth-personal"
        logout_first = bool(b.get("logoutFirst"))
        slot_id = str(b.get("slotId") or "").strip() or None
        force_regen = bool(b.get("force") or b.get("forceRegen"))
        try:
            if mid in ("oauth-personal", "oauth-business"):
                st = ctx.LOGIN_FLOW.start(
                    logout_first=logout_first,
                    force=force_regen,
                    slot_id=slot_id,
                )
                return h._json(200, {
                    "ok": True,
                    "pending": not bool(st.get("done")),
                    **st,
                })
            r = ctx.ACP.authenticate(mid)
            return h._json(200, {
                "ok": True,
                "done": bool(r.get("done")),
                "pending": bool(r.get("pending")),
                "authUrl": r.get("authUrl") or ctx.ACP.last_auth_url,
                "email": ctx._agy_current_email(),
                "result": r.get("result"),
                "tier": ctx.ACP.tier,
                "projectId": ctx._agy_project_id(),
                "models": ctx.ACP.models,
                "slotsInfo": ctx.get_agy_slots_public(),
            })
        except Exception as e:
            return h._json(500, {"error": str(e)[:250]})
        return None

    if p == "/api/account/callback":
        b = h._body()
        if not isinstance(b, dict):
            b = {}
        raw = b.get("input") or b.get("url") or b.get("code") or ""
        run_id = b.get("runId")
        slot_id = str(b.get("slotId") or "").strip() or None
        try:
            st = ctx.LOGIN_FLOW.submit_callback(raw, expected_run_id=run_id, slot_id=slot_id)
            return h._json(200, {"ok": True, **st})
        except Exception as e:
            return h._json(400, {"error": str(e)[:250], "login": ctx.LOGIN_FLOW.status(slot_id=slot_id)})
        return None

    if p == "/api/account/login_cancel":
        b = {}
        try:
            if int(h.headers.get("content-length") or 0) > 0:
                b = h._body() or {}
            else:
                h._drain_body()
        except Exception:
            b = {}
        if isinstance(b, dict) and b.get("all") and hasattr(ctx.LOGIN_FLOW, "cancel_all"):
            ctx.LOGIN_FLOW.cancel_all()
        else:
            sid = str(b.get("slotId") or "").strip() or None if isinstance(b, dict) else None
            ctx.LOGIN_FLOW.cancel(slot_id=sid)
        return h._json(200, {"ok": True, "activeFlows": ctx.LOGIN_FLOW.active_flows_summary() if hasattr(ctx.LOGIN_FLOW, "active_flows_summary") else {}})

    if p == "/api/account/slots/switch":
        from services import acp_slots as _as_mod
        from services.slot_vault import append_audit as _append_audit
        b = h._body()
        if not isinstance(b, dict):
            b = {}
        slot_id = str(b.get("slotId") or "").strip()
        force = bool(b.get("force"))
        if not _as_mod.SLOT_SWITCH_LOCK.acquire(blocking=False):
            return h._json(409, {"error": "另一个切号操作正在进行中，请稍候片刻再试", "code": "SWITCH_IN_PROGRESS"})
        try:
            t0 = time.monotonic()
            data = ctx.load_agy_slots()
            target = next((s for s in data["slots"] if s["id"] == slot_id), None)
            if not target:
                return h._json(404, {"error": "槽位不存在"})
            if target.get("disabled") and not force:
                return h._json(409, {"error": "该槽位已被设为禁用状态，请先启用或选择强制切换", "code": "SLOT_DISABLED"})
            target_alert = ctx._evaluate_slot_country_health(target)
            if target_alert and not force:
                _append_audit(ctx.STATE, "slot_switch_blocked", slot_id=slot_id, status="error", detail=target_alert["message"])
                return h._json(409, {
                    "error": target_alert["message"],
                    "code": target_alert["code"],
                    "countryAlert": target_alert,
                    "slotsInfo": ctx.get_agy_slots_public(),
                })
            # Active-Work Guard: prevent cutting off streaming chats unless explicitly forced
            if data["activeSlot"] != slot_id and data.get("activeWorkGuard", True) and not force:
                active_runs = 0
                try:
                    with ctx.ACP.active_lock:
                        active_runs += len(ctx.ACP.active_prompts)
                except Exception:
                    pass
                try:
                    with ctx._LIVE_LOCK:
                        active_runs = max(active_runs, len(ctx._LIVE_RUNS))
                except Exception:
                    pass
                if active_runs > 0:
                    _append_audit(
                        ctx.STATE, "active_work_guard", slot_id=slot_id, status="warn",
                        detail="切号被活跃任务护栏拦截（当前有 %d 个进行中的对话）" % active_runs,
                    )
                    return h._json(409, {
                        "error": "检测到当前有 %d 个正在运行中的对话，切号会重启官方引擎并中断生成。请等待完成，或选择强制切换。" % active_runs,
                        "code": "ACTIVE_WORK_GUARD",
                        "activeRuns": active_runs,
                        "slotsInfo": ctx.get_agy_slots_public(),
                    })
            prev_slot_id = data["activeSlot"]
            if prev_slot_id != slot_id:
                now = time.time()
                left = int(round(data["cooldownSec"] - (now - data["lastSwitchTs"]))) if data["lastSwitchTs"] > 0 else 0
                if left > 0 and not force:
                    return h._json(429, {
                        "error": "切号防连点保护中：请等待 %d 秒后再切槽位（降低多号高频切换风控）" % left,
                        "cooldownLeft": left,
                        "slotsInfo": ctx.get_agy_slots_public(),
                    })
                for s in data["slots"]:
                    if s["id"] in (prev_slot_id, slot_id):
                        s["lastUsedAt"] = now
                data["activeSlot"] = slot_id
                data["lastSwitchTs"] = now
                ctx.save_agy_slots(data)
            ctx.LOGIN_FLOW.cancel(slot_id=prev_slot_id)
            ok = ctx.ACP.restart()
            if ok:
                try:
                    ctx.ACP.ensure_models()
                except Exception:
                    pass
            _s = ctx.get_active_agy_slot()
            _r = ctx.AGY_REGIONS.get(_s.get("region") or "direct", ctx.AGY_REGIONS["direct"])
            _si = ctx.get_agy_slots_public()
            em = ctx._agy_current_email()
            _append_audit(
                ctx.STATE,
                "slot_switch_force" if force else "slot_switch",
                slot_id=slot_id,
                email=em,
                status="ok" if ok else "warn",
                detail="从 %s 切换至 %s（%s）" % (prev_slot_id, slot_id, _r["short"]),
                duration_ms=int(round((time.monotonic() - t0) * 1000)),
            )
            return h._json(200, {
                "ok": True,
                "ready": ctx.ACP.ready,
                "email": em,
                "tier": ctx.ACP.tier,
                "models": ctx.ACP.models,
                "slotId": _s["id"],
                "slotName": _s["name"],
                "lockedCountry": _s.get("lockedCountry") or _r["country"],
                "lockedCountryLabel": ctx._country_label(_s.get("lockedCountry") or _r["country"]),
                "region": _r["id"],
                "regionLabel": _r["label"],
                "regionShort": _r["short"],
                "installationIdShort": ctx._slot_installation_id(_s["appDataDir"])[:8],
                "countryAlert": _si.get("activeAlert"),
                "slotsInfo": _si,
            })
        finally:
            _as_mod.SLOT_SWITCH_LOCK.release()

    if p == "/api/account/slots/config":
        from services import acp_slots as _as_mod
        from services.slot_vault import append_audit as _append_audit
        b = h._body()
        if not isinstance(b, dict):
            return h._json(400, {"error": "请求必须是对象"})
        data = ctx.load_agy_slots()
        # Support top-level policy updates without requiring slotId
        if isinstance(b.get("policy"), dict):
            pol = b["policy"]
            if "cooldownSec" in pol:
                try:
                    data["cooldownSec"] = max(0, min(600, int(pol["cooldownSec"])))
                except (TypeError, ValueError):
                    pass
            if "lowQuotaThreshold" in pol:
                try:
                    data["lowQuotaThreshold"] = max(1, min(50, int(pol["lowQuotaThreshold"])))
                except (TypeError, ValueError):
                    pass
            if "activeWorkGuard" in pol:
                data["activeWorkGuard"] = bool(pol["activeWorkGuard"])
            if "maskEmailsDefault" in pol:
                data["maskEmailsDefault"] = bool(pol["maskEmailsDefault"])
            ctx.save_agy_slots(data)
            _append_audit(ctx.STATE, "policy_update", status="ok", detail="更新多账号安全与提醒策略")
            if not b.get("slotId"):
                return h._json(200, {"ok": True, "slotsInfo": ctx.get_agy_slots_public()})
        slot_id = str(b.get("slotId") or "").strip()
        target = next((s for s in data["slots"] if s["id"] == slot_id), None)
        if not target:
            return h._json(404, {"error": "槽位不存在"})
        region_changed = False
        if "name" in b and str(b.get("name") or "").strip():
            target["name"] = str(b["name"]).strip()[:32]
        if "note" in b:
            target["note"] = str(b.get("note") or "").strip()[:64]
        if "disabled" in b:
            if bool(b.get("disabled")) and data["activeSlot"] == slot_id:
                return h._json(400, {"error": "不能禁用当前正在使用的槽位，请先切换到其他槽位"})
            target["disabled"] = bool(b.get("disabled"))
        if "health" in b:
            hv = str(b.get("health") or "healthy").strip()
            if hv in _as_mod._VALID_SLOT_HEALTH:
                target["health"] = hv
        if "region" in b:
            reg = str(b.get("region") or "").strip()
            if reg not in ctx.AGY_REGIONS:
                return h._json(400, {"error": "不支持的出口地区: %s" % reg})
            locked = str(target.get("lockedCountry") or ctx.AGY_REGIONS[target["region"]]["country"]).upper()
            new_country = ctx.AGY_REGIONS[reg]["country"]
            if new_country != locked:
                _append_audit(ctx.STATE, "country_mismatch_blocked", slot_id=slot_id, status="error",
                              detail="拦截跨国修改：%s -> %s" % (locked, new_country))
                return h._json(409, {
                    "error": (
                        "🚨 跨国 IP 冲突拦截！「%s」已硬锁定仅限【%s】IP，"
                        "严禁切换到【%s · %s】！不同国家混用 IP 极易触发 Google 账号风控封禁。"
                        "如需使用【%s】IP，请切换到对应【%s】槽位或新建【%s】槽位。"
                    ) % (
                        target["name"], ctx._country_label(locked),
                        ctx._country_label(new_country), ctx.AGY_REGIONS[reg]["label"],
                        ctx._country_label(new_country), ctx._country_label(new_country), ctx._country_label(new_country),
                    ),
                    "code": "COUNTRY_MISMATCH",
                    "lockedCountry": locked,
                    "lockedCountryLabel": ctx._country_label(locked),
                    "attemptedCountry": new_country,
                    "attemptedCountryLabel": ctx._country_label(new_country),
                    "slotsInfo": ctx.get_agy_slots_public(),
                })
            if target["region"] != reg:
                target["region"] = reg
                region_changed = True
        ctx.save_agy_slots(data)
        restarted = False
        if region_changed and data["activeSlot"] == slot_id:
            ctx.ACP.restart()
            restarted = True
        return h._json(200, {
            "ok": True,
            "restarted": restarted,
            "ready": ctx.ACP.ready,
            "slotsInfo": ctx.get_agy_slots_public(),
        })

    if p == "/api/account/slots/create":
        from services import acp_slots as _as_mod
        from services.slot_vault import append_audit as _append_audit
        b = h._body()
        if not isinstance(b, dict):
            b = {}
        data = ctx.load_agy_slots()
        if len(data["slots"]) >= _as_mod.MAX_AGY_SLOTS:
            return h._json(400, {"error": "最多支持 %d 个独立槽位" % _as_mod.MAX_AGY_SLOTS})
        existing_ids = {s["id"] for s in data["slots"]}
        idx = len(data["slots"]) + 1
        while f"slot-{idx}" in existing_ids:
            idx += 1
        sid = f"slot-{idx}"
        locked = str(b.get("lockedCountry") or "").strip().upper()
        reg = str(b.get("region") or "").strip()
        if locked in ctx.AGY_COUNTRIES:
            if reg not in ctx.AGY_REGIONS or ctx.AGY_REGIONS[reg]["country"] != locked:
                reg = ctx._default_region_for_country(locked)
        else:
            if reg not in ctx.AGY_REGIONS:
                reg = "direct"
            locked = ctx.AGY_REGIONS[reg]["country"]
        nm = str(b.get("name") or f"槽位 {idx} · {ctx._country_label(locked)}").strip()[:32]
        note = str(b.get("note") or "").strip()[:64]
        new_slot = {
            "id": sid,
            "name": nm,
            "note": note,
            "disabled": False,
            "health": "healthy",
            "lastUsedAt": 0.0,
            "appDataDir": f"antigravity-cli-slot{idx}",
            "lockedCountry": locked,
            "region": reg,
        }
        ctx._ensure_slot_dir(new_slot)
        data["slots"].append(new_slot)
        ctx.save_agy_slots(data)
        _append_audit(ctx.STATE, "slot_create", slot_id=sid, status="ok", detail="新建槽位 %s（🔒 %s）" % (nm, locked))
        return h._json(200, {"ok": True, "slotId": sid, "slotsInfo": ctx.get_agy_slots_public()})

    if p == "/api/account/slots/delete":
        from services import acp_slots as _as_mod
        from services.slot_vault import append_audit as _append_audit
        b = h._body()
        slot_id = str((b or {}).get("slotId") or "").strip()
        data = ctx.load_agy_slots()
        if slot_id == "slot-1":
            return h._json(400, {"error": "默认主力槽位不可删除"})
        if data["activeSlot"] == slot_id:
            return h._json(400, {"error": "请先切换到其他槽位后再删除"})
        before = len(data["slots"])
        data["slots"] = [s for s in data["slots"] if s["id"] != slot_id]
        if len(data["slots"]) == before:
            return h._json(404, {"error": "槽位不存在"})
        ctx.LOGIN_FLOW.cancel(slot_id=slot_id)
        _as_mod.cleanup_slot_home(slot_id)
        ctx.save_agy_slots(data)
        _append_audit(ctx.STATE, "slot_delete", slot_id=slot_id, status="ok", detail="移除槽位配置（保留目录数据防误删）")
        return h._json(200, {"ok": True, "slotsInfo": ctx.get_agy_slots_public()})

    if p == "/api/account/slots/probe_exit":
        from services import acp_slots as _as_mod
        from services.slot_vault import append_audit as _append_audit
        b = h._body()
        if not isinstance(b, dict):
            b = {}
        slot_id = str(b.get("slotId") or "").strip() or ctx.get_active_agy_slot()["id"]
        data = ctx.load_agy_slots()
        target = next((s for s in data["slots"] if s["id"] == slot_id), None)
        if not target:
            return h._json(404, {"error": "槽位不存在"})
        probe = _as_mod._probe_slot_google_tunnel(target, force=bool(b.get("force", True)))
        if not probe.get("ok"):
            _append_audit(ctx.STATE, "tunnel_probe_fail", slot_id=slot_id, status="error", detail=probe.get("error") or "隧道不可达")
        return h._json(200, {"ok": True, "slotId": slot_id, "probe": probe, "slotsInfo": ctx.get_agy_slots_public()})

    if p == "/api/account/slots/import_token":
        from services import acp_slots as _as_mod
        from services.slot_vault import append_audit as _append_audit, parse_oauth_token_json, write_slot_token_atomic
        b = h._body()
        if not isinstance(b, dict):
            return h._json(400, {"error": "请求必须是对象"})
        slot_id = str(b.get("slotId") or "").strip()
        allow_dup = bool(b.get("allowDuplicate"))
        data = ctx.load_agy_slots()
        target = next((s for s in data["slots"] if s["id"] == slot_id), None)
        if not target:
            return h._json(404, {"error": "目标槽位不存在"})
        try:
            tok_obj, email = parse_oauth_token_json(b.get("tokenJson") or b.get("raw") or "")
        except ValueError as ve:
            return h._json(400, {"error": str(ve)})
        dups = _as_mod.find_duplicate_email_slots(email, exclude_slot_id=slot_id) if email else []
        if dups and not allow_dup:
            return h._json(409, {
                "error": "该邮箱已绑定在其他槽位（%s），为避免重复占用请确认是否覆盖导入" % ", ".join(d["id"] for d in dups),
                "code": "DUPLICATE_EMAIL",
                "duplicateSlots": dups,
            })
        abs_dir = _as_mod._ensure_slot_dir(target)
        write_slot_token_atomic(abs_dir, tok_obj)
        restarted = False
        if data["activeSlot"] == slot_id:
            ctx.ACP.restart()
            restarted = True
        _append_audit(ctx.STATE, "token_import", slot_id=slot_id, email=email, status="ok",
                      detail="直接导入原生 OAuth 凭证 JSON%s" % ("（已重启当前 ACP）" if restarted else "（后台零打断）"))
        return h._json(200, {"ok": True, "slotId": slot_id, "email": email, "restarted": restarted, "slotsInfo": ctx.get_agy_slots_public()})

    if p == "/api/account/vault/export":
        from services import acp_slots as _as_mod
        from services.slot_vault import append_audit as _append_audit, export_vault_encrypted
        b = h._body()
        if not isinstance(b, dict):
            return h._json(400, {"error": "请求必须是对象"})
        passphrase = str(b.get("passphrase") or "")
        slot_id = str(b.get("slotId") or "").strip() or None
        try:
            vault = export_vault_encrypted(ctx.load_agy_slots(), _as_mod._slot_abs_dir, passphrase, slot_id=slot_id)
        except ValueError as ve:
            return h._json(400, {"error": str(ve)})
        _append_audit(ctx.STATE, "vault_export", slot_id=slot_id or "all", status="ok",
                      detail="导出 AES-256-GCM 加密金库（%d 个槽位）" % vault["slotCount"])
        return h._json(200, {"ok": True, "vault": vault})

    if p == "/api/account/vault/import":
        from services import acp_slots as _as_mod
        from services.slot_vault import (
            append_audit as _append_audit, decrypt_vault_encrypted, parse_oauth_token_json, write_slot_token_atomic,
        )
        b = h._body()
        if not isinstance(b, dict):
            return h._json(400, {"error": "请求必须是对象"})
        passphrase = str(b.get("passphrase") or "")
        payload = b.get("vault") or b.get("raw") or ""
        try:
            decoded = decrypt_vault_encrypted(payload, passphrase)
        except ValueError as ve:
            _append_audit(ctx.STATE, "vault_import_fail", status="error", detail=str(ve))
            return h._json(400, {"error": str(ve)})
        data = ctx.load_agy_slots()
        imported = []
        skipped = []
        active_touched = False
        for item in decoded.get("slots") or []:
            if not isinstance(item, dict):
                continue
            tok_raw = item.get("oauthToken")
            if not tok_raw:
                skipped.append({"id": item.get("id"), "reason": "空槽位无凭证"})
                continue
            try:
                tok_obj, email = parse_oauth_token_json(tok_raw)
            except ValueError as ve:
                skipped.append({"id": item.get("id"), "reason": str(ve)})
                continue
            # Match existing empty slot with same country, or create a new slot
            locked = str(item.get("lockedCountry") or "US").upper()
            if locked not in ctx.AGY_COUNTRIES:
                locked = "US"
            reg = str(item.get("region") or "").strip()
            if reg not in ctx.AGY_REGIONS or ctx.AGY_REGIONS[reg]["country"] != locked:
                reg = ctx._default_region_for_country(locked)
            target = next(
                (s for s in data["slots"] if s.get("lockedCountry") == locked and not _as_mod._slot_has_token(s.get("appDataDir"))),
                None,
            )
            if target is None:
                if len(data["slots"]) >= _as_mod.MAX_AGY_SLOTS:
                    skipped.append({"id": item.get("id"), "email": email, "reason": "已达最大槽位上限"})
                    continue
                existing_ids = {s["id"] for s in data["slots"]}
                idx = len(data["slots"]) + 1
                while f"slot-{idx}" in existing_ids:
                    idx += 1
                sid = f"slot-{idx}"
                target = {
                    "id": sid,
                    "name": str(item.get("name") or f"槽位 {idx} · {ctx._country_label(locked)}")[:32],
                    "note": str(item.get("note") or "")[:64],
                    "disabled": bool(item.get("disabled")),
                    "health": "healthy",
                    "lastUsedAt": 0.0,
                    "appDataDir": f"antigravity-cli-slot{idx}",
                    "lockedCountry": locked,
                    "region": reg,
                }
                data["slots"].append(target)
            abs_dir = _as_mod._ensure_slot_dir(target)
            write_slot_token_atomic(abs_dir, tok_obj)
            if data["activeSlot"] == target["id"]:
                active_touched = True
            imported.append({"slotId": target["id"], "email": email, "lockedCountry": locked})
        ctx.save_agy_slots(data)
        if active_touched:
            ctx.ACP.restart()
        _append_audit(ctx.STATE, "vault_import", status="ok",
                      detail="从加密金库导入 %d 个账号，跳过 %d 个" % (len(imported), len(skipped)))
        return h._json(200, {"ok": True, "imported": imported, "skipped": skipped, "slotsInfo": ctx.get_agy_slots_public()})

    if p == "/api/server/reload":
        b_rel = {}
        try:
            if int(h.headers.get("content-length") or 0) > 0:
                b_rel = h._body() or {}
            else:
                h._drain_body()
        except Exception:
            b_rel = {}
        if not isinstance(b_rel, dict):
            b_rel = {}
        q_rel = parse_qs(urlparse(h.path).query)
        app = ctx.APP
        sched_mod = ctx.sched

        # Allow explicit cancellation of a queued drain and restore admission + scheduler.
        cancel_req = bool(b_rel.get("cancel")) or str(b_rel.get("action") or "").strip().lower() == "cancel" or (
            (q_rel.get("cancel") or [""])[0].lower() in ("1", "true", "yes")
        )
        if cancel_req:
            was_pending = app.abort_reload_drain(scheduler_mod=sched_mod)
            ctx.set_reload_pending_flag(False)
            return h._json(200, {
                "ok": True,
                "cancelled": True,
                "wasPending": bool(was_pending),
                "acceptingChats": app.is_accepting_chats(),
                "schedulerPaused": bool(sched_mod.is_paused()) if hasattr(sched_mod, "is_paused") else False,
            })

        force_reload = bool(b_rel.get("force")) or ((q_rel.get("force") or [""])[0].lower() in ("1", "true", "yes"))
        raw_timeout = b_rel.get("timeout")
        try:
            drain_timeout = float(raw_timeout) if raw_timeout is not None else float(ctx.get("RELOAD_DRAIN_TIMEOUT", 600.0))
            drain_timeout = max(0.05, min(drain_timeout, 3600.0))
        except (TypeError, ValueError):
            drain_timeout = 600.0

        # 重启前语法看门狗预检：只要核心 .py 存在语法错，立刻拒绝重启防远程变砖！
        for rel_py in ctx._discover_watch_srv_files(ctx.HERE):
            fp_py = os.path.join(ctx.HERE, rel_py)
            if fp_py.endswith(".py") and os.path.isfile(fp_py):
                try:
                    py_compile.compile(fp_py, doraise=True)
                except py_compile.PyCompileError as ce:
                    h._json(400, {"error": "语法看门狗拦截重启（%s）：%s" % (rel_py, str(ce)[:220])})
                    return None

        def _count_active_runs():
            n = len(ctx.rtctl.list_running()) + int(ctx.QUOTA_DASHBOARD.busy())
            with ctx.ACP.active_lock:
                n += len(ctx.ACP.active_prompts)
            with ctx._LIVE_LOCK:
                n = max(n, len(ctx._LIVE_RUNS))
            with ctx.compress_mod._COMP_LOCK:
                n += len(ctx.compress_mod._BG_INFLIGHT)
            if hasattr(sched_mod, "inflight_count"):
                n += int(sched_mod.inflight_count())
            return n

        # Unified admission gate: atomically stop accepting new chats & pause scheduler dispatch
        initiated = app.begin_reload_drain(scheduler_mod=sched_mod)
        ctx.set_reload_pending_flag(True)
        active_now = _count_active_runs()
        settle_sec = min(0.4, max(0.01, drain_timeout / 10.0))
        poll_sec = min(0.5, max(0.01, drain_timeout / 10.0))

        def _do_reload(wait_drain=False):
            if wait_drain:
                deadline = time.monotonic() + drain_timeout
                while _count_active_runs() > 0:
                    if app.is_reload_cancelled():
                        app.abort_reload_drain(scheduler_mod=sched_mod)
                        ctx.set_reload_pending_flag(False)
                        return
                    if time.monotonic() >= deadline:
                        print("[reload] 排空等待超过 %.1fs 仍有活跃任务，已取消自动重启并恢复准入与调度" % drain_timeout, flush=True)
                        app.abort_reload_drain(scheduler_mod=sched_mod)
                        ctx.set_reload_pending_flag(False)
                        return
                    app.wait_reload_cancel(poll_sec)
                if app.is_reload_cancelled():
                    app.abort_reload_drain(scheduler_mod=sched_mod)
                    ctx.set_reload_pending_flag(False)
                    return
                if app.wait_reload_cancel(min(0.6, settle_sec)):
                    app.abort_reload_drain(scheduler_mod=sched_mod)
                    ctx.set_reload_pending_flag(False)
                    return
            else:
                if app.wait_reload_cancel(settle_sec):
                    app.abort_reload_drain(scheduler_mod=sched_mod)
                    ctx.set_reload_pending_flag(False)
                    return
            # 4C P1-3 修复：systemd 托管（Restart=always）下不调 start.sh，先 AppServices.close() 再退出交由 systemd 拉起
            under_systemd = bool(os.environ.get("INVOCATION_ID") or os.environ.get("SYSTEMD_EXEC_PID"))
            if not under_systemd:
                try:
                    subprocess.run(
                        ["bash", os.path.join(ctx.HERE, "start.sh")],
                        check=True, timeout=15,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                except Exception as e:
                    print("无法启动重载守护：%s，已恢复准入与定时调度" % type(e).__name__, flush=True)
                    app.abort_reload_drain(scheduler_mod=sched_mod)
                    ctx.set_reload_pending_flag(False)
                    return
            try:
                app.close()
            except Exception:
                pass
            try:
                acp = ctx.ACP
                if acp.proc and acp.proc.poll() is None:
                    acp.proc.terminate()
                    acp.proc.wait(timeout=6)
            except Exception:
                pass
            ctx.exit_process(0)

        if active_now > 0 and not force_reload:
            if initiated:
                threading.Thread(target=_do_reload, kwargs={"wait_drain": True}, daemon=True).start()
            return h._json(202, {
                "ok": True,
                "queued": True,
                "activeCount": active_now,
                "acceptingChats": False,
                "schedulerPaused": bool(sched_mod.is_paused()) if hasattr(sched_mod, "is_paused") else True,
                "message": "检测到 %d 个运行中任务，已关闭新对话准入并暂停定时任务派发，待活跃任务完成后自动重启（传 force=true 可立即强制中断重启，cancel=true 可取消排空）" % active_now,
            })
        if initiated or force_reload:
            threading.Thread(target=_do_reload, kwargs={"wait_drain": False}, daemon=True).start()
        return h._json(200, {
            "ok": True,
            "queued": False,
            "activeCount": active_now,
            "acceptingChats": False,
            "schedulerPaused": bool(sched_mod.is_paused()) if hasattr(sched_mod, "is_paused") else True,
        })

    if p == "/api/providers":
        lst = h._body().get("providers")
        if not isinstance(lst, list):
            return h._json(400, {"error": "providers 必须是数组"})

        def _safe_int(val):
            try:
                return max(0, int(val or 0))
            except (TypeError, ValueError):
                return 0

        pm = ctx.providers_mod
        with pm._PROVIDERS_LOCK:
            try:
                old_list = pm.load_providers(strict=True)
            except Exception as e:
                h._json(500, {"error": "读取 providers.json 失败，已中止覆盖保存：%s" % str(e)[:120]})
                return None
            old = {x.get("id"): x for x in old_list}
            clean = []
            for x in lst:
                if not isinstance(x, dict) or not x.get("id"):
                    continue
                prev = old.get(x.get("id")) or {}
                new_base = (x.get("base") or "").strip()
                if new_base:
                    nb_u = urlparse(new_base)
                    if nb_u.scheme.lower() not in ("http", "https"):
                        h._json(400, {"error": "API 地址仅支持 http:// 或 https://"})
                        return None
                    if (nb_u.hostname or "").strip().lower() in ("169.254.169.254", "metadata.google.internal"):
                        h._json(400, {"error": "API 地址禁止指向云元数据地址"})
                        return None
                api_mode = (x.get("api") or prev.get("api") or "").strip()
                kind = (x.get("kind") or prev.get("kind") or "openai").strip()
                if api_mode == "anthropic":
                    kind = "anthropic"
                elif api_mode in ("chat", "responses"):
                    kind = "openai"
                else:
                    api_mode = "anthropic" if kind == "anthropic" else "chat"
                tool_mode = (x.get("toolMode") or prev.get("toolMode") or "native").strip()
                if tool_mode not in ("native", "xml"):
                    tool_mode = "native"
                prev_base = (prev.get("base") or "").strip()
                prev_u, new_u = urlparse(prev_base), urlparse(new_base)
                same_host = (not prev_base) or (
                    new_u.netloc == prev_u.netloc
                    and not (prev_u.scheme.lower() == "https" and new_u.scheme.lower() == "http")
                )
                eff_key = (x.get("key") or "").strip() or (prev.get("key") if same_host else "") or ""
                clean_models = [str(m).strip() for m in (x.get("models") or []) if str(m).strip()]
                raw_meta = x.get("modelMeta") if isinstance(x.get("modelMeta"), dict) else (prev.get("modelMeta") or {})
                if clean_models and isinstance(raw_meta, dict):
                    mset = set(clean_models)
                    clean_meta = {m: raw_meta[m] for m in clean_models if m in raw_meta and m in mset}
                else:
                    clean_meta = raw_meta if isinstance(raw_meta, dict) else {}
                item = {
                    "id": x["id"],
                    "name": x.get("name") or x["id"],
                    "kind": kind,
                    "api": api_mode,
                    "toolMode": tool_mode,
                    "base": new_base,
                    "key": eff_key,
                    "models": clean_models,
                    "modelMeta": clean_meta,
                    "bridgeStats": bool(x.get("bridgeStats", prev.get("bridgeStats", False))),
                    "vision": bool(x.get("vision", prev.get("vision", True))),
                    "contextWindow": _safe_int(x.get("contextWindow")),
                    "maxTokens": _safe_int(x.get("maxTokens")),
                    "providersBlocked": pm._clean_providers_blocked(
                        x.get("providersBlocked") if "providersBlocked" in x else prev.get("providersBlocked")
                    ),
                    "maskSecrets": bool(
                        x.get("maskSecrets") if "maskSecrets" in x else prev.get("maskSecrets", False)
                    ),
                    "trust": "trusted" if (x.get("trust") if "trust" in x else prev.get("trust")) == "trusted" else "untrusted",
                }
                for keep_k in ("ua", "originator"):
                    if prev.get(keep_k):
                        item[keep_k] = prev[keep_k]
                clean.append(item)
            pm.save_providers(clean)
        return h._json(200, {"ok": True, "providers": pm.public_view(clean)})

    if p in ("/api/providers/models", "/api/providers/fidelity",
             "/api/providers/bridge-stats", "/api/providers/probe"):
        b = h._body()
        pm = ctx.providers_mod
        saved = pm.get_provider(b.get("id") or "") or {}
        pr = dict(saved)
        req_base = (b.get("base") or "").strip()
        if req_base:
            if urlparse(req_base).scheme.lower() not in ("http", "https"):
                return h._json(400, {"error": "API 地址仅支持 http:// 或 https://"})
            if saved.get("base") and urlparse(req_base).netloc != urlparse(saved["base"]).netloc and not b.get("key"):
                pr["key"] = ""
            pr["base"] = req_base
        if b.get("key"):
            pr["key"] = b["key"]
        if b.get("api"):
            pr["api"] = b["api"]
            pr["kind"] = "anthropic" if b["api"] == "anthropic" else "openai"
        elif b.get("kind"):
            pr["kind"] = b["kind"]
        if p == "/api/providers/models":
            ok, models, msg, meta, is_bridge = pm.fetch_models_detail(pr)
            return h._json(200, {"ok": ok, "models": models, "message": msg, "meta": meta, "isBridge": is_bridge})
        if p == "/api/providers/fidelity":
            m = b.get("model") or (pr.get("models") or [None])[0]
            if not pr.get("base") or not m:
                return h._json(400, {"error": "请先填写 API 地址并选择模型"})
            return h._json(200, pm.probe_channel_fidelity(pr, m))
        if p == "/api/providers/bridge-stats":
            return h._json(200, pm.fetch_bridge_stats(pr))
        if not pr.get("base"):
            return h._json(400, {"error": "请先填写 API 地址"})
        m = b.get("model") or (pr.get("models") or [None])[0]
        if not m:
            return h._json(400, {"error": "请先选择或填写至少一个模型"})
        ok, msg = pm.probe(pr, m)
        return h._json(200, {"ok": ok, "model": m, "message": msg})

    if p == "/api/settings":
        b = h._body()
        if not isinstance(b, dict):
            return h._json(400, {"error": "请求必须是对象"})
        if isinstance(b.get("patch"), dict):
            incoming = b["patch"]
            mode = str(b.get("mode") or "patch").strip().lower()
        else:
            incoming = b.get("settings") if isinstance(b.get("settings"), dict) else {}
            mode = str(b.get("mode") or "merge").strip().lower()
        cur = ctx.patch_settings(incoming, mode=mode, prefix=h._prefix())
        return h._json(200, {"ok": True, "settings": cur})

    if p == "/api/runtime":
        b = h._body()
        rt = ctx.load_runtime()
        inc = b.get("runtime") or {}
        if "sandbox" in inc:
            rt["sandbox"] = bool(inc["sandbox"])
        if "effort" in inc:
            eff_in = str(inc["effort"] or "").strip().lower()
            if eff_in not in ctx._VALID_EFFORT_LEVELS:
                return h._json(400, {"error": "非法 effort 参数"})
            rt["effort"] = eff_in
        if "addDirs" in inc and isinstance(inc["addDirs"], list):
            rt["addDirs"] = ctx._sanitize_add_dirs(inc["addDirs"])
        ctx.save_runtime(rt)
        if b.get("restart"):
            ctx.ACP.restart()
        return h._json(200, {
            "ok": True,
            "runtime": rt,
            "restarted": bool(b.get("restart")),
            "ready": ctx.ACP.ready,
        })

    if p == "/api/config":
        b = h._body()
        sid = b.get("session") or ctx.ACP.boot_sid
        if not sid:
            return h._json(400, {"error": "没有活动会话"})
        try:
            if b.get("mode"):
                ctx.ACP.set_mode(sid, b["mode"])
            if b.get("configId"):
                ctx.ACP.set_config(sid, b["configId"], b.get("value"))
            return h._json(200, {"ok": True, "config": ctx.ACP.current_config(), "modes": ctx.ACP.modes})
        except Exception as e:
            return h._json(500, {"error": str(e)[:200]})
        return None

    if p == "/api/notify/config":
        b = h._body()
        try:
            from v2.engine.notify import save_notify_config
            return h._json(200, save_notify_config(b))
        except Exception as e:
            return h._json(400, {"error": str(e)[:200]})
        return None

    if p == "/api/notify/test":
        h._drain_body()
        try:
            from v2.engine.notify import send_alert
            res = send_alert(title="Antigravity Studio 测试推送", body="锁屏推送通道正常（隐私脱敏已生效）")
            return h._json(200, res)
        except Exception as e:
            return h._json(400, {"error": str(e)[:200]})
        return None

    return UNHANDLED
