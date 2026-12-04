"""Shared frontend bundle & browser helpers for pytest and unittest suites (Phase 4a)."""
import json
import os
from pathlib import Path
import re
import shutil

ROOT = Path(__file__).resolve().parents[1]

STUDIO_BUNDLE_FILE_RE = re.compile(r"^static/app-studio\.[0-9a-f]{8}\.js$")
HTML_STUDIO_SCRIPT_TAG_RE = re.compile(
    r'<script\b[^>]*\bsrc=["\'](/static/app-studio\.[0-9a-f]{8}\.js)["\'][^>]*></script>'
)

_CHROME_FALLBACK_CANDIDATES = (
    "/opt/google/chrome/chrome",
    "/usr/local/bin/chromium",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
    "/root/bin/agy-chromium",
)


def resolve_chrome_executable(env_vars=("COMPOSER_CHROME",)):
    """Return a usable Chromium/Chrome executable path, preferring explicit env vars."""
    for var in env_vars:
        val = (os.environ.get(var) or "").strip()
        if val and os.path.isfile(val) and os.access(val, os.X_OK):
            return val
    for candidate in _CHROME_FALLBACK_CANDIDATES:
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    for cmd in ("google-chrome", "chromium", "chromium-browser"):
        found = shutil.which(cmd)
        if found:
            return found
    pw_root = Path("/root/.cache/ms-playwright")
    if pw_root.is_dir():
        for name in ("chrome", "headless_shell"):
            for found in sorted(pw_root.glob(f"**/{name}")):
                if found.is_file() and os.access(found, os.X_OK):
                    return str(found)
    return None


def load_studio_manifest(root=ROOT):
    """Read and validate static/app-studio.manifest.json."""
    root = Path(root)
    mf_path = root / "static" / "app-studio.manifest.json"
    assert mf_path.is_file(), f"Missing Studio bundle manifest: {mf_path}"
    data = json.loads(mf_path.read_text(encoding="utf-8"))
    rel = str(data.get("file") or "")
    assert STUDIO_BUNDLE_FILE_RE.fullmatch(rel), f"Invalid bundle file in manifest: {rel!r}"
    assert (root / rel).is_file(), f"Manifest points to missing bundle: {rel}"
    return data


def studio_bundle_path(root=ROOT):
    root = Path(root)
    return root / load_studio_manifest(root)["file"]


def studio_bundle_url(root=ROOT):
    return "/" + load_studio_manifest(root)["file"]


def studio_bundle_text(root=ROOT):
    return studio_bundle_path(root).read_text(encoding="utf-8")


def studio_entry_source(root=ROOT):
    return (Path(root) / "frontend" / "src" / "boot.js").read_text(encoding="utf-8")


def load_edition_html(edition="index.html", root=ROOT):
    return (Path(root) / edition).read_text(encoding="utf-8")


def load_edition_script_bundle(edition="index.html", root=ROOT):
    """Return the runtime JS bundle text for Studio, or full classic HTML for index_classic.html."""
    if edition == "index_classic.html":
        return load_edition_html(edition, root=root)
    return studio_bundle_text(root=root)


def load_edition_combined_view(edition="index.html", root=ROOT):
    """Return HTML + runtime JS bundle text (plus Studio entry source for exact-quote assertions)."""
    html = load_edition_html(edition, root=root)
    if edition == "index_classic.html":
        return html
    return html + "\n" + studio_bundle_text(root=root) + "\n" + studio_entry_source(root=root)


def load_edition_runtime_view(edition="index.html", root=ROOT):
    """Return only HTML + built runtime bundle (strictly what the browser receives)."""
    html = load_edition_html(edition, root=root)
    if edition == "index_classic.html":
        return html
    return html + "\n" + studio_bundle_text(root=root)


def _inject_bundle_hook(bundle_js, hook_js, *, replace_boot=True):
    marker = "  boot();\n})();"
    assert bundle_js.count(marker) == 1, f"Expected unique Studio boot marker, found {bundle_js.count(marker)}"
    tail = "\n})();" if replace_boot else "\n  boot();\n})();"
    return bundle_js.replace(marker, hook_js.rstrip("\n") + tail, 1)


def inject_edition_boot_hook(edition, hook_js, *, replace_boot=True, html_transform=None, root=ROOT):
    """Inject a test hook at the IIFE boot boundary for either Studio (hashed bundle) or Classic (inline)."""
    html = load_edition_html(edition, root=root)
    if html_transform is not None:
        html = html_transform(html)
    if edition == "index_classic.html":
        marker = "  boot();\n})();"
        assert html.count(marker) == 1, f"Expected unique Classic boot marker, found {html.count(marker)}"
        tail = "\n})();" if replace_boot else "\n  boot();\n})();"
        return html.replace(marker, hook_js.rstrip("\n") + tail, 1), {}

    url = studio_bundle_url(root=root)
    assert url in html, f"Expected {url} script tag in {edition}"
    bundle_js = studio_bundle_text(root=root)
    patched_js = _inject_bundle_hook(bundle_js, hook_js, replace_boot=replace_boot)
    return html, {url: patched_js}


def inline_studio_bundle_for_file_uri(html, hook_js, *, replace_boot=True, root=ROOT):
    """Inline the built Studio bundle (with hook injected) into standalone HTML for file:// dump-dom tests."""
    url = studio_bundle_url(root=root)
    assert url in html, f"Expected {url} script tag in Studio HTML"
    bundle_js = studio_bundle_text(root=root)
    patched_js = _inject_bundle_hook(bundle_js, hook_js, replace_boot=replace_boot)
    tag_re = re.compile(
        r'<script\b[^>]*\bsrc=["\']' + re.escape(url) + r'["\'][^>]*></script>'
    )
    assert tag_re.search(html), f"Expected script tag for {url}"
    # Use lambda replacement so backslashes in bundle_js are never interpreted as regex escapes.
    return tag_re.sub(lambda _: "<script>\n" + patched_js + "\n</script>", html, count=1)
