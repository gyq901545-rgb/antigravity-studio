"""Relay tool execution runtime: read-parallel/write-barrier, signature check & context propagation."""
import inspect
import json
import re
import time

import privacy_vault as PV

from .contracts import StopRequested, _ERR_HINTS, _PLAN_BLOCKED_TOOLS

_ARTIFACT_REF_RE = re.compile(r'read_artifact\(id="([A-Za-z0-9_-]{4,48})"')
_EXIT_CODE_RE = re.compile(r"^exit=(-?\d+)\b")
_FULL_OUTPUT_INLINE_CAP = 16384


def _parse_receipt_exit_code(res, meta=None):
    if isinstance(meta, dict) and meta.get("exit_code") is not None:
        try:
            return int(meta["exit_code"])
        except (TypeError, ValueError):
            pass
    if isinstance(res, str):
        m = _EXIT_CODE_RE.match(res.strip())
        if m:
            try:
                return int(m.group(1))
            except ValueError:
                pass
    return None


def _resolve_output_ref(res, AT, threshold=300):
    s = res if isinstance(res, str) else str(res)
    m = _ARTIFACT_REF_RE.search(s)
    if m:
        return m.group(1)
    if len(s) > threshold and hasattr(AT, "save_artifact"):
        try:
            art_id, _sha = AT.save_artifact(s)
            if art_id:
                return art_id
        except Exception:
            pass
    return None


def _build_tool_receipt(tid, tool_name, status, res, *, duration_ms=0, meta=None, AT=None, summary=None):
    s = res if isinstance(res, str) else str(res)
    meta = meta if isinstance(meta, dict) else {}
    exit_code = _parse_receipt_exit_code(s, meta)
    out_ref = _resolve_output_ref(s, AT) if AT is not None else None
    receipt = {
        "id": tid,
        "tool_call_id": tid,
        "title": tool_name,
        "kind": "tool",
        "status": status,
        "result": summary if summary is not None else s[:300],
        "duration_ms": max(0, int(duration_ms or 0)),
        "exit_code": exit_code,
        "output": s[:_FULL_OUTPUT_INLINE_CAP],
        "output_chars": len(s),
        "output_truncated": len(s) > _FULL_OUTPUT_INLINE_CAP,
        "output_ref": out_ref,
        "output_url": ("/api/tool-output?id=%s" % out_ref) if out_ref else None,
    }
    if isinstance(meta.get("diff"), dict):
        receipt["diff"] = meta["diff"]
    return receipt


def _validate_tool_args(name, raw_args):
    """自愈式 JSON 参数预检：解析失败时不静默传空字典，而是返回清晰纠错提示让模型下轮自纠。"""
    s = (raw_args or "").strip()
    if not s:
        return True, ""
    try:
        parsed = json.loads(s)
    except Exception as e:
        return False, (
            "[参数 JSON 解析失败，请自纠重试] 工具 `%s` 的 arguments 不是合法 JSON：%s。"
            "原始片段：%s" % (name, str(e)[:140], s[:220])
        )
    if not isinstance(parsed, dict):
        return False, (
            "[参数 JSON 解析失败，请自纠重试] 工具 `%s` 的 arguments 必须是 JSON 对象（dict），实际类型：%s。"
            % (name, type(parsed).__name__)
        )
    return True, ""



class _DoomLoopTracker:
    """无损死循环检测器：不删除任何历史，仅在同一工具连续 3 次报相同错时追加温和换思路提示。"""

    def __init__(self, threshold=3):
        self.threshold = threshold
        self.streaks = {}  # tool_name -> (err_sig, count)

    @staticmethod
    def _error_sig(res):
        s = (res or "").strip()
        if not s:
            return ""
        low = s[:400].lower()
        if any(h in low for h in _ERR_HINTS):
            first = s.splitlines()[0].strip()[:120]
            return first
        return ""

    def check(self, tool_name, res):
        sig = self._error_sig(res)
        if not sig:
            self.streaks.pop(tool_name, None)
            return res
        prev_sig, cnt = self.streaks.get(tool_name, ("", 0))
        cnt = (cnt + 1) if prev_sig == sig else 1
        self.streaks[tool_name] = (sig, cnt)
        if cnt >= self.threshold:
            return (
                res
                + "\n\n[防死循环提示] 工具 `%s` 已连续 %d 次出现相同错误。"
                "请暂停重复相同调用，先换一种思路检查前置条件、文件路径或重读上下文后再继续。"
                % (tool_name, cnt)
            )
        return res


def _is_tool_error_text(res):
    s = (res or "").strip()
    if not s:
        return False
    return s.startswith((
        "错误：", "错误(", "工具执行异常：", "[参数 JSON 解析失败", "[参数校验失败",
        "安全策略禁止", "用户拒绝", "当前无用户交互", "[Plan 只读",
    ))



def _callable_accepts_kwarg(fn, name):
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return False
    for p in sig.parameters.values():
        if p.kind == inspect.Parameter.VAR_KEYWORD:
            return True
        if p.name == name and p.kind in (
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            inspect.Parameter.KEYWORD_ONLY,
        ):
            return True
    return False


