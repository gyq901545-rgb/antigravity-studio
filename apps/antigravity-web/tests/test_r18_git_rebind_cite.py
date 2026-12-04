"""Comprehensive regression tests for r18 upgrades:
- Git Worktree isolation + Commit / Push / PR engine (v2/engine/git_ops.py)
- Thread-local agent_tools workdir binding for isolated Worktree relay runs
- Official ACP auto-rebind on /api/edit & /api/checkpoint/rollback(rewind=True)
  with zero zombie resurrection of old native transcript_full.jsonl turns
- Keep-Alive POST body drain AST audit + Frontend r18 contracts
"""

from __future__ import annotations

import ast
import json
import os
import subprocess
import threading
import time
from pathlib import Path

import pytest
from _frontend_helpers import load_edition_runtime_view

import agent_tools
import providers as P
import server as S
import transcript_db
from v2.engine import git_ops


def _init_temp_repo(tmp_path: Path):
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "tester@local"], cwd=repo, check=True, capture_output=True)
    (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "remote", "add", "origin", str(bare)], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "push", "-u", "origin", "main"], cwd=repo, check=True, capture_output=True)
    return repo, bare


def test_git_worktree_lifecycle_commit_push_and_safety(tmp_path):
    repo, _bare = _init_temp_repo(tmp_path)
    wt_base = tmp_path / "worktrees"

    # 1. Create isolated worktree
    wt = git_ops.create_worktree(str(repo), branch_name="feat/demo-r18", worktree_base=str(wt_base))
    assert wt["ok"] is True
    assert wt["branch"] == "feat/demo-r18"
    assert wt["isWorktree"] is True
    wt_dir = Path(wt["path"])
    assert wt_dir.is_dir()

    # Main checkout must remain clean & on main
    main_st = git_ops.get_git_status(str(repo), include_gh=False)
    assert main_st["ok"] is True
    assert main_st["branch"] == "main"
    assert main_st["isWorktree"] is False
    assert len(main_st["worktrees"]) == 2

    # 2. Modify normal + sensitive file inside worktree
    (wt_dir / "hello.py").write_text("print('hi')\n", encoding="utf-8")
    (wt_dir / ".env").write_text("SECRET=123\n", encoding="utf-8")
    wt_st = git_ops.get_git_status(str(wt_dir), include_gh=False)
    assert wt_st["isWorktree"] is True
    assert wt_st["branch"] == "feat/demo-r18"
    by_path = {f["path"]: f for f in wt_st["files"]}
    assert by_path["hello.py"]["sensitive"] is False
    assert by_path[".env"]["sensitive"] is True

    # 3. Path traversal rejection & commit only safe file
    with pytest.raises(ValueError, match="路径穿越"):
        git_ops.git_commit(str(wt_dir), "bad", files=["../escape.txt"])
    cm = git_ops.git_commit(str(wt_dir), "add hello", files=["hello.py"])
    assert cm["ok"] is True
    assert cm["sha"]
    assert "hello.py" in cm["filesCommitted"]
    assert ".env" not in cm["filesCommitted"]

    # 4. Push branch to local bare remote
    ps = git_ops.git_push(str(wt_dir))
    assert ps["ok"] is True
    assert ps["branch"] == "feat/demo-r18"

    # 5. Force push on main is blocked
    with pytest.raises(ValueError, match="禁止强推"):
        git_ops.git_push(str(repo), branch="main", force=True)

    # 6. Dirty worktree (.env still untracked) refuses non-force remove, succeeds with force
    with pytest.raises(ValueError, match="未提交改动"):
        git_ops.remove_worktree(str(wt_dir), force=False, worktree_base=str(wt_base))

    # Refuses removing main checkout
    with pytest.raises(ValueError, match="主仓库"):
        git_ops.remove_worktree(str(repo), force=True)

    rm = git_ops.remove_worktree(str(wt_dir), force=True, delete_branch=True, worktree_base=str(wt_base))
    assert rm["ok"] is True
    assert not wt_dir.exists()
    assert rm["branchDeleted"] is True


