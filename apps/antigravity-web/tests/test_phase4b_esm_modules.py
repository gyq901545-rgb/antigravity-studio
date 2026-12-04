"""Phase 4b (Step 4.2) Studio ESM modularization contract tests."""
import hashlib
import json
from pathlib import Path
import re
import subprocess

from _frontend_helpers import (
    load_studio_manifest,
    studio_bundle_path,
)

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "frontend" / "src"

EXPECTED_MODULES = (
    "frontend/src/boot.js",
    "frontend/src/core/api-auth.js",
    "frontend/src/core/store.js",
    "frontend/src/core/dom-events.js",
    "frontend/src/modules/status-bar.js",
    "frontend/src/modules/theme-studio.js",
    "frontend/src/modules/sessions.js",
    "frontend/src/modules/composer.js",
    "frontend/src/modules/streaming.js",
    "frontend/src/modules/rendering.js",
    "frontend/src/modules/workbench.js",
    "frontend/src/modules/providers-modal.js",
    "frontend/src/modules/settings.js",
)


def test_legacy_entry_deleted_and_13_esm_modules_exist():
    assert not (SRC / "legacy-entry.js").exists(), "frontend/src/legacy-entry.js must be deleted"
    for rel in EXPECTED_MODULES:
        p = ROOT / rel
        assert p.is_file(), f"Missing required ESM module: {rel}"
        assert len(p.read_text(encoding="utf-8").splitlines()) >= 30, f"Module unexpectedly tiny/empty: {rel}"


def test_all_13_modules_included_in_boot_dependency_graph():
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
      console.log(JSON.stringify(Object.keys(res.metafile.inputs).sort()));
    })().catch((e) => { console.error(e); process.exit(1); });
    """
    cp = subprocess.run(
        ["node", "-e", script],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    inputs = set(json.loads(cp.stdout.strip()))
    missing = [rel for rel in EXPECTED_MODULES if rel not in inputs]
    assert not missing, f"Modules not included in boot.js bundle graph: {missing}"


def _strip_js_comments(src: str) -> str:
    return re.sub(r"//[^\n]*|/\*[\s\S]*?\*/", "", src)


def test_private_token_never_attached_to_window():
    api_auth = _strip_js_comments((SRC / "core" / "api-auth.js").read_text(encoding="utf-8"))
    assert "let TOKEN =" in api_auth
    assert not re.search(r"window\.\w*TOKEN|window\[['\"][^'\"]*token", api_auth, re.I)

    boot_src = _strip_js_comments((SRC / "boot.js").read_text(encoding="utf-8"))
    assert "window.__AGY_TEST_HOOKS__" in boot_src
    assert not re.search(r"window\.\w*TOKEN|\bTOKEN\b", boot_src)


def test_studio_ui_explicit_idempotent_mount_no_domcontentloaded_race():
    studio_ui = _strip_js_comments((ROOT / "static" / "studio" / "studio-ui.js").read_text(encoding="utf-8"))
    boot_src = _strip_js_comments((SRC / "boot.js").read_text(encoding="utf-8"))

    # Eliminates DOMContentLoaded listener race in studio-ui.js
    assert "DOMContentLoaded" not in studio_ui
    assert "window.__AGY_STUDIO_UI__" in studio_ui
    assert "window.__AGY_STUDIO_UI_PENDING_MOUNT__" in studio_ui
    assert "mountStudioUI" in boot_src
    assert "window.__AGY_STUDIO_UI__" in boot_src

    # Verify idempotent mount behavior in an isolated Node VM stub
    vm_check = r"""
    const fs = require('fs');
    const vm = require('vm');
    const assert = require('assert');
    let addCalls = 0;
    const cls = { add: () => { addCalls++; }, toggle: () => {}, contains: () => false, remove: () => {} };
    const stubEl = () => ({
      classList: cls, style: {}, dataset: {}, innerHTML: '', textContent: '',
      appendChild: () => {}, insertBefore: () => {}, addEventListener: () => {},
      querySelector: () => null, querySelectorAll: () => [], closest: () => null,
    });
    const ctx = {
      window: null,
      document: {
        readyState: 'interactive',
        documentElement: { classList: cls },
        body: stubEl(),
        getElementById: (id) => (id === 'stiClose' ? stubEl() : null),
        querySelector: () => null,
        querySelectorAll: () => [],
        createElement: () => stubEl(),
        addEventListener: (ev) => {
          if (ev === 'DOMContentLoaded') throw new Error('studio-ui.js must not register DOMContentLoaded');
        },
      },
      location: { search: '', href: 'http://localhost/' },
      localStorage: { getItem: () => '' },
      URLSearchParams,
      URL,
      MutationObserver: class { observe() {} },
      setTimeout: () => 1,
      console,
    };
    ctx.window = ctx;
    vm.createContext(ctx);
    vm.runInContext(fs.readFileSync('static/studio/studio-ui.js', 'utf8'), ctx);
    // Without boot.js pending flag, studio-ui must not prematurely auto-mount
    assert.strictEqual(ctx.__AGY_STUDIO_UI__.isMounted(), false);
    assert.strictEqual(addCalls, 0);
    // Explicit mount by boot.js succeeds once and subsequent calls are idempotent no-ops
    assert.strictEqual(ctx.__AGY_STUDIO_UI__.mount(), true);
    assert.strictEqual(ctx.__AGY_STUDIO_UI__.isMounted(), true);
    assert.strictEqual(addCalls, 1);
    assert.strictEqual(ctx.__AGY_STUDIO_UI__.mount(), false);
    assert.strictEqual(addCalls, 1);
    """
    cp = subprocess.run(["node", "-e", vm_check], cwd=str(ROOT), capture_output=True, text=True)
    assert cp.returncode == 0, cp.stderr


def test_build_bundle_manifest_entry_and_node_check():
    manifest = load_studio_manifest(ROOT)
    assert manifest.get("entry") == "frontend/src/boot.js"
    bundle = studio_bundle_path(ROOT)
    raw = bundle.read_bytes()
    actual_hash = hashlib.sha256(raw).hexdigest()[:8]
    assert manifest["hash"] == actual_hash
    assert manifest["bytes"] == len(raw)

    cp = subprocess.run(["node", "--check", str(bundle)], capture_output=True, text=True)
    assert cp.returncode == 0, cp.stderr
