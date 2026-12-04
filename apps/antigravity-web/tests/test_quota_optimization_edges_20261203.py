"""Offline regressions for B3/B5 and summary attribution; no CLI, network or service startup."""
import ast
from pathlib import Path
import sys
from types import MethodType, SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _source_tree():
    return ast.parse((ROOT / "server.py").read_text(encoding="utf-8"))


def _acp_source_tree():
    return ast.parse((ROOT / "services" / "acp_client.py").read_text(encoding="utf-8"))


def _acp_model_methods():
    tree = _acp_source_tree()
    acp = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "AcpClient")
    wanted = [n for n in acp.body if isinstance(n, ast.FunctionDef)
              and n.name in ("new_session", "set_model")]
    cls = ast.ClassDef(name="TestACP", bases=[], keywords=[], body=wanted, decorator_list=[])
    ns = {"WORKDIR": "/tmp/workdir"}
    exec(compile(ast.fix_missing_locations(ast.Module(body=[cls], type_ignores=[])),
                 "<ACP model methods>", "exec"), ns)
    return ns["TestACP"]


def _quota_route():
    tree = ast.parse((ROOT / "routes" / "admin_quota.py").read_text(encoding="utf-8"))
    get = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "handle_get")
    branch = next(n for n in get.body if isinstance(n, ast.If)
                  and isinstance(n.test, ast.Compare)
                  and any(isinstance(x, ast.Constant) and x.value == "/api/quota"
                          for x in n.test.comparators))
    ctx_assign = ast.parse("ctx = SimpleNamespace(**globals())").body[0]
    p_assign = ast.parse("p = urlparse(h.path).path").body[0]
    fn = ast.FunctionDef(
        name="legacy_quota_route",
        args=ast.arguments(posonlyargs=[], args=[ast.arg(arg="h")],
                           kwonlyargs=[], kw_defaults=[], defaults=[]),
        body=[ctx_assign, p_assign, branch],
        decorator_list=[],
    )
    ns = {"SimpleNamespace": SimpleNamespace}
    exec(compile(ast.fix_missing_locations(ast.Module(body=[fn], type_ignores=[])),
                 "<legacy quota adapter>", "exec"), ns)
    return ns["legacy_quota_route"]


def _client(request_fn):
    cls = _acp_model_methods()
    client = cls()
    client.loaded_sessions = set()
    client.confirmed_session_models = {}
    client.models, client.modes, client.config_options = [], {}, []
    client.request = MethodType(request_fn, client)
    return client


def test_b3_confirmed_same_model_skips_only_redundant_rpc():
    calls = []
    def request(self, method, params, **kwargs):
        calls.append((method, params))
        return {"models": {"currentModelId": params["modelId"]}}
    client = _client(request)
    client.confirmed_session_models["native"] = "model-a"

    result = client.set_model("native", "model-a")
    assert result["skipped"] is True
    assert calls == []

    client.set_model("native", "model-b")
    assert calls == [("session/set_model", {"sessionId": "native", "modelId": "model-b"})]
    assert client.confirmed_session_models["native"] == "model-b"


def test_b3_unknown_new_and_force_paths_call_and_propagate_failures():
    calls = []
    def request(self, method, params, **kwargs):
        calls.append((method, params))
        if method == "session/new":
            return {"sessionId": "native", "models": {"currentModelId": "stale"}}
        if method == "session/set_model":
            return {"models": {"currentModelId": "model-a"}}
        raise AssertionError(method)
    client = _client(request)
    client._acp_sessions_ts = 0
    assert client.new_session(model="model-a") == "native"
    assert [x[0] for x in calls] == ["session/new", "session/set_model"]
    assert client.confirmed_session_models["native"] == "model-a"

    client.set_model("native", "model-a", force=True)
    assert calls[-1][0] == "session/set_model"

    def rejected(self, method, params, **kwargs):
        raise RuntimeError("upstream refused")
    client.request = MethodType(rejected, client)
    with pytest.raises(RuntimeError, match="upstream refused"):
        client.set_model("unknown", "model-a")
    assert client.confirmed_session_models["native"] == "model-a"


def test_b3_wrong_reported_model_is_explicit_error_and_not_confirmed():
    def request(self, method, params, **kwargs):
        return {"models": {"currentModelId": "different-model"}}
    client = _client(request)
    client.confirmed_session_models["native"] = "old-model"
    with pytest.raises(RuntimeError, match="不同型号"):
        client.set_model("native", "target-model")
    assert client.confirmed_session_models["native"] == "old-model"


