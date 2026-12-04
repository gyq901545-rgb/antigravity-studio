"""Step 2 E2E HTTP/SSE, auth, B2 POST-only approval, and frontend module verification."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

from starlette.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from v2.app.server import create_app
from v2.ledger.schema import Event, make_ulid
from v2.runtimes.base import Caps, TurnCtx


class _MockRuntime:
    def __init__(self, rt_id: str, approval_cb=None) -> None:
        self.id = rt_id
        self._approval_cb = approval_cb
        self.steered: list[str] = []
        self._cancelled: set[str] = set()

    def caps(self) -> Caps:
        return Caps(context_owner="upstream" if self.id == "acp" else "ledger", can_steer=True, can_cancel=True)

    def list_models(self) -> list[dict[str, Any]]:
        return [{"id": "gemini-4-neon-high", "name": "Gemini 4 Neon"}]

    def list_providers(self) -> list[dict[str, Any]]:
        return [{"id": "mock-relay", "name": "Mock Relay", "models": ["smart"]}]

    def status_view(self) -> dict[str, Any]:
        return {"enabled": True, "ready": True, "models_count": 1}

    def start_turn(self, ctx: TurnCtx, emit: Callable[[Event], None]) -> str:
        if ctx.user_text == "TRIGGER_APPROVAL":
            emit(Event(kind="msg.delta", turn_id=ctx.turn_id, message_id=ctx.assistant_message_id, payload={"delta": "Need approval. ", "part_kind": "text"}, source=self.id))
            req_id = f"req_{ctx.turn_id}"
            approved = bool(self._approval_cb(ctx.session_id, ctx.turn_id, req_id, "delete_file", "high", "delete /tmp/x"))
            emit(Event(kind="tool.result", turn_id=ctx.turn_id, message_id=ctx.assistant_message_id, payload={"call_id": "c1", "name": "delete_file", "ok": approved, "summary": "approved" if approved else "denied"}, source=self.id))
            emit(Event(kind="msg.delta", turn_id=ctx.turn_id, message_id=ctx.assistant_message_id, payload={"delta": "Approved!" if approved else "Denied!", "part_kind": "text"}, source=self.id))
            return "final"

        emit(Event(kind="msg.delta", turn_id=ctx.turn_id, message_id=ctx.assistant_message_id, payload={"delta": f"[{self.id}:{ctx.model}] ", "part_kind": "text"}, source=self.id))
        emit(Event(kind="tool.call", turn_id=ctx.turn_id, message_id=ctx.assistant_message_id, payload={"call_id": "tc1", "name": "read_file", "args": {"path": "demo.py"}}, source=self.id))
        emit(Event(kind="tool.result", turn_id=ctx.turn_id, message_id=ctx.assistant_message_id, payload={"call_id": "tc1", "name": "read_file", "ok": True, "summary": "20 lines"}, source=self.id))
        emit(Event(kind="msg.delta", turn_id=ctx.turn_id, message_id=ctx.assistant_message_id, payload={"delta": f"Reply to {ctx.user_text}", "part_kind": "text"}, source=self.id))
        return "final"

    def steer(self, turn_id: str, text: str) -> bool:
        self.steered.append(text)
        return True

    def cancel(self, turn_id: str) -> None:
        self._cancelled.add(turn_id)

    def resolve_approval(self, req_id: str, approve: bool) -> None:
        return None


def _make_test_app(tmp_path: Path):
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    tok = "test-secret-token-v2"
    (data_dir / "token.txt").write_text(tok, encoding="utf-8")

    broker_holder: list[Any] = []

    def _app_cb(sid, tid, req_id, tname, rlevel, summary):
        return broker_holder[0].wait_for_approval(sid, tid, req_id, tname, rlevel, summary, timeout_sec=10.0)

    acp_rt = _MockRuntime("acp", approval_cb=_app_cb)
    relay_rt = _MockRuntime("relay", approval_cb=_app_cb)
    app = create_app(
        db_path=tmp_path / "e2e.db",
        data_dir=data_dir,
        custom_runtimes={"acp": acp_rt, "relay": relay_rt},
    )
    broker_holder.append(app.state.broker)
    return app, tok


def test_auth_security_and_static_assets(tmp_path: Path) -> None:
    app, tok = _make_test_app(tmp_path)
    with TestClient(app) as client:
        # Public endpoints work without token and never leak token
        hz = client.get("/healthz")
        assert hz.status_code == 200
        assert hz.json()["ok"] is True
        assert hz.json()["network_mode"] == "A1_VPS_HTTPS_WEBPUSH"
        assert hz.json()["unattended_policy"] == "OWNER_STANDING_AUTHORIZATION"

        mf = client.get("/manifest.json")
        assert mf.status_code == 200
        assert tok not in mf.text

        # Protected API rejects missing token
        assert client.get("/api/bootstrap").status_code == 401

        # ?t= sets HttpOnly cookie & allows access
        r_idx = client.get(f"/?t={tok}")
        assert r_idx.status_code == 200
        assert "importmap" in r_idx.text
        assert r_idx.headers["x-content-type-options"] == "nosniff"
        assert "no-store" in r_idx.headers["cache-control"]

        # Subsequent cookie-authenticated static/ESM & API requests succeed
        assert client.get("/web/app.js").status_code == 200
        assert client.get("/web/vendor/preact.module.js").status_code == 200
        assert client.get("/web/vendor/signals.module.js").status_code == 200
        assert client.get("/static/math-render.js").status_code == 200
        assert client.get("/static/vendor/katex/katex.min.js").status_code == 200
        b = client.get("/api/bootstrap")
        assert b.status_code == 200
        assert len(b.json()["official_models"]) == 1


def test_single_thread_cross_engine_relay_fts_and_context(tmp_path: Path) -> None:
    app, tok = _make_test_app(tmp_path)
    hdr = {"Authorization": f"Bearer {tok}"}
    with TestClient(app) as client:
        sid = client.post("/api/sessions", json={"runtime": "acp", "model": "gemini-4-neon-high"}, headers=hdr).json()["session"]["id"]

        # Turn 1 on official ACP
        r1 = client.post(
            f"/api/sessions/{sid}/turns",
            json={"text": "AlphaQuestion", "runtime": "acp", "model": "gemini-4-neon-high", "client_msg_id": "c1"},
            headers=hdr,
        )
        assert r1.status_code == 200
        # Duplicate client_msg_id is idempotent
        r1_dup = client.post(
            f"/api/sessions/{sid}/turns",
            json={"text": "AlphaQuestion", "runtime": "acp", "model": "gemini-4-neon-high", "client_msg_id": "c1"},
            headers=hdr,
        )
        assert r1_dup.status_code == 200
        assert r1_dup.json()["deduplicated"] is True
        assert r1_dup.json()["turn_id"] == r1.json()["turn_id"]

        # Wait briefly for mock turn to finish
        for _ in range(40):
            m = client.get(f"/api/sessions/{sid}/messages", headers=hdr).json()
            if not (m["session"] or {}).get("in_flight_turn_id"):
                break
            time.sleep(0.05)

        # Turn 2 seamlessly switches to relay inside the SAME thread
        r2 = client.post(
            f"/api/sessions/{sid}/turns",
            json={"text": "BetaQuestion", "runtime": "relay", "provider_id": "mock-relay", "model": "smart", "client_msg_id": "c2"},
            headers=hdr,
        )
        assert r2.status_code == 200
        for _ in range(40):
            m = client.get(f"/api/sessions/{sid}/messages", headers=hdr).json()
            if not (m["session"] or {}).get("in_flight_turn_id"):
                break
            time.sleep(0.05)

        msgs = m["messages"]
        assert len(msgs) == 4
        assert [x["role"] for x in msgs] == ["user", "assistant", "user", "assistant"]
        assert "[acp:gemini-4-neon-high]" in msgs[1]["text_plain"]
        assert "[relay:smart]" in msgs[3]["text_plain"]

        # Context inspector & FTS5 search both work
        ctx = client.get(f"/api/context/{sid}", headers=hdr).json()
        assert ctx["message_count"] == 4
        assert ctx["tool_call_count"] == 2
        hits = client.get("/api/search?q=BetaQuestion", headers=hdr).json()["hits"]
        assert len(hits) >= 1 and hits[0]["session_id"] == sid


def test_b2_approval_post_only_and_one_time_token(tmp_path: Path) -> None:
    app, tok = _make_test_app(tmp_path)
    hdr = {"Authorization": f"Bearer {tok}"}
    with TestClient(app) as client:
        sid = client.post("/api/sessions", json={"runtime": "relay", "model": "smart"}, headers=hdr).json()["session"]["id"]

        # Subscribe to hub directly to capture one_time_token issued by TurnBroker
        turn = client.post(
            f"/api/sessions/{sid}/turns",
            json={"text": "TRIGGER_APPROVAL", "runtime": "relay", "model": "smart", "client_msg_id": "c_app"},
            headers=hdr,
        ).json()
        req_id = f"req_{turn['turn_id']}"

        # Wait for pending approval to register
        for _ in range(40):
            pends = app.state.broker.list_pending_approvals(sid)
            if pends:
                break
            time.sleep(0.05)
        assert len(pends) == 1 and pends[0]["req_id"] == req_id

        # GET prefetch MUST be rejected with 405 (never auto-approves!)
        assert client.get(f"/api/approvals/{req_id}").status_code == 405

        # Unauthenticated POST with wrong token rejected
        bad = client.post(f"/api/approvals/{req_id}", json={"approved": True, "token": "wrong"})
        assert bad.status_code == 400 and bad.json()["error"] == "invalid_token"

        # Authenticated POST approves cleanly
        ok = client.post(f"/api/approvals/{req_id}", json={"approved": True}, headers=hdr)
        assert ok.status_code == 200 and ok.json()["approved"] is True

        # Replaying the same approval fails cleanly (already decided / removed)
        replay = client.post(f"/api/approvals/{req_id}", json={"approved": True}, headers=hdr)
        assert replay.status_code == 400

        for _ in range(40):
            m = client.get(f"/api/sessions/{sid}/messages", headers=hdr).json()
            if not (m["session"] or {}).get("in_flight_turn_id"):
                break
            time.sleep(0.05)
        assert "Approved!" in m["messages"][1]["text_plain"]


def test_frontend_markdown_freeze_block_splitter() -> None:
    js_check = f"""
