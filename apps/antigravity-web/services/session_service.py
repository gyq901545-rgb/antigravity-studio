"""Session rebinding, history cleaning, compaction handoff, interrupted recovery, and CheckpointManager.

Zero import-time side effects (no directory creation on import or CheckpointManager construction).
Never imports ``server``.
"""
import difflib
import glob
import hashlib
import json
import os
import re
import sqlite3
import threading
import time
import uuid

import compress as compress_mod
import providers as providers_mod
import runtime_ctl as rtctl
from services import acp_client, interaction_service, transcript_repo
from state_paths import resolve_state_dir as _resolve_state_dir
import tool_engine as tool_eng
from v2.engine import git_ops as git_ops_mod

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE = _resolve_state_dir()
WORKDIR = os.environ.get("AGY_WORKDIR") or "/root"
AGY_BRAIN_DIR = "/root/.gemini/antigravity-cli/brain"
AGY_CONV_DIR = "/root/.gemini/antigravity-cli/conversations"

_RELAY_SYNC_HEAD = "[以下为同会话中转站对话同步]"
_RELAY_SYNC_MARKER = "\n\n---\n[用户当前新消息]\n"
_RECOVERY_HEAD = "[系统自动附带：上一轮被中断/截断前的进度交接]"
_RECOVERY_MARKER = "\n\n---\n[用户当前指令]\n"
_MODE_TAG_HEAD = "[模式指令:"
_MODE_TAG_MARKER = "\n\n[用户问题]\n"

_SHORT_RETRY_USER_RE = re.compile(
    r"^\s*(?:继续|接着|重试|再试(?:一次|一遍)?|重新(?:生成|发送|试)|retry|continue)\s*[!！。.~～]*\s*$",
    re.I,
)
_MAX_ACP_SYNC_UTF8_BYTES = 96_000
_RECOVERY_NOISE_RE = re.compile(
    r"^(?:[A-Za-z0-9_$:/.-]{20,}|b?\$[0-9a-f-]{20,}|[0-9a-f-]{32,}|I'm thinking through how to approach this\.?)$"
)
_RECOVERY_MILESTONE_RE = re.compile(
    r"(?:Subtotal|partial sum|total\s+(?:is|of|=)|yielded a total|Group\s+\d|Structure\s+\w|小计|合计|总计|结论|已完成|TODO|##\s+)",
    re.I,
)

CKPT_DIR = os.path.join(STATE, "checkpoints")
_CKPT_EXTS = {
    ".py", ".js", ".ts", ".tsx", ".jsx", ".html", ".css", ".json",
    ".md", ".sh", ".yaml", ".yml", ".toml", ".txt", ".sql", ".vue",
}
_CKPT_SKIP_DIRS = {
    ".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build",
    "uploads", "checkpoints", "rollback_backups", ".cache", "_context_archive",
    "raw_parts", "track2_raw", "track3_raw",
    "repair-backup-20261120-session-restore",
    "repair-backup-20261120-startup",
}

# Bound by bootstrap.py / server facade.
ACP = None


def _strip_error_banner(text):
    return interaction_service._strip_error_banner(text)


def _build_partial_resume_draft(text="", think="", tools=None, max_chars=16000):
    return interaction_service._build_partial_resume_draft(text, think, tools, max_chars=max_chars)


def _active_acp():
    return ACP if ACP is not None else acp_client.ACP


def _apply_mode_prefix(text, mode="agent", council=False):
    tags = []
    if mode == "chat":
        tags.append("纯对话模式：无需调用本地工具或修改文件，请直接简洁高质量回答。")
    elif mode == "plan":
        tags.append("Plan 规划模式：只做调研与方案设计，严禁修改任何文件或执行写命令，输出分步计划待用户确认。")
    if council:
        tags.append("多模型议会模式：请调用 relay_council 让多个第三方模型并发独立作答并交叉评审，再综合输出你的最终结论。")
    if not tags:
        return text
    return _MODE_TAG_HEAD + " " + " ".join(tags) + "]" + _MODE_TAG_MARKER + text


def _resolve_acp_sid(sid):
    """返回该前端会话绑定的本机官方 ACP 会话 ID（若未桥接则返回原 sid）。"""
    if not sid:
        return sid
    d = transcript_repo.trans_load(sid)
    return d.get("acpSessionId") or sid


def _is_missing_acp_session_err(err_text):
    low = (err_text or "").lower()
    return any(k in low for k in (
        "failed to read session",
        "not found",
        "no such",
        "does not exist",
        "unknown session",
        "invalid session",
        "load it with session/load",
    ))


def _session_cwd(sid):
    """返回会话绑定的工作目录（例如独立 Git Worktree），不存在时回落全局 WORKDIR。"""
    if not sid:
        return WORKDIR
    try:
        d = transcript_repo.trans_load(sid)
        cwd = d.get("cwd") or ""
        if cwd and os.path.isdir(cwd):
            return cwd
    except Exception:
        pass
    return WORKDIR


