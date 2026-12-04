import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = Path(__file__).resolve().parent
for _p in (str(ROOT), str(TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import server as SRV
from _frontend_helpers import load_edition_runtime_view, resolve_chrome_executable


class TestPhase15ThemesCss(unittest.TestCase):
    EXPECTED_THEMES = (
        "dark", "midnight", "forest", "sunset",
        "catppuccin-mocha", "nord", "tokyo-night", "gruvbox-dark", "rose-pine", "kanagawa",
        "light", "warm-paper", "catppuccin-latte", "rose-pine-dawn", "solarized-light",
    )

    def test_load_order_and_asset_hash_injection(self):
        html = (ROOT / "index.html").read_text(encoding="utf-8")
        p_katex = html.index("/static/vendor/katex/katex.min.css")
        p_studio = html.index("/static/studio/studio.css")
        p_base = html.index("/static/base.css")
        p_themes = html.index("/static/themes.css")
        self.assertTrue(p_katex < p_studio < p_base < p_themes, "CSS load order must be katex -> studio -> base -> themes")

        self.assertIn("static/themes.css", SRV._WATCH_UI_FILES)
        rendered = SRV._inject_asset_hashes(html, "studio")
        expected_h = SRV._asset_hash("static/themes.css")
        self.assertIn(f"/static/themes.css?v={expected_h}", rendered)

    def test_base_and_studio_preserve_layout_vars_and_remove_duplicate_themes(self):
        base_css = (ROOT / "static/base.css").read_text(encoding="utf-8")
        for var in ("--radius:", "--fs:", "--gap:", "--pad:", "--text:var(--txt)", "--fg:var(--txt)"):
            self.assertIn(var, base_css, f"base.css must preserve {var}")
        self.assertNotIn('html[data-theme="light"]', base_css)
        self.assertNotIn('html[data-theme="midnight"]', base_css)

        studio_css = (ROOT / "static/studio/studio.css").read_text(encoding="utf-8")
        for var in ("--glass:", "--glass-strong:", "--highlight:", "--shadow-float:", "--radius:", "--font-sans:", "--font-mono:"):
            self.assertIn(var, studio_css, f"studio.css must preserve {var}")
        self.assertNotIn('html[data-theme="midnight"]', studio_css)
        self.assertNotIn('html[data-theme="forest"]', studio_css)
        self.assertNotIn('html[data-theme="sunset"]', studio_css)

    def test_themes_css_has_15_themes_oklch_slots_and_editorial_hooks(self):
        themes_css = (ROOT / "static/themes.css").read_text(encoding="utf-8")
        for theme_id in self.EXPECTED_THEMES:
            self.assertIn(f'html[data-theme="{theme_id}"]', themes_css, f"missing theme {theme_id}")
        self.assertIn("color-mix(in oklch", themes_css)
        for i in range(1, 7):
            self.assertIn(f"--slot-{i}:", themes_css)
        self.assertIn("--reading-max-w: 720px;", themes_css)
        self.assertIn("html.wide-mode #log .msg", themes_css)
        self.assertIn("font-size: 1.06em;", themes_css)
        self.assertIn("font-size: 1.12em;", themes_css)

    def test_index_html_apply_cfg_only_sets_user_acc_no_hex_dd_concat(self):
        runtime_src = load_edition_runtime_view("index.html", root=ROOT)
        self.assertNotIn("+ 'dd 100%)'", runtime_src)
        self.assertNotIn("+'dd 100%)'", runtime_src)
        self.assertNotIn('+ "dd 100%)"', runtime_src)
        self.assertTrue(
            "r.setProperty('--user-acc', CFG.accent)" in runtime_src
            or 'r.setProperty("--user-acc", CFG.accent)' in runtime_src
        )
        for theme_id in self.EXPECTED_THEMES:
            self.assertTrue(f"'{theme_id}'" in runtime_src or f'"{theme_id}"' in runtime_src)

    def test_browser_computed_tokens_and_wide_mode(self):
        chrome = resolve_chrome_executable()
        if not chrome:
            self.skipTest("chrome binary not installed")
        from playwright.sync_api import sync_playwright

        studio_css = (ROOT / "static/studio/studio.css").read_text(encoding="utf-8")
        base_css = (ROOT / "static/base.css").read_text(encoding="utf-8")
        themes_css = (ROOT / "static/themes.css").read_text(encoding="utf-8")
        doc = (
            "<!doctype html><html data-theme='dark'><head><meta charset='utf-8'>"
            f"<style>{studio_css}</style><style>{base_css}</style><style>{themes_css}</style>"
            "</head><body><div id='log'><div class='msg a'><div class='bub'>hello</div></div></div></body></html>"
        )
        with sync_playwright() as p:
            b = p.chromium.launch(executable_path=str(chrome), headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
            try:
                page = b.new_page(viewport={"width": 1440, "height": 900})
                page.set_content(doc)
                # Verify preserved layout tokens + dark theme colors
                info_dark = page.evaluate("""() => {
                    const cs = getComputedStyle(document.documentElement);
                    const msgW = getComputedStyle(document.querySelector('#log .msg')).maxWidth;
                    return {
                        bg: cs.getPropertyValue('--bg').trim(),
                        radius: cs.getPropertyValue('--radius').trim(),
                        glass: cs.getPropertyValue('--glass').trim(),
                        fontSans: cs.getPropertyValue('--font-sans').trim(),
                        msgW
                    };
                }""")
                self.assertEqual(info_dark["bg"], "#0a0d14")
                self.assertEqual(info_dark["radius"], "14px")
                self.assertTrue(info_dark["glass"])
                self.assertTrue(info_dark["fontSans"])
                self.assertIn("720px", info_dark["msgW"])

                # Switch theme to warm-paper + custom OKLCH accent + wide-mode
                info_wp = page.evaluate("""() => {
                    document.documentElement.setAttribute('data-theme', 'warm-paper');
                    document.documentElement.style.setProperty('--user-acc', 'oklch(0.62 0.18 250)');
                    document.documentElement.classList.add('wide-mode');
                    const cs = getComputedStyle(document.documentElement);
                    const msgW = getComputedStyle(document.querySelector('#log .msg')).maxWidth;
                    return {
                        bg: cs.getPropertyValue('--bg').trim(),
                        txt: cs.getPropertyValue('--txt').trim(),
                        acc: cs.getPropertyValue('--acc').trim(),
                        msgW
                    };
                }""")
                self.assertEqual(info_wp["bg"], "#f7f5f0")
                self.assertEqual(info_wp["txt"], "#2b2b2b")
                self.assertIn("oklch", info_wp["acc"])
                self.assertIn("1280px", info_wp["msgW"])
            finally:
                b.close()


if __name__ == "__main__":
    unittest.main()
