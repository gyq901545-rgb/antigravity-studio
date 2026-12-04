import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = Path(__file__).resolve().parent
for _p in (str(ROOT), str(TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import agent_tools as AT
import providers as PR
import server as SRV
from _frontend_helpers import load_edition_runtime_view, studio_bundle_text, studio_bundle_url


class TestPhase1BugsB1B2B3B5B6(unittest.TestCase):
    def test_b1_studio_ui_does_not_duplicate_paste_or_drop_uploads(self):
        studio_js = (ROOT / "static/studio/studio-ui.js").read_text(encoding="utf-8")
        runtime_src = load_edition_runtime_view("index.html", root=ROOT)
        self.assertNotIn("pushFilesToInput", studio_js)
        self.assertNotIn("addEventListener('paste'", studio_js)
        self.assertIn("st-dragover", studio_js)
        self.assertTrue("it.kind === 'file'" in runtime_src or 'it.kind === "file"' in runtime_src)
        self.assertTrue(
            "const fs = [...(e.dataTransfer?.files || [])];" in runtime_src
            or "const fs = [...e.dataTransfer?.files || []];" in runtime_src
        )

    def test_b2_inject_asset_hashes_preserves_js_sentinel(self):
        raw_html = (ROOT / "index.html").read_text(encoding="utf-8")
        rendered = SRV._inject_asset_hashes(raw_html, "studio")
        expected_ver = SRV._ui_version("studio")
        self.assertIn(f'<meta name="agy-ui-build" content="{expected_ver}">', rendered)
        self.assertIn(studio_bundle_url(ROOT), rendered)
        # JS sentinel comparison must remain intact in built Studio bundle so frontend update banner works!
        bundle_src = studio_bundle_text(ROOT)
        self.assertTrue(
            "LOADED_UI_BUILD!=='__AGY_UI_BUILD__'" in bundle_src
            or 'LOADED_UI_BUILD !== "__AGY_UI_BUILD__"' in bundle_src
        )

    def test_b3_run_tool_calls_never_reruns_tool_on_internal_typeerror(self):
        calls = []

        def buggy_tool(name, args, allowed_tools=None):
            calls.append((name, args, allowed_tools))
            raise TypeError("internal bug inside tool")

        with mock.patch.object(AT, "run_tool", buggy_tool):
            done = PR._run_tools_parallel(
                [{"id": "tc1", "name": "bash", "args": '{"command":"echo hi"}'}],
                rnd=1,
                AT=AT,
                on_tool=None,
                on_confirm=None,
                allowed_tools={"bash"},
            )
        self.assertEqual(len(calls), 1, "tool must execute exactly once even if it raises TypeError")
        done_map = dict(done)
        self.assertIn("工具执行异常", done_map["tc1"])

    def test_b3_run_tool_calls_supports_legacy_two_arg_callable(self):
        calls = []

        def legacy_tool(name, args):
            calls.append((name, args))
            return "LEGACY_OK"

        with mock.patch.object(AT, "run_tool", legacy_tool):
            done = PR._run_tools_parallel(
                [{"id": "tc2", "name": "read_file", "args": '{"path":"/tmp/x"}'}],
                rnd=1,
                AT=AT,
                on_tool=None,
                on_confirm=None,
                allowed_tools={"read_file"},
            )
        self.assertEqual(len(calls), 1)
        done_map = dict(done)
        self.assertEqual(done_map["tc2"], "LEGACY_OK")

    def test_b5_token_url_strip_preserves_query_and_hash(self):
        runtime_src = load_edition_runtime_view("index.html", root=ROOT)
        self.assertTrue(
            "cleanUrl.searchParams.delete('t')" in runtime_src
            or 'cleanUrl.searchParams.delete("t")' in runtime_src
        )
        self.assertIn("cleanUrl.pathname + cleanUrl.search + cleanUrl.hash", runtime_src)
        self.assertNotIn("history.replaceState({}, '', location.pathname);", runtime_src)
        self.assertNotIn('history.replaceState({}, "", location.pathname);', runtime_src)

    def test_b6_sw_only_deletes_same_instance_caches(self):
        sw_path = ROOT / "static/sw.js"
        js_harness = r"""
const fs = require('fs');
const vm = require('vm');
const code = fs.readFileSync(process.argv[1], 'utf8');
const deleted = [];
const listeners = {};
const existing = [
  'agweb-sub1-agweb-v13',
  'agweb-sub1-agweb-v14',
  'agweb-sub1-agweb-v15',
  'agweb-sub2-agweb-v15',
  'agweb-v15',
  'other-pwa-v1'
];
const sandbox = {
  self: {
    location: { pathname: '/sub1/static/sw.js' },
    addEventListener: (ev, fn) => { listeners[ev] = fn; },
    skipWaiting: () => Promise.resolve(),
    clients: { claim: () => Promise.resolve() }
  },
  caches: {
    open: () => Promise.resolve({ addAll: () => Promise.resolve(), put: () => Promise.resolve() }),
    keys: () => Promise.resolve(existing),
    delete: (k) => { deleted.push(k); return Promise.resolve(true); },
    match: () => Promise.resolve(null)
  },
  URL
};
vm.runInNewContext(code, sandbox);
let p;
listeners.activate({ waitUntil: (pr) => { p = pr; } });
p.then(() => { console.log(JSON.stringify(deleted)); });
"""
        proc = subprocess.run(
            ["node", "-e", js_harness, str(sw_path)],
            capture_output=True, text=True, check=True,
        )
        deleted = json.loads(proc.stdout.strip())
        self.assertEqual(deleted, ["agweb-sub1-agweb-v13", "agweb-sub1-agweb-v14"])

    def test_b6_base_css_defines_text_and_fg_aliases(self):
        css = (ROOT / "static/base.css").read_text(encoding="utf-8")
        self.assertIn("--text:var(--txt)", css)
        self.assertIn("--fg:var(--txt)", css)


if __name__ == "__main__":
    unittest.main()