def _ensure_or_bridge_acp_session(sid, model=None):
    """确保官方 ACP 会话可用；若 sid 来自其他机器、纯中转站会话或刚被编辑/回滚重绑，自动透明桥接到新 ACP 会话并保留原窗口。

    返回 (acp_sid, just_bridged)。
    """
    acp = _active_acp()
    d = transcript_repo.trans_load(sid)
    if d.get("taskSpaceId"):
        raise RuntimeError("独立子空间禁止绑定官方会话，请使用已选中转路由")
    acp_sid = d.get("acpSessionId") or sid
    pref_model = model or d.get("preferredModel") or None
    sess_cwd = _session_cwd(sid)
    needs_rebind = bool(d.get("acpNeedsRebind"))
    if not needs_rebind:
        try:
            acp.ensure_session(acp_sid)
            return acp_sid, False
        except Exception as e:
            if not _is_missing_acp_session_err(str(e)):
                raise
    new_acp_sid = (
        acp.new_session(cwd=sess_cwd, model=pref_model)
        if (sess_cwd and sess_cwd != WORKDIR)
        else acp.new_session(model=pref_model)
    )
    with transcript_repo._TRANS_LOCK:
        d = transcript_repo.trans_load(sid)
        hist = list(d.get("acpSessionHistory") or [])
        old_acp = d.get("acpSessionId")
        if old_acp and old_acp != sid and old_acp not in hist:
            hist.append(old_acp)
        if new_acp_sid and new_acp_sid != sid and new_acp_sid not in hist:
            hist.append(new_acp_sid)
        if hist:
            d["acpSessionHistory"] = hist
        d["acpSessionId"] = new_acp_sid
        d.pop("acpNeedsRebind", None)
        if not needs_rebind:
            d["relaySyncedIdx"] = 0
            d["acpNeedsHistorySync"] = bool(d.get("messages"))
        if pref_model:
            d["preferredModel"] = pref_model
        transcript_repo.trans_save(sid, d)
    return new_acp_sid, True


def _rebind_acp_after_truncate(sid, cut_at, model=None):
    """在编辑旧提问或回滚倒带对话后，同步截断本地历史并无感重绑官方 ACP 会话。"""
    acp = _active_acp()
    unified = transcript_repo.trans_messages_for_ui(sid)
    if not unified:
        unified = list(transcript_repo.trans_load(sid).get("messages") or [])
    cut = max(0, min(int(cut_at or 0), len(unified)))
    kept = [dict(m) for m in unified[:cut]]
    d_old = transcript_repo.trans_load(sid)
    pref_model = model or d_old.get("preferredModel") or None
    sess_cwd = _session_cwd(sid)

    new_acp_sid = ""
    if acp is not None and getattr(acp, "ready", False):
        try:
            new_acp_sid = (
                acp.new_session(cwd=sess_cwd, model=pref_model)
                if (sess_cwd and sess_cwd != WORKDIR)
                else acp.new_session(model=pref_model)
            ) or ""
        except Exception:
            new_acp_sid = ""

    with transcript_repo._TRANS_LOCK:
        d = transcript_repo.trans_load(sid)
        rewound_set = set(str(x) for x in (d.get("acpRewoundNativeSids") or []) if x)
        for cand in ([sid, d.get("acpSessionId")] + list(d.get("acpSessionHistory") or [])):
            if cand:
                rewound_set.add(str(cand))
        rewound_set.discard(new_acp_sid)
        d["messages"] = kept
        d["acpRewoundNativeSids"] = sorted(rewound_set)
        d["acpSessionHistory"] = []
        if new_acp_sid:
            d["acpSessionId"] = new_acp_sid
            d.pop("acpNeedsRebind", None)
        else:
            d["acpSessionId"] = ""
            d["acpNeedsRebind"] = True
        d["relaySyncedIdx"] = 0
        d["acpNeedsHistorySync"] = bool(kept)
        d.pop("acpCompactedContext", None)
        d.pop("acpRecoveredStepIdx", None)
        d["acpAutoCompactArmed"] = False
        if pref_model:
            d["preferredModel"] = pref_model
        transcript_repo.trans_save(sid, d)

    with transcript_repo._UI_TRANS_CACHE_LOCK:
        transcript_repo._UI_TRANS_CACHE.pop(sid, None)
    try:
        compress_mod.reset(sid)
    except Exception:
        pass
    # 同步 providers_mod 的纯文本历史，确保切中转站后上下文也完全一致
    try:
        providers_mod.save_msgs(
            sid,
            [
                {"role": m.get("role"), "text": m.get("text") or ""}
                for m in kept
                if m.get("role") in ("user", "assistant")
            ],
        )
    except Exception:
        pass
    return {
        "ok": True,
        "acpRebound": bool(new_acp_sid),
        "acpPendingRebind": not bool(new_acp_sid),
        "newAcpSid": new_acp_sid,
        "keptMessages": len(kept),
        "kept": kept,
    }


def _should_drop_orphan_user_before(prev_user_text, next_user_text):
    """仅当后续并非纯“重试/继续”短指令，或前条本身也是短重试/完全重复时，清理失败气泡前那条孤立 user。"""
    prev = (prev_user_text or "").strip()
    nxt = (next_user_text or "").strip()
    if not nxt:
        return True
    if _SHORT_RETRY_USER_RE.match(nxt):
        return bool(_SHORT_RETRY_USER_RE.match(prev)) or prev == nxt
    return True


