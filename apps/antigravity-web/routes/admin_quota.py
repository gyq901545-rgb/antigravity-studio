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
        return h._json(200, ctx.LOGIN_FLOW.status())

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
        _cli_ok, _standalone = detect_standalone_relay(ctx)
        return h._json(200, {
            "runtime": ctx.load_runtime(),
            "workdir": ctx.WORKDIR,
            "colab": colab_snap,
            "cliAvailable": _cli_ok,
            "standaloneRelay": _standalone,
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
        mid = b.get("methodId") or "oauth-personal"
        logout_first = bool(b.get("logoutFirst"))
        try:
            if mid in ("oauth-personal", "oauth-business"):
                st = ctx.LOGIN_FLOW.start(logout_first=logout_first)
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
        raw = b.get("input") or b.get("url") or b.get("code") or ""
        run_id = b.get("runId")
        try:
            st = ctx.LOGIN_FLOW.submit_callback(raw, expected_run_id=run_id)
            return h._json(200, {"ok": True, **st})
        except Exception as e:
            return h._json(400, {"error": str(e)[:250], "login": ctx.LOGIN_FLOW.status()})
        return None

    if p == "/api/account/login_cancel":
        h._drain_body()
        ctx.LOGIN_FLOW.cancel()
        return h._json(200, {"ok": True})

    if p == "/api/account/slots/switch":
        b = h._body()
        slot_id = str(b.get("slotId") or "").strip()
        force = bool(b.get("force"))
        data = ctx.load_agy_slots()
        target = next((s for s in data["slots"] if s["id"] == slot_id), None)
        if not target:
            return h._json(404, {"error": "槽位不存在"})
        target_alert = ctx._evaluate_slot_country_health(target)
        if target_alert and not force:
            return h._json(409, {
                "error": target_alert["message"],
                "code": target_alert["code"],
                "countryAlert": target_alert,
                "slotsInfo": ctx.get_agy_slots_public(),
            })
        if data["activeSlot"] != slot_id:
            now = time.time()
            left = int(round(data["cooldownSec"] - (now - data["lastSwitchTs"]))) if data["lastSwitchTs"] > 0 else 0
            if left > 0 and not force:
                return h._json(429, {
                    "error": "切号防连点保护中：请等待 %d 秒后再切槽位（降低多号高频切换风控）" % left,
                    "cooldownLeft": left,
                    "slotsInfo": ctx.get_agy_slots_public(),
                })
            data["activeSlot"] = slot_id
            data["lastSwitchTs"] = now
            ctx.save_agy_slots(data)
        ctx.LOGIN_FLOW.cancel()
        ok = ctx.ACP.restart()
        if ok:
            try:
                ctx.ACP.ensure_models()
            except Exception:
                pass
        _s = ctx.get_active_agy_slot()
        _r = ctx.AGY_REGIONS.get(_s.get("region") or "direct", ctx.AGY_REGIONS["direct"])
        _si = ctx.get_agy_slots_public()
        return h._json(200, {
            "ok": True,
            "ready": ctx.ACP.ready,
            "email": ctx._agy_current_email(),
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

    if p == "/api/account/slots/config":
        b = h._body()
        slot_id = str(b.get("slotId") or "").strip()
        data = ctx.load_agy_slots()
        target = next((s for s in data["slots"] if s["id"] == slot_id), None)
        if not target:
            return h._json(404, {"error": "槽位不存在"})
        region_changed = False
        if "name" in b and str(b.get("name") or "").strip():
            target["name"] = str(b["name"]).strip()[:32]
        if "region" in b:
            reg = str(b.get("region") or "").strip()
            if reg not in ctx.AGY_REGIONS:
                return h._json(400, {"error": "不支持的出口地区: %s" % reg})
            locked = str(target.get("lockedCountry") or ctx.AGY_REGIONS[target["region"]]["country"]).upper()
            new_country = ctx.AGY_REGIONS[reg]["country"]
            if new_country != locked:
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
        b = h._body()
        data = ctx.load_agy_slots()
        if len(data["slots"]) >= 8:
            return h._json(400, {"error": "最多支持 8 个独立槽位"})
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
        new_slot = {
            "id": sid,
            "name": nm,
            "appDataDir": f"antigravity-cli-slot{idx}",
            "lockedCountry": locked,
            "region": reg,
        }
        ctx._ensure_slot_dir(new_slot)
        data["slots"].append(new_slot)
        ctx.save_agy_slots(data)
        return h._json(200, {"ok": True, "slotId": sid, "slotsInfo": ctx.get_agy_slots_public()})

    if p == "/api/account/slots/delete":
        b = h._body()
        slot_id = str(b.get("slotId") or "").strip()
        data = ctx.load_agy_slots()
        if slot_id == "slot-1":
            return h._json(400, {"error": "默认主力槽位不可删除"})
        if data["activeSlot"] == slot_id:
            return h._json(400, {"error": "请先切换到其他槽位后再删除"})
        before = len(data["slots"])
        data["slots"] = [s for s in data["slots"] if s["id"] != slot_id]
        if len(data["slots"]) == before:
            return h._json(404, {"error": "槽位不存在"})
        ctx.save_agy_slots(data)
        return h._json(200, {"ok": True, "slotsInfo": ctx.get_agy_slots_public()})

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
