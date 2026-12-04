"""Official ACP restore/reply regression tests, without importing live server globals.

The fake ACP transport deliberately floods old history around restoration and
sends trailing updates AFTER the RPC result. No vendor API calls are required.
"""
import ast
import io
import json
import os
from pathlib import Path
import queue
import threading
import time
import types
import unittest
import uuid
from unittest.mock import Mock


SOURCE = Path(__file__).resolve().parents[1] / "server.py"
ACP_CLIENT_SOURCE = Path(__file__).resolve().parents[1] / "services" / "acp_client.py"
CHAT_STREAM_SOURCE = Path(__file__).resolve().parents[1] / "routes" / "chat_stream.py"
TREE = ast.parse(SOURCE.read_text(encoding="utf-8"))
ACP_TREE = ast.parse(ACP_CLIENT_SOURCE.read_text(encoding="utf-8"))
CHAT_TREE = ast.parse(CHAT_STREAM_SOURCE.read_text(encoding="utf-8"))
CLIENT_AST = next(n for n in ACP_TREE.body if isinstance(n, ast.ClassDef) and n.name == "AcpClient")
CHECK_ADMIT_AST = next(n for n in CHAT_TREE.body if isinstance(n, ast.FunctionDef) and n.name == "_check_admission")
PROMPT_AST = next(n for n in CHAT_TREE.body if isinstance(n, ast.FunctionDef) and n.name == "handle_prompt")
NS = dict(threading=threading, queue=queue, json=json, time=time, uuid=uuid,
          os=os, re=__import__("re"), WORKDIR="/tmp", AGY="unused")
exec(compile(ast.Module(body=[CLIENT_AST], type_ignores=[]), str(ACP_CLIENT_SOURCE), "exec"), NS)
AcpClient = NS["AcpClient"]


def update(sid, text, kind="agent_message_chunk"):
    return {"jsonrpc": "2.0", "method": "session/update", "params": {
        "sessionId": sid, "update": {"sessionUpdate": kind,
                                     "content": {"type": "text", "text": text}}}}


class Pipe:
    def __init__(self):
        self.items = queue.Queue()

    def __iter__(self):
        while True:
            item = self.items.get()
            if item is None:
                return
            yield json.dumps(item) + "\n"


class FakeProc:
    def __init__(self):
        self.stdout = Pipe()
        self.stderr = io.StringIO()
        self.sent = []
        self.alive = True
        self.on_send = lambda d: None
        self.stdin = self

    def poll(self):
        return None if self.alive else 0

    def write(self, raw):
        d = json.loads(raw)
        self.sent.append(d)
        self.on_send(d)

    def flush(self):
        pass

    def emit(self, d):
        self.stdout.items.put(d)

    def result(self, request, result=None, error=None):
        d = {"jsonrpc": "2.0", "id": request["id"]}
        d["error" if error is not None else "result"] = error if error is not None else (result or {})
        self.emit(d)


def make_client():
    c = AcpClient.__new__(AcpClient)
    c.proc = FakeProc()
    c.lock = threading.Lock()
    c.route_lock = threading.RLock()
    c.pending = {}
    c.subs = {}
    c.prompt_routes = {}
    c.loaded_sessions = set()
    c.session_load_lock = threading.RLock()
    c.active_prompts = set()
    c.active_lock = threading.Lock()
    c.agent_capabilities = {"sessionCapabilities": {"resume": {}}}
    c.ready = True
    c.modes = {}
    c.commands = []
    c._thread = threading.Thread(target=c._reader, args=(c.proc,), daemon=True)
    c._thread.start()
    return c


class ReplayBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.c = make_client()
        self.p = self.c.proc

    def tearDown(self):
        self.p.stdout.items.put(None)
        self.c._thread.join(2)
        self.assertFalse(self.c._thread.is_alive())

    def test_resume_not_load_and_no_history_in_new_prompt(self):
        old_report = "OLD-DELIVERY-REPORT" * 3000
        def reply(d):
            sid = d["params"].get("sessionId")
            if d["method"] == "session/resume":
                self.p.emit(update(sid, old_report))
                self.p.result(d, {"sessionId": sid})
                self.p.emit(update(sid, old_report))
            else:
                self.p.emit(update(sid, "新的简短答案"))
                self.p.result(d, {"stopReason": "end_turn"})
        self.p.on_send = reply
        received = []
        r = self.c.request("session/prompt", {"sessionId": "s", "prompt": []}, timeout=2,
                           on_update=received.append)
        self.assertEqual([d["method"] for d in self.p.sent], ["session/resume", "session/prompt"])
        self.assertEqual(r["stopReason"], "end_turn")
        self.assertEqual([d["params"]["update"]["content"]["text"] for d in received], ["新的简短答案"])

    def test_tail_drained_before_return_post_terminal_not_forwarded(self):
        self.c.loaded_sessions.add("s")
        def reply(d):
            for i in range(160):
                self.p.emit(update("s", str(i) + ","))
            self.p.result(d, {"stopReason": "end_turn"})
            for _ in range(10):
                self.p.emit(update("s", "DO NOT FORWARD OLD REPORT"))
        self.p.on_send = reply
        received = []
        def slow_consumer(d):
            time.sleep(.001)
            received.append(d["params"]["update"]["content"]["text"])
        self.c.request("session/prompt", {"sessionId": "s"}, timeout=3, on_update=slow_consumer)
        self.assertEqual(received, [str(i) + "," for i in range(160)])
        self.assertEqual(self.c.prompt_routes, {})
        self.assertEqual(self.c.pending, {})

    def test_repeated_identical_legitimate_chunks_are_not_deduplicated(self):
        self.c.loaded_sessions.add("s")
        def reply(d):
            for _ in range(3):
                self.p.emit(update("s", "x"))
            self.p.result(d)
        self.p.on_send = reply
        received = []
        self.c.request("session/prompt", {"sessionId": "s"}, on_update=received.append)
        self.assertEqual(len(received), 3)

    def test_no_resume_capability_fails_without_replay_fallback(self):
        self.c.agent_capabilities = {"loadSession": True}
        with self.assertRaisesRegex(RuntimeError, "不支持无回放"):
            self.c.ensure_session("s")
        self.assertEqual(self.p.sent, [])
        self.assertNotIn("s", self.c.loaded_sessions)

    def test_resume_failure_never_marks_session_loaded(self):
        self.p.on_send = lambda d: self.p.result(d, error={"message": "restore failed"})
        with self.assertRaisesRegex(RuntimeError, "restore failed"):
            self.c.ensure_session("s")
        self.assertNotIn("s", self.c.loaded_sessions)
        self.assertEqual(self.c.pending, {})

    def test_already_loaded_or_active_session_never_restored_again(self):
        self.c.loaded_sessions.add("loaded")
        self.c.mark_prompt_active("running", True)
        self.assertTrue(self.c.load_session("loaded")["loaded"])
        self.assertTrue(self.c.load_session("running")["active"])
        self.assertEqual(self.p.sent, [])

    def test_concurrent_restore_only_once(self):
        self.p.on_send = lambda d: self.p.result(d)
        threads = [threading.Thread(target=self.c.ensure_session, args=("s",)) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(2)
            self.assertFalse(t.is_alive())
        self.assertEqual([d["method"] for d in self.p.sent], ["session/resume"])

    def test_updates_are_isolated_between_sessions(self):
        self.c.loaded_sessions.update(("a", "b"))
        first_sent = threading.Event()
        def reply(d):
            sid = d["params"]["sessionId"]
            if sid == "a":
                first_sent.set()
            else:
                requests = {x["params"]["sessionId"]: x for x in self.p.sent}
                self.p.emit(update("a", "A"))
                self.p.emit(update("b", "B"))
                self.p.result(requests["a"])
                self.p.result(requests["b"])
        self.p.on_send = reply
        received = {"a": [], "b": []}
        def run(sid):
            self.c.request("session/prompt", {"sessionId": sid}, timeout=2,
                           on_update=lambda d: received[sid].append(d["params"]["update"]["content"]["text"]))
        a = threading.Thread(target=run, args=("a",))
        a.start()
        self.assertTrue(first_sent.wait(1))
        b = threading.Thread(target=run, args=("b",))
        b.start()
        a.join(3)
        b.join(3)
        self.assertEqual(received, {"a": ["A"], "b": ["B"]})

    def test_duplicate_live_prompt_rejected_without_replacing_route(self):
        self.c.loaded_sessions.add("s")
        sent = threading.Event()
        self.p.on_send = lambda d: sent.set()
        worker = threading.Thread(target=lambda: self.c.request("session/prompt", {"sessionId": "s"}, timeout=2))
        worker.start()
        self.assertTrue(sent.wait(1))
        route = self.c.prompt_routes["s"]
        with self.assertRaisesRegex(RuntimeError, "正在回复"):
            self.c.request("session/prompt", {"sessionId": "s"}, timeout=1)
        self.assertEqual(self.c.prompt_routes["s"], route)
        self.p.result(self.p.sent[0])
        worker.join(2)
        self.assertFalse(worker.is_alive())

    def test_timeout_and_callback_failure_clean_routes(self):
        self.c.loaded_sessions.add("s")
        with self.assertRaises(TimeoutError):
            self.c.request("session/prompt", {"sessionId": "s"}, timeout=.025)
        self.assertFalse(self.c.prompt_routes)
        self.assertFalse(self.c.pending)
        def reply(d):
            self.p.emit(update("s", "hello"))
            self.p.result(d)
        self.p.on_send = reply
        def bad_consumer(_):
            raise ValueError("consumer failed")
        with self.assertRaisesRegex(ValueError, "consumer failed"):
            self.c.request("session/prompt", {"sessionId": "s"}, on_update=bad_consumer)
        self.assertFalse(self.c.prompt_routes)
        self.assertFalse(self.c.pending)

    def test_process_exit_wakes_waiting_request(self):
        self.c.loaded_sessions.add("s")
        self.p.on_send = lambda d: self.p.stdout.items.put(None)
        with self.assertRaisesRegex(RuntimeError, "ACP 进程已断开"):
            self.c.request("session/prompt", {"sessionId": "s"}, timeout=2)
        self.assertFalse(self.c.ready)

    def test_old_reader_does_not_flush_replacement_requests(self):
        replacement = FakeProc()
        self.c.proc = replacement
        waiting = queue.Queue()
        self.c.pending["new-process-request"] = waiting
        self.p.stdout.items.put(None)
        self.c._thread.join(1)
        self.assertTrue(waiting.empty())
        self.assertIn("new-process-request", self.c.pending)

    def test_handler_persists_all_tail_before_done_and_has_no_pump_thread(self):
        self.c.loaded_sessions.add("s")
        def reply(d):
            for text in ("首段", "末段"):
                self.p.emit(update("s", text))
            self.p.result(d, {"stopReason": "end_turn"})
            self.p.emit(update("s", "旧报告不应追加"))
        self.p.on_send = reply
        events, saved = [], []
        def test_new_meter():
            return {"started": time.monotonic(), "first": None, "last": None, "seconds": 0.0}
        def test_mark_chunk(meter):
            now = time.monotonic()
            if meter["first"] is None:
                meter["first"] = now
            meter["last"] = now
        def test_pause_meter(meter):
            meter["last"] = None
        checkpoints = types.SimpleNamespace(begin=lambda sid: None, finish=lambda snap, sid: None)
        ns = dict(NS, _new_generation_meter=test_new_meter, _mark_generation_chunk=test_mark_chunk,
                  _pause_generation_meter=test_pause_meter,
                  _build_turn_usage_record=lambda *args, **kwargs: {"schemaVersion": 2},
                  ACP=self.c, CHECKPOINTS=checkpoints, EVENTS=types.SimpleNamespace(mark_delivered=Mock()),
                  _ensure_or_bridge_acp_session=lambda sid, model=None: (self.c.ensure_session(sid) or sid, False),
                  _build_relay_sync_prefix=lambda sid, **kwargs: ("", None),
                  _build_interrupted_recovery_prefix=lambda sid, acp_sid=None: ("", 0),
                  _mark_interrupted_recovered=Mock(),
                  _apply_mode_prefix=lambda text, **kwargs: text,
                  _mark_relay_synced=Mock(), _agy_verification_url=lambda: "",
                  _live_begin=lambda *a, **kw: None, _live_end=lambda *a, **kw: None,
                  _save_session_ctx_meta=lambda *a, **kw: {"used": 0, "size": 0, "source": kw["source"]},
                  trans_load=lambda sid: {}, trans_load_meta=lambda sid: {},
                  attachments_mod=__import__('attachment_pipeline'),
                  trans_messages_for_ui=lambda sid: [], UPLOAD_DIR='/tmp',
                  _is_allowed_attachment_path=lambda path: False,
                  trans_add=lambda *args, **kwargs: saved.append((args, kwargs)))
        exec(compile(ast.Module(body=[CHECK_ADMIT_AST, PROMPT_AST], type_ignores=[]), str(CHAT_STREAM_SOURCE), "exec"), ns)
        ctx = types.SimpleNamespace(**ns, get=ns.get)
        handler = types.SimpleNamespace(_body=lambda: {"session": "s", "text": "现在怎样？"},
                                        _json=lambda *a: self.fail(str(a)),
                                        _sse_head=lambda: None, _ev=events.append,
                                        _end=lambda: events.append({"END": True}))
        ns["handle_prompt"](handler, ctx)
        self.assertEqual([ev["x"] for ev in events if "x" in ev], ["首段", "末段"])
        self.assertEqual(saved[-1][0][2], "首段末段")
        self.assertEqual([ev["ctx"] for ev in events if "ctx" in ev],
                         [{"used": 0, "size": 0, "source": "unreported"}])
        self.assertEqual(events[-2]["done"], 1)
        self.assertEqual(events[-2]["stop"], "end_turn")
        self.assertEqual(events[-1], {"END": True})
        self.assertFalse(self.c.is_prompt_active("s"))
        prompt_source = ast.unparse(PROMPT_AST)
        self.assertNotIn("Thread(", prompt_source)
        self.assertNotIn("sleep(", prompt_source)


if __name__ == "__main__":
    unittest.main()