def test_b5_legacy_quota_uses_dashboard_and_preserves_unknown_fields():
    calls = []
    snapshot = {"slots": [{"id": "slot-3", "active": True, "quotas": [],
                           "fetchedAt": 0, "error": "not ready", "stale": False}]}
    dashboard = SimpleNamespace(
        snapshot=lambda: calls.append(("snapshot", None)) or snapshot,
        refresh=lambda slot_id=None: calls.append(("refresh", slot_id)) or snapshot)
    handler = SimpleNamespace(path="/api/quota", _json=lambda code, data: (code, data))
    ns = {"urlparse": __import__("urllib.parse", fromlist=["urlparse"]).urlparse,
          "parse_qs": __import__("urllib.parse", fromlist=["parse_qs"]).parse_qs,
          "QUOTA_DASHBOARD": dashboard,
          "get_active_agy_slot": lambda: {"id": "slot-3"}}
    route = _quota_route()
    route.__globals__.update(ns)
    status, payload = route(handler)
    assert status == 200
    assert payload["ok"] is False
    assert payload["slot"] == "slot-3"
    assert payload["quotas"] == []
    assert payload["credits"] == {"remaining": "", "upgradeUrl": ""}
    assert payload["fetchedAt"] == 0
    assert payload["rawError"] == "not ready"
    assert payload["refreshing"] is False
    assert payload["status"] == "unknown"
    assert payload["queryGen"] == 0
    assert calls == [("snapshot", None), ("refresh", "slot-3")]


def test_b5_force_refresh_still_delegates_to_dashboard_cooldown():
    calls = []
    snapshot = {"slots": [{"id": "slot-3", "active": True,
                           "quotas": [{"group": "G", "pct": 50}], "fetchedAt": 123,
                           "stale": False}]}
    dashboard = SimpleNamespace(snapshot=lambda: calls.append(("snapshot", None)) or snapshot,
                                refresh=lambda slot_id=None: calls.append(("refresh", slot_id)) or snapshot)
    handler = SimpleNamespace(path="/api/quota?refresh=1", _json=lambda code, data: (code, data))
    route = _quota_route()
    route.__globals__.update({"urlparse": __import__("urllib.parse", fromlist=["urlparse"]).urlparse,
                              "parse_qs": __import__("urllib.parse", fromlist=["parse_qs"]).parse_qs,
                              "QUOTA_DASHBOARD": dashboard,
                              "get_active_agy_slot": lambda: {"id": "slot-3"}})
    status, payload = route(handler)
    assert status == 200 and payload["ok"] is True
    assert payload["credits"] == {"remaining": "", "upgradeUrl": ""}
    assert calls == [("snapshot", None), ("refresh", "slot-3")]


def test_b5_refreshes_active_stale_slot_only_and_returns_refreshed_snapshot():
    calls = []
    before = {"slots": [
        {"id": "slot-3", "active": True, "quotas": [{"group": "old"}],
         "fetchedAt": 100, "stale": True},
        {"id": "slot-1", "active": False, "quotas": [{"group": "fresh"}],
         "fetchedAt": 200, "stale": False}]}
    after = {"slots": [
        {"id": "slot-3", "active": True, "quotas": [{"group": "new"}],
         "fetchedAt": 300, "stale": False}]}
    def refresh(slot_id=None):
        calls.append(slot_id)
        return after
    dashboard = SimpleNamespace(snapshot=lambda: before, refresh=refresh)
    handler = SimpleNamespace(path="/api/quota", _json=lambda code, data: (code, data))
    route = _quota_route()
    route.__globals__.update({"urlparse": __import__("urllib.parse", fromlist=["urlparse"]).urlparse,
                              "parse_qs": __import__("urllib.parse", fromlist=["parse_qs"]).parse_qs,
                              "QUOTA_DASHBOARD": dashboard,
                              "get_active_agy_slot": lambda: {"id": "slot-3"}})
    status, payload = route(handler)
    assert status == 200 and payload["quotas"] == [{"group": "new"}]
    assert calls == ["slot-3"]


def test_b5_does_not_refresh_a_fresh_active_slot():
    calls = []
    snapshot = {"slots": [{"id": "slot-3", "active": True,
                           "quotas": [{"group": "G"}], "fetchedAt": 123,
                           "stale": False}]}
    dashboard = SimpleNamespace(snapshot=lambda: snapshot,
                                refresh=lambda slot_id=None: calls.append(slot_id) or snapshot)
    handler = SimpleNamespace(path="/api/quota", _json=lambda code, data: (code, data))
    route = _quota_route()
    route.__globals__.update({"urlparse": __import__("urllib.parse", fromlist=["urlparse"]).urlparse,
                              "parse_qs": __import__("urllib.parse", fromlist=["parse_qs"]).parse_qs,
                              "QUOTA_DASHBOARD": dashboard,
                              "get_active_agy_slot": lambda: {"id": "slot-3"}})
    status, payload = route(handler)
    assert status == 200 and payload["quotas"] == [{"group": "G"}]
    assert calls == []


