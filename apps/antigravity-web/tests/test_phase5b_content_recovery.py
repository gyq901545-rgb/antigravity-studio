"""Phase 5b Content Presentation & iPad Seamless Recovery tests:
- Micro-timeline tool cards (default collapsed, Lucide icons, tabular-nums duration, exit code badge,
  lazy fetch /api/tool-output?id=... breaking 200/300-char truncation + legacy history compatibility)
- Unified Diff cards for edit_file/write_file with green/red syntax highlighting, old/new line numbers,
  truncation notice, and workbench file / Git Diff linkage
- Print-grade code blocks (language label, unselectable tabular-nums line numbers, silent green-check
  copy without blocking toast, >28-line soft collapse/expand, independent horizontal scroll)
- Formulas & diagrams never buried inside collapsed thinking/tool blocks + fullscreen Lightbox (ESC/backdrop/close)
- iPad background/weak-network recovery (visibilitychange/pageshow/online/focus -> tail snapshot ->
  history calibration without duplicate text + top status bar refresh)
"""
import io
import json
from pathlib import Path
import re
import sys

from PIL import Image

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


def _sample_png_bytes():
    buf = io.BytesIO()
    Image.new("RGB", (120, 60), "#2563eb").save(buf, format="PNG")
    return buf.getvalue()


def test_phase5b_static_contracts_and_css_craft():
    studio_css = (ROOT / "static" / "studio" / "studio.css").read_text(encoding="utf-8")
    streaming_js = (ROOT / "frontend" / "src" / "modules" / "streaming.js").read_text(encoding="utf-8")
    rendering_js = (ROOT / "frontend" / "src" / "modules" / "rendering.js").read_text(encoding="utf-8")
    icons_js = (ROOT / "frontend" / "src" / "core" / "icons.js").read_text(encoding="utf-8")

    # No wildcard lucide import
    assert not re.search(r"import\s+\*\s+as\s+\w+\s+from\s+['\"]lucide['\"]", icons_js)
    for name in ("FileDiff", "FileCode", "Copy", "ChevronRight", "Brain", "ZoomIn", "ZoomOut"):
        assert name in icons_js

    # Print-grade code gutter must be unselectable & tabular-nums
    assert ".code-gutter" in studio_css
    assert "user-select: none;" in studio_css
    assert "font-variant-numeric: tabular-nums;" in studio_css
    # Lightbox modal animation must not use scale(0)
    assert ".ag-lb-shell" in studio_css
    assert "transform: scale(0.95);" in studio_css
    assert "@media (prefers-reduced-motion: reduce)" in studio_css

    # Unified iPad resume lifecycle hooks
    for ev in ("visibilitychange", "pageshow", "online", "focus"):
        assert ev in streaming_js
    assert "refreshRuntimeStatus" in streaming_js
    assert "/api/tool-output?id=" in streaming_js
    assert "CODE_COLLAPSE_THRESHOLD" in rendering_js