def _extract_clean_raw_history(unified, *, rescue_err_draft=False, new_user_text=""):
    """从 UI 统一消息流提取干净的交替对话历史，过滤纯空报错及其产生的孤立重复 user 轮次。"""
    raw = []
    orphan_user_idx = None
    for m in (unified or []):
        role = m.get("role")
        if role not in ("user", "assistant"):
            continue
        mt = (m.get("text") or "").strip()
        is_err_bubble = bool(m.get("isError")) or (
            role == "assistant" and "⚠️ 请求未完成：" in mt and mt.lstrip().startswith(("> ⚠️", "⚠️"))
        )
        if role == "assistant":
            if rescue_err_draft:
                clean_mt = _strip_error_banner(mt)
                draft = (m.get("resumeDraft") or "").strip()
                if is_err_bubble:
                    if not draft:
                        draft = _build_partial_resume_draft(clean_mt, m.get("think") or "", m.get("tools") or [])
                    if not draft:
                        if raw and raw[-1].get("role") == "user":
                            orphan_user_idx = len(raw) - 1
                        continue
                    mt = "[上一轮在中途中断，以下为中断前已自动保留的推导与工具进度；请直接在此基础上继续完成并给出最终正文回答，不要从头重复推导]\n\n" + draft
                else:
                    if (not draft) and (not clean_mt) and ((m.get("think") or "").strip() or (m.get("tools") or [])):
                        draft = _build_partial_resume_draft("", m.get("think") or "", m.get("tools") or [])
                    if draft:
                        mt = "[上一轮思考/执行在完成前中断，以下为已完成的进度；请直接在此基础上继续完成并给出最终正文回答，不要从头重复推导]\n\n" + draft
                    elif clean_mt != mt:
                        mt = clean_mt
            elif is_err_bubble:
                if raw and raw[-1].get("role") == "user":
                    orphan_user_idx = len(raw) - 1
                continue
        elif is_err_bubble:
            continue

        if role == "assistant" and m.get("turnTrace"):
            tr_line = tool_eng.format_turn_trace_for_history(m.get("turnTrace") or [])
            if tr_line:
                mt = (mt + "\n" + tr_line).strip()
        if mt:
            if role == "user":
                if orphan_user_idx is not None and _should_drop_orphan_user_before(raw[orphan_user_idx].get("text"), mt):
                    raw.pop(orphan_user_idx)
                orphan_user_idx = None
            else:
                orphan_user_idx = None
            raw.append({"role": role, "text": mt})

    if orphan_user_idx is not None:
        if (not rescue_err_draft) or _should_drop_orphan_user_before(raw[orphan_user_idx].get("text"), new_user_text):
            raw.pop(orphan_user_idx)
    return raw


def _clean_history_for_compact(sid):
    """提取用于高保真压缩的干净历史消息（过滤失败报错气泡，附带工具执行记录）。"""
    unified = transcript_repo.trans_messages_for_ui(sid)
    raw = _extract_clean_raw_history(unified, rescue_err_draft=False)
    if not raw:
        raw = providers_mod.get_msgs(sid)
    return raw


def _build_compacted_sync_prefix(summary, recent_msgs, archive="", source_archive=""):
    """交接必须完整装入；绝不以截断摘要/近期消息来换取成功。"""
    summary = compress_mod._require_summary(summary)
    parts = [_RELAY_SYNC_HEAD,
             "本会话准备交接：以下含早期高保真摘要及近期完整原文。摘要不是原始证据；遇到分歧须回查归档，不把旧推测当成事实。",
             "【最早期对话高保真摘要】\n" + summary]
    if archive:
        parts.append("早期原文归档：artifact_id=" + archive)
    if source_archive:
        parts.append("原生工具执行证据与交接前历史完整归档：artifact_id=" + source_archive
                     + "（read_artifact 按需读取；引用结果前核对来源与版本）")
    parts.append("【近期保留的完整原文对话】")
    for m in recent_msgs:
        role = "用户" if m.get("role") == "user" else "助手"
        parts.append("- %s：%s" % (role, m.get("text") or ""))
    prefix = "\n".join(parts) + _RELAY_SYNC_MARKER
    if len(prefix.encode("utf-8")) > _MAX_ACP_SYNC_UTF8_BYTES:
        raise ValueError("完整摘要和近期原文超出官方单次交接上限；未截断、未换底，保留原会话")
    return prefix


def _archive_acp_compaction_source(sid, clean, meta):
    """在改绑前无损归档当前原生轨迹（含工具结果），不向其他供应商外发。"""
    native_sid = meta.get("acpSessionId") or sid
    fp = transcript_repo._agy_transcript_path(native_sid)
    if not fp:
        raise ValueError("未找到完整原生执行轨迹，暂缓换底以免丢失工具证据")
    with open(fp, encoding="utf-8") as f:
        native = f.read()
    import agent_tools
    # 文件与可见消息均完整保留，不截日志；归档失败则保持原会话。
    archive, _ = agent_tools.save_artifact(json.dumps(
        {"nativeSession": native_sid, "visibleHistory": clean, "nativeTranscript": native},
        ensure_ascii=False), prefix="context_native_")
    if not archive:
        raise ValueError("原生证据归档失败，保持原会话")
    art_path = os.path.join(agent_tools.STATE_DIR, "tool_artifacts", archive + ".txt")
    os.chmod(art_path, 0o600)
    return archive