def test_agent_tools_thread_local_workdir_isolation(tmp_path):
    wt_a = tmp_path / "wt_a"
    wt_a.mkdir()
    (wt_a / "only_a.txt").write_text("alpha", encoding="utf-8")

    orig = agent_tools.get_workdir()
    other_thread_wd = {}

    def worker():
        other_thread_wd["wd"] = agent_tools.get_workdir()

    try:
        agent_tools.set_workdir(str(wt_a))
        assert agent_tools.get_workdir() == os.path.realpath(str(wt_a))
        assert agent_tools._abs("only_a.txt") == os.path.join(os.path.realpath(str(wt_a)), "only_a.txt")
        out = agent_tools.t_bash({"command": "pwd && cat only_a.txt"})
        assert "alpha" in out
        assert "wt_a" in out
        # Other threads must not see this thread's workdir override
        t = threading.Thread(target=worker)
        t.start()
        t.join(timeout=3)
        assert other_thread_wd["wd"] == orig
    finally:
        agent_tools.set_workdir(None)
    assert agent_tools.get_workdir() == orig


def test_rebind_acp_after_truncate_prevents_native_zombie_resurrection(tmp_path, monkeypatch):
    # Isolate TranscriptDB (auto-scoped by TRANS_DIR), history, and native transcript path
    tdir = tmp_path / "trans"
    tdir.mkdir()
    monkeypatch.setattr(S, "TRANS_DIR", str(tdir))
    monkeypatch.setattr(S, "_TRANS_DB_INSTANCES", {})
    monkeypatch.setattr(P, "HISTORY_FILE", str(tmp_path / "hist.json"))
    S._UI_TRANS_CACHE.clear()

    sid = "11111111-2222-3333-4444-555555555555"
    old_native = [
        {"role": "user", "text": "第一问", "ts": 1000},
        {"role": "assistant", "text": "第一答", "ts": 1005},
        {"role": "user", "text": "第二问（待编辑）", "ts": 1010},
        {"role": "assistant", "text": "第二答（将被清除）", "ts": 1015},
    ]

    # Mock native agy transcript loader so old sid always returns 4 messages on disk
    monkeypatch.setattr(S, "_agy_transcript_path", lambda nsid: f"/fake/{nsid}.jsonl" if nsid == sid else "")
    monkeypatch.setattr(S, "_file_stat_sig", lambda fp: (1, 100) if fp else None)
    monkeypatch.setattr(S, "_load_agy_transcript", lambda nsid: list(old_native) if nsid == sid else [])

    # Mock ACP.new_session to return a fresh ACP session ID
    created = []

    class FakeACP:
        ready = True

        def new_session(self, cwd=None, model=None):
            ns = f"fresh-acp-{len(created) + 1}"
            created.append((ns, cwd, model))
            return ns

    monkeypatch.setattr(S, "ACP", FakeACP())

    # Before edit: unified sees all 4 messages from native transcript
    before = S.trans_messages_for_ui(sid)
    assert len(before) == 4

    # Rebind after truncating at index 2 (removing second turn)
    res = S._rebind_acp_after_truncate(sid, cut_at=2, model="gemini-4-neon")
    assert res["ok"] is True
    assert res["acpRebound"] is True
    assert res["newAcpSid"] == "fresh-acp-1"
    assert res["keptMessages"] == 2
    assert created[0][0] == "fresh-acp-1"

    # Reload UI messages: old native sid MUST NOT resurrect turns 3 & 4!
    after = S.trans_messages_for_ui(sid)
    assert [m["text"] for m in after] == ["第一问", "第一答"]

    # Next official prompt must generate sync prefix from the 2 kept turns
    prefix, target_idx = S._build_relay_sync_prefix(sid)
    assert "第一问" in prefix and "第一答" in prefix
    assert "第二答" not in prefix
    assert target_idx == 2

    # Relay history in providers.py also synced cleanly
    assert [m["text"] for m in P.get_msgs(sid)] == ["第一问", "第一答"]

    # Truncating all the way to turn 0 must NOT produce a stale sync prefix
    res0 = S._rebind_acp_after_truncate(sid, cut_at=0)
    assert res0["keptMessages"] == 0
    assert S.trans_messages_for_ui(sid) == []
    prefix0, _ = S._build_relay_sync_prefix(sid)
    assert prefix0 == ""
    for inst in list(S._TRANS_DB_INSTANCES.values()):
        inst.close()