def test_phase5b_end_to_end_chromium_smoke():
    chrome = resolve_chrome_executable()
    assert chrome, "Chromium executable required for Phase 5b E2E smoke test"
    from playwright.sync_api import sync_playwright

    html = load_edition_html("index.html", root=ROOT)
    bundle_url = studio_bundle_url(root=ROOT)
    bundle_js = studio_bundle_text(root=ROOT)
    sample_png = _sample_png_bytes()

    mime_map = {
        ".css": "text/css; charset=utf-8",
        ".js": "application/javascript; charset=utf-8",
        ".woff2": "font/woff2",
        ".woff": "font/woff",
        ".ttf": "font/ttf",
    }

    long_output_body = "FULL_TOOL_OUTPUT_START\n" + ("A" * 900) + "\nFULL_TOOL_OUTPUT_END"
    long_code = "\n".join(f"line_{i:02d} = {i} * 2  # very_long_token_" + ("x" * 24) for i in range(1, 37))

    tool_output_fetches = []
    file_preview_fetches = []
    git_status_fetches = []
    runtime_fetches = []
    running_state = {"active": False, "live": None}
    session_messages_state = {
        "messages": [
            {"role": "user", "text": "运行测试并修改文件，同时给出公式与代码"},
            {
                "role": "assistant",
                "model": "gemini-3-pro",
                "think": "先检查单测日志，再修改 streaming.js 并验证。",
                "thinkSec": 2.3,
                "tools": [
                    {
                        "id": "tc_bash_ok",
                        "tool_call_id": "tc_bash_ok",
                        "title": "bash",
                        "args": json.dumps({"command": "pytest tests/test_image_lifecycle.py -q"}),
                        "status": "completed",
                        "duration_ms": 1420,
                        "exit_code": 0,
                        "result": "short 300-char summary",
                        "output_ref": "art_5b_full",
                        "output_url": "/api/tool-output?id=art_5b_full",
                    },
                    {
                        "id": "tc_bash_fail",
                        "tool_call_id": "tc_bash_fail",
                        "title": "bash",
                        "args": json.dumps({"command": "exit 7"}),
                        "status": "failed",
                        "duration_ms": 42,
                        "exit_code": 7,
                        "result": "boom (exit 7)",
                    },
                    {
                        "id": "tc_legacy",
                        "title": "legacy_search",
                        "status": "completed",
                        "result": "legacy summary only",
                    },
                    {
                        "id": "tc_edit_diff",
                        "tool_call_id": "tc_edit_diff",
                        "title": "edit_file",
                        "args": json.dumps({"path": "demo.py"}),
                        "status": "completed",
                        "duration_ms": 65,
                        "exit_code": 0,
                        "result": "Edited demo.py",
                        "diff": {
                            "path": "demo.py",
                            "created": False,
                            "added": 2,
                            "removed": 1,
                            "truncated": True,
                            "shownBytes": 120,
                            "totalBytes": 4096,
                            "diff": "--- a/demo.py\n+++ b/demo.py\n@@ -1,2 +1,3 @@\n a = 1\n-b = 2\n+b = 42\n+c = 3\n",
                        },
                    },
                ],
                "text": (
                    "核心推导公式：\n\n"
                    "$$\\int_0^{\\infty} e^{-x^2}\\,dx = \\frac{\\sqrt{\\pi}}{2}$$\n\n"
                    "配图展示：\n\n"
                    "![实验配图](/srv/antigravity-workspace/image-fixture/phase5b.png)\n\n"
                    "```python\n" + long_code + "\n```\n"
                ),
            },
        ]
    }

    with sync_playwright() as p:
        browser = p.chromium.launch(
            executable_path=str(chrome),
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        try:
            ctx = browser.new_context(viewport={"width": 1280, "height": 840}, service_workers="block")
            page = ctx.new_page()

            def handle_route(route):
                url = route.request.url
                path = "/" + url.split("://", 1)[-1].split("/", 1)[-1].split("?", 1)[0]
                if path in ("/", "/index.html"):
                    return route.fulfill(status=200, content_type="text/html; charset=utf-8", body=html)
                if path == bundle_url:
                    return route.fulfill(status=200, content_type="application/javascript; charset=utf-8", body=bundle_js)
                if path.startswith("/static/"):
                    asset = ROOT / path.lstrip("/")
                    if asset.is_file():
                        return route.fulfill(
                            status=200,
                            content_type=mime_map.get(asset.suffix, "application/octet-stream"),
                            body=asset.read_bytes(),
                        )
                    return route.fulfill(status=404, body="")
                if path == "/api/artifact/download":
                    return route.fulfill(status=200, content_type="image/png", body=sample_png)
                if path == "/api/tool-output":
                    tool_output_fetches.append(url)
                    return route.fulfill(json={
                        "ok": True,
                        "id": "art_5b_full",
                        "content": long_output_body,
                        "offset": 0,
                        "nextOffset": len(long_output_body),
                        "total": len(long_output_body),
                        "hasMore": False,
                    })
                if path == "/api/file/preview":
                    file_preview_fetches.append(url)
                    return route.fulfill(json={"ok": True, "content": "a = 1\nb = 42\nc = 3\n", "truncated": False})
                if path == "/api/git/status":
                    git_status_fetches.append(url)
                    return route.fulfill(json={
                        "ok": True, "root": "/srv/antigravity-web", "branch": "master",
                        "headSha": "63b1d3e", "isWorktree": False, "dirtyCount": 1, "files": [],
                    })
                if path == "/api/runtime":
                    runtime_fetches.append(url)
                    return route.fulfill(json={
                        "runtime": {"sandbox": False, "effort": "high"},
                        "workdir": "/srv/antigravity-web",
                        "colab": {
                            "activeCount": 1,
                            "sessions": [{"name": "t4-resume", "accelerator": "T4", "variant": "gpu", "running": True, "first_seen_at": 1733313000.0}],
                            "cloudCalibration": {"calibrated": False, "status": "local_only_uncalibrated", "note": "仅本机只读"},
                        },
                    })
                if path == "/api/running":
                    return route.fulfill(json={
                        "active": running_state["active"],
                        "live": running_state["live"],
                        "running": [{"sid": "s1", "elapsed": 12}] if running_state["active"] else [],
                    })
                if path == "/api/bootstrap":
                    return route.fulfill(json={
                        "providers": [],
                        "settings": {
                            "theme": "dark", "activeTheme": "dark", "themeMode": "manual",
                            "showThinking": True, "showTools": True, "markdown": True,
                            "fontSize": 15, "codeFontSize": 14, "readWidth": 720,
                        },
                        "slashCommands": [],
                        "config": [{"id": "mode", "current": "default"}],
                        "modes": {"availableModes": [{"id": "default", "name": "default"}]},
                        "models": [{"id": "gemini-3-pro", "name": "Gemini 3 Pro"}],
                        "sessions": [{"sessionId": "s1", "title": "Phase 5b 验收会话", "updatedAt": "2026-12-04T12:45:00Z"}],
                        "runtime": {"sandbox": False},
                        "workdir": "/srv/antigravity-web",
                        "colab": {"activeCount": 0, "sessions": []},
                        "account": {"email": "test@example.com", "slotId": "slot-1", "region": "direct", "regionShort": "US"},
                        "bootId": "boot-phase5b-test",
                    })
                if path in ("/api/session/load", "/api/transcript"):
                    msgs = session_messages_state["messages"]
                    return route.fulfill(json={"messages": msgs, "total": len(msgs), "start": 0, "hasMore": False, "usage": {}, "ctx": None})
                if path.startswith("/api/"):
                    return route.fulfill(json={"ok": True, "slots": [], "quotas": [], "rows": [], "total": {}, "subagents": []})
                return route.fulfill(status=200, body="")

            page.route("**/*", handle_route)
            page.goto("http://127.0.0.1:4199/?t=test-token-5b", wait_until="load")
            page.wait_for_selector(".tl-tool[data-tool-call-id='tc_bash_ok']")
            page.wait_for_selector("pre.code-pre.pg-code")
            page.wait_for_function("document.querySelector('img.ag-answer-image')?.dataset.agImageState === 'ready'")

            # 1. Micro-timeline tool cards: default collapsed, tabular-nums duration + exit_code + lazy fetch
            assert page.locator(".think.tl-think.collapsed").count() == 1
            assert page.locator(".toolres.tl-drawer.on").count() == 0
            assert len(tool_output_fetches) == 0, "Full tool output must only be fetched lazily on expand"

            bash_ok_txt = page.locator(".tl-tool[data-tool-call-id='tc_bash_ok']").inner_text()
            assert "1.42s" in bash_ok_txt and "0" in bash_ok_txt
            bash_fail_txt = page.locator(".tl-tool[data-tool-call-id='tc_bash_fail']").inner_text()
            assert "42ms" in bash_fail_txt and "exit 7" in bash_fail_txt

            # Expand tc_bash_ok -> fetches /api/tool-output?id=art_5b_full and shows >900 chars
            page.locator(".tl-tool[data-tool-call-id='tc_bash_ok']").click()
            page.wait_for_selector(".tl-fetch-bar.ok")
            assert len(tool_output_fetches) == 1 and "id=art_5b_full" in tool_output_fetches[0]
            drawer_text = page.locator(".tl-tool[data-tool-call-id='tc_bash_ok'] + .tl-drawer .tl-out-pre").inner_text()
            assert "FULL_TOOL_OUTPUT_START" in drawer_text and "FULL_TOOL_OUTPUT_END" in drawer_text

            # Backwards compatibility: legacy tool without output_url still expands cleanly
            legacy_tool = page.locator(".tl-tool", has_text="legacy_search")
            legacy_tool.click()
            assert "legacy summary only" in page.locator(".tl-item", has_text="legacy_search").locator(".tl-drawer").inner_text()

            # 2. Diff card: green/red highlighting, old/new line numbers, truncation notice, workbench linkage
            page.locator(".tl-tool[data-tool-call-id='tc_edit_diff']").click()
            page.wait_for_selector(".tl-diff-card")
            assert page.locator(".tl-diff-tbl tr.diff-add").count() == 2
            assert page.locator(".tl-diff-tbl tr.diff-del").count() == 1
            assert page.locator(".tl-diff-trunc").count() == 1
            # Check old/new line numbers
            del_ln = page.locator(".tl-diff-tbl tr.diff-del td.ln.old").inner_text().strip()
            add_lns = [el.inner_text().strip() for el in page.locator(".tl-diff-tbl tr.diff-add td.ln.new").all()]
            assert del_ln == "2" and add_lns == ["2", "3"]

            # Click "在工作台打开文件" -> opens #treePanel and fetches /api/file/preview?path=demo.py
            page.locator(".tl-diff-card [data-wb-open-file='demo.py']").click()
            page.wait_for_selector("#treePanel.on")
            assert any("path=demo.py" in u for u in file_preview_fetches)
            page.locator("#treePanel [data-close='treePanel']").click()

            # Click "查看 Git Diff" -> opens #wbPanel on diff tab and fetches /api/git/status
            page.locator(".tl-diff-card [data-wb-open-git-diff='demo.py']").click()
            page.wait_for_selector("#wbPanel.on .wbtab.on[data-wbt='diff']")
            assert len(git_status_fetches) >= 1
            page.locator("#wbPanel [data-close='wbPanel']").click()

            # 3. Print-grade code blocks: lang label, unselectable line numbers, silent copy (no toast), collapse/expand
            code_meta = page.evaluate("""() => {
                const pre = document.querySelector('pre.code-pre.pg-code');
                const gutter = pre.querySelector('.code-gutter');
                const scroll = pre.querySelector('.code-scroll');
                const code = pre.querySelector('code');
                const gCs = getComputedStyle(gutter);
                const sCs = getComputedStyle(scroll);
                return {
                    lang: pre.querySelector('.code-lang')?.textContent.trim(),
                    lines: Number(pre.dataset.lines),
                    gutterCount: gutter.querySelectorAll('span').length,
                    gutterUserSelect: gCs.userSelect || gCs.webkitUserSelect,
                    gutterTabular: gCs.fontVariantNumeric,
                    scrollOverflowX: sCs.overflowX,
                    collapsed: pre.classList.contains('code-collapsed'),
                    codeStartsClean: code.textContent.startsWith('line_01 ='),
                };
            }""")
            assert code_meta["lang"] == "python"
            assert code_meta["lines"] == 36 and code_meta["gutterCount"] == 36
            assert code_meta["gutterUserSelect"] == "none"
            assert "tabular-nums" in code_meta["gutterTabular"]
            assert code_meta["scrollOverflowX"] == "auto"
            assert code_meta["collapsed"] is True
            assert code_meta["codeStartsClean"] is True

            # Silent green-check copy without blocking toast
            page.locator("pre.code-pre.pg-code [data-copy]").click()
            page.wait_for_selector("pre.code-pre.pg-code [data-copy].copied")
            assert not page.evaluate("document.getElementById('toast').classList.contains('on')")

            # Expand & re-collapse >28-line code block
            fold_btn = page.locator("pre.code-pre.pg-code [data-code-fold]")
            assert "展开全部 36 行" in fold_btn.inner_text()
            fold_btn.click()
            assert not page.evaluate("document.querySelector('pre.code-pre.pg-code').classList.contains('code-collapsed')")
            assert "收起代码" in fold_btn.inner_text()
            fold_btn.click()
            assert page.evaluate("document.querySelector('pre.code-pre.pg-code').classList.contains('code-collapsed')")

            # 4. Formulas & images outside collapsed think/tools + fullscreen Lightbox + ESC close
            outside_ok = page.evaluate("""() => {
                const mw = document.querySelector('.bub .math-block-wrap');
                const img = document.querySelector('.bub img.ag-answer-image');
                return {
                    mathOutside: !!mw && !mw.closest('.think, .tools'),
                    imgOutside: !!img && !img.closest('.think, .tools'),
                };
            }""")
            assert outside_ok["mathOutside"] and outside_ok["imgOutside"]

            # Lightbox on display math -> opens, zoom works, ESC closes
            page.locator(".math-block-wrap[data-lightbox='math']").first.click()
            page.wait_for_selector("#agLightbox.on .ag-lb-math .katex-display")
            page.click("#agLbZoomIn")
            assert page.locator("#agLbPct").inner_text().strip() == "160%"
            page.keyboard.press("Escape")
            page.wait_for_function("!document.getElementById('agLightbox').classList.contains('on')")

            # Lightbox on ready answer image -> opens without disturbing image lifecycle state
            page.locator(".bub img.ag-answer-image").first.click()
            page.wait_for_selector("#agLightbox.on .ag-lb-img")
            assert page.evaluate("document.querySelector('.bub img.ag-answer-image').dataset.agImageState") == "ready"
            page.click("#agLbClose")
            page.wait_for_function("!document.getElementById('agLightbox').classList.contains('on')")

            # 5. iPad background / weak-network recovery: tail snapshot -> finish -> history calibration + status bar sync
            rt_before = len(runtime_fetches)
            running_state["active"] = True
            running_state["live"] = {
                "model": "gemini-3-pro",
                "elapsed": 14,
                "thinkSec": 4.2,
                "thinkChars": 320,
                "thinkTail": "正在推导第三问边界条件…",
                "tools": [{"id": "tc_bg_1", "title": "bash", "status": "running"}],
                "text": "后台实时尾部进度快照正文第一段。",
            }
            # Trigger online recovery (weak-network reconnect)
            res_active = page.evaluate("window.__AGY_TEST_HOOKS__.resumeVisibleSession('online', { force: true })")
            assert res_active["mode"] == "bg-tail-snapshot"
            page.wait_for_selector(".msg.a[data-bg-live='1'] .bg-sync-note")
            assert "后台实时尾部进度快照正文第一段" in page.locator(".msg.a[data-bg-live='1'] .bub").inner_text()
            assert len(runtime_fetches) > rt_before, "Resume must refresh top status bar via /api/runtime"
            assert page.evaluate("document.getElementById('rtPillBtn').classList.contains('running')") is True

            # Now simulate task finishing on server -> next resume/tick calibrates full history with zero duplicate bubbles
            running_state["active"] = False
            running_state["live"] = None
            session_messages_state["messages"] = session_messages_state["messages"] + [
                {"role": "assistant", "model": "gemini-3-pro", "text": "最终校准后的完整回复（无重复字）。"}
            ]
            res_done = page.evaluate("window.__AGY_TEST_HOOKS__.resumeVisibleSession('visibilitychange', { force: true })")
            assert res_done["mode"] == "history-calibrated"
            page.wait_for_function("!document.querySelector('.msg.a[data-bg-live=\"1\"]')")
            final_log_txt = page.locator("#log").inner_text()
            assert final_log_txt.count("最终校准后的完整回复（无重复字）。") == 1
            assert "后台实时尾部进度快照正文第一段" not in final_log_txt

            # Verify TOKEN never attached to window
            assert page.evaluate("'TOKEN' in window || '__TOKEN__' in window") is False
            ctx.close()
        finally:
            browser.close()
