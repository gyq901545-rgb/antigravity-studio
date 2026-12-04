"""Phase 4a (Step 4.1) Studio frontend esbuild pipeline & asset contract tests."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time

import pytest

import routes
from routes import pages_static
import server as SRV
from _frontend_helpers import (
    load_studio_manifest,
    studio_bundle_path,
    studio_bundle_url,
)

ROOT = Path(__file__).resolve().parents[1]
BUILD_SCRIPT = ROOT / "scripts" / "build-ui.mjs"


def test_studio_skeleton_and_bundle_script_order():
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    lines = html.splitlines()
    assert len(lines) <= 420, f"index.html should be a slim HTML skeleton (~400 lines), got {len(lines)}"
    # No giant inline IIFE left inside index.html
    inline_scripts = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>([\s\S]*?)</script>", html)
    assert all(len(s.splitlines()) < 30 for s in inline_scripts)

    bundle_url = studio_bundle_url(ROOT)
    assert f'<script src="{bundle_url}"' in html
    # Synchronous classic script order: account-quota.js -> app-studio.<hash>.js -> studio-ui.js
    p_quota = html.index("/static/account-quota.js")
    p_bundle = html.index(bundle_url)
    p_studio = html.index("/static/studio/studio-ui.js")
    assert p_quota < p_bundle < p_studio
    # Must NOT have defer/async on Studio bundle tag
    m_tag = re.search(r'<script\b[^>]*' + re.escape(bundle_url) + r'[^>]*></script>', html)
    assert m_tag is not None
    assert "defer" not in m_tag.group(0) and "async" not in m_tag.group(0)


def test_built_bundle_matches_legacy_entry_and_passes_node_check(tmp_path):
    manifest = load_studio_manifest(ROOT)
    bundle = studio_bundle_path(ROOT)
    assert bundle.is_file()
    raw = bundle.read_bytes()
    actual_hash = hashlib.sha256(raw).hexdigest()[:8]
    assert manifest["hash"] == actual_hash
    assert manifest["filename"] == f"app-studio.{actual_hash}.js"
    assert manifest["file"] == f"static/app-studio.{actual_hash}.js"
    assert manifest["url"] == f"/static/app-studio.{actual_hash}.js"
    assert manifest["bytes"] == len(raw)

    cp_chk = subprocess.run(["node", "--check", str(bundle)], capture_output=True, text=True)
    assert cp_chk.returncode == 0, cp_chk.stderr

    # Rebuild current boot.js into an isolated temp static dir and assert exact hash match
    tmp_static = tmp_path / "static"
    tmp_static.mkdir()
    cp_build = subprocess.run(
        [
            "node",
            str(BUILD_SCRIPT),
            "--entry",
            str(ROOT / "frontend/src/boot.js"),
            "--static-dir",
            str(tmp_static),
            "--no-sync-html",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    info = json.loads(cp_build.stdout.strip().splitlines()[-1])
    assert info["hash"] == actual_hash, "Committed static/app-studio.<hash>.js is out of sync with boot.js"


def test_atomic_build_retains_recent_old_hashes_and_prunes_expired(tmp_path):
    entry = tmp_path / "entry.js"
    static_dir = tmp_path / "static"
    static_dir.mkdir()
    html_file = tmp_path / "index.html"
    html_file.write_text(
        '<!doctype html><script src="/static/app-studio.__AGY_STUDIO_HASH__.js" data-agy-studio-bundle></script>\n',
        encoding="utf-8",
    )

    built_files = []
    for idx in range(6):
        entry.write_text(f"(function(){{ window.__ver = {idx}; }})();\n", encoding="utf-8")
        cp = subprocess.run(
            [
                "node",
                str(BUILD_SCRIPT),
                "--entry",
                str(entry),
                "--static-dir",
                str(static_dir),
                "--html",
                str(html_file),
                "--keep",
                "4",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        info = json.loads(cp.stdout.strip().splitlines()[-1])
        built_files.append(Path(info["file"]).name)
        # Ensure distinct mtimes across fast builds
        target = static_dir / Path(info["file"]).name
        t = time.time() + idx * 10
        os.utime(target, (t, t))

    present = sorted(p.name for p in static_dir.glob("app-studio.*.js"))
    # Keep total 4: current + 3 most recent previous hashes
    assert len(present) == 4
    assert set(present) == set(built_files[-4:])
    assert built_files[0] not in present and built_files[1] not in present

    # Staging dir has no leftover temp files
    staging = static_dir / ".staging"
    assert not staging.exists() or list(staging.iterdir()) == []

    # Manifest and HTML both point to the latest build
    mf = json.loads((static_dir / "app-studio.manifest.json").read_text(encoding="utf-8"))
    assert mf["filename"] == built_files[-1]
    assert f'/static/{built_files[-1]}' in html_file.read_text(encoding="utf-8")


def test_dev_watch_output_is_isolated_from_production_bundle(tmp_path):
    entry = tmp_path / "entry.js"
    static_dir = tmp_path / "static"
    static_dir.mkdir()
    entry.write_text("(function(){ window.__prod = 1; })();\n", encoding="utf-8")

    # 1. Production build
    subprocess.run(
        [
            "node",
            str(BUILD_SCRIPT),
            "--entry",
            str(entry),
            "--static-dir",
            str(static_dir),
            "--no-sync-html",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    mf_path = static_dir / "app-studio.manifest.json"
    mf_before = mf_path.read_text(encoding="utf-8")
    mf_data = json.loads(mf_before)
    prod_bundle = static_dir / mf_data["filename"]
    prod_before = prod_bundle.read_bytes()

    # 2. Modify entry and run dev watch-once
    entry.write_text("(function(){ window.__prod = 999; })();\n", encoding="utf-8")
    subprocess.run(
        [
            "node",
            str(BUILD_SCRIPT),
            "--watch-once",
            "--entry",
            str(entry),
            "--static-dir",
            str(static_dir),
        ],
        capture_output=True,
        text=True,
        check=True,
    )

    dev_out = static_dir / ".dev" / "app-studio.dev.js"
    assert dev_out.is_file()
    assert "window.__prod = 999" in dev_out.read_text(encoding="utf-8")
    # Production bundle and manifest MUST remain untouched
    assert mf_path.read_text(encoding="utf-8") == mf_before
    assert prod_bundle.read_bytes() == prod_before


def test_backend_watch_files_manifest_injection_and_static_headers(tmp_path):
    assert "static/app-studio.manifest.json" in SRV._WATCH_UI_FILES

    # Test dynamic manifest injection overriding stale hash or placeholder
    manifest = load_studio_manifest(ROOT)
    expected_url = manifest["url"]
    placeholder_html = '<meta name="agy-ui-build" content="__AGY_UI_BUILD__"><script src="/static/app-studio.00000000.js" data-agy-studio-bundle></script>'
    rendered = SRV._inject_asset_hashes(placeholder_html, "studio")
    assert expected_url in rendered
    assert "00000000" not in rendered
    assert expected_url + "?v=" not in rendered

    # Test serving hashed bundle, manifest, hidden dir denial, and reverse-proxy prefix rewrite
    captured = {}

    class DummyHandler:
        def __init__(self, path):
            self.path = path
            self.headers = {}

        def _send(self, code, body, ct="text/html", extra=None):
            captured["code"] = code
            captured["body"] = body
            captured["ct"] = ct
            captured["extra"] = dict(extra or [])
            return True

        def _json(self, code, payload):
            captured["code"] = code
            captured["json"] = payload
            return True

        def _auth_cookie_header(self, prefix):
            return ("Set-Cookie", "test=1")

    class DummyCtx:
        HERE = str(ROOT)
        TOKEN = "test-tok"
        _WATCH_UI_FILES = SRV._WATCH_UI_FILES

        @staticmethod
        def load_settings():
            return {"uiEdition": "studio"}

        @staticmethod
        def get(name, default=None):
            return default

    ctx = DummyCtx()

    # 1. Hashed bundle -> 200 + immutable cache
    captured.clear()
    pages_static.handle_get_public(DummyHandler(expected_url), ctx, expected_url, "")
    assert captured["code"] == 200
    assert "javascript" in captured["ct"]
    assert "immutable" in captured["extra"]["Cache-Control"]

    # 2. Manifest -> 200 + no-cache
    captured.clear()
    pages_static.handle_get_public(DummyHandler("/static/app-studio.manifest.json"), ctx, "/static/app-studio.manifest.json", "")
    assert captured["code"] == 200
    assert captured["extra"]["Cache-Control"] == "no-cache"

    # 3. Hidden staging/dev directories -> 404
    for blocked in ("/static/.dev/app-studio.dev.js", "/static/.staging/tmp.js"):
        captured.clear()
        pages_static.handle_get_public(DummyHandler(blocked), ctx, blocked, "")
        assert captured["code"] == 404

    # 4. Reverse-proxy prefix rewrites Studio bundle URL
    captured.clear()
    pages_static.handle_get_public(DummyHandler("/agy/"), ctx, "/", "/agy")
    assert captured["code"] == 200
    body_text = captured["body"].decode("utf-8")
    assert f'src="/agy{expected_url}"' in body_text
    assert 'var B="/agy";window.__AGY_BASE__=B;' in body_text


def test_gitignore_excludes_node_modules_and_dev_staging():
    gi = (ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "node_modules/" in gi
    assert "static/.staging/" in gi
    assert "static/.dev/" in gi
