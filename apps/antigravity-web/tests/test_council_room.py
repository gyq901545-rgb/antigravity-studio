"""Tests for Live Multi-Model Council Room (AG-UI JSONL persistence, runner & Studio UI)."""
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = Path(__file__).resolve().parent
for _p in (str(ROOT), str(TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from _frontend_helpers import (
    load_edition_html,
    resolve_chrome_executable,
    studio_bundle_text,
    studio_bundle_url,
)
from services import council_service


def test_council_service_two_round_synthesis_and_followup(tmp_path, monkeypatch):
    calls = []

    def fake_stream(provider, model, messages, *, effort=None, timeout=150, should_stop=None, on_delta=None, on_think=None):
        calls.append((provider["id"], model, len(messages)))
        if on_think:
            on_think(f"think-{model}")
        if on_delta:
            on_delta(f"[{model}] 第一段。")
            on_delta("第二段结论。")
        return (
            f"[{model}] 第一段。第二段结论。",
            f"think-{model}",
            {"prompt_tokens": 120, "completion_tokens": 80, "total_tokens": 200},
        )

    monkeypatch.setattr(council_service, "_call_provider_streaming", fake_stream)
    provs = [
        {"id": "p1", "name": "ProviderA", "models": ["m-alpha", "m-beta"]},
        {"id": "p2", "name": "ProviderB", "models": ["m-gamma"]},
    ]
    cid = council_service.start_council(
        str(tmp_path),
        provs,
        topic="如何设计零闪烁多模型讨论室？",
        targets=[
            {"provider": "p1", "model": "m-alpha"},
            {"provider": "p2", "model": "m-gamma"},
        ],
        rounds=2,
        preset="redblue",
        synthesize=True,
    )

    deadline = time.time() + 5.0
    while time.time() < deadline:
        snap = council_service.get_council_snapshot(str(tmp_path), cid)
        if snap and snap["status"] == "done":
            break
        time.sleep(0.05)

    snap = council_service.get_council_snapshot(str(tmp_path), cid)
    assert snap is not None and snap["status"] == "done"
    assert len(snap["rounds"]) == 3  # R1 independent + R2 critique + R3 chairman synthesis
    assert snap["rounds"][0]["kind"] == "independent"
    assert snap["rounds"][1]["kind"] == "critique"
    assert snap["rounds"][2]["kind"] == "synthesis"
    assert snap["totalTokens"] == 1000  # 5 calls * 200 tokens
    assert len(council_service.list_councils(str(tmp_path))) == 1

    # Follow-up targeting only m2
    nxt = council_service.followup_council(
        str(tmp_path),
        provs,
        cid,
        prompt="请单独评估平板端内存占用",
        target_ids=["m2"],
    )
    assert nxt == 4
    deadline = time.time() + 5.0
    while time.time() < deadline:
        snap = council_service.get_council_snapshot(str(tmp_path), cid)
        if snap and snap["status"] == "done" and len(snap["rounds"]) == 4:
            break
        time.sleep(0.05)
    assert len(snap["rounds"]) == 4
    assert snap["rounds"][3]["kind"] == "followup"
    assert list(snap["rounds"][3]["members"].keys()) == ["m2"]


def test_council_mid_round_interjection_injected_into_round2(tmp_path, monkeypatch):
    import threading
    r1_gate = threading.Event()
    seen_r2_prompts = []

    def fake_stream(provider, model, messages, *, effort=None, timeout=150, should_stop=None, on_delta=None, on_think=None):
        if len(messages) == 2:
            r1_gate.wait(timeout=3.0)
        else:
            seen_r2_prompts.append(messages[-1]["content"])
        if on_delta:
            on_delta(f"ok-{model}")
        return f"ok-{model}", "", {"total_tokens": 50}

    monkeypatch.setattr(council_service, "_call_provider_streaming", fake_stream)
    provs = [
        {"id": "p1", "name": "A", "models": ["m1"]},
        {"id": "p2", "name": "B", "models": ["m2"]},
    ]
    cid = council_service.start_council(
        str(tmp_path), provs, topic="架构对比",
        targets=[{"provider": "p1", "model": "m1"}, {"provider": "p2", "model": "m2"}],
        rounds=2, synthesize=False,
    )
    time.sleep(0.08)
    res = council_service.interject_council(str(tmp_path), provs, cid, text="重点比较内存上限", mode="queue")
    assert res["ok"] and res["action"] == "queued"
    r1_gate.set()

    deadline = time.time() + 5.0
    while time.time() < deadline:
        snap = council_service.get_council_snapshot(str(tmp_path), cid)
        if snap and snap["status"] == "done":
            break
        time.sleep(0.05)

    snap = council_service.get_council_snapshot(str(tmp_path), cid)
    assert snap["status"] == "done"
    assert len(snap["interjections"]) == 1
    assert any("重点比较内存上限" in p for p in seen_r2_prompts), seen_r2_prompts
    assert "已融入用户插话" in snap["rounds"][1]["label"]


def test_council_room_chromium_e2e():
    chrome = resolve_chrome_executable()
    assert chrome, "Chromium executable required"
    from playwright.sync_api import sync_playwright

    html = load_edition_html("index.html", root=ROOT)
    bundle_url = studio_bundle_url(root=ROOT)
    static_files = {
        "/static/studio/studio.css": ("text/css", (ROOT / "static/studio/studio.css").read_text(encoding="utf-8")),
        "/static/base.css": ("text/css", (ROOT / "static/base.css").read_text(encoding="utf-8")),
        "/static/themes.css": ("text/css", (ROOT / "static/themes.css").read_text(encoding="utf-8")),
        "/static/studio/studio-ui.js": ("application/javascript", (ROOT / "static/studio/studio-ui.js").read_text(encoding="utf-8")),
        "/static/model-dispatch.js": ("application/javascript", (ROOT / "static/model-dispatch.js").read_text(encoding="utf-8")),
        "/static/model-selection.js": ("application/javascript", (ROOT / "static/model-selection.js").read_text(encoding="utf-8")),
        "/static/task-spaces.js": ("application/javascript", (ROOT / "static/task-spaces.js").read_text(encoding="utf-8")),
        "/static/account-quota.js": ("application/javascript", (ROOT / "static/account-quota.js").read_text(encoding="utf-8")),
        bundle_url: ("application/javascript", studio_bundle_text(root=ROOT)),
    }

    sample_snap = {
        "councilId": "c_demo_001",
        "topic": "评估新架构并发稳定性",
        "preset": "redblue",
        "roundsPlanned": 2,
        "status": "done",
        "currentRound": 2,
        "totalTokens": 1480,
        "lastSeq": 12,
        "members": [
            {"id": "m1", "provider": "p1", "model": "gpt-6.1-sol", "label": "GPT 6.1", "role": "正方主建派"},
            {"id": "m2", "provider": "p2", "model": "claude-sonnet", "label": "Claude Sonnet", "role": "红队挑刺官"},
        ],
        "rounds": [
            {
                "round": 1, "kind": "independent", "label": "第 1 轮 · 独立初见", "prompt": "评估新架构并发稳定性",
                "members": {
                    "m1": {"memberId": "m1", "status": "done", "text": "建议采用分片事件流。", "durationMs": 1250, "tokens": 620},
                    "m2": {"memberId": "m2", "status": "done", "text": "需防范断线重连重复追加。", "durationMs": 1480, "tokens": 540},
                },
            },
            {
                "round": 2, "kind": "synthesis", "label": "主席裁决 · GPT 6.1", "prompt": "",
                "members": {
                    "m1": {"memberId": "m1", "status": "done", "text": "最终拍板：使用 seq 幂等去重 + rAF 合批更新。", "durationMs": 920, "tokens": 320},
                },
            },
        ],
    }

    followups = []
    errors = []
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=str(chrome), headless=True, args=["--no-sandbox"])
        try:
            page = browser.new_page(viewport={"width": 1180, "height": 800})
            page.on("pageerror", lambda e: errors.append(str(e)))

            def hr(route):
                path = "/" + route.request.url.split("://", 1)[-1].split("/", 1)[-1].split("?", 1)[0]
                if path in ("/", "/index.html"):
                    return route.fulfill(status=200, content_type="text/html; charset=utf-8", body=html)
                if path in static_files:
                    ct, body = static_files[path]
                    return route.fulfill(status=200, content_type=ct, body=body)
                if path.startswith("/static/") or path == "/manifest.json":
                    return route.fulfill(status=200, content_type="text/plain", body="")
                if path == "/api/bootstrap":
                    return route.fulfill(json={
                        "settings": {},
                        "models": [{"id": "gemini-4-neon-medium", "name": "Gemini 4 Neon"}],
                        "providers": [{"id": "p1", "name": "RelayA", "models": ["gpt-6.1-sol", "claude-sonnet"]}],
                        "sessions": [{"sessionId": "s1", "title": "Test"}],
                        "config": [{"id": "mode", "current": "default"}],
                        "modes": {"availableModes": [{"id": "default", "name": "default"}]},
                    })
                if path == "/api/councils":
                    return route.fulfill(json={"ok": True, "councils": [{
                        "councilId": "c_demo_001", "topic": sample_snap["topic"], "status": "done",
                        "currentRound": 2, "roundsPlanned": 2, "doneCount": 2, "memberCount": 2,
                        "members": sample_snap["members"], "totalTokens": 1480,
                    }]})
                if path == "/api/councils/snapshot":
                    return route.fulfill(json={"ok": True, "council": sample_snap})
                if path == "/api/councils/followup":
                    followups.append(route.request.post_data_json or {})
                    return route.fulfill(json={"ok": True, "councilId": "c_demo_001", "round": 3})
                if path == "/api/councils/stream":
                    ev_done = json.dumps({"seq": 13, "ts": time.time(), "type": "COUNCIL_DONE", "status": "done"})
                    return route.fulfill(status=200, content_type="text/event-stream", body=f"id: 13\ndata: {ev_done}\n\n")
                return route.fulfill(json={"ok": True, "messages": []})

            page.route("**/*", hr)
            page.goto("http://127.0.0.1:4199/?t=x", wait_until="domcontentloaded")
            page.wait_for_selector("#councilTopBtn")
            page.click("#councilTopBtn")
            page.wait_for_selector("#councilModal.on")
            page.wait_for_selector(".cr-card[data-rcard='1:m1']")

            # Toggle side-by-side comparison layout
            page.click("#crLayoutBtn")
            assert page.get_attribute("#crArena", "data-layout") == "columns"

            # Filter by single member
            page.click("#crSeatBar .cr-seat[data-mid='m2']")
            assert page.locator(".cr-card[data-rcard='1:m1']").is_hidden()
            assert page.locator(".cr-card[data-rcard='1:m2']").is_visible()
            page.click("#crSeatBar .cr-seat[data-mid='m2']")

            # Follow-up interjection targeting @m2
            page.click("#crFuMentions .cr-mtag[data-mid='m2']")
            page.fill("#crFuInp", "再补充一下弱网断流怎么处理？")
            page.click("#crFollowupSend")
            page.wait_for_timeout(150)
            assert len(followups) == 1 and followups[0]["targetIds"] == ["m2"]

            # Quote synthesis back to main composer
            page.click("#crQuoteBackBtn")
            assert not page.locator("#councilModal").is_visible()
            assert "最终拍板" in page.input_value("#inp")

            # New council launcher form opens cleanly
            page.click("#councilTopBtn")
            page.wait_for_selector("#councilModal.on")
            page.click("#crNewBtn")
            page.wait_for_selector("#crTopicInp")
            assert page.locator("#crModelGrid .cr-mchip").count() == 2
            assert not errors, f"Page errors: {errors}"
        finally:
            browser.close()