def _run_tools_parallel(tcs, rnd, AT, on_tool, on_confirm, plan_mode=False, tracker=None,
                        confirm_enabled=True, allowed_tools=None, should_stop=None,
                        privacy_vault=None, privacy_strict_tools=False, receipts_out=None):
    """Read Batch + Ordered Barrier 调度器（带白名单、隐私分层安全闸、unallowable 硬拦截、异常隔离与失败态上报）。"""
    from concurrent.futures import ThreadPoolExecutor, as_completed

    PARALLEL_SAFE_TOOLS = {
        "read_file", "list_dir", "glob", "grep", "read_artifact",
        "fetch_url", "crawl_site", "web_search",
    }

    def _is_parallel_safe(tc):
        nm = tc.get("name")
        if nm in PARALLEL_SAFE_TOOLS:
            return True
        if nm == "subagent":
            try:
                args_d = json.loads(tc.get("args") or "{}")
                if isinstance(args_d, dict) and not args_d.get("list_models"):
                    return True
            except Exception:
                return False
        return False

    def _safe_on_tool(ev):
        if on_tool:
            try:
                on_tool(ev)
            except Exception:
                pass

    def _emit_failed_receipt(tid, tool_name, full_msg, summary=None):
        ev = _build_tool_receipt(
            tid, tool_name, "failed", full_msg,
            duration_ms=0, meta=None, AT=AT, summary=summary,
        )
        if isinstance(receipts_out, dict):
            receipts_out[tid] = ev
        _safe_on_tool(ev)

    items = []
    for i, t in enumerate(tcs):
        tid = t["id"] or ("call_%d_%d" % (rnd, i))
        items.append((tid, t))

    approved = {}
    eff_args_map = {}
    for tid, t in items:
        _safe_on_tool({"id": tid, "tool_call_id": tid, "title": t["name"], "kind": "tool",
                       "status": "in_progress", "args": (t["args"] or "")[:200]})
        if allowed_tools is not None and t["name"] not in allowed_tools:
            approved[tid] = "错误：当前模式未开放工具 `%s`" % t["name"]
            _emit_failed_receipt(tid, t["name"], approved[tid], summary=approved[tid])
            continue
        if plan_mode and t["name"] in _PLAN_BLOCKED_TOOLS:
            msg = "[Plan 只读规划模式] 当前禁止调用 `%s` 修改文件或执行写命令，请只做调研并输出完整方案等待用户确认。" % t["name"]
            approved[tid] = msg
            _emit_failed_receipt(tid, t["name"], msg, summary="Plan 模式已拦截写操作")
            continue
        ok_args, err_args = _validate_tool_args(t["name"], t.get("args"))
        if not ok_args:
            approved[tid] = err_args
            _emit_failed_receipt(tid, t["name"], err_args, summary=err_args[:240])
            continue
        eff_args = t["args"]
        if privacy_vault is not None or privacy_strict_tools:
            ok_gate, gated_args, block_why, _tier = PV.gate_tool_call(
                t["name"], eff_args, vault=privacy_vault,
                workdir=(AT.get_workdir() if hasattr(AT, "get_workdir") else getattr(AT, "WORKDIR", "/root")),
                strict=bool(privacy_strict_tools),
            )
            if not ok_gate:
                approved[tid] = block_why
                _emit_failed_receipt(tid, t["name"], block_why, summary=block_why[:240])
                continue
            eff_args = gated_args
        eff_args_map[tid] = eff_args
        risk_info = (
            AT.assess_risk_info(t["name"], eff_args)
            if hasattr(AT, "assess_risk_info")
            else {"high_risk": AT.needs_confirm(t["name"], eff_args), "key": t["name"], "reason": "危险命令", "unallowable": False}
        )
        if risk_info.get("unallowable"):
            approved[tid] = "安全策略禁止执行：" + str(risk_info.get("reason") or t["name"])
            _emit_failed_receipt(tid, t["name"], approved[tid], summary=approved[tid])
            continue
        if confirm_enabled and risk_info.get("high_risk"):
            if not on_confirm:
                approved[tid] = "当前无用户交互审批通道，已默认拒绝执行高危操作（%s）。" % (risk_info.get("reason") or t["name"])
                _emit_failed_receipt(tid, t["name"], approved[tid], summary="无审批通道，已拦截")
                continue
            if not on_confirm({"id": tid, "tool": t["name"], "args": eff_args, "risk": risk_info}):
                approved[tid] = "用户拒绝执行该高危操作（%s）。请换个安全做法或询问用户。" % (risk_info.get("reason") or t["name"])
                _emit_failed_receipt(tid, t["name"], approved[tid], summary="用户拒绝")
                continue
        approved[tid] = None

    done = {}

    has_full_exec_ctx = (
        hasattr(AT, "capture_execution_context")
        and hasattr(AT, "apply_execution_context")
        and hasattr(AT, "restore_execution_context")
    )
    parent_exec_snap = AT.capture_execution_context() if has_full_exec_ctx else None
    parent_ctx = AT.get_run_context() if hasattr(AT, "get_run_context") else {}
    parent_depth = getattr(getattr(AT, "_DEPTH_LOCAL", None), "depth", 0)

    def _exec(tid, t):
        prev_exec_snap = None
        prev_ctx = None
        prev_d = 0
        has_ctx = hasattr(AT, "set_run_context") and hasattr(AT, "restore_run_context")
        if has_full_exec_ctx:
            prev_exec_snap = AT.apply_execution_context(parent_exec_snap)
        else:
            if has_ctx and parent_ctx:
                prev_ctx = AT.set_run_context(
                    session_id=parent_ctx.get("session_id"),
                    provider={"id": parent_ctx.get("provider_id"), "name": parent_ctx.get("provider_name")},
                    model=parent_ctx.get("model"),
                )
            if hasattr(AT, "_DEPTH_LOCAL"):
                prev_d = getattr(AT._DEPTH_LOCAL, "depth", 0)
                AT._DEPTH_LOCAL.depth = parent_depth
        if should_stop and should_stop():
            if has_full_exec_ctx:
                AT.restore_execution_context(prev_exec_snap)
            return tid, "已停止", 0, {}
        run_args = eff_args_map.get(tid, t["args"])
        t0 = time.monotonic()
        try:
            if _callable_accepts_kwarg(AT.run_tool, "allowed_tools"):
                res = AT.run_tool(t["name"], run_args, allowed_tools=allowed_tools)
            else:
                res = AT.run_tool(t["name"], run_args)
            dt_ms = max(0, int(round((time.monotonic() - t0) * 1000)))
            meta = AT.pop_last_tool_meta() if hasattr(AT, "pop_last_tool_meta") else {}
            if isinstance(meta, dict) and meta.get("duration_ms") is not None:
                dt_ms = max(0, int(meta["duration_ms"]))
            return tid, (res if isinstance(res, str) else str(res)), dt_ms, (meta if isinstance(meta, dict) else {})
        except Exception as e:
            dt_ms = max(0, int(round((time.monotonic() - t0) * 1000)))
            if hasattr(AT, "pop_last_tool_meta"):
                try:
                    AT.pop_last_tool_meta()
                except Exception:
                    pass
            return tid, "工具执行异常：%s" % str(e)[:150], dt_ms, {}
        finally:
            if has_full_exec_ctx:
                AT.restore_execution_context(prev_exec_snap)
            else:
                if has_ctx:
                    AT.restore_run_context(prev_ctx)
                if hasattr(AT, "_DEPTH_LOCAL"):
                    AT._DEPTH_LOCAL.depth = prev_d

    def record(tid, t, res, duration_ms=0, meta=None):
        done[tid] = res
        status = "failed" if _is_tool_error_text(res) else "completed"
        ev = _build_tool_receipt(
            tid, t["name"], status, res,
            duration_ms=duration_ms, meta=meta, AT=AT,
        )
        if isinstance(receipts_out, dict):
            receipts_out[tid] = ev
        _safe_on_tool(ev)

    batch = []

    def flush():
        if not batch:
            return
        if should_stop and should_stop():
            raise StopRequested("用户已停止")
        if len(batch) == 1:
            tid, t = batch[0]
            _, res, dt_ms, meta = _exec(tid, t)
            record(tid, t, res, dt_ms, meta)
            batch.clear()
            return
        with ThreadPoolExecutor(max_workers=min(len(batch), 6)) as ex:
            futures = {ex.submit(_exec, tid, t): (tid, t) for tid, t in batch}
            for f in as_completed(futures):
                tid, t = futures[f]
                _, res, dt_ms, meta = f.result()
                record(tid, t, res, dt_ms, meta)
        batch.clear()

    for tid, t in items:
        if approved.get(tid) is not None:
            continue
        if _is_parallel_safe(t):
            batch.append((tid, t))
        else:
            flush()
            if should_stop and should_stop():
                raise StopRequested("用户已停止")
            _, res, dt_ms, meta = _exec(tid, t)
            record(tid, t, res, dt_ms, meta)
    flush()

    out = []
    for tid, t in items:
        res = approved[tid] if approved.get(tid) is not None else done.get(tid, "（未执行）")
        if tracker is not None:
            res = tracker.check(t["name"], res)
        out.append((tid, res))
    # 忙时纠偏（Steer）：把用户中途补充指令平滑注入本轮最后一个工具返回，零毁缓存、零破协议配对
    if out and hasattr(AT, "drain_steer"):
        steers = AT.drain_steer() or []
        if steers:
            steer_txt = "\n".join("- " + str(s).strip() for s in steers if str(s).strip())
            if steer_txt:
                last_tid, last_res = out[-1]
                out[-1] = (
                    last_tid,
                    last_res + "\n\n[用户中途补充/纠偏指令，请在接下来的步骤中优先按此调整]：\n" + steer_txt,
                )
                _safe_on_tool({
                    "id": "steer_%d" % rnd,
                    "title": "📌 已吸收用户下步纠偏",
                    "kind": "tool",
                    "status": "completed",
                    "result": steer_txt[:240],
                })
    return out

