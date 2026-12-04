"""Phase 5a Studio UI tests: Theme Studio, Material You, Status Bar, Custom Tags, Lucide & Floating UI."""
import json
from pathlib import Path
import re
import subprocess
import sys

import pytest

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


def test_lucide_tree_shaken_and_floating_ui_bundled():
    pkg = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
    all_deps = {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})}
    assert "lucide" in all_deps, "lucide must be installed in package.json"
    assert "@floating-ui/dom" in all_deps, "@floating-ui/dom must be installed in package.json"

    # Strictly forbid wildcard `import * as ... from 'lucide'` anywhere in frontend/src
    for js_file in (ROOT / "frontend" / "src").rglob("*.js"):
        src = js_file.read_text(encoding="utf-8")
        assert not re.search(r"import\s+\*\s+as\s+\w+\s+from\s+['\"]lucide['\"]", src), (
            f"Wildcard lucide import forbidden in {js_file}"
        )

    # Verify esbuild metafile proves lucide tree-shaking and @floating-ui/dom inclusion
    script = r"""
    const esbuild = require('esbuild');
    const path = require('path');
    (async () => {
      const res = await esbuild.build({
        entryPoints: [path.resolve('frontend/src/boot.js')],
        bundle: true,
        write: false,
        metafile: true,
        format: 'iife',
        target: ['es2020', 'safari15'],
      });
      const out = Object.values(res.metafile.outputs)[0];
      const emitted = Object.entries(out.inputs).filter(([, info]) => info.bytesInOutput > 0).map(([k]) => k);
      const lucideIcons = emitted.filter(k => k.includes('node_modules/lucide/') && k.includes('/icons/'));
      const floating = emitted.filter(k => k.includes('node_modules/@floating-ui/dom/'));
      console.log(JSON.stringify({ totalEmitted: emitted.length, lucideIconCount: lucideIcons.length, floatingCount: floating.length }));
    })().catch((e) => { console.error(e); process.exit(1); });
    """
    cp = subprocess.run(["node", "-e", script], cwd=str(ROOT), capture_output=True, text=True, check=True)
    meta = json.loads(cp.stdout.strip())
    assert 10 <= meta["lucideIconCount"] <= 80, f"Expected tree-shaken lucide icon count, got {meta}"
    assert meta["floatingCount"] >= 1, f"Expected @floating-ui/dom in bundle graph, got {meta}"


def test_emil_micro_interactions_and_heavy_blur_degradation_css():
    studio_css = (ROOT / "static" / "studio" / "studio.css").read_text(encoding="utf-8")
    themes_css = (ROOT / "static" / "themes.css").read_text(encoding="utf-8")

    assert "--ease-out: cubic-bezier(0.23, 1, 0.32, 1);" in themes_css
    assert "transform: scale(0.97);" in studio_css
    assert "@media (hover: hover) and (pointer: fine)" in studio_css
    assert "transform-origin: var(--transform-origin" in studio_css
    assert "wallpaper-heavy-blur" in themes_css
    assert "backdrop-filter: none !important;" in themes_css
    assert "#chatMascotLayer" in themes_css
    assert "pointer-events: none !important;" in themes_css
    assert "font-variant-numeric: tabular-nums;" in studio_css


