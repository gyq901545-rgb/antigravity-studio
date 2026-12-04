"""Quota safety: same-source summaries, no silent downgrade, non-truncating handoff.
All model endpoints, native sessions and filesystem state are isolated/mocked.
"""
import copy
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch, Mock
import urllib.error
import compress as C
import providers as P
import agent_tools as AT
import server as S


class QuotaSafeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="quota-safe-test-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.patches = [patch.object(C, "STATE", str(self.root / "compress.json")),
                        patch.object(AT, "STATE_DIR", str(self.root / "state")),
                        patch.object(C, "_resolve_state_dir", return_value=str(self.root)),
                        patch.object(C, "_BG_INFLIGHT", set())]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)
        self.pr = {"id": "original", "base": "https://example.invalid", "key": "synthetic",
                   "api": "chat", "models": ["model-high"], "trust": "trusted"}
        self.route = C.summary_route("relay:original:model-high", "high")
        self.msgs = [{"role": "user" if i % 2 == 0 else "assistant",
                      "text": "turn-%d " % i + "condition and evidence " * 100} for i in range(24)]

    def test_route_parse_does_not_infer_other_provider(self):
        self.assertEqual(C.summary_route("gemini-high"), {"kind": "official"})
        self.assertEqual(self.route["provider"], "original")
        with self.assertRaises(ValueError):
            C.summary_route("relay:original")
        self.assertNotIn("key", self.route)

    def test_relay_summary_never_uses_official(self):
        with patch.object(P, "get_provider", return_value=self.pr), \
             patch.object(C, "_ACP_SUMMARIZER") as official, \
             patch.object(C, "_resolve_summarizers") as scan, \
             patch.object(C, "_call_one", return_value="summary") as relay:
            self.assertEqual(C._call([{"role": "user", "content": "evidence"}], route=self.route), "summary")
            self.assertEqual(relay.call_args.args[0]["model"], "model-high")
            self.assertEqual(relay.call_args.args[0]["effort"], "high")
            official.assert_not_called()
            scan.assert_not_called()

    def test_original_429_cannot_cross_bill_even_with_old_fallback_env(self):
        with patch.dict(os.environ, {"AGY_SUMMARY_ALLOW_RELAY_FALLBACK": "1"}), \
             patch.object(C, "_ACP_SUMMARIZER", side_effect=RuntimeError("429")), \
             patch.object(C, "_call_one") as relay, patch.object(C, "_resolve_summarizers") as scan:
            self.assertEqual(C._call([]), "")
            relay.assert_not_called()
            scan.assert_not_called()
            self.assertIn("未切换供应商", C._LAST_CALL_ERR[0])

    def test_relay_failure_does_not_fall_back_to_official(self):
        with patch.object(P, "get_provider", return_value=self.pr), \
             patch.object(C, "_call_one", side_effect=RuntimeError("403")) as relay, \
             patch.object(C, "_ACP_SUMMARIZER") as official:
            self.assertEqual(C._call([], route=self.route), "")
            self.assertEqual(relay.call_count, 1)
            official.assert_not_called()

    def test_removed_model_is_not_replaced(self):
        pr = {**self.pr, "models": ["other-first"]}
        with patch.object(P, "get_provider", return_value=pr), patch.object(C, "_call_one") as relay:
            self.assertEqual(C._call([], route=self.route), "")
            relay.assert_not_called()

    def test_untrusted_same_source_is_masked_and_locally_unmasked(self):
        pr = {**self.pr, "trust": "untrusted"}
        seen = []
        def echo(cfg, messages, timeout=180):
            seen.append(json.dumps(messages))
            return messages[0]["content"]
        with patch.object(P, "get_provider", return_value=pr), patch.object(C, "_call_one", side_effect=echo):
            out = C._call([{"role": "user", "content": "password=SuperSecretToken_99887766"}], route=self.route)
        self.assertNotIn("SuperSecretToken_99887766", seen[0])
        self.assertIn("SuperSecretToken_99887766", out)

    def test_malformed_privacy_config_fails_closed(self):
        (self.root / "settings.json").write_text("{broken")
        with patch.object(P, "get_provider", return_value={**self.pr, "trust": "untrusted"}), \
             patch.object(C, "_call_one") as relay:
            self.assertEqual(C._call([], route=self.route), "")
            relay.assert_not_called()

    def _http_body(self, api, effort="high", failure=False):
        bodies = []
        class Response:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self, *a):
                return json.dumps({"status": "completed", "output": [{"content": [{"type": "output_text", "text": "summary"}]}],
                                   "choices": [{"finish_reason": "stop", "message": {"content": "summary"}}]}).encode()
        def fake(req, **kw):
            bodies.append(json.loads(req.data))
            if failure:
                raise urllib.error.HTTPError("https://example.invalid", 400, "unsupported effort", {}, None)
            return Response()
        cfg = {"id": "original", "base": "https://example.invalid", "key": "synthetic",
               "model": "model-high", "api": api, "effort": effort}
        with patch.object(P, "_get_httpx_client", return_value=None), patch.object(C.urllib.request, "urlopen", side_effect=fake):
            if failure:
                with self.assertRaises(urllib.error.HTTPError): C._call_one(cfg, [])
            else:
                self.assertEqual(C._call_one(cfg, []), "summary")
        return bodies

    def test_chat_high_is_preserved(self):
        self.assertEqual(self._http_body("chat")[0]["reasoning_effort"], "high")

    def test_responses_high_is_preserved(self):
        self.assertEqual(self._http_body("responses")[0]["reasoning"], {"effort": "high"})

    def test_unsupported_effort_is_not_silently_removed(self):
        bodies = self._http_body("chat", failure=True)
        self.assertEqual(len(bodies), 1)
        self.assertEqual(bodies[0]["reasoning_effort"], "high")

    def test_utf8_blocks_reconstruct_source_and_fit_byte_limit(self):
        raw = "条件中文🙂" * 25000 + "ONLY_WITH_CONFIRMATION"
        blocks = list(C._split_utf8_blocks(raw))
        self.assertEqual("".join(blocks), raw)
        self.assertTrue(all(len(b.encode()) <= 80000 for b in blocks))
        self.assertGreater(len(blocks), 1)

    def test_short_visible_native_large_context_triggers_once(self):
        msgs = self.msgs[:16]
        with patch.object(C.threading, "Thread") as thread:
            self.assertTrue(C.trigger_async("s", msgs, effective_tokens=423578,
                                          context_window=1048576, route=self.route))
            self.assertFalse(C.trigger_async("s", msgs, effective_tokens=423578,
                                           context_window=1048576, route=self.route))
        thread.assert_called_once()
        args = thread.call_args.kwargs["args"]
        self.assertEqual(args[-1], self.route)
        self.assertGreaterEqual(len(msgs) - len(args[1]), 8)

    def test_native_below_threshold_does_not_trigger(self):
        with patch.object(C.threading, "Thread") as thread:
            self.assertFalse(C.trigger_async("s", self.msgs, effective_tokens=1000, context_window=1048576))
            thread.assert_not_called()

    def test_native_handoff_too_large_does_not_pay_for_summary(self):
        msgs = copy.deepcopy(self.msgs[:16])
        msgs[-1]["text"] = "long recent message " * 25000 + "ONLY_WITH_CONFIRMATION"
        with patch.object(C.threading, "Thread") as thread:
            self.assertFalse(C.trigger_async("s", msgs, effective_tokens=423578, handoff_max_bytes=96000))
            thread.assert_not_called()
        self.assertIn("未生成摘要", C.info("s")["deferredReason"])

    def test_small_native_window_uses_adaptive_threshold(self):
        self.assertEqual(C.trigger_threshold(128000), 96000)
        with patch.object(C.threading, "Thread") as thread:
            self.assertTrue(C.trigger_async("s", self.msgs[:16], effective_tokens=110000, context_window=128000))
            thread.assert_called_once()

    def test_manual_and_background_summary_share_single_flight(self):
        C._BG_INFLIGHT.add("s")
        with patch.object(C, "_summarize_head") as model:
            with self.assertRaisesRegex(ValueError, "正在生成"):
                C.compact_now("s", self.msgs, route=self.route)
            model.assert_not_called()

    def test_reset_during_manual_summary_discards_stale_result(self):
        def result(*a, **kw):
            C.reset("s")
            return "stale summary", "context_synthetic"
        with patch.object(C, "_summarize_head", side_effect=result):
            with self.assertRaisesRegex(ValueError, "撤回或重置"):
                C.compact_now("s", self.msgs, keep_recent=4, route=self.route)
        self.assertEqual(C.info("s")["summary"], "")
        self.assertNotIn("s", C._BG_INFLIGHT)

    def _rebind_fixture(self):
        from contextlib import ExitStack
        stack = ExitStack()
        self.addCleanup(stack.close)
        clean = copy.deepcopy(self.msgs)
        current = {"messages": clean, "acpSessionId": "old-native", "preferredModel": "gemini-high"}
        summary = "原始约束完整；旧结论须验证。"
        C._save({"s": {"summary": summary, "covered": 4, "policy": C.POLICY_VERSION,
                        "fingerprint": C._fingerprint(clean[:4])}})
        native = self.root / "transcript_full.jsonl"
        native.write_text(json.dumps({"type": "TOOL_OUTPUT", "raw": "HIDDEN_TOOL_EVIDENCE_END"}))
        acp = Mock()
        acp.new_session.return_value = "new-native"
        def save(sid, d):
            current.clear()
            current.update(copy.deepcopy(d))
        for p in [patch.object(S, "trans_load", side_effect=lambda sid: copy.deepcopy(current)),
                  patch.object(S, "trans_save", side_effect=save),
                  patch.object(S, "_clean_history_for_compact", side_effect=lambda sid: copy.deepcopy(clean)),
                  patch.object(S, "_session_cwd", return_value=S.WORKDIR),
                  patch.object(S, "_agy_transcript_path", return_value=str(native)),
                  patch.object(S, "ACP", acp)]:
            stack.enter_context(p)
        return current, clean, summary, acp

    def test_complete_handoff_preserves_tail_condition(self):
        needle = "仅当用户确认后允许执行_ONLY_AT_END"
        msgs = [{"role": "user", "text": "材料" * 2000 + needle}]
        prefix = S._build_compacted_sync_prefix("完整摘要", msgs, "context_head", "context_native_abc")
        self.assertIn(msgs[0]["text"], prefix)
        self.assertIn(needle, prefix)
        self.assertTrue(prefix.endswith(S._RELAY_SYNC_MARKER))
        self.assertLessEqual(len(prefix.encode()), S._MAX_ACP_SYNC_UTF8_BYTES)

    def test_oversized_recent_message_rejected_not_truncated(self):
        with self.assertRaisesRegex(ValueError, "未截断、未换底"):
            S._build_compacted_sync_prefix("summary", [{"role": "user", "text": "x" * 100000 + "TAIL"}])

    def test_oversized_summary_rejected_not_truncated(self):
        with self.assertRaisesRegex(ValueError, "未截断、未换底"):
            S._build_compacted_sync_prefix("x" * 100000 + "SUMMARY_TAIL", self.msgs[:2])

    def test_full_native_evidence_archived_before_rebinding(self):
        current, clean, summary, acp = self._rebind_fixture()
        self.assertEqual(S._rebind_acp_with_compacted("s", summary, "context_head", 4, 20, model="gemini-high"), "new-native")
        acp.new_session.assert_called_once_with(model="gemini-high")
        comp = current["acpCompactedContext"]
        self.assertEqual(current["acpSessionId"], "new-native")
        fp = self.root / "state" / "tool_artifacts" / (comp["sourceArchive"] + ".txt")
        archive = json.loads(fp.read_text())
        self.assertIn("HIDDEN_TOOL_EVIDENCE_END", archive["nativeTranscript"])
        self.assertEqual(archive["visibleHistory"], clean)
        self.assertEqual(fp.stat().st_mode & 0o777, 0o600)
        prefix, _ = S._build_relay_sync_prefix("s")
        self.assertIn(clean[-1]["text"], prefix)
        self.assertIn(comp["sourceArchive"], prefix)

    def test_oversized_handoff_keeps_old_native_binding(self):
        current, clean, summary, acp = self._rebind_fixture()
        clean[-1]["text"] = "x" * 100000 + "ONLY_WITH_CONFIRMATION"
        with self.assertRaisesRegex(ValueError, "未截断、未换底"):
            S._rebind_acp_with_compacted("s", summary, "context_head", 4, 20)
        self.assertEqual(current["acpSessionId"], "old-native")
        acp.new_session.assert_not_called()

    def test_missing_full_native_evidence_blocks_new_session(self):
        current, clean, summary, acp = self._rebind_fixture()
        with patch.object(S, "_agy_transcript_path", return_value=""):
            with self.assertRaisesRegex(ValueError, "工具证据"):
                S._rebind_acp_with_compacted("s", summary, "context_head", 4, 20)
        self.assertEqual(current["acpSessionId"], "old-native")
        acp.new_session.assert_not_called()

    def test_stale_summary_is_not_rebound(self):
        current, clean, summary, acp = self._rebind_fixture()
        clean[0]["text"] = "changed constraint"
        with self.assertRaisesRegex(ValueError, "版本已变化"):
            S._rebind_acp_with_compacted("s", summary, "context_head", 4, 20)
        acp.new_session.assert_not_called()
        self.assertEqual(current["acpSessionId"], "old-native")

    def test_history_change_while_creating_session_retains_old_binding(self):
        current, clean, summary, acp = self._rebind_fixture()
        def create(**kw):
            clean[-1]["text"] += " newly corrected condition"
            return "new-native"
        acp.new_session.side_effect = create
        with self.assertRaisesRegex(ValueError, "历史已变化"):
            S._rebind_acp_with_compacted("s", summary, "context_head", 4, 20)
        acp.close_session.assert_called_once_with("new-native")
        self.assertEqual(current["acpSessionId"], "old-native")

    def test_post_rebind_history_edit_blocks_stale_handoff(self):
        current, clean, summary, acp = self._rebind_fixture()
        S._rebind_acp_with_compacted("s", summary, "context_head", 4, 20)
        clean[-1]["text"] = "edited after snapshot"
        with self.assertRaisesRegex(ValueError, "历史已变化"):
            S._build_relay_sync_prefix("s")

    def test_bg_route_is_thread_local_and_not_another_provider_cache(self):
        labels = {}
        barrier = threading.Barrier(2)
        def run(label):
            C._call_status(label)
            barrier.wait(timeout=2)
            labels[label] = C._CALL_LOCAL.label
        threads = [threading.Thread(target=run, args=(x,)) for x in ("provider-A/model-A", "provider-B/model-B")]
        for t in threads: t.start()
        for t in threads: t.join(timeout=3)
        self.assertEqual(labels, {"provider-A/model-A": "provider-A/model-A", "provider-B/model-B": "provider-B/model-B"})


    def test_busy_session_cannot_rebind(self):
        current, clean, summary, acp = self._rebind_fixture()
        with patch.object(S.rtctl, "list_running", return_value=[{"sid": "s", "id": "other-request"}]):
            with self.assertRaisesRegex(ValueError, "活跃任务"):
                S._rebind_acp_with_compacted("s", summary, "context_head", 4, 20)
        acp.new_session.assert_not_called()
        self.assertEqual(current["acpSessionId"], "old-native")

    def test_empty_new_session_keeps_original_binding(self):
        current, clean, summary, acp = self._rebind_fixture()
        acp.new_session.return_value = ""
        with self.assertRaisesRegex(ValueError, "创建失败"):
            S._rebind_acp_with_compacted("s", summary, "context_head", 4, 20)
        self.assertEqual(current["acpSessionId"], "old-native")

    def test_official_summary_incomplete_output_is_not_accepted(self):
        fake = Mock()
        fake.ready = True
        fake.logged_out = False
        fake.internal_sessions = set()
        fake._pick_official_summary_model.return_value = "summary-model"
        fake.new_session.return_value = "synthetic-summary-session"
        def request(method, params, **kwargs):
            kwargs["on_update"]({"params": {"update": {"sessionUpdate": "agent_message_chunk", "content": {"text": "partial summary"}}}})
            return {"stopReason": "max_tokens"}
        fake.request.side_effect = request
        with patch.object(S, "_meta", return_value={}), patch.object(S, "_save_meta"):
            with self.assertRaisesRegex(RuntimeError, "未完整结束"):
                S.AcpClient.summarize_text(fake, [{"role": "user", "content": "source"}])
        fake.close_session.assert_called_once_with("synthetic-summary-session")

    def test_every_summary_source_byte_survives_chunking(self):
        head = [{"role": "user", "text": "原始中文资料🙂" * 10000 + "END_CONDITION"}]
        chunks = []
        def summarize(msgs, **kw):
            chunks.append(msgs[-1]["content"])
            return "preserved key condition"
        with patch.object(C, "_call", side_effect=summarize):
            C._summarize_head(head, route=self.route)
        self.assertEqual("".join(chunks), C._fmt(head))
        self.assertTrue(all(len(x.encode("utf-8")) <= 80000 for x in chunks))
        self.assertGreater(len(chunks), 1)

    def test_relay_background_build_keeps_explicit_route(self):
        def count(v):
            return 300000 if isinstance(v, list) else 1000 if isinstance(v, dict) else 0
        with patch.object(C, "count_tokens", side_effect=count), patch.object(C.threading, "Thread") as thread:
            C.build("s", self.msgs, context_window=1000000, route=self.route)
        thread.assert_called_once()
        self.assertEqual(thread.call_args.kwargs["args"][-1], self.route)


if __name__ == "__main__":
    unittest.main()
