"""Zero-resident-RAM (<30ms) Post-Patch Micro-Gates for Python AST & native JS ESM/htm.

Replaces 400MB+ resident LSPs on mobile containers:
- Python: in-process `ast.parse()` + top-level export signature diff + `rg` caller scan.
- JS ESM/htm: `node --check` syntax gate + relative import path verification + htm tag balance check.
"""

from __future__ import annotations

import ast
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any

_JS_IMPORT_RE = re.compile(r"""(?:import|export)\s+(?:[^'"]*?\s+from\s+)?['"](\.[^'"]+)['"]""")
_ROOT_MARKERS = (".git", "pyproject.toml", "package.json", "server.py")


def _detect_repo_root(path: Path, repo_root: str | Path | None = None) -> Path:
    """Resolve true project root upward (up to 5 levels) without escaping AGY_WORKDIR in sandbox mode."""
    start = Path(repo_root).resolve() if repo_root else path.resolve().parent
    cur = start if start.is_dir() else start.parent
    best = cur
    jail_root: Path | None = None
    broker_on = bool(
        (os.environ.get("TOOL_BROKER_SOCK") or "").strip()
        or (os.environ.get("TOOL_BROKER_REQUIRED") or "").strip().lower() in ("1", "true", "yes")
    )
    if broker_on and os.environ.get("AGY_WORKDIR"):
        try:
            jr = Path(os.environ["AGY_WORKDIR"]).resolve()
            if cur == jr or jr in cur.parents:
                jail_root = jr
        except OSError:
            jail_root = None
    for _ in range(6):
        if any((cur / m).exists() for m in _ROOT_MARKERS):
            best = cur
            if (cur / ".git").exists():
                return cur
        if jail_root is not None and cur == jail_root:
            break
        if cur.parent == cur:
            break
        cur = cur.parent
    return best


def _extract_py_exports(src: str) -> dict[str, str]:
    """Extract top-level function/class signatures using stdlib `ast`."""
    tree = ast.parse(src)
    exports: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name.startswith("_"):
                continue
            args = [a.arg for a in node.args.posonlyargs + node.args.args]
            if node.args.vararg:
                args.append("*" + node.args.vararg.arg)
            kwonly = [a.arg for a in node.args.kwonlyargs]
            if kwonly:
                if not node.args.vararg:
                    args.append("*")
                args.extend(kwonly)
            if node.args.kwarg:
                args.append("**" + node.args.kwarg.arg)
            exports[node.name] = f"def({', '.join(args)})"
        elif isinstance(node, ast.ClassDef):
            if node.name.startswith("_"):
                continue
            init_sig = "class"
            for item in node.body:
                if isinstance(item, ast.FunctionDef) and item.name == "__init__":
                    cargs = [a.arg for a in item.args.args[1:]]
                    init_sig = f"class.__init__({', '.join(cargs)})"
                    break
            exports[node.name] = init_sig
    return exports


def _find_callers_rg(symbol: str, repo_root: Path, exclude_file: Path, limit: int = 10) -> list[str]:
    if not repo_root.exists() or not symbol:
        return []
    try:
        r = subprocess.run(
            ["rg", "-n", "--no-heading", "-w", symbol, str(repo_root), "-g", "*.py"],
            capture_output=True,
            text=True,
            timeout=2.0,
        )
        if r.returncode not in (0, 1):
            return []
        hits: list[str] = []
        ex_str = str(exclude_file.resolve())
        for line in r.stdout.splitlines():
            parts = line.split(":", 2)
            if len(parts) < 2:
                continue
            fpath = str(Path(parts[0]).resolve())
            if fpath == ex_str:
                continue
            try:
                rel = str(Path(fpath).relative_to(repo_root.resolve()))
            except ValueError:
                rel = Path(fpath).name
            hits.append(f"{rel}:{parts[1]}")
            if len(hits) >= limit:
                break
        return hits
    except Exception:
        return []


def check_python_patch(
    path: str | Path,
    before_src: str | None,
    after_src: str,
    *,
    repo_root: str | Path | None = None,
) -> dict[str, Any]:
    """Run in-process Python AST syntax + exported signature change + caller impact gate."""
    p = Path(path)
    try:
        after_exports = _extract_py_exports(after_src)
    except SyntaxError as exc:
        return {
            "ok": False,
            "hard_error": True,
            "kind": "python_ast",
            "error": f"Python SyntaxError at {p.name}:{exc.lineno}:{exc.offset}: {exc.msg}",
            "warnings": [],
        }

    warnings: list[str] = []
    if before_src is not None:
        try:
            before_exports = _extract_py_exports(before_src)
        except SyntaxError:
            before_exports = {}

        root = _detect_repo_root(p, repo_root)
        for sym, old_sig in before_exports.items():
            new_sig = after_exports.get(sym)
            if new_sig is None:
                callers = _find_callers_rg(sym, root, p)
                if callers:
                    warnings.append(
                        f"[AST 契约预警] 公共符号 `{sym}` 已被删除，请检查 {len(callers)} 处调用方: {', '.join(callers)}"
                    )
            elif new_sig != old_sig:
                callers = _find_callers_rg(sym, root, p)
                if callers:
                    warnings.append(
                        f"[AST 契约预警] 符号 `{sym}` 签名由 `{old_sig}` 变为 `{new_sig}`，请同步检查 {len(callers)} 处调用方: {', '.join(callers)}"
                    )

    return {"ok": True, "hard_error": False, "kind": "python_ast", "error": "", "warnings": warnings}