def test_phase5a_end_to_end_chromium_smoke():
    chrome = resolve_chrome_executable()
    assert chrome, "Chromium executable required for Phase 5a E2E smoke test"
    from playwright.sync_api import sync_playwright

    html = load_edition_html("index.html", root=ROOT)
    bundle_url = studio_bundle_url(root=ROOT)
    bundle_js = studio_bundle_text(root=ROOT)

    static_files = {
        "/static/studio/studio.css": ("text/css", (ROOT / "static/studio/studio.css").read_text(encoding="utf-8")),
        "/static/base.css": ("text/css", (ROOT / "static/base.css").read_text(encoding="utf-8")),
        "/static/themes.css": ("text/css", (ROOT / "static/themes.css").read_text(encoding="utf-8")),
        "/static/studio/studio-ui.js": ("application/javascript", (ROOT / "static/studio/studio-ui.js").read_text(encoding="utf-8")),
        "/static/model-dispatch.js": ("application/javascript", (ROOT / "static/model-dispatch.js").read_text(encoding="utf-8")),
        "/static/model-selection.js": ("application/javascript", (ROOT / "static/model-selection.js").read_text(encoding="utf-8")),
        "/static/task-spaces.js": ("application/javascript", (ROOT / "static/task-spaces.js").read_text(encoding="utf-8")),
        "/static/account-quota.js": ("application/javascript", (ROOT / "static/account-quota.js").read_text(encoding="utf-8")),
        bundle_url: ("application/javascript", bundle_js),
    }

    settings_patches = []
    slot_switches = []
    confirm_calls = []

    slots_state = {
        "slots": [
            {
                "id": "slot-1", "name": "槽位 1 · 美国主力", "active": True,
                "lockedCountry": "US", "lockedCountryLabel": "美国", "region": "direct",
                "regionShort": "US", "loggedIn": True, "email": "s1@example.com",
            },
            {
                "id": "slot-2", "name": "槽位 2 · 日本备用", "active": False,
                "lockedCountry": "JP", "lockedCountryLabel": "日本", "region": "jp",
                "regionShort": "JP", "loggedIn": True, "email": "s2@example.com",
            },
        ],
        "cooldownLeft": 0,
    }

    colab_payload = {
        "sessions": [
            {
                "name": "gpu-train-1",
                "accelerator": "T4",
                "variant": "gpu",
                "machine_shape": "standard",
                "running": True,
                "token_expires_at": None,
                "last_execution": "2026-12-04T12:00:00Z",
                "first_seen_at": 1733313000.0,
                "account": "default",
                "source": "default",
            }
        ],
        "activeCount": 1,
        "localRecordedCount": 1,
        "lastExecutionAt": "2026-12-04T12:00:00Z",
        "localFilesFound": 1,
        "parseErrors": 0,
        "sources": [],
        "cloudCalibration": {
            "calibrated": False,
            "status": "local_only_uncalibrated",
            "localFilesMissing": False,
            "note": "仅基于本机 sessions.json 只读汇总，未向云端实时校准。",
        },
    }

    with sync_playwright() as p:
        browser = p.chromium.launch(
            executable_path=str(chrome),
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 840})

            def handle_route(route):
                url = route.request.url
                path = url.split("://", 1)[-1].split("/", 1)[-1]
                path = "/" + path.split("?", 1)[0]

                if path in ("/", "/index.html"):
                    return route.fulfill(status=200, content_type="text/html; charset=utf-8", body=html)
                if path in static_files:
                    ctype, body = static_files[path]
                    return route.fulfill(status=200, content_type=ctype, body=body)
                if path.startswith("/static/") or path == "/manifest.json":
                    return route.fulfill(status=200, content_type="text/plain", body="")
                if path == "/api/bootstrap":
                    return route.fulfill(json={
                        "providers": [],
                        "settings": {
                            "theme": "dark", "activeTheme": "dark", "themeMode": "manual",
                            "dayTheme": "warm-paper", "nightTheme": "catppuccin-mocha",
                            "accent": "#4c9aff", "fontSize": 15, "codeFontSize": 14, "readWidth": 720,
                            "wideMode": False, "readMode": "focus",
                            "aiName": "Antigravity", "aiAvatar": "", "aiAvatarShape": "circle",
                            "customTags": [], "projectGroups": [], "sessionTags": {}, "customThemes": [],
                        },
                        "slashCommands": [],
                        "config": [{"id": "mode", "current": "default"}],
                        "modes": {"availableModes": [{"id": "default", "name": "default"}]},
                        "models": [{"id": "gemini-3-pro", "name": "Gemini 3 Pro"}],
                        "sessions": [
                            {"sessionId": "s1", "title": "重构 Antigravity 前端", "updatedAt": "2026-12-04T11:50:00Z"},
                            {"sessionId": "s2", "title": "高中物理电磁感应压轴", "updatedAt": "2026-12-04T11:40:00Z"},
                        ],
                        "runtime": {"sandbox": False, "addDirs": [], "effort": ""},
                        "workdir": "/srv/antigravity-web",
                        "colab": colab_payload,
                        "account": {"email": "s1@example.com", "slotId": "slot-1", "region": "direct", "regionShort": "US"},
                        "bootId": "boot-phase5a-test",
                    })
                if path == "/api/settings" and route.request.method == "POST":
                    payload = route.request.post_data_json or {}
                    settings_patches.append(payload)
                    return route.fulfill(json={"ok": True, "settings": payload.get("patch") or payload.get("settings") or {}})
                if path == "/api/runtime":
                    return route.fulfill(json={
                        "runtime": {"sandbox": False, "addDirs": [], "effort": ""},
                        "workdir": "/srv/antigravity-web",
                        "colab": colab_payload,
                    })
                if path == "/api/account/slots":
                    return route.fulfill(json=slots_state)
                if path == "/api/account/slots/switch":
                    body = route.request.post_data_json or {}
                    slot_switches.append(body)
                    target = body.get("slotId")
                    for s in slots_state["slots"]:
                        s["active"] = (s["id"] == target)
                    active = next(s for s in slots_state["slots"] if s["active"])
                    return route.fulfill(json={
                        "ok": True,
                        "slotId": active["id"],
                        "slotName": active["name"],
                        "email": active["email"],
                        "region": active["region"],
                        "regionShort": active["regionShort"],
                        "slotsInfo": slots_state,
                    })
                if path.startswith("/api/session/load") or path == "/api/session/load":
                    return route.fulfill(json={"messages": [], "usage": {}, "ctx": None})
                if path.startswith("/api/"):
                    return route.fulfill(json={"ok": True, "quotas": [], "rows": [], "total": {}, "subagents": []})
                return route.fulfill(status=200, body="")

            page.route("**/*", handle_route)
            page.on("dialog", lambda d: (confirm_calls.append(d.message), d.dismiss()))

            page.goto("http://127.0.0.1:4199/?t=test-token-5a", wait_until="domcontentloaded")
            page.wait_for_selector("#paletteTopBtn")
            page.wait_for_selector(".sess[data-sid='s1']")

            # 1. Theme Studio Drawer: 15 real-preview theme cards + Day/Night + OKLCH hue slider
            page.click("#paletteTopBtn")
            page.wait_for_selector("#themeDrawer.on")
            card_count = page.locator("#themeDrawer .ts-card").count()
            assert card_count == 15, f"Expected 15 theme preview cards, got {card_count}"
            accent_ball_count = page.locator("#tsAccentBalls .ts-ball:not(.def)").count()
            assert accent_ball_count == 12, f"Expected 12 curated accent balls, got {accent_ball_count}"

            page.click("#themeDrawer .ts-card[data-theme-id='nord']")
            assert page.evaluate("document.documentElement.getAttribute('data-theme')") == "nord"
            assert any("patch" in p and p["patch"].get("theme") == "nord" for p in settings_patches), (
                f"Expected incremental patch for nord theme, got {settings_patches}"
            )

            # Day/Night binding verification
            page.click("#tsModeSeg [data-tmode='light']")
            assert page.evaluate("document.documentElement.getAttribute('data-theme')") == "warm-paper"
            page.click("#tsModeSeg [data-tmode='dark']")
            assert page.evaluate("document.documentElement.getAttribute('data-theme')") == "catppuccin-mocha"

            # OKLCH hue slider
            page.evaluate("""() => {
                const r = document.getElementById('tsHueRng');
                r.value = '145';
                r.dispatchEvent(new Event('input', { bubbles: true }));
                r.dispatchEvent(new Event('change', { bubbles: true }));
            }""")
            user_acc = page.evaluate("document.documentElement.style.getPropertyValue('--user-acc').trim()")
            assert user_acc.startswith("oklch(") and "145" in user_acc, f"Unexpected OKLCH accent: {user_acc}"

            # 2. 128x128 Offscreen Canvas Material You quantizer -> OKLCH dark/light custom theme
            mu_res = page.evaluate("""async () => {
                const c = document.createElement('canvas');
                c.width = 64; c.height = 64;
                const ctx = c.getContext('2d');
                ctx.fillStyle = '#e04878';
                ctx.fillRect(0, 0, 64, 64);
                const blob = await new Promise(resolve => c.toBlob(resolve, 'image/png'));
                const res = await window.__AGY_TEST_HOOKS__.extractMaterialYouFromFile(blob, 'RoseAnime');
                if (res.ok) {
                    await window.__AGY_TEST_HOOKS__.patchCfg({
                        customThemes: [res.theme],
                        theme: 'custom:' + res.theme.id + ':dark',
                        activeTheme: 'custom:' + res.theme.id + ':dark',
                        themeMode: 'manual',
                    });
                }
                return {
                    ok: res.ok,
                    elapsedMs: res.elapsedMs,
                    hasDark: !!(res.theme && res.theme.dark && res.theme.dark.bg && res.theme.dark.acc),
                    hasLight: !!(res.theme && res.theme.light && res.theme.light.bg && res.theme.light.acc),
                    customAttr: document.documentElement.getAttribute('data-custom-theme'),
                };
            }""")
            assert mu_res["ok"] and mu_res["hasDark"] and mu_res["hasLight"], f"Material You failed: {mu_res}"
            assert mu_res["customAttr"], "Expected data-custom-theme attribute when applying custom theme"

            # 3. Canonical upload path anti-double-prefix check
            canon_check = page.evaluate("""() => {
                const prev = window.__AGY_BASE__;
                window.__AGY_BASE__ = '/agweb';
                const norm = window.__AGY_TEST_HOOKS__.normalizeCanonicalUploadPath('/agweb/agweb/uploads/abc12345_kuro.png?t=old');
                const resolved = window.__AGY_TEST_HOOKS__.resolveAssetUrl('/agweb/uploads/abc12345_kuro.png');
                window.__AGY_BASE__ = prev;
                return { norm, resolved };
            }""")
            assert canon_check["norm"] == "/uploads/abc12345_kuro.png"
            assert canon_check["resolved"].startswith("/agweb/uploads/abc12345_kuro.png")
            assert "/agweb/agweb/" not in canon_check["resolved"]

            # 4. Wallpaper heavy-blur backdrop-filter degradation, Mascot pointer-events: none & AI bilateral avatar
            wp_res = page.evaluate("""async () => {
                await window.__AGY_TEST_HOOKS__.patchCfg({
                    wallpaper: '/uploads/wp_test.jpg',
                    wallpaperOpacity: 0.24,
                    wallpaperBlur: 16,
                    mascotImage: '/uploads/mascot_test.png',
                    mascotEnabled: true,
                    aiName: 'Kuro',
                    aiAvatar: '/uploads/kuro_av.png',
                    aiAvatarShape: 'rounded',
                    modelAvatars: { 'gemini-3-pro': { avatar: '/uploads/gemini_kuro.png', name: 'KuroPro' } },
                    codeFontSize: 16,
                    readWidth: 800,
                });
                const wpEl = document.getElementById('chatWallpaperLayer');
                const mEl = document.getElementById('chatMascotLayer');
                const hdrCs = getComputedStyle(document.querySelector('#main > header'));
                const rootCs = getComputedStyle(document.documentElement);
                const aiPrev = document.getElementById('tsAiAvPrev');
                return {
                    hasHeavyClass: document.documentElement.classList.contains('wallpaper-heavy-blur'),
                    wpPos: wpEl ? getComputedStyle(wpEl).position : '',
                    hdrBackdrop: hdrCs.backdropFilter,
                    mascotPtr: mEl ? getComputedStyle(mEl).pointerEvents : '',
                    codeFs: rootCs.getPropertyValue('--code-fs').trim(),
                    readW: rootCs.getPropertyValue('--reading-max-w').trim(),
                    aiRounded: !!(aiPrev && aiPrev.querySelector('.av.ai.av-rounded')),
                };
            }""")
            assert wp_res["hasHeavyClass"] is True
            assert wp_res["wpPos"] == "fixed"
            assert wp_res["hdrBackdrop"] in ("none", "")
            assert wp_res["mascotPtr"] == "none"
            assert wp_res["codeFs"] == "16px"
            assert wp_res["readW"] == "800px"
            assert wp_res["aiRounded"] is True

            page.click("#themeDrawerClose")

            # 5. Focus (720px) <-> Wide Mode toggle
            page.click("#wideToggleBtn")
            assert page.evaluate("document.documentElement.classList.contains('wide-mode')") is True
            page.click("#wideToggleBtn")
            assert page.evaluate("document.documentElement.classList.contains('wide-mode')") is False

            # 6. Topbar 6-Slot Capsule (zero confirmation popup) & Colab GPU live timing pill
            page.click("#slotPillBtn")
            page.wait_for_selector("#slotPop.on .slot-item[data-slot-id='slot-2']")
            page.click("#slotPop .slot-item[data-slot-id='slot-2']")
            page.wait_for_timeout(120)
            assert len(slot_switches) == 1 and slot_switches[0].get("slotId") == "slot-2"
            assert len(confirm_calls) == 0, f"Slot switch must NEVER show confirm modal, got {confirm_calls}"
            assert page.locator("#slotPillLbl").inner_text().strip() == "S2"

            # Colab GPU live breathing micro-dot & redacted popover
            assert page.evaluate("document.getElementById('rtPillBtn').classList.contains('running')") is True
            page.click("#rtPillBtn")
            page.wait_for_selector("#rtPop.on")
            rt_text = page.locator("#rtPop").inner_text()
            assert "gpu-train-1" in rt_text and "T4" in rt_text
            assert "未向云端实时校准" in rt_text
            page.click("#rtPillBtn")

            # 7. Custom Tags & Project Groups CRUD + 3px Sidebar Stripe + Segmented Filter Bar
            tag_res = page.evaluate("""async () => {
                const H = window.__AGY_TEST_HOOKS__;
                const prj = await H.createTagOrGroup({ name: 'antigravity-web', color: '#63a69f', kind: 'project' });
                const tag = await H.createTagOrGroup({ name: '物理压轴', color: '#6c8ebf', kind: 'tag' });
                await H.updateTagOrGroup(tag.id, 'tag', { name: '电磁物理', color: '#c49b5a' });
                await H.assignSessionTag('s1', { projectId: prj.id });
                await H.assignSessionTag('s2', { tagId: tag.id });
                return { prjId: prj.id, tagId: tag.id };
            }""")
            assert page.locator(".sess[data-sid='s1'].has-tag-stripe").count() == 1
            assert "antigravity-web" in page.locator("#hTagBadge").inner_text()
            assert page.locator("#sessFilterBar .sf-pill", has_text="antigravity-web").count() == 1
            assert page.locator("#sessFilterBar .sf-pill", has_text="电磁物理").count() == 1

            # Open sidebar (openSession collapses it on load) before clicking filter pills
            if page.evaluate("document.getElementById('side').classList.contains('hide')"):
                page.click("#menuBtn")
                page.wait_for_timeout(260)

            # Filter sidebar by project group -> only s1 shown
            page.locator("#sessFilterBar .sf-pill", has_text="antigravity-web").click()
            assert page.locator("#sessList .sess").count() == 1
            assert page.locator("#sessList .sess[data-sid='s1']").count() == 1

            # Back to all & verify delete cleans up
            page.locator("#sessFilterBar .sf-pill", has_text="全部").click()
            assert page.locator("#sessList .sess").count() == 2
            page.evaluate(f"window.__AGY_TEST_HOOKS__.deleteTagOrGroup('{tag_res['tagId']}', 'tag')")
            assert page.locator("#sessFilterBar .sf-pill", has_text="电磁物理").count() == 0

            # 8. Narrow iPad/mobile viewport: Floating UI popovers stay within viewport & no page overflow
            page.set_viewport_size({"width": 390, "height": 844})
            page.click("#slotPillBtn")
            page.wait_for_selector("#slotPop.on")
            page.wait_for_timeout(120)
            box = page.locator("#slotPop").bounding_box()
            assert box["x"] >= 0 and box["x"] + box["width"] <= 391, f"slotPop overflowed narrow viewport: {box}"
            assert box["y"] >= 0 and box["y"] + box["height"] <= 845, f"slotPop clipped vertically: {box}"
            assert not page.evaluate("document.documentElement.scrollWidth > window.innerWidth"), (
                "Page must not overflow horizontally at 390px viewport"
            )

            # Verify TOKEN is never exposed on window
            assert page.evaluate("'TOKEN' in window || '__TOKEN__' in window") is False
        finally:
            browser.close()
