"""Regression tests for Studio dual-edition routing, CheckpointManager.revert_hunk, and reasoning_details."""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import providers as P
import server as S
from _frontend_helpers import load_edition_runtime_view, studio_bundle_url


def test_extract_delta_thinking_reasoning_details() -> None:
    d1 = {"reasoning_details": [{"type": "reasoning.text", "text": "step 1 "}, {"summary": "step 2"}]}
    out = P._extract_delta_thinking(d1)
    assert "step 1" in out and "step 2" in out
    assert P._extract_delta_thinking({"reasoning_content": "abc"}) == "abc"


def test_checkpoint_single_hunk_revert(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    store_dir = tmp_path / "ckpts"
    f = ws / "demo.py"
    f.write_text("\n".join(f"x_{i} = {i}" for i in range(1, 25)) + "\n", encoding="utf-8")

    cm = S.CheckpointManager(store_dir=str(store_dir), roots=[str(ws)])
    snap = cm.begin("sid_hunk")

    lines = f.read_text(encoding="utf-8").splitlines()
    lines[1] = "x_2 = 222"
    lines[20] = "x_21 = 2121"
    f.write_text("\n".join(lines) + "\n", encoding="utf-8")

    ckpt = cm.finish(snap, "sid_hunk")
    assert ckpt is not None and len(ckpt["files"]) == 1
    diff_txt = ckpt["files"][0]["diff"]
    raw = diff_txt.splitlines()
    starts = [i for i, ln in enumerate(raw) if ln.startswith("@@ ")]
    assert len(starts) == 2

    # Revert ONLY first hunk
    hunk1 = "\n".join(raw[starts[0]:starts[1]])
    res = cm.revert_hunk(ckpt["id"], ckpt["files"][0]["rel"], hunk1)
    assert res["ok"] is True

    after = f.read_text(encoding="utf-8")
    assert "x_2 = 2\n" in after
    assert "x_21 = 2121\n" in after


def test_studio_and_classic_files_exist_and_wired() -> None:
    assert (ROOT / "index.html").is_file()
    assert (ROOT / "index_classic.html").is_file()
    assert (ROOT / "static/studio/studio.css").is_file()
    assert (ROOT / "static/studio/studio-ui.js").is_file()
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    runtime_src = load_edition_runtime_view("index.html", root=ROOT)
    assert "/static/studio/studio.css" in html
    assert "/static/studio/studio-ui.js" in html
    assert studio_bundle_url(ROOT) in html
    assert "/api/checkpoint/revert_hunk" in runtime_src
    assert "st-inline-update" in runtime_src
    classic = (ROOT / "index_classic.html").read_text(encoding="utf-8")
    assert "toStudioBtn" in classic
