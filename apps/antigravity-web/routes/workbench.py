"""Workbench, file tree, artifacts, tool outputs, subagents, Git, MCP/plugins, jobs, tasks & peer sync routes (Phase 3b).

Strictly zero import-time side effects. Never imports ``server``.
"""
import base64
import json
import os
import re
import time
import uuid
from urllib.parse import parse_qs, quote as _urlquote, urlparse

from routes import UNHANDLED
from services import council_service


def handle_get(h, ctx, p):
    """Handle authenticated GET routes owned by workbench. Returns True if matched."""
    if p in ("/api/artifact/file", "/api/artifact/download"):
        q = parse_qs(urlparse(h.path).query)
        raw_p = (q.get("path") or [""])[0].strip()
        if not raw_p or "\x00" in raw_p:
            return h._json(400, {"error": "缺少文件路径"})
        fp = os.path.realpath(os.path.expanduser(raw_p))
        if ctx._is_broker_enforced() and not (ctx._is_under_dir(fp, ctx.WORKDIR) or ctx._is_under_dir(fp, ctx.UPLOAD_DIR)):
            return h._json(403, {"error": "生产沙箱模式禁止读取工作区外文件"})
        sens, why = ctx.tool_eng._path_is_sensitive(fp, ctx.agent_tools.WORKDIR)
        if sens:
            return h._json(403, {"error": "禁止读取敏感路径：" + why})
        if not os.path.isfile(fp):
            return h._json(404, {"error": "文件不存在：" + raw_p})
        sz = os.path.getsize(fp)
        if p == "/api/artifact/file":
            if sz > 5 * 1024 * 1024:
                return h._json(413, {"error": "文件过大（超过 5MB），请直接下载查看"})
            ext = os.path.splitext(fp)[1].lower()
            if ext not in (".html", ".htm", ".svg"):
                return h._json(400, {"error": "仅支持预览 .html / .htm / .svg 文件"})
            with open(fp, "r", encoding="utf-8", errors="replace") as fh:
                content = fh.read()
            return h._json(200, {
                "ok": True,
                "name": os.path.basename(fp),
                "lang": "svg" if ext == ".svg" else "html",
                "content": content,
                "size": sz,
            })
        if sz > 500 * 1024 * 1024:
            return h._json(413, {"error": "文件过大（直接下载上限 500MB）"})
        raw_bn = re.sub(r'[\r\n\x00]', "_", os.path.basename(fp)) or "file.bin"
        ascii_bn = re.sub(r'[^\x20-\x7e]', "_", raw_bn).replace('"', "_").replace("\\", "_")
        if not ascii_bn.strip("._ "):
            ext_ascii = os.path.splitext(raw_bn)[1].encode("ascii", "ignore").decode("ascii")
            ascii_bn = "download" + (ext_ascii or ".bin")
        cd_hdr = "attachment; filename=\"%s\"; filename*=UTF-8''%s" % (ascii_bn, _urlquote(raw_bn, safe=""))
        rng_hdr = (h.headers.get("range") or "").strip()
        start_b, end_b, status_code = 0, sz - 1, 200
        if rng_hdr.startswith("bytes=") and sz > 0:
            m_rng = re.match(r"^bytes=(\d*)-(\d*)$", rng_hdr)
            if m_rng:
                s_str, e_str = m_rng.group(1), m_rng.group(2)
                if s_str or e_str:
                    if s_str:
                        start_b = int(s_str)
                        end_b = int(e_str) if e_str else (sz - 1)
                    else:
                        suffix = int(e_str)
                        start_b = max(0, sz - suffix)
                        end_b = sz - 1
                    if start_b >= sz or start_b > end_b:
                        h.send_response(416)
                        h.send_header("Content-Range", "bytes */%d" % sz)
                        h.end_headers()
                        return None
                    end_b = min(end_b, sz - 1)
                    status_code = 206
        send_len = (end_b - start_b + 1) if sz > 0 else 0
        h.send_response(status_code)
        h.send_header("Content-Type", "application/octet-stream")
        h.send_header("Content-Length", str(send_len))
        h.send_header("Accept-Ranges", "bytes")
        if status_code == 206:
            h.send_header("Content-Range", "bytes %d-%d/%d" % (start_b, end_b, sz))
        h.send_header("Cache-Control", "private")
        h.send_header("X-Content-Type-Options", "nosniff")
        h.send_header("Content-Disposition", cd_hdr)
        h.end_headers()
        try:
            with open(fp, "rb") as fh:
                if start_b > 0:
                    fh.seek(start_b)
                rem = send_len
                while rem > 0:
                    chunk = fh.read(min(65536, rem))
                    if not chunk:
                        break
                    h.wfile.write(chunk)
                    rem -= len(chunk)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        return None

    if p == "/api/councils":
        q = parse_qs(urlparse(h.path).query)
        try:
            lim = max(1, min(int((q.get("limit") or ["30"])[0] or 30), 100))
        except (TypeError, ValueError):
            lim = 30
        items = council_service.list_councils(ctx.agent_tools.STATE_DIR, limit=lim)
        return h._json(200, {"ok": True, "councils": items})

    if p == "/api/councils/snapshot":
        q = parse_qs(urlparse(h.path).query)
        cid = (q.get("id") or [""])[0].strip()
        try:
            snap = council_service.get_council_snapshot(ctx.agent_tools.STATE_DIR, cid)
        except ValueError as e:
            return h._json(400, {"error": str(e)})
        if not snap:
            return h._json(404, {"error": "议会记录不存在"})
        return h._json(200, {"ok": True, "council": snap})

    if p == "/api/councils/stream":
        q = parse_qs(urlparse(h.path).query)
        cid = (q.get("id") or [""])[0].strip()
        try:
            since = max(0, int((q.get("since") or ["0"])[0] or 0))
            snap0 = council_service.get_council_snapshot(ctx.agent_tools.STATE_DIR, cid)
        except ValueError as e:
            return h._json(400, {"error": str(e)})
        if not snap0:
            return h._json(404, {"error": "议会记录不存在"})
        h.send_response(200)
        h.send_header("Content-Type", "text/event-stream; charset=utf-8")
        h.send_header("Cache-Control", "no-cache, no-transform")
        h.send_header("X-Accel-Buffering", "no")
        h.send_header("Connection", "keep-alive")
        h.end_headers()
        last_seq = since
        last_hb = time.monotonic()
        idle_since = time.monotonic()
        try:
            while True:
                evs = council_service.read_events(ctx.agent_tools.STATE_DIR, cid, since_seq=last_seq)
                saw_done = False
                for ev in evs:
                    last_seq = max(last_seq, int(ev.get("seq") or 0))
                    payload = f"id: {last_seq}\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"
                    h.wfile.write(payload.encode("utf-8"))
                    if ev.get("type") == "COUNCIL_DONE":
                        saw_done = True
                if evs:
                    h.wfile.flush()
                    idle_since = time.monotonic()
                if saw_done and not council_service.is_council_running(cid):
                    break
                cur_snap = council_service.get_council_snapshot(ctx.agent_tools.STATE_DIR, cid)
                if cur_snap and cur_snap.get("status") in ("done", "error", "stopped", "interrupted") and not council_service.is_council_running(cid):
                    if last_seq >= int(cur_snap.get("lastSeq") or 0):
                        break
                now = time.monotonic()
                if now - last_hb >= 12.0:
                    h.wfile.write(b": hb\n\n")
                    h.wfile.flush()
                    last_hb = now
                if now - idle_since > 360.0 and not council_service.is_council_running(cid):
                    break
                time.sleep(0.22)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        return None

    if p == "/api/tool-output":
        q = parse_qs(urlparse(h.path).query)
        aid = (q.get("id") or [""])[0].strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{4,48}", aid):
            return h._json(400, {"error": "无效工具输出引用 ID"})
        art_root = os.path.realpath(os.path.join(ctx.agent_tools.STATE_DIR, "tool_artifacts"))
        fp = os.path.realpath(os.path.join(art_root, aid + ".txt"))
        if not fp.startswith(art_root + os.sep) or not os.path.isfile(fp):
            return h._json(404, {"error": "工具输出已清理或不存在"})
        try:
            off = max(0, int((q.get("offset") or ["0"])[0] or 0))
            lim = max(1000, min(int((q.get("limit") or ["65536"])[0] or 65536), 262144))
        except (TypeError, ValueError):
            return h._json(400, {"error": "非法 offset/limit 参数"})
        with open(fp, encoding="utf-8", errors="replace") as f:
            txt = f.read()
        chunk = txt[off:off + lim]
        nxt = off + len(chunk)
        return h._json(200, {
            "ok": True,
            "id": aid,
            "content": chunk,
            "offset": off,
            "nextOffset": nxt,
            "total": len(txt),
            "hasMore": nxt < len(txt),
        })

    if p == "/api/tasks":
        return h._json(200, {"tasks": ctx.sched.list_tasks()})

    if p == "/api/jobs":
        q = parse_qs(urlparse(h.path).query)
        jid = (q.get("id") or [""])[0]
        import jobs as J
        if jid:
            j = J.get(jid)
            if not j:
                return h._json(404, {"error": "没有这个任务"})
            txt, total = j.tail(max(1, min(int((q.get("lines") or ["120"])[0]), 2000)))
            return h._json(200, {"id": jid, "status": j.status(), "output": txt, "lines": total})
        return h._json(200, {"jobs": J.list_jobs()})

    if p == "/api/mcp":
        return h._json(200, {"mcp": ctx.mcp_list()})

    if p == "/api/plugins":
        return h._json(200, {"plugins": ctx.plugin_list()})

    if p == "/api/tree":
        q = parse_qs(urlparse(h.path).query)
        root = (q.get("path") or [ctx.WORKDIR])[0]
        return h._json(200, {"tree": ctx.file_tree(root, 3)})

    if p == "/api/workbench":
        q = parse_qs(urlparse(h.path).query)
        sid = (q.get("session") or [""])[0]
        return h._json(200, {
            "session": sid,
            "subagents": ctx.list_subagent_runs(sid),
            "skills": ctx.list_skills(),
            "artifacts": ctx.list_artifacts(sid),
            "memory": ctx.read_memory_graph(),
            "builtins": [
                {
                    "id": "research", "icon": "🔍", "name": "Research 调研子智体",
                    "desc": "独立只读上下文并行搜代码与文档，不污染主对话",
                    "prompt": "请派发 research 子智能体帮我深入调研：",
                },
                {
                    "id": "self", "icon": "🧠", "name": "Self 全能子智体",
                    "desc": "继承全部读写与命令工具，可在独立分支并行执行子任务",
                    "prompt": "请派发 self 子智能体帮我独立完成：",
                },
                {
                    "id": "image-generator", "icon": "🎨", "name": "Image-Generator 生图子智体",
                    "desc": "根据描述直接生成或编辑图片并返回保存路径",
                    "prompt": "请派发 image-generator 子智能体帮我生成图片：",
                },
                {
                    "id": "swarm", "icon": "🐝", "name": "Swarm 多智体协同",
                    "desc": "拉起多个并行协作智能体，通过共享公告板分工并互相审查",
                    "prompt": "请启动 swarm 多智能体协同完成以下项目：",
                },
            ],
        })

    if p == "/api/artifact":
        q = parse_qs(urlparse(h.path).query)
        sid = "".join(c for c in ((q.get("session") or [""])[0]) if c.isalnum() or c in "-_")[:80]
        rel = (q.get("path") or [""])[0]
        base = os.path.realpath(os.path.join(ctx.AGY_BRAIN_DIR, sid))
        target = os.path.realpath(os.path.join(base, rel))
        if not sid or not rel or not target.startswith(base + os.sep) or not os.path.isfile(target):
            return h._json(404, {"error": "产物不存在"})
        ext = os.path.splitext(target)[1].lower()
        if ext in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"):
            ct = {
                ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                ".webp": "image/webp", ".gif": "image/gif", ".svg": "image/svg+xml",
            }[ext]
            with open(target, "rb") as f:
                h._send(200, f.read(), ct)
            return None
        with open(target, encoding="utf-8", errors="replace") as f:
            txt = f.read(200000)
        return h._json(200, {
            "name": os.path.basename(target), "rel": rel,
            "isMd": ext in (".md", ".markdown"), "content": txt,
        })

    if p == "/api/subagents":
        q = parse_qs(urlparse(h.path).query)
        sid = (q.get("session") or [""])[0]
        return h._json(200, {"session": sid, "subagents": ctx.list_subagent_runs(sid)})

    if p == "/api/subagent/log":
        q = parse_qs(urlparse(h.path).query)
        cid = (q.get("id") or [""])[0].strip()
        if not cid:
            return h._json(400, {"error": "缺少子会话 id"})
        if cid.startswith("sub_") and hasattr(ctx.agent_tools, "load_subrun"):
            run = ctx.agent_tools.load_subrun(cid)
            if not run:
                return h._json(404, {"error": "子智能体记录不存在"})
            if run.get("status") == "running" and run.get("startedAt"):
                run = dict(run)
                run["elapsedSec"] = round(max(0.0, time.time() - float(run["startedAt"])), 1)
            msgs = []
            if run.get("prompt"):
                msgs.append({
                    "role": "user",
                    "text": run["prompt"],
                    "plan": run.get("plan") or "",
                    "ts": int(run.get("startedAt") or 0),
                })
            rounds = run.get("rounds") or []
            if rounds:
                for rd in rounds:
                    msgs.append({
                        "role": "assistant",
                        "roundLabel": rd.get("label") or ("第 %s 轮" % rd.get("round", "")),
                        "think": rd.get("think") or "",
                        "text": rd.get("text") or "",
                        "thinkSec": rd.get("thinkSec") or 0,
                        "model": run.get("model") or "",
                    })
            else:
                msgs.append({
                    "role": "assistant",
                    "think": run.get("think") or "",
                    "text": run.get("text") or "",
                    "tools": run.get("tools") or [],
                    "thinkSec": run.get("thinkSec") or 0,
                    "elapsedSec": run.get("elapsedSec") or 0,
                    "model": run.get("model") or "",
                    "error": run.get("error") or "",
                })
            return h._json(200, {
                "id": cid,
                "source": "relay",
                "active": run.get("status") == "running",
                "run": run,
                "messages": msgs,
            })
        msgs = ctx.trans_messages_for_ui(cid)
        live = ctx._live_snapshot(cid)
        with ctx.ACP.active_lock:
            is_act = cid in ctx.ACP.active_prompts
        is_sub_act = ctx.is_agy_subagent_active(cid)
        return h._json(200, {
            "id": cid,
            "source": "agy",
            "active": bool(is_act or live or is_sub_act),
            "live": live,
            "messages": msgs,
        })

    if p == "/api/files/suggest":
        q = parse_qs(urlparse(h.path).query)
        kw = (q.get("q") or [""])[0]
        return h._json(200, {"files": ctx.suggest_files(kw)})

    if p == "/api/file/preview":
        q = parse_qs(urlparse(h.path).query)
        res, err = ctx.preview_file((q.get("path") or [""])[0])
        if err:
            return h._json(400, {"error": err})
        return h._json(200, res)

    if p == "/api/git/diff":
        q = parse_qs(urlparse(h.path).query)
        d = (q.get("dir") or [""])[0].strip()
        qsid = (q.get("session") or [""])[0].strip()
        if not d:
            scwd = ctx._session_cwd(qsid) if qsid else ""
            d = scwd if (scwd and scwd != ctx.WORKDIR) else ctx.HERE
        return h._json(200, ctx.git_diff_summary(d))

    if p == "/api/git/status":
        q = parse_qs(urlparse(h.path).query)
        d = (q.get("dir") or [""])[0].strip()
        qsid = (q.get("session") or [""])[0].strip()
        inc_gh = (q.get("gh") or ["1"])[0] != "0"
        if not d:
            scwd = ctx._session_cwd(qsid) if qsid else ""
            d = scwd if (scwd and scwd != ctx.WORKDIR) else ctx.HERE
        d_real = os.path.realpath(d)
        if ctx.agent_tools._broker_enforced() and not (ctx._is_within_dir(d_real, ctx.WORKDIR) or ctx._is_within_dir(d_real, ctx.HERE)):
            return h._json(403, {"ok": False, "error": "沙箱策略禁止查询工作区之外的 Git 状态"})
        return h._json(200, ctx.git_ops_mod.get_git_status(d_real, include_gh=inc_gh))

    if p == "/api/sync/status":
        return h._json(200, ctx._get_peer_sync().public_status())

    if p == "/api/sync/manifest":
        return h._json(200, ctx._get_peer_sync().build_manifest())

    if p == "/api/sync/session/ids":
        q = parse_qs(urlparse(h.path).query)
        sid = (q.get("sid") or q.get("session") or [""])[0].strip()
        if not sid:
            return h._json(400, {"error": "缺少 sid"})
        return h._json(200, ctx._get_peer_sync().get_session_ids(sid))

    if p == "/api/sync/upload":
        q = parse_qs(urlparse(h.path).query)
        nm = (q.get("name") or [""])[0].strip()
        try:
            raw = ctx._get_peer_sync().get_upload_bytes(nm)
            if raw is None:
                return h._json(404, {"error": "upload not found"})
            return h._send(200, raw, "application/octet-stream")
        except PermissionError as e:
            return h._json(403, {"error": str(e)[:180]})
        except Exception as e:
            return h._json(400, {"error": str(e)[:180]})
        return None

    if p == "/api/sync/files/manifest":
        return h._json(200, ctx._get_peer_sync().get_files_manifest())

    if p == "/api/sync/files/get":
        q = parse_qs(urlparse(h.path).query)
        rel = (q.get("path") or [""])[0]
        try:
            raw, meta = ctx._get_peer_sync().get_workspace_file(rel)
            return h._json(200, {
                "ok": True,
                **meta,
                "contentB64": base64.b64encode(raw).decode("ascii"),
            })
        except FileNotFoundError:
            return h._json(404, {"error": "not found"})
        except PermissionError as e:
            return h._json(403, {"error": str(e)[:180]})
        except Exception as e:
            return h._json(400, {"error": str(e)[:180]})
        return None

    return UNHANDLED


