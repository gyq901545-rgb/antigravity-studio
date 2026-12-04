"""Cross-engine handoff compiler: salted fences, Stale-Read Elision, TASK_PIN, and disk diff."""

from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
from pathlib import Path
from typing import Any

from ..config import SHADOW_GIT_BLACKLIST

# Line-anchored regex with backreference `\1` to require exact matching dynamic nonce.
_HANDOFF_RE = re.compile(
    r"(?ms)^<<<AGY_HANDOFF_V1\s+nonce=([0-9a-f]{8})\s+seq=\d+\.\.\d+>>>\n"
    r".*?"
    r"^<<<END_AGY_HANDOFF_V1\s+nonce=\1>>>\n?",
)

_WRITE_TOOLS = frozenset({"write_file", "edit_file", "patch_file", "delete_file"})
_READ_TOOLS = frozenset({"read_file", "t_read"})


def build_task_pin(
    *,
    goal: str = "",
    modified_files: list[str] | None = None,
    last_error: str = "",
    dead_ends: list[str] | None = None,
) -> str:
    """Compact structured TASK_PIN block injected on cross-engine handoff."""
    lines = ["[TASK_PIN]"]
    if goal:
        lines.append(f"- Goal: {goal.strip()[:300]}")
    if modified_files:
        uniq = list(dict.fromkeys(str(x) for x in modified_files if x))[:20]
        lines.append(f"- Modified files: {', '.join(uniq)}")
    if last_error:
        lines.append(f"- Last error: {last_error.strip()[:300]}")
    if dead_ends:
        lines.append("- Dead ends (do not retry): " + "; ".join(x.strip()[:120] for x in dead_ends[:6]))
    return "\n".join(lines)


def _is_blacklisted_root(path: str | Path) -> bool:
    try:
        resolved = str(Path(path).resolve())
    except OSError:
        return True
    return resolved in SHADOW_GIT_BLACKLIST


def collect_workspace_diff_stat(cwd: str | Path | None) -> str:
    """Safely collect concise git status/diff stat, refusing blacklisted roots."""
    if not cwd:
        return ""
    p = Path(cwd)
    if not p.exists() or not p.is_dir():
        return ""
    _safe_git = (
        "git",
        "-c", "core.fsmonitor=false",
        "-c", "core.hooksPath=/dev/null",
        "-c", "diff.external=",
        "-c", "core.pager=cat",
        "-c", "protocol.ext.allow=never",
    )
    try:
        top = subprocess.run(
            [*_safe_git, "rev-parse", "--show-toplevel"],
            cwd=str(p),
            capture_output=True,
            text=True,
            timeout=3,
        )
        if top.returncode != 0:
            return ""
        root = top.stdout.strip()
        if not root or _is_blacklisted_root(root):
            return ""
        st = subprocess.run(
            [*_safe_git, "status", "--short"],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=3,
        )
        df = subprocess.run(
            [*_safe_git, "diff", "--no-ext-diff", "--stat"],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=3,
        )
        parts = []
        if st.stdout.strip():
            lines = st.stdout.strip().splitlines()[:30]
            parts.append("git status:\n" + "\n".join(lines))
        if df.stdout.strip():
            lines = df.stdout.strip().splitlines()[:25]
            parts.append("git diff --stat:\n" + "\n".join(lines))
        return "\n".join(parts)
    except Exception:
        return ""


def build_acp_handoff_fence(
    *,
    seq_start: int,
    seq_end: int,
    summary: str,
    task_pin: str = "",
    diff_stat: str = "",
    nonce: str | None = None,
) -> str:
    """Build pure-text salted handoff fence (zero XML tags, immune to source self-match)."""
    salt = (nonce or secrets.token_hex(4)).lower()[:8]
    body_parts = []
    if task_pin.strip():
        body_parts.append(task_pin.strip())
    if diff_stat.strip():
        body_parts.append("[WORKSPACE_DISK_STATE]\n" + diff_stat.strip())
    if summary.strip():
        body_parts.append("[INCREMENTAL_SUMMARY]\n" + summary.strip())
    body = "\n\n".join(body_parts).strip()
    return (
        f"<<<AGY_HANDOFF_V1 nonce={salt} seq={int(seq_start)}..{int(seq_end)}>>>\n"
        f"{body}\n"
        f"<<<END_AGY_HANDOFF_V1 nonce={salt}>>>\n"
    )


