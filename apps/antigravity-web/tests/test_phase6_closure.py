"""Phase 6 closure guard tests: SW agweb-v15, module-map, and architecture boundaries."""
import ast
import json
from pathlib import Path
import re
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]


class TestPhase6Closure(unittest.TestCase):
    def test_sw_version_and_syntax(self):
        sw_path = ROOT / "static/sw.js"
        self.assertTrue(sw_path.is_file(), "static/sw.js must exist")
        sw_text = sw_path.read_text(encoding="utf-8")

        m_ver = re.search(r"const\s+CACHE\s*=\s*['\"]agweb-v(\d+)['\"]", sw_text)
        self.assertIsNotNone(m_ver, "static/sw.js must declare const CACHE = 'agweb-v<N>'")
        self.assertGreaterEqual(int(m_ver.group(1)), 15, "SW cache version must be >= agweb-v15")
        self.assertIn("const CACHE_PREFIX = 'agweb-'", sw_text)

        chk = subprocess.run(["node", "--check", str(sw_path)], capture_output=True, text=True)
        self.assertEqual(chk.returncode, 0, msg=chk.stderr)

    def test_sw_activate_cleans_only_same_instance_agweb_caches(self):
        sw_path = ROOT / "static/sw.js"
        js_harness = r"""
const fs = require('fs');
const vm = require('vm');
const code = fs.readFileSync(process.argv[1], 'utf8');

async function runCase(swPathname, existingKeys) {
  const deleted = [];
  const listeners = {};
  const sandbox = {
    self: {
      location: { pathname: swPathname },
      addEventListener: (ev, fn) => { listeners[ev] = fn; },
      skipWaiting: () => Promise.resolve(),
      clients: { claim: () => Promise.resolve() },
    },
    caches: {
      open: () => Promise.resolve({ addAll: () => Promise.resolve(), put: () => Promise.resolve() }),
      keys: () => Promise.resolve(existingKeys.slice()),
      delete: (k) => { deleted.push(k); return Promise.resolve(true); },
      match: () => Promise.resolve(null),
    },
    URL,
  };
  vm.runInNewContext(code, sandbox);
  let p;
  listeners.activate({ waitUntil: (pr) => { p = pr; } });
  await p;
  return deleted;
}

(async () => {
  const rootDeleted = await runCase('/static/sw.js', [
    'agweb-v13',
    'agweb-v14',
    'agweb-root-agweb-v14',
    'agweb-root-agweb-v15',
    'agweb-sub1-agweb-v14',
    'other-pwa-v1',
    'workbox-precache-v2',
  ]);
  const subDeleted = await runCase('/sub1/static/sw.js', [
    'agweb-sub1-agweb-v14',
    'agweb-sub1-agweb-v15',
    'agweb-sub2-agweb-v14',
    'agweb-root-agweb-v14',
    'agweb-v14',
    'other-pwa-v1',
  ]);
  console.log(JSON.stringify({ rootDeleted, subDeleted }));
})();
"""
        proc = subprocess.run(
            ["node", "-e", js_harness, str(sw_path)],
            capture_output=True, text=True, check=True,
        )
        res = json.loads(proc.stdout.strip())
        self.assertEqual(
            sorted(res["rootDeleted"]),
            sorted(["agweb-v13", "agweb-v14", "agweb-root-agweb-v14"]),
        )
        self.assertEqual(res["subDeleted"], ["agweb-sub1-agweb-v14"])

    def test_sw_fetch_uses_network_first_for_app_assets_and_bypasses_api(self):
        sw_path = ROOT / "static/sw.js"
        manifest = json.loads((ROOT / "static/app-studio.manifest.json").read_text(encoding="utf-8"))
        bundle_url = manifest["url"]

        js_harness = r"""
const fs = require('fs');
const vm = require('vm');
const code = fs.readFileSync(process.argv[1], 'utf8');
const bundleUrl = process.argv[2];

async function probe(pathname, { failFetch = false } = {}) {
  const calls = [];
  const listeners = {};
  const sandbox = {
    self: {
      location: { pathname: '/static/sw.js' },
      addEventListener: (ev, fn) => { listeners[ev] = fn; },
      skipWaiting: () => Promise.resolve(),
      clients: { claim: () => Promise.resolve() },
    },
    fetch: (req) => {
      calls.push('fetch');
      if (failFetch) return Promise.reject(new Error('offline'));
      return Promise.resolve({
        ok: true,
        status: 200,
        source: 'network',
        clone() { return { ok: true, status: 200, source: 'cloned' }; },
      });
    },
    caches: {
      open: () => Promise.resolve({
        addAll: () => Promise.resolve(),
        put: () => { calls.push('cache.put'); return Promise.resolve(); },
      }),
      keys: () => Promise.resolve([]),
      delete: () => Promise.resolve(true),
      match: () => {
        calls.push('cache.match');
        return Promise.resolve({ ok: true, status: 200, source: 'cache' });
      },
    },
    URL,
  };
  vm.runInNewContext(code, sandbox);
  let responded = false;
  let respPromise = null;
  listeners.fetch({
    request: { method: 'GET', url: 'https://example.test' + pathname },
    respondWith: (pr) => { responded = true; respPromise = pr; },
  });
  if (!responded) {
    return { bypassed: true, calls };
  }
  const resp = await respPromise;
  return { bypassed: false, source: resp && resp.source, calls };
}

(async () => {
  const networkFirstTargets = [
    bundleUrl,
    '/static/app-studio.manifest.json',
    '/static/base.css',
    '/static/themes.css',
    '/static/studio/studio.css',
    '/static/studio/studio-ui.js',
    '/',
  ];
  const out = { online: {}, offline: {}, bypassed: {} };
  for (const p of networkFirstTargets) {
    out.online[p] = await probe(p, { failFetch: false });
    out.offline[p] = await probe(p, { failFetch: true });
  }
  for (const p of ['/api/health', '/api/chat/stream', '/uploads/a.png']) {
    out.bypassed[p] = await probe(p, { failFetch: false });
  }
  console.log(JSON.stringify(out));
})();
"""
        proc = subprocess.run(
            ["node", "-e", js_harness, str(sw_path), bundle_url],
            capture_output=True, text=True, check=True,
        )
        res = json.loads(proc.stdout.strip())
        for path, info in res["online"].items():
            self.assertFalse(info["bypassed"], f"{path} should be handled by SW")
            self.assertEqual(info["source"], "network", f"{path} must resolve from network first when online")
            self.assertEqual(info["calls"][0], "fetch", f"{path} must try fetch before cache.match")
        for path, info in res["offline"].items():
            self.assertFalse(info["bypassed"], f"{path} should fall back cleanly when offline")
            self.assertEqual(info["source"], "cache", f"{path} should fall back to cache when offline")
        for path, info in res["bypassed"].items():
            self.assertTrue(info["bypassed"], f"{path} must bypass SW interception completely")

    def test_module_map_doc_complete_and_accurate(self):
        doc_path = ROOT / "docs/module-map.md"
        self.assertTrue(doc_path.is_file(), "docs/module-map.md must exist")
        text = doc_path.read_text(encoding="utf-8")

        required_tokens = [
            # Backend
            "server.py",
            "bootstrap.py",
            "services/acp_client.py",
            "services/acp_slots.py",
            "services/colab_status.py",
            "services/event_hub.py",
            "services/interaction_service.py",
            "services/observers.py",
            "services/session_service.py",
            "services/transcript_repo.py",
            "services/workbench_service.py",
            "routes/__init__.py",
            "routes/admin_quota.py",
            "routes/chat_stream.py",
            "routes/pages_static.py",
            "routes/workbench.py",
            "relay/",
            "scheduler.py",
            "v2/engine/*",
            "v2/ledger/handoff.py",
            "v2/app",
            "v2/web",
            "v2/runtimes",
            # Frontend
            "index.html",
            "frontend/src/boot.js",
            "frontend/src/core/api-auth.js",
            "frontend/src/core/store.js",
            "frontend/src/core/dom-events.js",
            "frontend/src/core/icons.js",
            "frontend/src/core/floating.js",
            "frontend/src/modules/composer.js",
            "frontend/src/modules/sessions.js",
            "frontend/src/modules/streaming.js",
            "frontend/src/modules/rendering.js",
            "frontend/src/modules/status-bar.js",
            "frontend/src/modules/theme-studio.js",
            "frontend/src/modules/workbench.js",
            "frontend/src/modules/providers-modal.js",
            "frontend/src/modules/settings.js",
            "static/themes.css",
            "static/studio/studio.css",
            "static/sw.js",
            "agweb-v15",
            "index_classic.html",
            # Commands & Ops
            "npm run build",
            "npm run watch",
            "static/.dev/",
            "pytest",
            "1800M",
            "verify_model_selection.cjs",
            "node --check",
            "/api/server/reload",
            "/healthz",
            "bootId",
            "git revert",
        ]
        for tok in required_tokens:
            self.assertIn(tok, text, f"docs/module-map.md missing required reference: {tok}")

    def test_directory_and_artifact_boundaries(self):
        # Active v2 engine & ledger handoff must exist
        for rel in (
            "v2/engine/git_ops.py",
            "v2/engine/micro_gates.py",
            "v2/engine/notify.py",
            "v2/engine/timetravel.py",
            "v2/ledger/handoff.py",
            "index_classic.html",
        ):
            self.assertTrue((ROOT / rel).is_file(), f"Required active/fallback file missing: {rel}")

        # Frozen v2 directories remain intact
        for rel_dir in ("v2/app", "v2/web", "v2/runtimes"):
            self.assertTrue((ROOT / rel_dir).is_dir(), f"Frozen v2 directory missing: {rel_dir}")

        # Legacy bridge deleted
        self.assertFalse(
            (ROOT / "frontend/src/legacy-entry.js").exists(),
            "frontend/src/legacy-entry.js must remain deleted",
        )

        # Static bundle hygiene: manifest matches index.html and exact file on disk
        manifest_path = ROOT / "static/app-studio.manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        bundle_file = ROOT / manifest["file"]
        self.assertTrue(bundle_file.is_file(), f"Manifest bundle missing: {bundle_file}")
        html = (ROOT / "index.html").read_text(encoding="utf-8")
        self.assertIn(manifest["url"], html, "index.html must reference current manifest bundle URL")

        present_bundles = sorted(p.name for p in (ROOT / "static").glob("app-studio.*.js"))
        self.assertEqual(
            present_bundles,
            [manifest["filename"]],
            f"Unexpected stale bundles in static/: {present_bundles}",
        )

    def test_no_reverse_import_server_in_modular_packages(self):
        check_files = [ROOT / "bootstrap.py"]
        for pkg in ("services", "routes", "relay"):
            check_files.extend(sorted((ROOT / pkg).glob("*.py")))

        offenders = []
        for fp in check_files:
            tree = ast.parse(fp.read_text(encoding="utf-8"), filename=str(fp))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name == "server" or alias.name.startswith("server."):
                            offenders.append(f"{fp.relative_to(ROOT)}:{node.lineno} import {alias.name}")
                elif isinstance(node, ast.ImportFrom):
                    if node.module == "server" or (node.module or "").startswith("server."):
                        offenders.append(f"{fp.relative_to(ROOT)}:{node.lineno} from {node.module}")
        self.assertEqual(offenders, [], f"Forbidden reverse import of server: {offenders}")


if __name__ == "__main__":
    unittest.main()
