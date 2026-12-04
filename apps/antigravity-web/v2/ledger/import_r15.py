"""One-way idempotent cold importer from r15 transcripts and crash-recovery JSONL reader."""

from __future__ import annotations

import ctypes
import gc
import json
import os
import time
from pathlib import Path
from typing import Any

from ..config import DATA_DIR
from .handoff import strip_acp_handoff_fences
from .schema import Event, make_ulid, verify_file_anchor
from .store import LedgerStore


def import_r15_transcripts(
    store: LedgerStore,
    *,
    data_dir: str | Path = DATA_DIR,
    limit: int | None = None,
) -> dict[str, int]:
    """Read-only, idempotent cold import of r15 `/transcripts/*.json` into `ledger_v2.db`.

    Never modifies or deletes any r15 files. Re-running produces zero duplicate events.
    """
    base = Path(data_dir)
    trans_dir = base / "transcripts"
    meta_file = base / "session_meta.json"
    meta: dict[str, Any] = {}
    if meta_file.exists():
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
        except Exception:
            meta = {}

    imported_sessions = 0
    imported_messages = 0
    skipped_sessions = 0

    if not trans_dir.exists():
        return {"imported_sessions": 0, "imported_messages": 0, "skipped_sessions": 0}

    files = sorted(trans_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    if limit is not None:
        files = files[: max(0, int(limit))]

    for fp in files:
        sid = fp.stem
        smeta = meta.get(sid) if isinstance(meta.get(sid), dict) else {}
        if smeta.get("deleted") or smeta.get("internal"):
            skipped_sessions += 1
            continue
        try:
            raw = json.loads(fp.read_text(encoding="utf-8"))
        except Exception:
            skipped_sessions += 1
            continue
        msgs = raw.get("messages") if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
        if not msgs:
            skipped_sessions += 1
            continue

        title = str(smeta.get("title") or "")
        store.ensure_session(
            sid,
            title=title,
            runtime="acp",
            meta={"legacy_imported": True, "pinned": bool(smeta.get("pinned"))},
        )
        imported_sessions += 1

        cur_turn_id = f"legacy_turn_{sid}_0"
        batch: list[Event] = []
        for idx, m in enumerate(msgs):
            if not isinstance(m, dict):
                continue
            role = str(m.get("role") or "")
            text = str(m.get("text") or m.get("content") or "")
            ts = float(m.get("ts") or time.time())
            model = str(m.get("model") or "")
            if role == "user":
                cur_turn_id = f"legacy_turn_{sid}_{idx}"
                clean_text = strip_acp_handoff_fences(text)
                batch.append(
                    Event(
                        kind="msg.user",
                        turn_id=cur_turn_id,
                        message_id=f"legacy_msg_{sid}_{idx}",
                        payload={"text": clean_text, "model": model},
                        source_key=f"legacy:r15:{sid}:{idx}",
                        source="legacy",
                        ts=ts,
                    )
                )
            elif role == "assistant":
                asst_mid = f"legacy_msg_{sid}_{idx}"
                batch.append(
                    Event(
                        kind="msg.final",
                        turn_id=cur_turn_id,
                        message_id=asst_mid,
                        payload={"status": "final", "text": text, "model": model},
                        source_key=f"legacy:r15:{sid}:{idx}",
                        source="legacy",
                        ts=ts,
                    )
                )

        imported_messages += store.append_events_batch(sid, batch)
        del raw, msgs, batch

    gc.collect()
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except Exception:
        pass

    return {
        "imported_sessions": imported_sessions,
        "imported_messages": imported_messages,
        "skipped_sessions": skipped_sessions,
    }


def recover_from_jsonl_anchor(
    jsonl_path: str | Path,
    anchor: dict[str, Any],
) -> dict[str, Any]:
    """Deterministic post-crash recovery from native `transcript_full.jsonl` using byte anchor.

    - Verifies `(byte_offset, head_64b_sha256, offset_prev_64b_sha256)`.
    - Drops any trailing incomplete/corrupt UTF-8 or JSON line cleanly (marks `truncated_tail=True`).
    - Strips salted `<<<AGY_HANDOFF_V1 ...>>>` blocks to prevent re-import echo bubbles.
    """
    p = Path(jsonl_path)
    if not p.exists():
        return {"anchor_valid": False, "mode": "missing", "records": [], "truncated_tail": False, "new_offset": 0}

    valid = verify_file_anchor(p, anchor)
    start_offset = int(anchor.get("byte_offset", 0)) if valid else 0
    mode = "exact" if valid else "lossy_full_reimport"

    raw_bytes = b""
    with open(p, "rb") as f:
        f.seek(start_offset)
        raw_bytes = f.read()

    truncated_tail = False
    if raw_bytes and not raw_bytes.endswith(b"\n"):
        # Drop incomplete trailing line from mid-write crash
        last_nl = raw_bytes.rfind(b"\n")
        if last_nl == -1:
            raw_bytes = b""
        else:
            raw_bytes = raw_bytes[: last_nl + 1]
        truncated_tail = True

    records: list[dict[str, Any]] = []
    consumed = 0
    for line_bytes in raw_bytes.splitlines(keepends=True):
        try:
            line = line_bytes.decode("utf-8").strip()
            if not line:
                consumed += len(line_bytes)
                continue
            obj = json.loads(line)
        except (UnicodeDecodeError, json.JSONDecodeError):
            truncated_tail = True
            break
        consumed += len(line_bytes)
        if isinstance(obj, dict):
            # Strip handoff fences from user prompts so they never duplicate in ledger
            for field in ("text", "content", "prompt"):
                if isinstance(obj.get(field), str):
                    obj[field] = strip_acp_handoff_fences(obj[field])
            records.append(obj)

    return {
        "anchor_valid": valid,
        "mode": mode,
        "records": records,
        "truncated_tail": truncated_tail,
        "new_offset": start_offset + consumed,
    }