def strip_acp_handoff_fences(text: str) -> str:
    """Deterministically strip only valid salted handoff blocks (never truncates literal source code)."""
    if not text or "<<<AGY_HANDOFF_V1 " not in text:
        return text
    return _HANDOFF_RE.sub("", text).lstrip("\n")


def _extract_tool_path(args: Any) -> str:
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except Exception:
            return ""
    if not isinstance(args, dict):
        return ""
    for k in ("path", "Path", "file", "file_path", "target"):
        val = args.get(k)
        if isinstance(val, str) and val.strip():
            return os.path.normpath(val.strip())
    return ""


def elide_stale_reads(
    messages: list[dict[str, Any]],
    *,
    min_chars: int = 800,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Cache-aligned Stale-Read Elision (call ONLY at model-switch / compaction boundaries).

    Any `read_file` tool result whose target file path is later edited/written OR re-read
    is collapsed to a single-line tombstone, saving 40-60% context in long refactors.
    """
    # Map call_id -> (msg_idx, tool_name, target_path)
    call_meta: dict[str, tuple[int, str, str]] = {}
    # Track last mutation/read message index per file path
    latest_touch_idx: dict[str, int] = {}

    for idx, msg in enumerate(messages):
        if msg.get("role") == "assistant":
            for tc in msg.get("tool_calls") or []:
                cid = str(tc.get("id") or "")
                fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
                name = str(fn.get("name") or tc.get("name") or "")
                args = fn.get("arguments") if "arguments" in fn else tc.get("args")
                path = _extract_tool_path(args)
                if cid and path:
                    call_meta[cid] = (idx, name, path)
                if path and (name in _WRITE_TOOLS or name in _READ_TOOLS):
                    latest_touch_idx[path] = idx
        elif msg.get("role") == "tool":
            cid = str(msg.get("tool_call_id") or "")
            name = str(msg.get("name") or "")
            if cid in call_meta:
                _, cname, path = call_meta[cid]
                if cname in _WRITE_TOOLS or cname in _READ_TOOLS:
                    latest_touch_idx[path] = max(latest_touch_idx.get(path, -1), idx)
            elif name in _READ_TOOLS and msg.get("path"):
                path = os.path.normpath(str(msg["path"]))
                latest_touch_idx[path] = max(latest_touch_idx.get(path, -1), idx)

    out: list[dict[str, Any]] = []
    elided_count = 0
    saved_chars = 0

    for idx, msg in enumerate(messages):
        if msg.get("role") != "tool":
            out.append(msg)
            continue
        content = msg.get("content")
        if not isinstance(content, str) or len(content) < min_chars:
            out.append(msg)
            continue
        cid = str(msg.get("tool_call_id") or "")
        info = call_meta.get(cid)
        if info is None:
            out.append(msg)
            continue
        call_idx, tool_name, path = info
        if tool_name not in _READ_TOOLS:
            out.append(msg)
            continue
        latest = latest_touch_idx.get(path, -1)
        # Superseded if a strictly later step touched/re-read this same path
        if latest > idx and latest > call_idx:
            tombstone = f"[Elided: stale read of {path} ({len(content)} chars), superseded at msg #{latest}]"
            cloned = dict(msg)
            cloned["content"] = tombstone
            out.append(cloned)
            elided_count += 1
            saved_chars += len(content) - len(tombstone)
        else:
            out.append(msg)

    return out, {"elided_count": elided_count, "saved_chars": saved_chars}