def _rebind_acp_with_compacted(sid, summary, archive, covered, kept_count, model=None, compacted_at=None, active_req_id=None):
    """完整性预检、证据归档成功后才换底；失败时不触碰旧原生会话绑定。"""
    acp = _active_acp()
    if any(x.get("sid") == sid and x.get("id") != active_req_id for x in rtctl.list_running()):
        raise ValueError("该会话仍有活跃任务，暂缓换底以保护进度")
    d_old = transcript_repo.trans_load(sid)
    clean = _clean_history_for_compact(sid)
    covered = int(covered or 0)
    if not 0 <= covered <= len(clean):
        raise ValueError("摘要覆盖范围与当前历史不一致，保持原会话")
    rec = compress_mod.get_valid_record(sid, clean)
    if not rec or int(rec.get("covered") or 0) != covered or rec.get("summary") != summary:
        raise ValueError("摘要版本已变化，保持原会话")
    _build_compacted_sync_prefix(summary, clean[covered:], archive, "context_native_" + "0" * 12)
    history_fingerprint = compress_mod._fingerprint(clean)
    source_archive = _archive_acp_compaction_source(sid, clean, d_old)
    pref_model = model or d_old.get("preferredModel") or None
    sess_cwd = _session_cwd(sid)
    new_acp_sid = (
        acp.new_session(cwd=sess_cwd, model=pref_model)
        if (sess_cwd and sess_cwd != WORKDIR)
        else acp.new_session(model=pref_model)
    )
    if not new_acp_sid:
        raise ValueError("新官方会话创建失败，保持原会话")
    with transcript_repo._TRANS_LOCK:
        d = transcript_repo.trans_load(sid)
        if compress_mod._fingerprint(_clean_history_for_compact(sid)) != history_fingerprint:
            try:
                acp.close_session(new_acp_sid)
            except Exception:
                pass
            raise ValueError("交接期间历史已变化，保留原会话并暂缓换底")
        hist = list(d.get("acpSessionHistory") or [])
        old_acp = d.get("acpSessionId")
        if old_acp and old_acp != sid and old_acp not in hist:
            hist.append(old_acp)
        if new_acp_sid and new_acp_sid != sid and new_acp_sid not in hist:
            hist.append(new_acp_sid)
        if hist:
            d["acpSessionHistory"] = hist
        d["acpSessionId"] = new_acp_sid
        d.pop("acpNeedsRebind", None)
        d["acpCompactedContext"] = {
            "summary": summary,
            "archive": archive or "",
            "covered": int(covered or 0),
            "keptCount": int(kept_count or 0),
            "at": float(compacted_at or time.time()),
            "sourceArchive": source_archive,
            "historyCount": len(clean),
            "historyFingerprint": history_fingerprint,
        }
        d.pop("acpCompactDeferred", None)
        d["acpAutoCompactArmed"] = False
        d["acpLastCompactedAt"] = float(compacted_at or time.time())
        d["relaySyncedIdx"] = len(d.get("messages") or [])
        if pref_model:
            d["preferredModel"] = pref_model
        transcript_repo.trans_save(sid, d)
    return new_acp_sid


def _trim_utf8_bytes(s, max_bytes):
    raw = (s or "").encode("utf-8")
    if len(raw) <= max_bytes:
        return s or ""
    return raw[:max_bytes].decode("utf-8", errors="ignore")


def _build_relay_sync_prefix(sid, max_chars=12000, include_all=False):
    """提取尚未同步给官方 ACP 的同会话对话，拼成简洁上下文前缀。"""
    d = transcript_repo.trans_load(sid)
    msgs = d.get("messages") or []
    comp = d.get("acpCompactedContext")
    if isinstance(comp, dict) and (comp.get("summary") or "").strip():
        covered = int(comp.get("covered") or 0)
        clean_all = _clean_history_for_compact(sid)
        if not 0 <= covered <= len(clean_all):
            raise ValueError("交接覆盖范围无效，未发送不完整历史")
        count = int(comp.get("historyCount") or len(clean_all))
        if comp.get("historyFingerprint") and compress_mod._fingerprint(clean_all[:count]) != comp["historyFingerprint"]:
            raise ValueError("交接历史已变化，未发送过期摘要")
        prefix = _build_compacted_sync_prefix(
            comp["summary"], clean_all[covered:], comp.get("archive") or "", comp.get("sourceArchive") or "")
        return prefix, len(msgs)
    if not msgs:
        return "", 0
    full_sync = bool(include_all or d.get("acpNeedsHistorySync"))
    if full_sync:
        start_idx = max(0, int(d.get("relaySyncedIdx") or 0))
        pending = [
            m for m in msgs[start_idx:]
            if not m.get("isError") and (m.get("text") or "").strip()
            and not (m.get("role") == "assistant" and (m.get("text") or "").lstrip().startswith(("> ⚠️ 请求未完成：", "⚠️ 请求未完成：")))
        ]
    else:
        if "relaySyncedIdx" in d:
            start_idx = max(0, int(d.get("relaySyncedIdx") or 0))
        else:
            last_non_relay = -1
            for i, m in enumerate(msgs):
                if not m.get("relay"):
                    last_non_relay = i
            start_idx = last_non_relay + 1
        pending = [
            m for m in msgs[start_idx:]
            if m.get("relay") and not m.get("isError") and (m.get("text") or "").strip()
        ]
    if not pending:
        return "", 0
    lines = []
    used = 0
    for m in reversed(pending):
        if m.get("role") == "user":
            role = "用户"
        elif m.get("relay"):
            role = "中转模型(%s)" % (m.get("model") or "relay")
        else:
            role = "助手(%s)" % (m.get("model") or "Antigravity")
        txt = (m.get("text") or "").strip()
        if len(txt) > 1500:
            txt = txt[:1500] + "…(已截断)"
        item = "- %s：%s" % (role, txt)
        if lines and used + len(item) > max_chars:
            break
        lines.append(item)
        used += len(item) + 1
    lines.reverse()
    intro = (
        "以下对话是该会话此前已有的历史记录（跨设备/跨模型无缝衔接），仅供你了解上下文，无需复述，请直接回应最后的用户新消息：\n"
        if full_sync
        else "以下对话是用户刚才在本会话中切换到中转站模型产生的，仅供你衔接上下文，无需复述，请直接回应最后的用户新消息：\n"
    )
    prefix = (
        _RELAY_SYNC_HEAD + "\n"
        + intro
        + "\n".join(lines)
        + _RELAY_SYNC_MARKER
    )
    return prefix, len(msgs)


def _mark_relay_synced(sid, synced_idx):
    with transcript_repo._TRANS_LOCK:
        d = transcript_repo.trans_load(sid)
        changed = False
        if synced_idx and int(d.get("relaySyncedIdx") or 0) < synced_idx:
            d["relaySyncedIdx"] = synced_idx
            changed = True
        if d.pop("acpNeedsHistorySync", None):
            changed = True
        if d.pop("acpCompactedContext", None):
            changed = True
        if changed:
            transcript_repo.trans_save(sid, d)