def handle_post(h, ctx, p):
    """Handle authenticated POST routes owned by workbench. Returns True if matched."""
    if p == "/api/tasks":
        b = h._body()
        act = b.get("action") or "list"
        if act == "add":
            tid, err = ctx.sched.add(
                b.get("name"), b.get("kind") or "bash",
                (b.get("payload") or "").strip(),
                b.get("every") or "1h",
                b.get("session") or "",
            )
            if not tid:
                return h._json(400, {"error": err})
            return h._json(200, {"ok": True, "id": tid, "tasks": ctx.sched.list_tasks()})
        if act == "remove":
            ctx.sched.remove(b.get("id") or "")
            return h._json(200, {"ok": True, "tasks": ctx.sched.list_tasks()})
        if act == "toggle":
            ctx.sched.toggle(b.get("id") or "", b.get("on"))
            return h._json(200, {"ok": True, "tasks": ctx.sched.list_tasks()})
        return h._json(200, {"tasks": ctx.sched.list_tasks()})

    if p == "/api/jobs":
        import jobs as J
        b = h._body()
        act = b.get("action") or "list"
        if act == "start":
            j, err = J.start((b.get("command") or "").strip(), ctx.WORKDIR, b.get("name"))
            if not j:
                return h._json(400, {"error": err})
            return h._json(200, {"ok": True, "id": j.id, "jobs": J.list_jobs()})
        if act == "kill":
            j = J.get(b.get("id") or "")
            if not j:
                return h._json(404, {"error": "没有这个任务"})
            j.kill()
            return h._json(200, {"ok": True, "jobs": J.list_jobs()})
        if act == "clean":
            J.clean_ended()
            return h._json(200, {"ok": True, "jobs": J.list_jobs()})
        return h._json(200, {"jobs": J.list_jobs()})

    if p == "/api/mcp":
        b = h._body()
        ok, msg = ctx.mcp_action(b.get("action") or "list", b)
        return h._json(200 if ok else 500, {"ok": ok, "message": msg, "mcp": ctx.mcp_list()})

    if p == "/api/plugins":
        b = h._body()
        ok, msg = ctx.plugin_action(b.get("action") or "list", b)
        return h._json(200 if ok else 500, {"ok": ok, "message": msg, "plugins": ctx.plugin_list()})

    if p == "/api/git/worktree/create":
        b = h._body()
        repo_dir = (b.get("dir") or "").strip() or ctx.HERE
        branch_name = (b.get("branch") or "").strip()
        base_ref = (b.get("base") or "").strip()
        create_sess = b.get("createSession", True)
        mdl = (b.get("model") or "").strip()
        if mdl.startswith("relay:"):
            mdl = ""
        try:
            wt = ctx.git_ops_mod.create_worktree(repo_dir, branch_name=branch_name, base_ref=base_ref)
            new_sid = ""
            if create_sess:
                if ctx.ACP.ready:
                    try:
                        new_sid = ctx.ACP.new_session(cwd=wt["path"], model=mdl or None) or ""
                    except Exception:
                        new_sid = ""
                if not new_sid:
                    new_sid = str(uuid.uuid4())
                with ctx._TRANS_LOCK:
                    td_wt = ctx.trans_load(new_sid)
                    td_wt["cwd"] = wt["path"]
                    td_wt["worktree"] = wt
                    if mdl:
                        td_wt["preferredModel"] = mdl
                    ctx.trans_save(new_sid, td_wt)
            return h._json(200, {
                "ok": True,
                "worktree": wt,
                "session": new_sid,
                "models": list(ctx.ACP.models) if ctx.ACP.models else None,
                "loggedOut": bool(ctx.ACP.logged_out),
            })
        except Exception as e:
            return h._json(400, {"error": str(e)[:260]})
        return None

    if p == "/api/git/worktree/remove":
        b = h._body()
        wt_path = (b.get("path") or "").strip()
        force = bool(b.get("force"))
        del_br = bool(b.get("deleteBranch"))
        link_sid = (b.get("session") or "").strip()
        try:
            res = ctx.git_ops_mod.remove_worktree(wt_path, force=force, delete_branch=del_br)
            if link_sid:
                with ctx._TRANS_LOCK:
                    td_wt = ctx.trans_load(link_sid)
                    td_wt.pop("worktree", None)
                    if td_wt.get("cwd") == res.get("removed"):
                        td_wt["cwd"] = res.get("mainRoot") or ctx.WORKDIR
                    ctx.trans_save(link_sid, td_wt)
            return h._json(200, res)
        except Exception as e:
            return h._json(400, {"error": str(e)[:260]})
        return None

    if p == "/api/git/commit":
        b = h._body()
        d = (b.get("dir") or "").strip()
        qsid = (b.get("session") or "").strip()
        if not d:
            scwd = ctx._session_cwd(qsid) if qsid else ""
            d = scwd if (scwd and scwd != ctx.WORKDIR) else ctx.HERE
        try:
            res = ctx.git_ops_mod.git_commit(d, b.get("message") or "", files=b.get("files"))
            return h._json(200, res)
        except Exception as e:
            return h._json(400, {"error": str(e)[:280]})
        return None

    if p == "/api/git/push":
        b = h._body()
        d = (b.get("dir") or "").strip()
        qsid = (b.get("session") or "").strip()
        if not d:
            scwd = ctx._session_cwd(qsid) if qsid else ""
            d = scwd if (scwd and scwd != ctx.WORKDIR) else ctx.HERE
        try:
            res = ctx.git_ops_mod.git_push(
                d,
                remote=(b.get("remote") or "origin").strip(),
                branch=(b.get("branch") or "").strip(),
                force=bool(b.get("force")),
            )
            return h._json(200, res)
        except Exception as e:
            return h._json(400, {"error": str(e)[:280]})
        return None

    if p == "/api/git/pr":
        b = h._body()
        d = (b.get("dir") or "").strip()
        qsid = (b.get("session") or "").strip()
        if not d:
            scwd = ctx._session_cwd(qsid) if qsid else ""
            d = scwd if (scwd and scwd != ctx.WORKDIR) else ctx.HERE
        try:
            res = ctx.git_ops_mod.git_create_pr(
                d,
                title=b.get("title") or "",
                body=b.get("body") or "",
                base=b.get("base") or "",
                draft=bool(b.get("draft")),
                auto_push=b.get("autoPush", True),
            )
            return h._json(200, res)
        except Exception as e:
            return h._json(400, {"error": str(e)[:300]})
        return None

    if p == "/api/sync/config":
        b = h._body()
        try:
            return h._json(200, ctx._get_peer_sync().save_config(b))
        except Exception as e:
            return h._json(400, {"error": str(e)[:200]})
        return None

    if p == "/api/sync/now":
        b = h._body()
        res = ctx._get_peer_sync().sync_once(include_files=bool(b.get("includeFiles", True)))
        return h._json(200 if res.get("ok") else 502, res)

    if p == "/api/councils/start":
        b = h._body()
        try:
            provs = ctx.providers_mod.load_providers()
            cid = council_service.start_council(
                ctx.agent_tools.STATE_DIR,
                provs,
                topic=b.get("topic") or "",
                targets=b.get("targets") or [],
                rounds=b.get("rounds") or 2,
                preset=b.get("preset") or "balanced",
                context=b.get("context") or "",
                session_id=b.get("sessionId") or b.get("session") or "",
                synthesize=bool(b.get("synthesize", True)),
            )
            snap = council_service.get_council_snapshot(ctx.agent_tools.STATE_DIR, cid)
            return h._json(200, {"ok": True, "councilId": cid, "council": snap})
        except ValueError as e:
            return h._json(400, {"error": str(e)})
        except Exception as e:
            return h._json(500, {"error": str(e)[:220]})

    if p == "/api/councils/followup":
        b = h._body()
        cid = str(b.get("councilId") or b.get("id") or "").strip()
        try:
            provs = ctx.providers_mod.load_providers()
            nxt = council_service.followup_council(
                ctx.agent_tools.STATE_DIR,
                provs,
                cid,
                prompt=b.get("prompt") or "",
                target_ids=b.get("targetIds") or [],
            )
            return h._json(200, {"ok": True, "councilId": cid, "round": nxt})
        except ValueError as e:
            return h._json(400, {"error": str(e)})
        except Exception as e:
            return h._json(500, {"error": str(e)[:220]})

    if p == "/api/councils/interject":
        b = h._body()
        cid = str(b.get("councilId") or b.get("id") or "").strip()
        try:
            provs = ctx.providers_mod.load_providers()
            res = council_service.interject_council(
                ctx.agent_tools.STATE_DIR,
                provs,
                cid,
                text=b.get("text") or b.get("prompt") or "",
                target_ids=b.get("targetIds") or [],
                mode=b.get("mode") or "queue",
            )
            return h._json(200, res)
        except ValueError as e:
            return h._json(400, {"error": str(e)})
        except Exception as e:
            return h._json(500, {"error": str(e)[:220]})

    if p == "/api/councils/stop":
        b = h._body()
        cid = str(b.get("councilId") or b.get("id") or "").strip()
        stopped = council_service.stop_council(cid)
        return h._json(200, {"ok": True, "stopped": stopped})

    if p == "/api/sync/session/exchange":
        b = h._body()
        sid = (b.get("sid") or b.get("session") or "").strip()
        if not sid:
            return h._json(400, {"error": "缺少 sid"})
        push = b.get("push") if isinstance(b.get("push"), list) else []
        want = b.get("wantIds") if isinstance(b.get("wantIds"), list) else []
        return h._json(200, ctx._get_peer_sync().exchange_session(sid, push, want))

    if p == "/api/sync/meta/exchange":
        b = h._body()
        return h._json(200, ctx._get_peer_sync().exchange_meta(
            b.get("sessionMeta") if isinstance(b.get("sessionMeta"), dict) else None,
            b.get("memoryJsonl") if isinstance(b.get("memoryJsonl"), str) else None,
        ))

    if p == "/api/sync/upload":
        b = h._body()
        nm = (b.get("name") or (parse_qs(urlparse(h.path).query).get("name") or [""])[0]).strip()
        b64 = b.get("contentB64")
        if not isinstance(b64, str):
            return h._json(400, {"error": "缺少 contentB64"})
        try:
            raw = base64.b64decode(b64)
            return h._json(200, ctx._get_peer_sync().put_upload_bytes(nm, raw))
        except PermissionError as e:
            return h._json(403, {"error": str(e)[:180]})
        except Exception as e:
            return h._json(400, {"error": str(e)[:180]})
        return None

    if p == "/api/sync/files/put":
        b = h._body()
        rel = b.get("path") or ""
        b64 = b.get("contentB64")
        if not isinstance(b64, str):
            return h._json(400, {"error": "缺少 contentB64"})
        try:
            raw = base64.b64decode(b64)
            mtime = float(b["mtime"]) if b.get("mtime") is not None else None
            return h._json(200, ctx._get_peer_sync().put_workspace_file(rel, raw, mtime=mtime))
        except PermissionError as e:
            return h._json(403, {"error": str(e)[:180]})
        except Exception as e:
            return h._json(400, {"error": str(e)[:180]})
        return None

    if p == "/api/sync/files/delete":
        b = h._body()
        rel = b.get("path") or ""
        exp = str(b.get("expectedSha256") or "")
        try:
            return h._json(200, ctx._get_peer_sync().delete_workspace_file(rel, expected_sha256=exp))
        except PermissionError as e:
            return h._json(403, {"error": str(e)[:180]})
        except Exception as e:
            return h._json(400, {"error": str(e)[:180]})
        return None

    return UNHANDLED
