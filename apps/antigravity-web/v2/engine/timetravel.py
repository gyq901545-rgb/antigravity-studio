"""Dual-engine Time Travel: Plumbing-only Shadow Git Tree + non-Git CheckpointManager fallback.

Guarantees:
- Never pollutes user's `git log` or `.git/index` (uses isolated `GIT_INDEX_FILE` + private refs).
- Blacklists `/`, `/root`, `$HOME` so accidental home-dir `.git` never scans 20GB disk.
- Produces identical structured Hunk patches in both modes (non-Git uses `git diff --no-index`)
  so iPad touch single-Hunk revert UX is 100% unified.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..config import DATA_DIR, SHADOW_GIT_BLACKLIST

_HUNK_HDR_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+\d+(?:,\d+)? @@.*$")
_SAFE_ID_RE = re.compile(r"[^a-zA-Z0-9._-]")


_SAFE_GIT_FLAGS = (
    "-c", "core.fsmonitor=false",
    "-c", "core.hooksPath=/dev/null",
    "-c", "diff.external=",
    "-c", "core.pager=cat",
    "-c", "protocol.ext.allow=never",
)


def _git_run(args: list[str], **kwargs: Any) -> subprocess.CompletedProcess:
    env = dict(kwargs.pop("env", None) or os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    return subprocess.run(["git", *_SAFE_GIT_FLAGS, *args], env=env, **kwargs)


def _safe_ref_part(val: str) -> str:
    return _SAFE_ID_RE.sub("_", (val or "x").strip())[:64] or "x"


def _is_blacklisted_root(path: str | Path) -> bool:
    try:
        resolved = str(Path(path).resolve())
    except OSError:
        return True
    return resolved in SHADOW_GIT_BLACKLIST


def detect_git_root(workspace_dir: str | Path) -> Path | None:
    """Return safe Git repo root, or None if not a Git repo or root is blacklisted."""
    p = Path(workspace_dir)
    if not p.exists() or not p.is_dir():
        return None
    try:
        r = _git_run(
            ["rev-parse", "--show-toplevel"],
            cwd=str(p),
            capture_output=True,
            text=True,
            timeout=3,
        )
        if r.returncode != 0:
            return None
        top = Path(r.stdout.strip()).resolve()
        if _is_blacklisted_root(top):
            return None
        return top
    except Exception:
        return None


def parse_unified_diff_hunks(diff_text: str) -> list[dict[str, Any]]:
    """Split a unified diff into individual revertable single-Hunk patches."""
    if not diff_text or not diff_text.strip():
        return []
    hunks: list[dict[str, Any]] = []
    lines = diff_text.splitlines(keepends=True)
    file_header: list[str] = []
    cur_file = ""
    i = 0
    hunk_idx = 0

    while i < len(lines):
        ln = lines[i]
        if ln.startswith("diff --git "):
            file_header = [ln]
            cur_file = ""
            hunk_idx = 0
            i += 1
            while i < len(lines) and not lines[i].startswith("@@ ") and not lines[i].startswith("diff --git "):
                hdr_ln = lines[i]
                file_header.append(hdr_ln)
                if hdr_ln.startswith("+++ b/"):
                    cur_file = hdr_ln[6:].strip()
                elif hdr_ln.startswith("+++ ") and not cur_file:
                    cur_file = hdr_ln[4:].strip()
                i += 1
            continue

        if _HUNK_HDR_RE.match(ln.rstrip("\r\n")) and file_header:
            hunk_lines = [ln]
            added = 0
            removed = 0
            i += 1
            while i < len(lines) and not lines[i].startswith("@@ ") and not lines[i].startswith("diff --git "):
                hl = lines[i]
                hunk_lines.append(hl)
                if hl.startswith("+") and not hl.startswith("+++"):
                    added += 1
                elif hl.startswith("-") and not hl.startswith("---"):
                    removed += 1
                i += 1
            patch_text = "".join(file_header) + "".join(hunk_lines)
            if not patch_text.endswith("\n"):
                patch_text += "\n"
            hunks.append({
                "id": hashlib.sha1(patch_text.encode("utf-8")).hexdigest()[:12],
                "file": cur_file,
                "hunk_idx": hunk_idx,
                "header": ln.strip(),
                "added": added,
                "removed": removed,
                "patch_text": patch_text,
            })
            hunk_idx += 1
            continue

        i += 1
    return hunks


@dataclass
class CheckpointRecord:
    session_id: str
    turn_id: str
    mode: str                 # "shadow_git" | "file_snapshot"
    workspace_dir: str
    before_ref: str
    after_ref: str
    created_at: float
    files: list[str]


class TimeTravelEngine:
    """Unified Shadow Git + non-Git Checkpoint engine bound to `(session_id, turn_id)`."""

    def __init__(self, checkpoint_root: str | Path | None = None) -> None:
        self.checkpoint_root = Path(checkpoint_root) if checkpoint_root else (DATA_DIR / "v2_checkpoints")
        self.checkpoint_root.mkdir(parents=True, exist_ok=True)

    def _meta_path(self, session_id: str, turn_id: str) -> Path:
        d = self.checkpoint_root / _safe_ref_part(session_id) / _safe_ref_part(turn_id)
        d.mkdir(parents=True, exist_ok=True)
        return d / "meta.json"

    def _git_shadow_write_tree(self, git_root: Path, ref_name: str) -> str:
        """Write complete working-tree snapshot into a private Git ref without touching `.git/index`."""
        idx_file = git_root / ".git" / "antigravity_v2_shadow_idx"
        env = dict(os.environ, GIT_INDEX_FILE=str(idx_file))
        try:
            if idx_file.exists():
                idx_file.unlink()
            # Seed index from HEAD if repo has commits, then overlay working tree
            head_ok = _git_run(["rev-parse", "--verify", "HEAD"], cwd=str(git_root), capture_output=True)
            if head_ok.returncode == 0:
                _git_run(["read-tree", "HEAD"], cwd=str(git_root), env=env, check=True, capture_output=True)
            _git_run(["add", "-A"], cwd=str(git_root), env=env, check=True, capture_output=True)
            tree = _git_run(
                ["write-tree"],
                cwd=str(git_root),
                env=env,
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
            _git_run(
                ["update-ref", ref_name, tree],
                cwd=str(git_root),
                check=True,
                capture_output=True,
            )
            return tree
        finally:
            if idx_file.exists():
                try:
                    idx_file.unlink()
                except OSError:
                    pass

    def capture_before(
        self,
        session_id: str,
        turn_id: str,
        workspace_dir: str | Path,
        *,
        candidate_files: list[str] | None = None,
    ) -> dict[str, Any]:
        ws = Path(workspace_dir).resolve()
        git_root = detect_git_root(ws)
        meta_file = self._meta_path(session_id, turn_id)
        now = time.time()

        if git_root is not None:
            ref = f"refs/antigravity/v2/{_safe_ref_part(session_id)}/{_safe_ref_part(turn_id)}/before"
            tree = self._git_shadow_write_tree(git_root, ref)
            meta = {
                "session_id": session_id,
                "turn_id": turn_id,
                "mode": "shadow_git",
                "workspace_dir": str(git_root),
                "before_ref": ref,
                "before_tree": tree,
                "after_ref": "",
                "after_tree": "",
                "files": [],
                "created_at": now,
            }
            meta_file.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
            return meta

        # Non-Git fallback: snapshot candidate files before mutation
        snap_dir = meta_file.parent / "before"
        snap_dir.mkdir(parents=True, exist_ok=True)
        recorded: dict[str, dict[str, Any]] = {}
        for fp in candidate_files or []:
            p = Path(fp).resolve()
            rel = str(p)
            key = hashlib.sha1(rel.encode("utf-8")).hexdigest()[:16]
            if p.exists() and p.is_file():
                dst = snap_dir / key
                shutil.copy2(p, dst)
                recorded[rel] = {"existed": True, "backup": str(dst)}
            else:
                recorded[rel] = {"existed": False, "backup": ""}

        meta = {
            "session_id": session_id,
            "turn_id": turn_id,
            "mode": "file_snapshot",
            "workspace_dir": str(ws),
            "before_files": recorded,
            "after_files": {},
            "files": list(recorded.keys()),
            "created_at": now,
        }
        meta_file.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return meta

    def capture_after(
        self,
        session_id: str,
        turn_id: str,
        *,
        touched_files: list[str] | None = None,
    ) -> dict[str, Any]:
        meta_file = self._meta_path(session_id, turn_id)
        if not meta_file.exists():
            return {"ok": False, "error": "checkpoint_before_missing"}
        meta = json.loads(meta_file.read_text(encoding="utf-8"))

        if meta["mode"] == "shadow_git":
            git_root = Path(meta["workspace_dir"])
            ref = f"refs/antigravity/v2/{_safe_ref_part(session_id)}/{_safe_ref_part(turn_id)}/after"
            tree = self._git_shadow_write_tree(git_root, ref)
            diff_names = _git_run(
                ["diff-tree", "--name-only", "-r", meta["before_tree"], tree],
                cwd=str(git_root),
                capture_output=True,
                text=True,
                timeout=5,
            ).stdout.strip().splitlines()
            meta["after_ref"] = ref
            meta["after_tree"] = tree
            meta["files"] = [x.strip() for x in diff_names if x.strip()]
            meta_file.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
            return meta

        # Non-Git fallback: record after-state copies for unified `git diff --no-index`
        after_dir = meta_file.parent / "after"
        after_dir.mkdir(parents=True, exist_ok=True)
        before_files = meta.get("before_files") or {}
        all_paths = list(dict.fromkeys(list(before_files.keys()) + [str(Path(f).resolve()) for f in (touched_files or [])]))
        after_files: dict[str, dict[str, Any]] = {}
        for rel in all_paths:
            p = Path(rel)
            key = hashlib.sha1(rel.encode("utf-8")).hexdigest()[:16]
            if rel not in before_files:
                before_files[rel] = {"existed": False, "backup": ""}
            if p.exists() and p.is_file():
                dst = after_dir / key
                shutil.copy2(p, dst)
                after_files[rel] = {"existed": True, "backup": str(dst)}
            else:
                after_files[rel] = {"existed": False, "backup": ""}
        meta["before_files"] = before_files
        meta["after_files"] = after_files
        meta["files"] = all_paths
        meta_file.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return meta

    def get_turn_diff_and_hunks(self, session_id: str, turn_id: str) -> dict[str, Any]:
        meta_file = self._meta_path(session_id, turn_id)
        if not meta_file.exists():
            return {"ok": False, "error": "checkpoint_not_found", "hunks": []}
        meta = json.loads(meta_file.read_text(encoding="utf-8"))

        if meta["mode"] == "shadow_git":
            if not meta.get("after_tree"):
                return {"ok": True, "mode": "shadow_git", "files": [], "diff": "", "hunks": []}
            git_root = Path(meta["workspace_dir"])
            diff = _git_run(
                ["diff-tree", "-p", "--no-ext-diff", "--no-color", meta["before_tree"], meta["after_tree"]],
                cwd=str(git_root),
                capture_output=True,
                text=True,
                timeout=10,
            ).stdout
            hunks = parse_unified_diff_hunks(diff)
            return {
                "ok": True,
                "mode": "shadow_git",
                "workspace_dir": str(git_root),
                "files": meta.get("files") or [],
                "diff": diff,
                "hunks": hunks,
            }

        # Non-Git unified diff via `git diff --no-index`
        diffs: list[str] = []
        ws = Path(meta["workspace_dir"])
        for rel in meta.get("files") or []:
            binfo = (meta.get("before_files") or {}).get(rel) or {}
            ainfo = (meta.get("after_files") or {}).get(rel) or {}
            bpath = binfo.get("backup") if binfo.get("existed") else "/dev/null"
            apath = ainfo.get("backup") if ainfo.get("existed") else "/dev/null"
            if bpath == "/dev/null" and apath == "/dev/null":
                continue
            r = _git_run(
                ["diff", "--no-index", "--no-ext-diff", "--no-color", bpath, apath],
                capture_output=True,
                text=True,
                timeout=5,
            )
            raw = r.stdout
            if not raw:
                continue
            try:
                rel_disp = str(Path(rel).relative_to(ws))
            except ValueError:
                rel_disp = Path(rel).name
            # Rewrite temp backup paths to workspace-relative path so `git apply -R` works directly!
            norm = raw.replace(f"a{bpath}", f"a/{rel_disp}").replace(f"b{apath}", f"b/{rel_disp}")
            norm = norm.replace(bpath, rel_disp).replace(apath, rel_disp)
            diffs.append(norm)
        full_diff = "\n".join(diffs)
        return {
            "ok": True,
            "mode": "file_snapshot",
            "workspace_dir": str(ws),
            "files": meta.get("files") or [],
            "diff": full_diff,
            "hunks": parse_unified_diff_hunks(full_diff),
        }

    def revert_hunk(self, workspace_dir: str | Path, patch_text: str) -> dict[str, Any]:
        """Atomically reverse-apply a single unified diff Hunk (touch-friendly in both modes)."""
        ws = Path(workspace_dir).resolve()
        if not ws.exists() or not patch_text.strip():
            return {"ok": False, "error": "invalid_workspace_or_patch"}
        r = _git_run(
            ["apply", "-R", "--whitespace=nowarn", "-"],
            cwd=str(ws),
            input=patch_text,
            capture_output=True,
            text=True,
            timeout=10,
        )
        if r.returncode != 0:
            return {"ok": False, "error": (r.stderr or r.stdout or "git apply -R failed").strip()[:400]}
        return {"ok": True}

    def revert_turn(self, session_id: str, turn_id: str) -> dict[str, Any]:
        """Revert ONLY the files modified during `(session_id, turn_id)` without clobbering unrelated edits."""
        meta_file = self._meta_path(session_id, turn_id)
        if not meta_file.exists():
            return {"ok": False, "error": "checkpoint_not_found"}
        meta = json.loads(meta_file.read_text(encoding="utf-8"))

        if meta["mode"] == "shadow_git":
            git_root = Path(meta["workspace_dir"])
            before_tree = meta["before_tree"]
            changed_files = meta.get("files") or []
            if not changed_files:
                return {"ok": True, "reverted_files": []}
            # Check which files existed in before_tree vs newly created in this turn
            reverted: list[str] = []
            for rel in changed_files:
                exists_before = _git_run(
                    ["cat-file", "-e", f"{before_tree}:{rel}"],
                    cwd=str(git_root),
                    capture_output=True,
                ).returncode == 0
                target = git_root / rel
                if exists_before:
                    blob = _git_run(
                        ["show", f"{before_tree}:{rel}"],
                        cwd=str(git_root),
                        check=True,
                        capture_output=True,
                    ).stdout
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(blob)
                else:
                    if target.exists():
                        target.unlink()
                reverted.append(rel)
            return {"ok": True, "mode": "shadow_git", "reverted_files": reverted}

        # Non-Git fallback revert
        reverted = []
        for rel, binfo in (meta.get("before_files") or {}).items():
            target = Path(rel)
            if binfo.get("existed") and binfo.get("backup") and Path(binfo["backup"]).exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(binfo["backup"], target)
                reverted.append(rel)
            elif not binfo.get("existed") and target.exists():
                target.unlink()
                reverted.append(rel)
        return {"ok": True, "mode": "file_snapshot", "reverted_files": reverted}

    def list_session_checkpoints(self, session_id: str) -> list[dict[str, Any]]:
        sdir = self.checkpoint_root / _safe_ref_part(session_id)
        if not sdir.exists():
            return []
        items: list[dict[str, Any]] = []
        for mf in sorted(sdir.glob("*/meta.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            try:
                m = json.loads(mf.read_text(encoding="utf-8"))
                diff_info = self.get_turn_diff_and_hunks(session_id, m["turn_id"])
                items.append({
                    "turn_id": m["turn_id"],
                    "mode": m["mode"],
                    "workspace_dir": m["workspace_dir"],
                    "created_at": m.get("created_at", 0),
                    "files": m.get("files") or [],
                    "hunks": diff_info.get("hunks") or [],
                })
            except Exception:
                continue
        return items