def _extract_readable_step_text(payload):
    """从原生 SQLite steps.step_payload 二进制块中无损提取可读推理文本（过滤 protobuf 元数据噪音）。"""
    if not payload:
        return ""
    if isinstance(payload, bytes):
        raw = payload.decode("utf-8", errors="ignore")
    else:
        raw = str(payload)
    runs = re.findall(r"[\x20-\x7e\u4e00-\u9fff\u3000-\u303f\uff00-\uffef\n\t]{24,}", raw)
    cleaned = []
    for r in runs:
        lines = []
        for ln in r.splitlines():
            s = ln.strip()
            if not s or _RECOVERY_NOISE_RE.match(s):
                continue
            if len(s) < 16 and not re.search(r"[\u4e00-\u9fff=0-9]", s):
                continue
            lines.append(s)
        if lines:
            cleaned.append("\n".join(lines))
    return "\n\n".join(cleaned).strip()


def _build_interrupted_recovery_prefix(sid, acp_sid=None, conv_dir=None, brain_dir=None, max_chars=7200):
    """检测官方会话上一轮是否因 262K 输出上限或重启/取消被中断；若是，自动提取遗言交接单。

    返回 (prefix_text, interrupted_step_idx)；无需恢复时返回 ("", 0)。
    """
    target = re.sub(r"[^A-Za-z0-9_.-]", "", str(acp_sid or sid or ""))
    if not target:
        return "", 0
    cdir = conv_dir or AGY_CONV_DIR
    bdir = brain_dir or AGY_BRAIN_DIR
    db_path = os.path.join(cdir, target + ".db")
    try:
        td = transcript_repo.trans_load(sid)
        last_recovered = int(td.get("acpRecoveredStepIdx") or -1)
        last_recovered_ckpt = int(td.get("acpRecoveredCkptTs") or 0)
    except Exception:
        td = {}
        last_recovered = -1
        last_recovered_ckpt = 0

    acp = _active_acp()
    row = None
    if os.path.isfile(db_path):
        try:
            conn = sqlite3.connect("file:%s?mode=ro" % db_path, uri=True, timeout=1.5)
            try:
                rows = conn.execute(
                    "SELECT idx, step_type, status, step_payload, error_details "
                    "FROM steps ORDER BY idx DESC LIMIT 20"
                ).fetchall()
            finally:
                conn.close()
            acp_busy = bool(
                acp is not None
                and (acp.is_prompt_active(sid) or acp.is_prompt_active(target))
            )
            for r in rows:
                idx, stype, status, payload, err = r
                if stype == 15:
                    # status 6=cancelled, 7=error/262K; status 2=in_progress 被 SIGKILL 遗留（仅会话非活跃时抢救）
                    is_interrupted = (status in (6, 7)) or (status == 2 and not acp_busy)
                    if is_interrupted and int(idx) > last_recovered:
                        row = r
                    break
        except Exception:
            row = None

    if row:
        step_idx, _stype, status, payload, err = row
        body = _extract_readable_step_text(payload)
        scratch_files = []
        sdir = os.path.join(bdir, target, "scratch")
        if os.path.isdir(sdir):
            try:
                for nm in sorted(os.listdir(sdir)):
                    fp = os.path.join(sdir, nm)
                    if os.path.isfile(fp):
                        scratch_files.append((fp, os.path.getsize(fp)))
            except Exception:
                pass
        if len(body) < 60 and not scratch_files:
            row = None
    else:
        body = ""
        scratch_files = []

    if not row:
        # 兜底：若原生 DB 未及时刷盘（如 DSHA SIGKILL），使用本机实时检查点抢救的思考/工具草稿
        msgs_local = td.get("messages") or []
        for m in reversed(msgs_local):
            if m.get("role") != "assistant":
                continue
            if m.get("crashSalvaged") and (m.get("resumeDraft") or "").strip():
                mts = int(m.get("ts") or 0)
                if mts > last_recovered_ckpt:
                    draft = (m.get("resumeDraft") or "").strip()
                    parts = [
                        _RECOVERY_HEAD,
                        "原因：上一轮因服务/DSHA 重启意外中断，以下为中断前已实时落盘抢救的思考与工具进度；请直接承接继续推进，严禁从零重新思考（严禁输出或复述本交接段）：",
                        "\n【上轮中断前抢救进度】\n" + draft,
                    ]
                    prefix = "\n".join(parts)
                    if len(prefix) > max_chars:
                        prefix = prefix[:max_chars].rstrip() + "\n…(交接摘要已按上限精简)"
                    return prefix + _RECOVERY_MARKER, -max(1, mts)
            break
        return "", 0

    step_idx, _stype, status, payload, err = row
    err_txt = ""
    if err:
        err_parts = re.findall(
            r"[\x20-\x7e\u4e00-\u9fff]{5,}",
            err.decode("utf-8", errors="ignore") if isinstance(err, bytes) else str(err),
        )
        err_txt = " ".join(err_parts).strip()
    if "output token limit" in err_txt.lower() or status == 7:
        reason = "上一轮触发单轮输出上限（262K）或服务端错误被丢弃"
        if err_txt:
            reason += "（%s）" % err_txt[:120]
    elif status == 2:
        reason = "上一轮因服务/DSHA 重启被强制中断（status=2）"
    else:
        reason = "上一轮因服务重启/中止被中断（status=%s）" % status

    parts = [
        _RECOVERY_HEAD,
        "原因：%s（step #%d）。Google 服务端不会自动保留被丢弃轮次的内部思考，以下为本机数据库自动抢救的上轮推演进度；请直接承接继续推进，严禁从零重算（严禁输出或复述本交接段）："
        % (reason, int(step_idx)),
    ]

    if scratch_files:
        flines = ["\n【本会话 scratch/ 目录已落盘草稿（请优先 read_file 复用，勿重算）】"]
        for fp, sz in scratch_files[:20]:
            flines.append("- %s（%d 字节）" % (fp, sz))
        parts.append("\n".join(flines))

    if body:
        if len(body) <= 4600:
            parts.append("\n【上轮被中断前的推演摘要】\n" + body)
        else:
            head = body[:1100].rstrip()
            tail = body[-2800:].lstrip()
            mid = body[1100:-2800]
            milestones = []
            m_used = 0
            for ln in mid.splitlines():
                s = ln.strip()
                if len(s) >= 12 and _RECOVERY_MILESTONE_RE.search(s):
                    if len(s) > 220:
                        s = s[:220] + "…"
                    if m_used + len(s) + 1 > 1600:
                        break
                    milestones.append("- " + s)
                    m_used += len(s) + 3
            parts.append("\n【上轮开篇方案与框架】\n" + head)
            if milestones:
                parts.append("\n【上轮中段关键里程碑/小计】\n" + "\n".join(milestones))
            parts.append("\n【上轮中断前最后位置】\n" + tail)

    prefix = "\n".join(parts)
    if len(prefix) > max_chars:
        prefix = prefix[:max_chars].rstrip() + "\n…(交接摘要已按上限精简)"
    return prefix + _RECOVERY_MARKER, int(step_idx)