def test_acp_request_boundary_records_actual_rpc_identity_and_counters(monkeypatch):
    import hashlib
    import json
    import queue
    import threading
    import time
    import uuid
    import usage_ledger

    tree = _acp_source_tree()
    acp = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "AcpClient")
    method = next(n for n in acp.body if isinstance(n, ast.FunctionDef) and n.name == "request")
    cls = ast.ClassDef(name="TestRequestBoundary", bases=[], keywords=[], body=[method], decorator_list=[])
    ns = {"hashlib": hashlib, "json": json, "queue": queue, "threading": threading,
          "time": time, "uuid": uuid, "_BOOT_ID": "test-boot",
          "_ACP_OBSERVATION_PREVIOUS": {},
          "_cache_prefix_fingerprints": lambda: ("a" * 64, "b" * 64),
          "get_active_agy_slot": lambda: {"id": "slot-3"},
          "STATE": "/unused-test-state"}
    exec(compile(ast.fix_missing_locations(ast.Module(body=[cls], type_ignores=[])),
                 "<ACP request boundary>", "exec"), ns)

    class Ledger:
        def __init__(self):
            self.begin = None
            self.observation = None
            self.ended = None
        def begin_request(self, *args, **kwargs):
            self.begin = (args, kwargs)
            return True
        def record_observation(self, request_id, **kwargs):
            self.observation = (request_id, kwargs)
        def end_request(self, request_id, **kwargs):
            self.ended = (request_id, kwargs)

    ledger = Ledger()
    monkeypatch.setattr(usage_ledger, "get_ledger", lambda state: ledger)
    client = ns["TestRequestBoundary"]()
    client.confirmed_session_models = {"native-session": "model-high"}
    client.pending = {}
    client.prompt_routes = {}
    client.route_lock = threading.RLock()
    client.lock = threading.Lock()
    client.ensure_session = lambda sid: None

    class Stdin:
        def write(self, line):
            request = json.loads(line)
            client.pending[request["id"]].put({"id": request["id"], "result": {
                "usage": {"inputTokens": 12, "cachedReadTokens": 34, "outputTokens": 56,
                            "thoughtTokens": 999}}})
        def flush(self):
            pass
    client.proc = SimpleNamespace(poll=lambda: None, pid=12345, stdin=Stdin())
    context = {"role": "summary", "web_sid": "web-session", "task_id": None,
               "parent_task_id": "parent-task", "parent_native_sid": "parent-native"}
    result = client.request("session/prompt", {"sessionId": "native-session",
                           "prompt": [{"type": "text", "text": "PRIVATE PROMPT"}]},
                           usage_context=context)

    assert result["usage"]["outputTokens"] == 56
    (request_id, native_sid, slot), metadata = ledger.begin
    assert uuid.UUID(request_id)
    assert (native_sid, slot) == ("native-session", "slot-3")
    assert metadata["role"] == "summary"
    assert metadata["web_sid"] == "web-session"
    assert metadata["parent_task_id"] == "parent-task"
    assert metadata["parent_native_sid"] == "parent-native"
    observed_id, observed = ledger.observation
    assert observed_id == request_id
    assert (observed["input_uncached"], observed["cache_read"], observed["output"]) == (12, 34, 56)
    assert observed["role"] == "summary" and observed["native_sid"] == native_sid
    assert ledger.ended == (request_id, {"status": "completed"})
    assert "prompt" not in metadata and "PRIVATE PROMPT" not in repr(ledger.__dict__)


def test_summary_rpc_context_is_forwarded_and_role_is_summary(monkeypatch):
    import compress as C
    captured = {}
    def fake_call(messages, **kwargs):
        captured.update(kwargs)
        return "short faithful summary"
    monkeypatch.setattr(C, "_fmt", lambda messages: "source history")
    monkeypatch.setattr(C, "_get_enc", lambda: SimpleNamespace(
        encode=lambda text, disallowed_special=(): [1, 2, 3],
        decode_bytes=lambda ids: b"source history"))
    monkeypatch.setattr(C, "count_tokens", lambda value: 100 if isinstance(value, list) else 5)
    monkeypatch.setattr(C, "_call", fake_call)
    import agent_tools
    monkeypatch.setattr(agent_tools, "save_artifact", lambda *a, **k: ("artifact-id", None))
    context = {"role": "main", "web_sid": "web-session",
               "parent_task_id": "parent-task", "parent_native_sid": "native-parent"}
    summary, artifact = C._summarize_head([{"role": "user", "content": "source"}],
                                          route={"kind": "official"}, usage_context=context)
    assert artifact == "artifact-id" and "short faithful summary" in summary
    assert captured["usage_context"] == {**context, "role": "summary"}


def test_summary_callback_receives_metadata_without_changing_default_contract(monkeypatch):
    import compress as C
    seen = []
    def callback(messages, model=None, timeout=180, usage_context=None):
        seen.append((model, timeout, usage_context))
        return "summary text", "selected-model"
    monkeypatch.setattr(C, "_ACP_SUMMARIZER", callback)
    assert C._call([], usage_context={"role": "summary", "web_sid": "s"}) == "summary text"
    assert seen[-1][2] == {"role": "summary", "web_sid": "s"}
    assert C._call([]) == "summary text"
    assert seen[-1][2] is None
