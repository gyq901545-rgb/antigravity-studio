"""Step 3 verification: Dual-engine Time Travel + Single-Hunk Revert, Micro-Gates, and A1 Notify."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from starlette.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from v2.app.server import create_app
from v2.engine.micro_gates import run_post_patch_gate
from v2.engine.notify import build_safe_approval_url, load_notify_config, save_notify_config, scrub_alert_text
from v2.engine.timetravel import TimeTravelEngine, detect_git_root


def _init_git_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=str(repo), check=True)
    subprocess.run(["git", "config", "user.email", "v2@local"], cwd=str(repo), check=True)
    subprocess.run(["git", "config", "user.name", "v2"], cwd=str(repo), check=True)
    (repo / "app.py").write_text(
        "\n".join([f"line_{i} = {i}" for i in range(1, 35)]) + "\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "-A"], cwd=str(repo), check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(repo), check=True)


def test_shadow_git_time_travel_single_hunk_and_turn_revert(tmp_path: Path) -> None:
    repo = tmp_path / "demo_repo"
    _init_git_repo(repo)
    tt = TimeTravelEngine(tmp_path / "cp")

    # Blacklist guard: /root must NEVER be treated as Shadow Git root
    assert detect_git_root("/root") is None
    assert detect_git_root(repo) == repo.resolve()

    # Unrelated user file left untracked — must survive revert untouched!
    (repo / "user_notes.txt").write_text("keep me", encoding="utf-8")
    head_before = subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(repo), capture_output=True, text=True).stdout.strip()

    tt.capture_before("s1", "turn_1", repo)

    # Make TWO well-separated hunks in app.py + create a new file
    lines = (repo / "app.py").read_text(encoding="utf-8").splitlines()
    lines[1] = "line_2 = 222  # hunk1"
    lines[30] = "line_31 = 3131  # hunk2"
    (repo / "app.py").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (repo / "created_in_turn.py").write_text("x = 1\n", encoding="utf-8")

    cp = tt.capture_after("s1", "turn_1")
    assert "app.py" in cp["files"]
    assert "created_in_turn.py" in cp["files"]

    # User git log & HEAD must remain 100% untouched (zero pollution!)
    head_after = subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(repo), capture_output=True, text=True).stdout.strip()
    assert head_before == head_after

    info = tt.get_turn_diff_and_hunks("s1", "turn_1")
    app_hunks = [h for h in info["hunks"] if h["file"] == "app.py"]
    assert len(app_hunks) == 2

    # Touch single-Hunk revert: revert ONLY hunk 1, keep hunk 2 intact!
    res = tt.revert_hunk(repo, app_hunks[0]["patch_text"])
    assert res["ok"] is True
    cur_text = (repo / "app.py").read_text(encoding="utf-8")
    assert "line_2 = 2\n" in cur_text
    assert "line_31 = 3131  # hunk2" in cur_text

    # Full turn revert: restores app.py and deletes created_in_turn.py, keeping user_notes.txt!
    rt = tt.revert_turn("s1", "turn_1")
    assert rt["ok"] is True
    assert "line_31 = 31\n" in (repo / "app.py").read_text(encoding="utf-8")
    assert not (repo / "created_in_turn.py").exists()
    assert (repo / "user_notes.txt").read_text(encoding="utf-8") == "keep me"


def test_non_git_fallback_unified_hunk_revert(tmp_path: Path) -> None:
    ws = tmp_path / "plain_dir"
    ws.mkdir()
    f = ws / "notes.txt"
    f.write_text("alpha\nbeta\ngamma\n", encoding="utf-8")

    tt = TimeTravelEngine(tmp_path / "cp_plain")
    m = tt.capture_before("s2", "turn_2", ws, candidate_files=[str(f)])
    assert m["mode"] == "file_snapshot"

    f.write_text("alpha\nbeta_edited\ngamma\n", encoding="utf-8")
    tt.capture_after("s2", "turn_2", touched_files=[str(f)])

    info = tt.get_turn_diff_and_hunks("s2", "turn_2")
    assert info["mode"] == "file_snapshot"
    assert len(info["hunks"]) == 1

    # Unified single-Hunk revert works identically in non-Git directories!
    rev = tt.revert_hunk(ws, info["hunks"][0]["patch_text"])
    assert rev["ok"] is True
    assert f.read_text(encoding="utf-8") == "alpha\nbeta\ngamma\n"


def test_post_patch_micro_gates_python_ast_and_js_esm(tmp_path: Path) -> None:
    # 1. Python AST signature change + caller impact warning
    repo = tmp_path / "pyrepo"
    repo.mkdir()
    lib = repo / "lib.py"
    caller = repo / "caller.py"
    before = "def compute(a, b):\n    return a + b\n"
    after = "def compute(a, b, c=0):\n    return a + b + c\n"
    lib.write_text(after, encoding="utf-8")
    caller.write_text("from lib import compute\nx = compute(1, 2)\n", encoding="utf-8")

    gate = run_post_patch_gate(lib, before, after, repo_root=repo)
    assert gate["ok"] is True
    assert any("caller.py:2" in w and "compute" in w for w in gate["warnings"])

    # SyntaxError blocked immediately
    bad = run_post_patch_gate(lib, before, "def broken(:\n    pass\n", repo_root=repo)
    assert bad["ok"] is False
    assert "SyntaxError" in bad["error"]

    # 2. JS ESM micro-gate on our real v2 frontend files (must pass cleanly!)
    for js_file in ("v2/web/markdown.js", "v2/web/store.js", "v2/web/app.js"):
        p = ROOT / js_file
        res = run_post_patch_gate(p, None, p.read_text(encoding="utf-8"))
        assert res["ok"] is True, f"Micro-gate failed on {js_file}: {res}"

    # Missing relative import blocked (prevents iPad white screen)
    bad_js = tmp_path / "broken.js"
    bad_js.write_text("import { x } from './does_not_exist.js';\nconsole.log(x);\n", encoding="utf-8")
    res_bad = run_post_patch_gate(bad_js, None, bad_js.read_text(encoding="utf-8"))
    assert res_bad["ok"] is False
    assert "does_not_exist.js" in res_bad["error"]


def test_notify_privacy_scrub_and_http_endpoints(tmp_path: Path) -> None:
    # Privacy scrubbing strips keys and raw file paths
    scrubbed = scrub_alert_text("rm -rf /etc/shadow using sk-secret1234567890")
    assert "sk-secret" not in scrubbed
    assert "/etc/shadow" not in scrubbed

    # Approval URL opens UI only (never GET /api/approvals/...)
    url = build_safe_approval_url("https://workbench.example.com", "req_123", "tok_xyz")
    assert url == "https://workbench.example.com/?approval=req_123&otk=tok_xyz"
    assert "/api/approvals" not in url

    # HTTP integration with Starlette v2 server
    ddir = tmp_path / "data"
    ddir.mkdir()
    tok = "step3-secret-tok"
    (ddir / "token.txt").write_text(tok, encoding="utf-8")
    app = create_app(db_path=tmp_path / "s3.db", data_dir=ddir, enable_acp=False)
    hdr = {"Authorization": f"Bearer {tok}"}

    with TestClient(app) as client:
        # Save & read notify config (secrets never echoed back)
        r = client.post(
            "/api/notify/config",
            json={"public_base_url": "https://workbench.example.com", "telegram_bot_token": "123:fake_tg_secret_abcdefghijklmn", "telegram_chat_id": "999"},
            headers=hdr,
        )
        assert r.status_code == 200
        assert r.json()["telegram_configured"] is True
        assert "fake_tg_secret_abcdefghijklmn" not in r.text

        # Gate check API on real v2 frontend file
        g = client.post("/api/gate/check", json={"path": str(ROOT / "v2/web/app.js")}, headers=hdr)
        assert g.status_code == 200 and g.json()["ok"] is True

        # Checkpoints list API works cleanly
        c = client.get("/api/sessions/demo_sid/checkpoints", headers=hdr)
        assert c.status_code == 200 and c.json()["checkpoints"] == []