def _mark_interrupted_recovered(sid, step_idx):
    if not sid or not step_idx:
        return
    with transcript_repo._TRANS_LOCK:
        d = transcript_repo.trans_load(sid)
        idx_i = int(step_idx)
        if idx_i < 0:
            ckpt_ts = -idx_i
            if int(d.get("acpRecoveredCkptTs") or 0) < ckpt_ts:
                d["acpRecoveredCkptTs"] = ckpt_ts
                transcript_repo.trans_save(sid, d)
        elif int(d.get("acpRecoveredStepIdx") or -1) < idx_i:
            d["acpRecoveredStepIdx"] = idx_i
            transcript_repo.trans_save(sid, d)


def _strip_relay_sync_prefix(utext):
    s = (utext or "").strip()
    if s.startswith("<USER_REQUEST>"):
        s = s[len("<USER_REQUEST>"):].strip()
        if s.endswith("</USER_REQUEST>"):
            s = s[:-len("</USER_REQUEST>")].strip()
    for _ in range(4):
        changed = False
        if s.startswith(_RELAY_SYNC_HEAD):
            if _RELAY_SYNC_MARKER in s:
                s = s.split(_RELAY_SYNC_MARKER, 1)[1].strip()
                changed = True
            else:
                # 单条 USER_INPUT 被 agy 截尾导致末尾分隔符丢失时，隐藏内部同步前缀
                return ""
        if s.startswith(_RECOVERY_HEAD):
            if _RECOVERY_MARKER in s:
                s = s.split(_RECOVERY_MARKER, 1)[1].strip()
                changed = True
            else:
                return ""
        if s.startswith(_MODE_TAG_HEAD) and _MODE_TAG_MARKER in s:
            s = s.split(_MODE_TAG_MARKER, 1)[1].strip()
            changed = True
        if not changed:
            break
    return s