def _resolve_js_rel_target(parent: Path, rel_spec: str) -> Path | None:
    clean = rel_spec.split("?", 1)[0].split("#", 1)[0]
    if not clean:
        return None
    base = (parent / clean).resolve()
    candidates = [base]
    if not base.suffix:
        candidates.extend([
            base.with_suffix(".js"),
            base.with_suffix(".mjs"),
            base / "index.js",
            base / "index.mjs",
        ])
    for cand in candidates:
        if cand.exists():
            return cand
    return None


def check_js_esm_patch(
    path: str | Path,
    after_src: str,
) -> dict[str, Any]:
    """Run pre-write `node --check` on temp file + soft relative ESM import check (prevents iPad white-screen)."""
    p = Path(path).resolve()
    warnings: list[str] = []

    # 1. Syntax check via `node --check` on an isolated temp file (works BEFORE writing target file!)
    tmp_path: str | None = None
    try:
        tmp_dir = str(p.parent) if p.parent.exists() else None
        suf = p.suffix if p.suffix in (".js", ".mjs", ".cjs") else ".js"
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=suf, dir=tmp_dir, delete=False) as tf:
            tf.write(after_src)
            tmp_path = tf.name
        r = subprocess.run(
            ["node", "--check", tmp_path],
            capture_output=True,
            text=True,
            timeout=3.0,
        )
        if r.returncode != 0:
            err = (r.stderr or r.stdout or "JS syntax error").strip().splitlines()[:6]
            return {
                "ok": False,
                "hard_error": True,
                "kind": "js_esm",
                "error": "\n".join(err),
                "warnings": [],
            }
    except FileNotFoundError:
        warnings.append("[JS 门禁提示] 未检测到 node，跳过语法校验")
    except Exception as exc:
        warnings.append(f"[JS 门禁提示] 语法校验异常: {exc}")
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass

    # 2. Relative ESM import path existence check (explicit .js/.mjs missing sets ok=False but hard_error=False)
    for m in _JS_IMPORT_RE.finditer(after_src):
        rel_spec = m.group(1)
        if _resolve_js_rel_target(p.parent, rel_spec) is None:
            clean = rel_spec.split("?", 1)[0].split("#", 1)[0]
            if clean.endswith((".js", ".mjs", ".cjs")):
                return {
                    "ok": False,
                    "hard_error": False,
                    "kind": "js_esm",
                    "error": f"ESM import 目标不存在: `{rel_spec}` (位于 {p.name})",
                    "warnings": warnings,
                }
            warnings.append(f"[ESM 导入预警] 相对导入目标未找到: `{rel_spec}` (位于 {p.name})")

    # 3. Quick `html` tagged template backtick balance sanity check
    if "htm" in after_src and "html`" in after_src:
        unescaped = len(re.findall(r"(?<!\\)`", after_src))
        if unescaped % 2 != 0:
            return {
                "ok": False,
                "hard_error": True,
                "kind": "js_esm",
                "error": "检测到未闭合的反引号模板字符串 (`html\\`...`)，可能导致前端白屏",
                "warnings": warnings,
            }

    return {"ok": True, "hard_error": False, "kind": "js_esm", "error": "", "warnings": warnings}


def run_post_patch_gate(
    path: str | Path,
    before_src: str | None,
    after_src: str,
    *,
    repo_root: str | Path | None = None,
) -> dict[str, Any]:
    """Dispatch file-appropriate zero-RAM micro-gate and format a compact diagnostic banner."""
    p = Path(path)
    suf = p.suffix.lower()
    if suf == ".py":
        res = check_python_patch(p, before_src, after_src, repo_root=repo_root)
    elif suf in (".js", ".mjs"):
        res = check_js_esm_patch(p, after_src)
    else:
        res = {"ok": True, "hard_error": False, "kind": "none", "error": "", "warnings": []}

    res.setdefault("hard_error", not bool(res.get("ok", True)))
    lines = []
    if not res["ok"] and res.get("error"):
        lines.append(f"[微门禁阻断] {res['error']}")
    lines.extend(res.get("warnings") or [])
    res["diagnostic_text"] = "\n".join(lines)
    return res
