"""Git Worktree isolation + Commit / Push / PR engine for antigravity-web.

All git / gh commands run via subprocess.run(..., shell=False) with strict ref,
path, and sensitive-file checks.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
import uuid
from typing import Any

from state_paths import resolve_state_dir as _resolve_state_dir

WORKTREE_BASE = os.path.join(_resolve_state_dir(), "worktrees")

_REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,119}$")
_SENSITIVE_NAME_RE = re.compile(
    r"(?:^|/)(?:\.env(?:\.[^/]+)?|id_rsa(?:\.pub)?|id_ed25519(?:\.pub)?|"
    r"providers\.json|credentials\.json|secrets?\.json|.*\.pem|.*\.key|.*\.p12|.*\.jks|.*\.keystore)$",
    re.I,
)
_URL_CRED_RE = re.compile(r"(https?://)([^/@\s]+)@")
_SAFE_GIT_FLAGS = [
    "-c", "core.fsmonitor=false",
    "-c", "core.hooksPath=/dev/null",
    "-c", "diff.external=",
    "-c", "core.pager=cat",
    "-c", "protocol.ext.allow=never",
]


def _run(cmd: list[str], cwd: str, timeout: int = 15) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    eff_cmd = cmd
    if cmd and os.path.basename(cmd[0]) == "git":
        eff_cmd = [cmd[0], *_SAFE_GIT_FLAGS, *cmd[1:]]
    return subprocess.run(
        eff_cmd,
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
    )


def _sanitize_remote_url(url: str) -> str:
    return _URL_CRED_RE.sub(r"\1***@", (url or "").strip())


def _is_sensitive_path(rel_path: str) -> bool:
    p = (rel_path or "").replace("\\", "/").strip()
    return bool(_SENSITIVE_NAME_RE.search(p))


def _validate_ref(name: str, label: str = "分支名") -> str:
    s = (name or "").strip()
    if not s:
        return ""
    if (
        not _REF_RE.match(s)
        or ".." in s
        or "@{" in s
        or s.endswith("/")
        or s.endswith(".lock")
        or "//" in s
    ):
        raise ValueError(f"无效的{label}：{s[:60]}")
    return s


def _safe_rel_file(path_str: str) -> str:
    p = (path_str or "").replace("\\", "/").strip()
    if not p or p.startswith("/") or p.startswith("-") or "\x00" in p:
        raise ValueError(f"非法文件路径：{p[:80]}")
    parts = [x for x in p.split("/") if x]
    if any(x == ".." for x in parts):
        raise ValueError(f"禁止路径穿越：{p[:80]}")
    return "/".join(parts)


def resolve_git_repo(repo_dir: str) -> dict[str, Any]:
    d = os.path.abspath(os.path.expanduser(repo_dir or "/root"))
    if not os.path.isdir(d):
        return {"ok": False, "error": "目录不存在", "dir": d}
    try:
        top = _run(["git", "rev-parse", "--show-toplevel"], cwd=d, timeout=5)
        if top.returncode != 0:
            return {"ok": False, "error": "该目录不是 Git 仓库", "dir": d}
        root = os.path.realpath(top.stdout.strip())
        gd = _run(["git", "rev-parse", "--git-dir"], cwd=root, timeout=5).stdout.strip()
        gcd = _run(["git", "rev-parse", "--git-common-dir"], cwd=root, timeout=5).stdout.strip()
        gd_abs = os.path.realpath(gd if os.path.isabs(gd) else os.path.join(root, gd))
        gcd_abs = os.path.realpath(gcd if os.path.isabs(gcd) else os.path.join(root, gcd))
        is_worktree = gd_abs != gcd_abs
        main_root = os.path.dirname(gcd_abs) if os.path.basename(gcd_abs) == ".git" else root

        br_r = _run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=root, timeout=5)
        branch = (br_r.stdout or "").strip() if br_r.returncode == 0 else ""
        detached = (branch == "HEAD")
        head_r = _run(["git", "rev-parse", "--short", "HEAD"], cwd=root, timeout=5)
        head_sha = (head_r.stdout or "").strip() if head_r.returncode == 0 else ""

        base_branch = ""
        sym = _run(["git", "symbolic-ref", "--short", "refs/remotes/origin/HEAD"], cwd=root, timeout=5)
        if sym.returncode == 0 and sym.stdout.strip():
            base_branch = sym.stdout.strip().split("/", 1)[-1]
        else:
            for cand in ("main", "master"):
                chk = _run(["git", "show-ref", "--verify", "--quiet", f"refs/heads/{cand}"], cwd=root, timeout=4)
                if chk.returncode == 0:
                    base_branch = cand
                    break

        return {
            "ok": True,
            "root": root,
            "mainRoot": main_root,
            "isWorktree": is_worktree,
            "branch": branch or "(无提交)",
            "detached": detached,
            "headSha": head_sha,
            "baseBranch": base_branch,
        }
    except Exception as e:
        return {"ok": False, "error": str(e)[:180], "dir": d}


def list_worktrees(repo_dir: str) -> list[dict[str, Any]]:
    info = resolve_git_repo(repo_dir)
    if not info.get("ok"):
        return []
    root = info["root"]
    r = _run(["git", "worktree", "list", "--porcelain"], cwd=root, timeout=6)
    if r.returncode != 0:
        return []
    items: list[dict[str, Any]] = []
    cur: dict[str, Any] = {}
    for ln in (r.stdout or "").splitlines() + [""]:
        if not ln.strip():
            if cur.get("path"):
                p_real = os.path.realpath(cur["path"])
                cur["path"] = p_real
                cur["isMain"] = (len(items) == 0)
                cur["isCurrent"] = (p_real == root)
                cur["exists"] = os.path.isdir(p_real)
                items.append(cur)
            cur = {}
            continue
        if ln.startswith("worktree "):
            cur["path"] = ln[9:].strip()
        elif ln.startswith("HEAD "):
            cur["head"] = ln[5:].strip()[:10]
        elif ln.startswith("branch "):
            ref = ln[7:].strip()
            cur["branch"] = ref[len("refs/heads/"):] if ref.startswith("refs/heads/") else ref
        elif ln == "bare":
            cur["bare"] = True
        elif ln == "detached":
            cur["detached"] = True
    return items


def _check_gh_status(root: str, check_pr: bool = True) -> dict[str, Any]:
    gh_bin = shutil.which("gh")
    if not gh_bin:
        return {"installed": False, "loggedIn": False, "user": "", "existingPr": None}
    try:
        st = _run([gh_bin, "auth", "status"], cwd=root, timeout=4)
        logged = (st.returncode == 0)
        user = ""
        m = re.search(r"Logged in to [^\s]+ account ([^\s(]+)", (st.stdout or "") + "\n" + (st.stderr or ""))
        if m:
            user = m.group(1)
        existing_pr = None
        if logged and check_pr:
            pr = _run(
                [gh_bin, "pr", "view", "--json", "url,number,title,state"],
                cwd=root,
                timeout=4,
            )
            if pr.returncode == 0 and (pr.stdout or "").strip().startswith("{"):
                import json
                try:
                    existing_pr = json.loads(pr.stdout)
                except Exception:
                    existing_pr = None
        return {"installed": True, "loggedIn": logged, "user": user, "existingPr": existing_pr}
    except Exception:
        return {"installed": True, "loggedIn": False, "user": "", "existingPr": None}


def get_git_status(repo_dir: str, include_gh: bool = True) -> dict[str, Any]:
    info = resolve_git_repo(repo_dir)
    if not info.get("ok"):
        return info
    root = info["root"]

    st_r = _run(["git", "status", "--porcelain=v1", "-uall"], cwd=root, timeout=6)
    st_raw = st_r.stdout or ""
    files: list[dict[str, Any]] = []
    for ln in st_raw.splitlines():
        if len(ln) < 4:
            continue
        xy = ln[:2]
        path_part = ln[3:].strip()
        if " -> " in path_part:
            path_part = path_part.split(" -> ", 1)[1].strip()
        if path_part.startswith('"') and path_part.endswith('"'):
            path_part = path_part[1:-1]
        x, y = xy[0], xy[1]
        untracked = (xy == "??")
        staged = (not untracked) and (x not in (" ", "?"))
        unstaged = (not untracked) and (y not in (" ", "?"))
        files.append({
            "path": path_part,
            "code": xy.strip() or xy,
            "staged": staged,
            "unstaged": unstaged,
            "untracked": untracked,
            "sensitive": _is_sensitive_path(path_part),
        })

    # Ahead / behind upstream
    ahead, behind, has_upstream = 0, 0, False
    ab = _run(["git", "rev-list", "--left-right", "--count", "@{u}...HEAD"], cwd=root, timeout=4)
    if ab.returncode == 0:
        parts = (ab.stdout or "").strip().split()
        if len(parts) == 2:
            try:
                behind = int(parts[0])
                ahead = int(parts[1])
                has_upstream = True
            except ValueError:
                pass

    rem_r = _run(["git", "remote", "get-url", "origin"], cwd=root, timeout=4)
    has_remote = (rem_r.returncode == 0 and bool((rem_r.stdout or "").strip()))
    remote_url = _sanitize_remote_url(rem_r.stdout or "") if has_remote else ""

    # Combined diff: unstaged + staged
    df_u = _run(["git", "diff", "--no-color"], cwd=root, timeout=8).stdout or ""
    df_s = _run(["git", "diff", "--cached", "--no-color"], cwd=root, timeout=8).stdout or ""
    diff_parts = []
    if df_s.strip():
        diff_parts.append("# === 已暂存 (Staged) ===\n" + df_s.rstrip())
    if df_u.strip():
        diff_parts.append(df_u.rstrip())
    diff_full = "\n\n".join(diff_parts)

    worktrees = list_worktrees(root)
    gh_info = _check_gh_status(root, check_pr=has_remote) if include_gh else {
        "installed": bool(shutil.which("gh")),
        "loggedIn": False,
        "user": "",
        "existingPr": None,
    }

    return {
        "ok": True,
        "root": root,
        "mainRoot": info["mainRoot"],
        "isWorktree": info["isWorktree"],
        "branch": info["branch"],
        "detached": info["detached"],
        "headSha": info["headSha"],
        "baseBranch": info["baseBranch"],
        "status": st_raw[:12000],
        "files": files[:300],
        "dirtyCount": len(files),
        "ahead": ahead,
        "behind": behind,
        "hasUpstream": has_upstream,
        "hasRemote": has_remote,
        "remoteUrl": remote_url,
        "diff": diff_full[:60000],
        "truncated": len(diff_full) > 60000,
        "worktrees": worktrees,
        "gh": gh_info,
    }


def create_worktree(
    repo_dir: str,
    branch_name: str = "",
    base_ref: str = "",
    worktree_base: str | None = None,
) -> dict[str, Any]:
    info = resolve_git_repo(repo_dir)
    if not info.get("ok"):
        raise ValueError(info.get("error") or "目标目录不是 Git 仓库")
    root = info["mainRoot"]
    chk_head = _run(["git", "rev-parse", "--verify", "HEAD"], cwd=root, timeout=5)
    if chk_head.returncode != 0:
        raise ValueError("该 Git 仓库尚无任何提交（请先至少 commit 一次再建 Worktree）")

    branch = _validate_ref(branch_name, "分支名") if (branch_name or "").strip() else (
        "agy/wt-" + time.strftime("%m%d-%H%M") + "-" + uuid.uuid4().hex[:4]
    )
    base = _validate_ref(base_ref, "基准分支") if (base_ref or "").strip() else "HEAD"

    # Check if branch already exists
    br_exists = _run(
        ["git", "show-ref", "--verify", "--quiet", f"refs/heads/{branch}"],
        cwd=root,
        timeout=5,
    ).returncode == 0
    if br_exists:
        raise ValueError(f"分支已存在：{branch}（请换一个分支名）")

    wt_root = os.path.abspath(worktree_base or WORKTREE_BASE)
    os.makedirs(wt_root, exist_ok=True)
    repo_slug = re.sub(r"[^A-Za-z0-9._-]+", "-", os.path.basename(root)).strip("-") or "repo"
    br_slug = re.sub(r"[^A-Za-z0-9._-]+", "-", branch).strip("-")[:48] or uuid.uuid4().hex[:8]
    target = os.path.join(wt_root, f"{repo_slug}-{br_slug}")
    if os.path.exists(target):
        target = f"{target}-{uuid.uuid4().hex[:4]}"

    res = _run(["git", "worktree", "add", "-b", branch, target, base], cwd=root, timeout=30)
    if res.returncode != 0:
        err = (res.stderr or res.stdout or "git worktree add 失败").strip()
        raise ValueError(err[:300])

    return {
        "ok": True,
        "path": os.path.realpath(target),
        "branch": branch,
        "repoRoot": root,
        "baseRef": base,
        "isWorktree": True,
        "createdAt": int(time.time()),
    }


def remove_worktree(
    worktree_path: str,
    force: bool = False,
    delete_branch: bool = False,
    worktree_base: str | None = None,
) -> dict[str, Any]:
    target = os.path.realpath(os.path.expanduser(worktree_path or ""))
    if not target or not os.path.isdir(target):
        raise ValueError("Worktree 目录不存在")
    info = resolve_git_repo(target)
    if not info.get("ok"):
        raise ValueError("目标目录不是有效的 Git Worktree")
    if not info.get("isWorktree"):
        raise ValueError("拒绝清理主仓库目录（只能清理独立创建的 Worktree 副本）")
    main_root = info["mainRoot"]
    branch = info.get("branch") or ""

    # Confirm target is registered in git worktree list as non-main
    wts = list_worktrees(main_root)
    matched = next((w for w in wts if w["path"] == target and not w.get("isMain")), None)
    if not matched:
        raise ValueError("该目录不在当前仓库的独立 Worktree 列表中")
    if worktree_base:
        wb_real = os.path.realpath(worktree_base)
        if not target.startswith(wb_real + os.sep):
            raise ValueError("目标路径不在允许的 Worktree 目录下")

    if not force:
        st = _run(["git", "status", "--porcelain"], cwd=target, timeout=5)
        if (st.stdout or "").strip():
            raise ValueError("Worktree 内还有未提交改动，请先提交/丢弃，或选择强制清理")

    cmd = ["git", "worktree", "remove"]
    if force:
        cmd.append("--force")
    cmd.append(target)
    rm = _run(cmd, cwd=main_root, timeout=20)
    if rm.returncode != 0:
        raise ValueError(((rm.stderr or rm.stdout or "清理 Worktree 失败").strip())[:300])

    _run(["git", "worktree", "prune"], cwd=main_root, timeout=10)
    branch_deleted = False
    if delete_branch and branch and branch not in ("HEAD", "main", "master"):
        flag = "-D" if force else "-d"
        bd = _run(["git", "branch", flag, branch], cwd=main_root, timeout=10)
        branch_deleted = (bd.returncode == 0)

    return {
        "ok": True,
        "removed": target,
        "mainRoot": main_root,
        "branch": branch,
        "branchDeleted": branch_deleted,
    }


def git_commit(
    repo_dir: str,
    message: str,
    files: list[str] | None = None,
) -> dict[str, Any]:
    info = resolve_git_repo(repo_dir)
    if not info.get("ok"):
        raise ValueError(info.get("error") or "目标目录不是 Git 仓库")
    root = info["root"]
    msg = (message or "").strip()
    if not msg:
        raise ValueError("请填写提交说明（Commit message）")
    if len(msg) > 2000:
        msg = msg[:2000]

    staged_files: list[str] = []
    if files is not None:
        if not isinstance(files, list) or not files:
            raise ValueError("请至少勾选一个要提交的文件")
        safe_paths = [_safe_rel_file(f) for f in files]
        add_r = _run(["git", "add", "--"] + safe_paths, cwd=root, timeout=15)
        if add_r.returncode != 0:
            raise ValueError(((add_r.stderr or add_r.stdout or "git add 失败").strip())[:300])
        staged_files = safe_paths
    else:
        # Stage all non-sensitive files when files list is omitted
        st = get_git_status(root, include_gh=False)
        non_sens = [f["path"] for f in (st.get("files") or []) if not f.get("sensitive")]
        if not non_sens:
            raise ValueError("没有可提交的普通改动文件（敏感文件需显式勾选）")
        add_r = _run(["git", "add", "--"] + non_sens, cwd=root, timeout=15)
        if add_r.returncode != 0:
            raise ValueError(((add_r.stderr or add_r.stdout or "git add 失败").strip())[:300])
        staged_files = non_sens

    # Check whether anything is actually staged
    chk = _run(["git", "diff", "--cached", "--name-only"], cwd=root, timeout=5)
    actually_staged = [x.strip() for x in (chk.stdout or "").splitlines() if x.strip()]
    if not actually_staged:
        raise ValueError("暂存区为空，没有需要提交的改动")

    # Ensure author identity fallback if unset
    uname = _run(["git", "config", "user.name"], cwd=root, timeout=4).stdout.strip()
    uemail = _run(["git", "config", "user.email"], cwd=root, timeout=4).stdout.strip()
    cmd = ["git"]
    if not uname:
        cmd += ["-c", "user.name=Antigravity"]
    if not uemail:
        cmd += ["-c", "user.email=antigravity@local"]
    cmd += ["commit", "-m", msg]
    cm = _run(cmd, cwd=root, timeout=20)
    if cm.returncode != 0:
        raise ValueError(((cm.stderr or cm.stdout or "git commit 失败").strip())[:320])

    sha = _run(["git", "rev-parse", "--short", "HEAD"], cwd=root, timeout=5).stdout.strip()
    return {
        "ok": True,
        "sha": sha,
        "branch": info["branch"],
        "filesCommitted": actually_staged,
        "summary": (cm.stdout or "").strip()[:400],
    }


def git_push(
    repo_dir: str,
    remote: str = "origin",
    branch: str = "",
    force: bool = False,
) -> dict[str, Any]:
    info = resolve_git_repo(repo_dir)
    if not info.get("ok"):
        raise ValueError(info.get("error") or "目标目录不是 Git 仓库")
    root = info["root"]
    rem = _validate_ref(remote or "origin", "远程名")
    br = _validate_ref(branch, "分支名") if (branch or "").strip() else info["branch"]
    if not br or br in ("HEAD", "(无提交)"):
        raise ValueError("当前处于游离 HEAD 状态，无法推送，请先切到具体分支")
    if force and br in ("main", "master"):
        raise ValueError("安全保护：禁止强推 main / master 分支")

    rem_chk = _run(["git", "remote", "get-url", rem], cwd=root, timeout=5)
    if rem_chk.returncode != 0:
        raise ValueError(f"未配置远程仓库 {rem}")

    cmd = ["git", "push", "-u", rem, br]
    if force:
        cmd.insert(2, "--force-with-lease")
    r = _run(cmd, cwd=root, timeout=45)
    if r.returncode != 0:
        err = _sanitize_remote_url((r.stderr or r.stdout or "git push 失败").strip())
        raise ValueError(err[:350])
    return {
        "ok": True,
        "remote": rem,
        "branch": br,
        "output": _sanitize_remote_url((r.stderr or r.stdout or "推送成功").strip())[:400],
    }


def git_create_pr(
    repo_dir: str,
    title: str = "",
    body: str = "",
    base: str = "",
    draft: bool = False,
    auto_push: bool = True,
) -> dict[str, Any]:
    info = resolve_git_repo(repo_dir)
    if not info.get("ok"):
        raise ValueError(info.get("error") or "目标目录不是 Git 仓库")
    root = info["root"]
    gh_bin = shutil.which("gh")
    if not gh_bin:
        raise ValueError("本机未安装 GitHub CLI (gh)")
    gh_st = _check_gh_status(root, check_pr=True)
    if not gh_st.get("loggedIn"):
        raise ValueError("本机 gh 尚未登录 GitHub，请先在终端执行 `gh auth login` 或配置 GH_TOKEN")
    if gh_st.get("existingPr") and gh_st["existingPr"].get("url"):
        ex = gh_st["existingPr"]
        return {
            "ok": True,
            "existed": True,
            "url": ex.get("url") or "",
            "number": ex.get("number"),
            "title": ex.get("title") or "",
        }

    branch = info["branch"]
    if not branch or branch in ("HEAD", "(无提交)"):
        raise ValueError("当前处于游离 HEAD，请先在分支上提交再创建 PR")
    base_br = _validate_ref(base, "目标分支") if (base or "").strip() else (info.get("baseBranch") or "")
    if base_br and base_br == branch:
        raise ValueError(f"当前就在 {branch} 分支，无法向自身开 PR（请用 Worktree 新建功能分支）")

    # Auto-push branch if no upstream tracking branch yet
    ab = _run(["git", "rev-parse", "--abbrev-ref", "@{u}"], cwd=root, timeout=4)
    if ab.returncode != 0 and auto_push:
        git_push(root, remote="origin", branch=branch)

    pr_title = (title or "").strip()
    if not pr_title:
        subj = _run(["git", "log", "-1", "--pretty=%s"], cwd=root, timeout=4).stdout.strip()
        pr_title = subj or branch
    pr_body = (body or "").strip() or f"Created from Antigravity WebUI ({branch})."

    cmd = [gh_bin, "pr", "create", "--title", pr_title[:200], "--body", pr_body[:4000]]
    if base_br:
        cmd += ["--base", base_br]
    if draft:
        cmd.append("--draft")
    r = _run(cmd, cwd=root, timeout=30)
    if r.returncode != 0:
        raise ValueError(((r.stderr or r.stdout or "创建 PR 失败").strip())[:350])
    out = (r.stdout or "").strip()
    url = ""
    for ln in reversed(out.splitlines()):
        if ln.strip().startswith("http"):
            url = ln.strip()
            break
    return {
        "ok": True,
        "existed": False,
        "url": url or out[:240],
        "title": pr_title,
        "base": base_br,
    }