import {{ splitFrozenAndTail }} from 'file://{ROOT}/v2/web/markdown.js';
const md = [
  'Paragraph one.',
  '',
  '```python',
  'def foo():',
  '',
  '    return 1',
  '```',
  '',
  'Active tail still typing'
].join('\\n');
const res = splitFrozenAndTail(md);
if (res.frozen.length !== 2) throw new Error('Expected 2 frozen blocks, got ' + res.frozen.length);
if (!res.frozen[1].includes('return 1')) throw new Error('Code fence was broken at internal blank line');
if (res.tail !== 'Active tail still typing') throw new Error('Wrong tail: ' + res.tail);
console.log('SPLIT_OK');
"""
    r = subprocess.run(["node", "--input-type=module", "-e", js_check], capture_output=True, text=True, check=True)
    assert "SPLIT_OK" in r.stdout


def test_sse_publishes_msg_part_before_turn_end(tmp_path: Path) -> None:
    """Regression: flushed msg.part must reach live SSE before turn.end clears streamingTail."""
    import asyncio

    app, tok = _make_test_app(tmp_path)
    hdr = {"Authorization": f"Bearer {tok}"}
    with TestClient(app) as client:
        sid = client.post("/api/sessions", json={"runtime": "acp", "model": "gemini-4-neon-high"}, headers=hdr).json()["session"]["id"]

        captured: list[dict[str, Any]] = []
        done_ev = threading.Event()
        loop = asyncio.new_event_loop()

        def _pump() -> None:
            asyncio.set_event_loop(loop)
            q = app.state.hub.subscribe(sid, loop)

            async def _drain() -> None:
                try:
                    while True:
                        frame = await asyncio.wait_for(q.get(), timeout=5.0)
                        captured.append(frame)
                        if frame.get("type") == "event" and frame.get("kind") == "turn.end":
                            break
                finally:
                    app.state.hub.unsubscribe(sid, loop, q)
                    done_ev.set()

            loop.run_until_complete(_drain())
            loop.close()

        t = threading.Thread(target=_pump, daemon=True)
        t.start()
        time.sleep(0.05)

        r = client.post(
            f"/api/sessions/{sid}/turns",
            json={"text": "VerifyNoVanish", "runtime": "acp", "model": "gemini-4-neon-high", "client_msg_id": "c_novanish"},
            headers=hdr,
        )
        assert r.status_code == 200
        assert done_ev.wait(timeout=6.0), "Timed out waiting for turn.end on SSE hub"
        t.join(timeout=2.0)

        ev_kinds = [f.get("kind") for f in captured if f.get("type") == "event"]
        assert "msg.part" in ev_kinds, f"msg.part missing from SSE stream: {ev_kinds}"
        assert "turn.end" in ev_kinds
        assert ev_kinds.index("msg.part") < ev_kinds.index("turn.end")
        part_texts = "".join(
            (f.get("payload") or {}).get("text") or ""
            for f in captured
            if f.get("type") == "event" and f.get("kind") == "msg.part"
        )
        assert "Reply to VerifyNoVanish" in part_texts