class CheckpointManager:
    """通用文件改动 Diff 与一键回滚管理器（支持 Git 与非 Git 目录，带后续修改冲突保护）。"""

    def __init__(self, roots=None, store_dir=None):
        if roots:
            self.roots = list(roots)
        else:
            default_wd = globals().get("WORKDIR") or os.environ.get("AGY_WORKDIR") or "/srv/antigravity-workspace"
            self.roots = [
                HERE,
                default_wd,
                "/root/.gemini/config/plugins/personal-profile",
                "/root/.gemini/config/plugins/relay-agents",
            ]
        self.store_dir = store_dir if store_dir is not None else CKPT_DIR
        self._cache = {}  # path -> (mtime_ns, size, text)
        self._lock = threading.Lock()

    def _allowed_roots(self, extra_roots=None):
        roots = []
        for r in list(self.roots) + list(extra_roots or []):
            if r and os.path.isdir(r):
                rp = os.path.realpath(r)
                if rp not in roots:
                    roots.append(rp)
        wt_base = getattr(git_ops_mod, "WORKTREE_BASE", "")
        if wt_base and os.path.isdir(wt_base):
            wbp = os.path.realpath(wt_base)
            if wbp not in roots:
                roots.append(wbp)
        return roots

    def _scan_files(self, extra_roots=None):
        out = {}
        scan_roots = []
        for root in list(self.roots) + list(extra_roots or []):
            if not root or not os.path.isdir(root):
                continue
            rp = os.path.realpath(root)
            if rp not in scan_roots:
                scan_roots.append(rp)
        for rbase in scan_roots:
            for dp, dns, fns in os.walk(rbase):
                dns[:] = [
                    d for d in dns
                    if d not in _CKPT_SKIP_DIRS
                    and not d.startswith((".", "repair-"))
                ]
                for fn in fns:
                    if ".bak" in fn or fn.endswith((".log", ".keep", ".tmp")):
                        continue
                    ext = os.path.splitext(fn)[1].lower()
                    if ext not in _CKPT_EXTS:
                        continue
                    fp = os.path.join(dp, fn)
                    try:
                        st = os.stat(fp)
                        if st.st_size > 512 * 1024:
                            continue
                        key = (st.st_mtime_ns, st.st_size)
                        with self._lock:
                            cached = self._cache.get(fp)
                        if cached and cached[0] == key[0] and cached[1] == key[1]:
                            txt = cached[2]
                        else:
                            with open(fp, encoding="utf-8", errors="replace") as f:
                                txt = f.read()
                            with self._lock:
                                self._cache[fp] = (key[0], key[1], txt)
                        rel = os.path.relpath(fp, rbase)
                        if rbase != os.path.realpath(HERE):
                            rel = os.path.basename(rbase) + "/" + rel
                        out[fp] = (key[0], key[1], txt, rel)
                    except Exception:
                        continue
        return out

    def begin(self, sid, extra_root=None):
        extras = [extra_root] if (extra_root and os.path.isdir(extra_root)) else []
        try:
            return {"sid": sid, "ts": int(time.time()), "extras": extras, "files": self._scan_files(extras)}
        except Exception:
            return {"sid": sid, "ts": int(time.time()), "extras": extras, "files": {}}

    def finish(self, snap, sid):
        if not snap:
            return None
        extras = snap.get("extras") or []
        before = snap.get("files") or {}
        after = self._scan_files(extras)
        all_paths = sorted(set(before.keys()) | set(after.keys()))
        changed = []
        restore_map = []
        for fp in all_paths:
            b = before.get(fp)
            a = after.get(fp)
            if b and a:
                if b[0] == a[0] and b[1] == a[1]:
                    continue
                if b[2] == a[2]:
                    continue
                b_txt, a_txt, rel, status = b[2], a[2], a[3], "modified"
            elif a and not b:
                b_txt, a_txt, rel, status = "", a[2], a[3], "created"
            else:
                b_txt, a_txt, rel, status = b[2], "", b[3], "deleted"
            diff_lines = list(difflib.unified_diff(
                b_txt.splitlines(), a_txt.splitlines(),
                fromfile="a/" + rel, tofile="b/" + rel, lineterm="", n=3
            ))
            added = sum(1 for ln in diff_lines if ln.startswith("+") and not ln.startswith("+++"))
            deleted = sum(1 for ln in diff_lines if ln.startswith("-") and not ln.startswith("---"))
            diff_txt = "\n".join(diff_lines)
            if len(diff_txt) > 24000:
                diff_txt = diff_txt[:24000] + "\n…(Diff 过长已截断)"
            changed.append({
                "path": fp, "rel": rel, "status": status,
                "added": added, "deleted": deleted, "diff": diff_txt,
            })
            after_sha = hashlib.sha256(a_txt.encode("utf-8")).hexdigest() if status != "deleted" else None
            restore_map.append({
                "path": fp, "rel": rel, "status": status,
                "before": b_txt if b else None,
                "after_sha256": after_sha,
            })
        if not changed:
            return None
        cid = "ck_" + time.strftime("%H%M%S") + "_" + uuid.uuid4().hex[:6]
        payload = {"id": cid, "sid": sid, "ts": int(time.time()), "extras": extras, "restore": restore_map}
        try:
            os.makedirs(self.store_dir, exist_ok=True)
            with open(os.path.join(self.store_dir, cid + ".json"), "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False)
            files = sorted(glob.glob(os.path.join(self.store_dir, "ck_*.json")),
                           key=os.path.getmtime, reverse=True)
            for old in files[25:]:
                try:
                    os.remove(old)
                except Exception:
                    pass
        except Exception:
            pass
        return {"id": cid, "files": changed}

    def rollback(self, cid, force=False):
        safe = "".join(c for c in (cid or "") if c.isalnum() or c in "_-")[:64]
        fp = os.path.join(self.store_dir, safe + ".json")
        if not safe or not os.path.isfile(fp):
            raise ValueError("快照不存在或已过期")
        with self._lock:
            with open(fp, encoding="utf-8") as f:
                data = json.load(f)
            restored = []
            conflicts = []
            allowed_roots = self._allowed_roots(data.get("extras"))
            bkp_dir = os.path.join(self.store_dir, "rollback_backups")
            for item in (data.get("restore") or []):
                target = os.path.realpath(item.get("path") or "")
                if not any(target.startswith(r + os.sep) for r in allowed_roots):
                    continue
                st = item.get("status")
                rel = item.get("rel") or os.path.basename(target)
                exp_sha = item.get("after_sha256")
                cur_exists = os.path.isfile(target)
                cur_sha = None
                cur_txt = None
                if cur_exists:
                    try:
                        with open(target, encoding="utf-8", errors="replace") as cf:
                            cur_txt = cf.read()
                        cur_sha = hashlib.sha256(cur_txt.encode("utf-8")).hexdigest()
                    except Exception:
                        cur_sha = "unreadable"

                if not force:
                    if st == "created":
                        if cur_exists and exp_sha and cur_sha != exp_sha:
                            conflicts.append(rel)
                            continue
                    elif st == "modified":
                        if exp_sha and ((not cur_exists) or cur_sha != exp_sha):
                            conflicts.append(rel)
                            continue
                    elif st == "deleted":
                        if cur_exists:
                            conflicts.append(rel)
                            continue

                if cur_exists and cur_txt is not None:
                    try:
                        os.makedirs(bkp_dir, exist_ok=True)
                        bfp = os.path.join(bkp_dir, "%s_%d_%s" % (safe, int(time.time()), os.path.basename(target)))
                        with open(bfp, "w", encoding="utf-8") as bfh:
                            bfh.write(cur_txt)
                        old_bkps = sorted(glob.glob(os.path.join(bkp_dir, "*")), key=os.path.getmtime, reverse=True)
                        for ob in old_bkps[50:]:
                            try:
                                os.remove(ob)
                            except Exception:
                                pass
                    except Exception:
                        pass

                if st == "created":
                    if cur_exists:
                        os.remove(target)
                        restored.append("删除新建 " + rel)
                else:
                    before = item.get("before")
                    if before is not None:
                        os.makedirs(os.path.dirname(target), exist_ok=True)
                        tmp = target + ".ckpt.tmp"
                        with open(tmp, "w", encoding="utf-8") as fh:
                            fh.write(before)
                        os.replace(tmp, target)
                        restored.append("还原 " + rel)
            return {
                "ok": True,
                "id": safe,
                "sid": data.get("sid") or "",
                "ts": int(data.get("ts") or 0),
                "restored": restored,
                "conflicts": conflicts,
            }

    def revert_hunk(self, cid, rel_or_path, hunk_patch):
        """触屏级单 Hunk 精确撤回：加锁 + 持久化已撤回防重复 + 落盘前硬语法门禁保护。"""
        safe = "".join(c for c in (cid or "") if c.isalnum() or c in "_-")[:64]
        fp = os.path.join(self.store_dir, safe + ".json")
        if not safe or not os.path.isfile(fp):
            raise ValueError("快照不存在或已过期")
        with self._lock:
            with open(fp, encoding="utf-8") as f:
                data = json.load(f)
            hunk_id = hashlib.sha1((str(rel_or_path or "") + "\n" + str(hunk_patch or "")).encode("utf-8")).hexdigest()[:12]
            reverted_list = list(data.get("reverted_hunks") or [])
            if hunk_id in reverted_list:
                raise ValueError("该代码块已撤回，请勿重复操作")
            allowed_roots = self._allowed_roots(data.get("extras"))
            target = ""
            for item in (data.get("restore") or []):
                if item.get("rel") == rel_or_path or item.get("path") == rel_or_path:
                    cand = os.path.realpath(item.get("path") or "")
                    if any(cand.startswith(r + os.sep) for r in allowed_roots):
                        target = cand
                        break
            if not target or not os.path.isfile(target):
                raise ValueError("目标文件不在允许的工作区内或已不存在")
            patch_lines = str(hunk_patch or "").splitlines()
            hdr_idx = next((i for i, ln in enumerate(patch_lines) if ln.startswith("@@ ")), -1)
            if hdr_idx < 0:
                raise ValueError("无效的 Hunk 补丁格式")
            m = re.match(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", patch_lines[hdr_idx])
            if not m:
                raise ValueError("无法解析 Hunk 行号")
            new_start = max(1, int(m.group(3)))
            body = []
            for ln in patch_lines[hdr_idx + 1:]:
                if ln.startswith("@@ ") or ln.startswith("diff --git "):
                    break
                if ln.startswith("\\ No newline"):
                    continue
                body.append(ln)
            expected_cur = [ln[1:] for ln in body if ln.startswith(" ") or ln.startswith("+")]
            reverted_old = [ln[1:] for ln in body if ln.startswith(" ") or ln.startswith("-")]
            if not expected_cur and not reverted_old:
                raise ValueError("空 Hunk 无法撤回")
            with open(target, encoding="utf-8") as rf:
                raw_text = rf.read()
            eol = "\r\n" if "\r\n" in raw_text else "\n"
            had_trailing_nl = raw_text.endswith("\n")
            cur_lines = raw_text.splitlines()
            hint = min(max(0, new_start - 1), len(cur_lines))
            n_exp = len(expected_cur)
            match_pos = -1
            for delta in range(0, 80):
                for cand_i in (hint - delta, hint + delta):
                    if 0 <= cand_i <= len(cur_lines) - n_exp:
                        if cur_lines[cand_i:cand_i + n_exp] == expected_cur:
                            match_pos = cand_i
                            break
                if match_pos >= 0:
                    break
            if match_pos < 0 and n_exp > 0:
                all_hits = [
                    i for i in range(0, len(cur_lines) - n_exp + 1)
                    if cur_lines[i:i + n_exp] == expected_cur
                ]
                if len(all_hits) == 1:
                    match_pos = all_hits[0]
            if match_pos < 0:
                raise ValueError("该代码块已发生二次变更或已被撤回，无法安全逆向应用")
            updated = cur_lines[:match_pos] + reverted_old + cur_lines[match_pos + n_exp:]
            out_text = eol.join(updated) + (eol if (had_trailing_nl and updated) else "")
            try:
                from v2.engine.micro_gates import run_post_patch_gate
                gres = run_post_patch_gate(target, raw_text, out_text, repo_root=None)
                if gres.get("hard_error") or not gres.get("ok", True):
                    raise ValueError("撤回后会导致语法错误，已阻止落盘：" + str(gres.get("error") or "")[:180])
            except ValueError:
                raise
            except Exception:
                pass
            tmp = target + ".hunk.tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(out_text)
            os.replace(tmp, target)
            reverted_list.append(hunk_id)
            data["reverted_hunks"] = reverted_list
            ck_tmp = fp + ".tmp"
            with open(ck_tmp, "w", encoding="utf-8") as cf:
                json.dump(data, cf, ensure_ascii=False)
            os.replace(ck_tmp, fp)
            return {"ok": True, "id": safe, "file": rel_or_path, "hunkId": hunk_id, "revertedHunks": reverted_list}

    def get_reverted_hunks(self, cid):
        safe = "".join(c for c in (cid or "") if c.isalnum() or c in "_-")[:64]
        fp = os.path.join(self.store_dir, safe + ".json")
        if not safe or not os.path.isfile(fp):
            return []
        try:
            with open(fp, encoding="utf-8") as f:
                data = json.load(f)
            return list(data.get("reverted_hunks") or [])
        except Exception:
            return []
