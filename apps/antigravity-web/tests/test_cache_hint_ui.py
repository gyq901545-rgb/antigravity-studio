from pathlib import Path
from _frontend_helpers import load_edition_runtime_view

ROOT = Path(__file__).resolve().parents[1]


def test_both_frontends_expose_nonblocking_context_hint_controls():
    for name in ("index.html", "index_classic.html"):
        text = load_edition_runtime_view(name, root=ROOT)
        assert 'id="cacheHint" role="status"' in text
        assert 'id="cacheHintNew"' in text and 'id="cacheHintIgnore"' in text
        assert "CACHE_HINT.eligible" in text
        assert "await newSession()" in text
        # The hint only toggles its own presentation; the send path remains independent.
        assert "dispatchBoard.beforeSend" in text
        assert "loadSessionUsage();" in text


def test_server_hint_requires_official_context_and_both_triggers_are_soft():
    text = "\n".join(
        [(ROOT / "server.py").read_text(encoding="utf-8")]
        + [p.read_text(encoding="utf-8") for p in sorted((ROOT / "routes").glob("*.py"))]
    )
    assert 'get("source") == "acp"' in text
    assert '>= 100000' in text
    assert 'idle_seconds >= 3600' in text
    assert 'if prefix_changed:' in text
    assert '"eligible": bool(eligible_ctx and reasons)' in text
    assert '"handoffSummary": res.get("summary") or ""' in text


def test_observation_does_not_store_prompt_content():
    text = (ROOT / "usage_ledger.py").read_text(encoding="utf-8")
    block = text.split("def record_observation(", 1)[1].split("def latest_native_observation", 1)[0]
    assert "prompt=" not in block
    assert "prompt_body" not in block
    assert "prefix_hash" in block and "input_uncached" in block and "cache_read" in block
