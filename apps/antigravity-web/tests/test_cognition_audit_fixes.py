#!/usr/bin/env python3
"""Permanent regression tests for cognition-path remediation (relay effort receipts,
read-only document extraction, cross-turn tool evidence, and bounded profile stickiness).
"""
import copy
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import agent_tools as AT
import providers as P
import tool_engine as TE


class TestCognitionAuditFixes(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(prefix="ag-cog-test-")
        self.tmp = Path(self.td.name)
        self.env_patch = patch.dict(os.environ, {
            "AGWEB_STAGING_ROOT": str(self.tmp / "staging"),
        })
        self.env_patch.start()

    def tearDown(self):
        self.env_patch.stop()
        self.td.cleanup()

    def test_anthropic_effort_and_strict_or_compat_fallback(self):
        base = {"id": "syn", "base": "https://syn.invalid", "key": "k", "distill": False, "stallMonitor": False}
        msgs = [{"role": "user", "content": "hi"}]
        bodies = []
        stages = []

        def fake_stream(_method, _url, headers=None, json=None, timeout=None):
            bodies.append(copy.deepcopy(json))
            if len(bodies) == 1:
                class BadResp:
                    status_code = 400
                    def iter_bytes(self, *a):
                        yield b'{"error":{"message":"Unsupported parameter: thinking","param":"thinking"}}'
                    def __enter__(self): return self
                    def __exit__(self, *a): return False
                return BadResp()

            class OkResp:
                status_code = 200
                def iter_lines(self):
                    yield 'data: {"type":"message_start","message":{"usage":{"input_tokens":8}}}'
                    yield 'data: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"ok"}}'
                    yield 'data: {"type":"message_delta","delta":{"stop_reason":"end_turn"},"usage":{"output_tokens":3}}'
                    yield 'data: {"type":"message_stop"}'
                def __enter__(self): return self
                def __exit__(self, *a): return False
            return OkResp()

        with patch.object(AT, "memory_context_block", return_value=""), \
             patch.object(AT, "system_prompt", return_value="sys"), \
             patch.object(AT, "get_tools_for_profile", return_value=[]), \
             patch.object(P, "_get_httpx_client", return_value=SimpleNamespace(stream=fake_stream)):
            res = P.agent_run_anthropic(
                base, "claude-test", msgs, lambda x: None, lambda x: None, lambda x: None,
                effort="high", no_tools=True, on_stage=stages.append,
            )
            self.assertIn("thinking", bodies[0])
            self.assertEqual(bodies[0]["thinking"]["type"], "enabled")
            self.assertNotIn("thinking", bodies[1])
            self.assertIn("effort_removed", res.get("degraded") or "")
            self.assertEqual(res.get("effectiveEffort"), "unknown(upstream_default)")
            self.assertTrue(any(s.get("phase") == "compat_fallback" for s in stages))

            bodies.clear()
            with self.assertRaises(RuntimeError) as ctx:
                P.agent_run_anthropic(
                    {**base, "strictParams": True}, "claude-test", msgs,
                    lambda x: None, lambda x: None, lambda x: None,
                    effort="high", no_tools=True,
                )
            self.assertIn("严格参数模式", str(ctx.exception))

    def test_chat_and_responses_effort_semantics(self):
        base = {"id": "syn", "base": "https://syn.invalid", "key": "k", "distill": False, "stallMonitor": False}
        msgs = [{"role": "user", "content": "hi"}]
        captured = []

        def fake_res(url, hdr, body, on_text, on_think, *a, **kw):
            captured.append(copy.deepcopy(body))
            on_text("done")
            return "done", [], {"in": 4, "out": 2, "_finish_reason": "stop", "_saw_done": True}

        with patch.object(AT, "memory_context_block", return_value=""), \
             patch.object(AT, "system_prompt", return_value="sys"), \
             patch.object(AT, "get_tools_for_profile", return_value=[]), \
             patch.object(P, "_responses_stream", side_effect=fake_res):
            P.agent_run_responses(base, "gpt-test", msgs, lambda x: None, lambda x: None, lambda x: None, effort=None, no_tools=True)
            P.agent_run_responses(base, "gpt-test", msgs, lambda x: None, lambda x: None, lambda x: None, effort="standard", no_tools=True)
            P.agent_run_responses(base, "gpt-test", msgs, lambda x: None, lambda x: None, lambda x: None, effort="high", no_tools=True)
        self.assertNotIn("reasoning", captured[0])
        self.assertEqual(captured[1].get("reasoning"), {"effort": "none"})
        self.assertEqual(captured[2].get("reasoning", {}).get("effort"), "high")

    def test_pdf_office_and_scanned_pdf_honesty(self):
        TE._ensure_venv_site_packages()
        import openpyxl
        import pypdf
        from pypdf.generic import ContentStream, DecodedStreamObject, DictionaryObject, NameObject

        # 1) Multi-page real PDF with page targeting + blank/scanned PDF honesty
        writer = pypdf.PdfWriter()
        for pno in range(1, 4):
            pg = writer.add_blank_page(width=300, height=300)
            font_dict = DictionaryObject({
                NameObject("/F1"): DictionaryObject({
                    NameObject("/Type"): NameObject("/Font"),
                    NameObject("/Subtype"): NameObject("/Type1"),
                    NameObject("/BaseFont"): NameObject("/Helvetica"),
                })
            })
            pg[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): font_dict})
            stream = DecodedStreamObject()
            stream.set_data(f"BT /F1 12 Tf 20 200 Td (PAGE_{pno}_SECRET_{pno*111}) Tj ET".encode("ascii"))
            pg[NameObject("/Contents")] = ContentStream(stream, writer)
        pdf_ok = self.tmp / "multi.pdf"
        with open(pdf_ok, "wb") as fh:
            writer.write(fh)

        prompt_txt = TE.format_attachment_for_prompt(
            str(pdf_ok), name="multi.pdf", mime="application/pdf",
            chat_only=True, query_hint="请看第三页写了什么", max_chars=120,
        )
        self.assertIn("PAGE_3_SECRET_333", prompt_txt)
        self.assertNotIn(str(pdf_ok), prompt_txt)

        # Blank/scanned PDF (valid PDF structure, 0 text) must NOT claim extracted
        blank_writer = pypdf.PdfWriter()
        blank_writer.add_blank_page(width=200, height=200)
        pdf_blank = self.tmp / "scanned.pdf"
        with open(pdf_blank, "wb") as fh:
            blank_writer.write(fh)
        blank_prompt = TE.format_attachment_for_prompt(
            str(pdf_blank), name="scanned.pdf", mime="application/pdf", chat_only=True,
        )
        self.assertIn("提取失败/受限", blank_prompt)
        self.assertIn("严禁声称已通读", blank_prompt)
        self.assertNotIn("本地路径:", blank_prompt)

        # 2) Excel preserves sheet name + cell coordinate + formula
        xlsx_p = self.tmp / "budget.xlsx"
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Revenue2026"
        ws["A1"] = 120
        ws["A2"] = 80
        ws["A3"] = "=SUM(A1:A2)"
        wb.save(xlsx_p)
        xlsx_prompt = TE.format_attachment_for_prompt(str(xlsx_p), name="budget.xlsx", chat_only=True)
        self.assertIn("Revenue2026", xlsx_prompt)
        self.assertIn("=SUM(A1:A2)", xlsx_prompt)

    def test_turn_trace_preserves_late_and_failed_items(self):
        traces = []
        for i in range(1, 19):
            traces.append({
                "tool": "read_file",
                "target": f"f{i}.py",
                "status": "failed" if i == 9 else "ok",
                "summary": f"FACT_{i}",
            })
        out = TE.format_turn_trace_for_history(traces, max_items=14)
        self.assertIn("#9 read_file(f9.py):failed => FACT_9", out)
        self.assertIn("#18 read_file(f18.py):ok => FACT_18", out)
        self.assertIn("另有", out)

    def test_profile_stickiness_and_chat_revocation(self):
        sid = "sess-stickiness-1"
        self.assertEqual(AT.select_profile("agent", "请记住我的新偏好", session_id=sid), "full")
        self.assertEqual(AT.select_profile("agent", "把刚才那条删掉", session_id=sid), "full")
        # Explicit chat immediately revokes execution profile and clears sticky state
        self.assertEqual(AT.select_profile("chat", "继续", session_id=sid), "chat")
        self.assertEqual(AT.select_profile("agent", "写个二分查找", session_id=sid), "code")

    def test_frontend_vm_checks_pass(self):
        proc = subprocess.run(
            ["node", str(ROOT / "tests" / "verify_model_selection.cjs")],
            capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("NOT_REPRODUCED missing_saved_model_replaced_by_first", proc.stdout)
        self.assertIn("NOT_REPRODUCED effort_options_ignore_advertised_modes", proc.stdout)


if __name__ == "__main__":
    unittest.main()