def test_checkpoint_manager_worktree_rollback_and_rewind(tmp_path, monkeypatch):
    wt_base = tmp_path / "worktrees"
    wt_dir = wt_base / "demo-wt"
    wt_dir.mkdir(parents=True)
    f = wt_dir / "app.py"
    f.write_text("x = 1\n", encoding="utf-8")

    monkeypatch.setattr(git_ops, "WORKTREE_BASE", str(wt_base))
    cm = S.CheckpointManager(roots=[str(tmp_path / "main")], store_dir=str(tmp_path / "ckpts"))
    snap = cm.begin("sess-wt-1", extra_root=str(wt_dir))
    f.write_text("x = 999\n", encoding="utf-8")
    ck = cm.finish(snap, sid="sess-wt-1")
    assert ck and ck["files"]
    assert ck["files"][0]["rel"].endswith("app.py")

    rb = cm.rollback(ck["id"])
    assert rb["ok"] is True
    assert rb["sid"] == "sess-wt-1"
    assert f.read_text(encoding="utf-8") == "x = 1\n"


def test_server_do_post_body_drain_and_r18_frontend_contracts():
    here = Path(S.HERE)
    srv_src = (here / "server.py").read_text(encoding="utf-8")
    idx = load_edition_runtime_view("index.html", root=here)
    css = (here / "static/studio/studio.css").read_text(encoding="utf-8")

    # AST check: every POST `/api/...` route branch across server.py + routes/*.py must consume body
    post_files = [here / "server.py"] + sorted((here / "routes").glob("*.py"))
    checked_branches = 0
    body_consumers = (
        "._body(",
        "._drain_body(",
        "._upload(",
        "._prompt(",
        "._relay_prompt(",
        "._relay_btw(",
        "handle_upload(",
        "handle_prompt(",
        "handle_relay_prompt(",
        "handle_relay_btw(",
    )

    def _is_api_post_test(test_node):
        if not isinstance(test_node, ast.Compare):
            return False
        if not (isinstance(test_node.left, ast.Name) and test_node.left.id == "p"):
            return False
        for comp in test_node.comparators:
            if isinstance(comp, ast.Constant) and isinstance(comp.value, str) and comp.value.startswith("/api/"):
                return True
            if isinstance(comp, (ast.Tuple, ast.List, ast.Set)):
                if any(isinstance(elt, ast.Constant) and isinstance(elt.value, str) and elt.value.startswith("/api/") for elt in comp.elts):
                    return True
        return False

    for fp in post_files:
        src = fp.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=str(fp))
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name in ("do_POST", "_do_POST_impl", "handle_post"):
                for stmt in node.body:
                    if isinstance(stmt, ast.If) and _is_api_post_test(stmt.test):
                        seg = ast.get_source_segment(src, stmt) or ""
                        checked_branches += 1
                        assert any(tok in seg for tok in body_consumers), (
                            f"POST handler in {fp.name} forgot to drain body: {seg[:160]}"
                        )

    assert checked_branches > 20, f"POST body drain AST guard checked too few branches ({checked_branches})"

    # r18 frontend & studio contracts
    assert "2026.11.24-r18" in idx
    assert "newWtBtn" in idx and "wtPanel" in idx and "/api/git/worktree/create" in idx
    assert "/api/git/status" in idx and "/api/git/commit" in idx and "/api/git/push" in idx and "/api/git/pr" in idx
    assert "ck-rewind" in idx and 'runRollbackReq(true, false)' in idx
    # 回滚请求的 true/false 实际语义由触屏浏览器回归验证，不绑定旧版字面量。
    assert "citePop" in idx and "addCitation" in idx and "formatCitationsPrefix" in idx
    assert "#newWtBtn" in css
