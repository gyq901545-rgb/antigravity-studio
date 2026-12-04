import json
import os
import random
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ["AGWEB_STAGING_ROOT"] = tempfile.mkdtemp(prefix="agweb-stg-")

import continuation_engine as CE  # noqa: E402
import staging as STG  # noqa: E402


def run_stitch(full_text, cuts, dup_len=0, greet=False, reopen_fence=False):
    """模拟：原文被切成多段，每段续写时模型复述 dup_len 个字符（可选寒暄/重开围栏）。"""
    out = []
    st = CE.Stitcher(lambda t: out.append(t))
    st.input_segments = []
    pos = 0
    bounds = list(cuts) + [len(full_text)]
    for si, end in enumerate(bounds):
        st.begin_segment(continuation=si > 0, seg_no=si + 1)
        seg = full_text[pos:end]
        if si > 0:
            prefix = ""
            if greet:
                prefix += "好的，继续：\n"
            if reopen_fence:
                fo = st.md.snapshot_fence()
                if fo and fo.get("info"):
                    prefix += fo["char"] * fo["len"] + fo["info"] + "\n"
            if dup_len:
                start = max(0, pos - dup_len)
                while start < pos and not CE._is_boundary(full_text, start):
                    start += 1
                prefix += full_text[start:pos]
            seg = prefix + seg
        st.input_segments.append(seg)
        # 随机粒度流式喂入
        i = 0
        while i < len(seg):
            step = random.randint(1, 7)
            st.feed(seg[i:i + step])
            i += step
        st.end_segment()
        pos = end
    return st.canonical, st


class TestMarkdownState(unittest.TestCase):
    def test_fence_open_close(self):
        s = CE.MarkdownState()
        s.feed("text\n```python\nprint(1)\n")
        self.assertIsNotNone(s.fence)
        self.assertEqual(s.fence["info"], "python")
        s.feed("```\nafter")
        self.assertIsNone(s.fence)

    def test_longer_fence_and_tilde(self):
        s = CE.MarkdownState()
        s.feed("````md\n```\ninner\n```\n")
        self.assertIsNotNone(s.fence)  # 4 反引号围栏尚未闭合
        s.feed("````\n")
        self.assertIsNone(s.fence)
        s.feed("~~~\nx\n~~~\n")
        self.assertIsNone(s.fence)

    def test_partial_line_fence_head(self):
        s = CE.MarkdownState()
        s.feed("hello\n```py")
        self.assertIsNotNone(s.snapshot_fence())
        self.assertIsNone(s.fence)

    def test_backtick_in_info_not_fence(self):
        s = CE.MarkdownState()
        s.feed("```a`b\nx\n")
        self.assertIsNone(s.fence)


class TestStitcher(unittest.TestCase):
    def setUp(self):
        random.seed(1234)

    def test_no_dup_zero_delay_passthrough(self):
        text = " ".join("word%d-%d" % (i, i * i) for i in range(120)) + "\n"
        res, st = run_stitch(text, [100, 220])
        self.assertEqual(res, text)

    def test_ambiguous_overlap_preserves_raw_stream(self):
        text = "".join("第%d行：结论是 %d，依据见上文推导。\n" % (i, i * 7) for i in range(1, 40))
        for dup in (0, 12, 30, 80, 120):
            for _ in range(15):
                cuts = sorted(random.sample(range(60, len(text) - 40), 3))
                res, st = run_stitch(text, cuts, dup_len=dup)
                self.assertEqual(res, ''.join(st.input_segments), "dup=%d cuts=%s" % (dup, cuts))

    def test_greeting_is_not_speculatively_stripped(self):
        text = "".join("alpha beta gamma delta %d epsilon zeta eta theta\n" % i for i in range(30))
        for _ in range(10):
            cuts = sorted(random.sample(range(80, len(text) - 50), 2))
            res, st = run_stitch(text, cuts, dup_len=40, greet=True)
            self.assertEqual(res, ''.join(st.input_segments))

    def test_fence_header_reopen_preserved_without_replay_proof(self):
        code = "```python\n" + "".join("x_%d = compute(%d) + offset_%d\n" % (i, i, i) for i in range(40)) + "```\n"
        # 切点必须落在围栏内
        for cut in (120, 260, 400):
            res, st = run_stitch(code, [cut], dup_len=0, reopen_fence=True)
            self.assertEqual(res, ''.join(st.input_segments), "cut=%d" % cut)
            self.assertTrue(all(not s.get("fence_fixed") for s in st.seams))

    def test_self_similar_list_not_over_trimmed(self):
        # Natural repetitions at line boundaries and mid-line must be byte-exact.
        text = "item: same line content here\n" * 30
        for cut in (200, 280, 560):
            res, st = run_stitch(text, [cut], dup_len=0)
            self.assertEqual(res, text)
            self.assertEqual(len(st.seams), 1)
            self.assertEqual(st.seams[0]['overlap_chars'], 0)

    def test_utf8_emoji_mixed(self):
        text = "".join("段落%d 😀 含 emoji 与 English mix %d；\n" % (i, i) for i in range(30))
        for _ in range(10):
            cuts = sorted(random.sample(range(40, len(text) - 40), 2))
            res, st = run_stitch(text, cuts, dup_len=25)
            self.assertEqual(res, ''.join(st.input_segments))

    def test_close_open_fence(self):
        out = []
        st = CE.Stitcher(lambda t: out.append(t))
        st.begin_segment(False)
        st.feed("```js\nlet a = 1;")
        st.close_open_fence()
        self.assertTrue("".join(out).rstrip().endswith("```"))
        self.assertIsNone(st.md.snapshot_fence())


class TestLayerA(unittest.TestCase):
    def test_extract_and_simulation_flag(self):
        r = ("Let me compute.\n```python\ndef count(n):\n    return n*2\n```\n"
             "Then 17 * 23 = 391\n>>> count(5)\n912\nOutput: 936\n最终答案 912\n")
        s = CE.extract_working_state(r, tool_results=None)
        self.assertEqual(s["verified"], [])  # 无真实工具 → 绝不 VERIFIED
        self.assertGreaterEqual(s["sim_count"], 2)
        self.assertTrue(any("def count" in a["text"] for a in s["artifacts"] if a["kind"] == "code"))
        self.assertTrue(any("391" in a["text"] for a in s["artifacts"] if a["kind"] == "eq"))
        self.assertIn("912", s["candidates"])

    def test_code_latest_version_wins(self):
        r = "```py\ndef f(x):\n    return 1\n```\n...\n```py\ndef f(x):\n    return 2\n```"
        s = CE.extract_working_state(r)
        codes = [a for a in s["artifacts"] if a["kind"] == "code"]
        self.assertEqual(len(codes), 1)
        self.assertIn("return 2", codes[0]["text"])

    def test_verified_only_from_tools(self):
        s = CE.extract_working_state("x", tool_results=[("bash", "893")])
        self.assertEqual(s["verified"][0]["text"], "893")


class TestDistillValidation(unittest.TestCase):
    SRC = "We found that the partition sum equals 4521 after checking case A thoroughly and carefully today."

    def test_hallucinated_number_dropped_and_weak_downgraded(self):
        raw = json.dumps({
            "derived": [
                {"text": "partition sum equals 4521", "evidence": "the partition sum equals 4521 after checking"},
                {"text": "total is 99999", "evidence": "the partition sum equals 4521 after checking"},
                {"text": "no evidence item", "evidence": "made up quote that is not in the source"},
            ],
            "refuted": [{"text": "case A route", "reason": "dead end", "evidence": "made up quote that does not exist"}],
            "open": ["verify case B"],
        })
        out = CE.parse_distill(raw, self.SRC)
        self.assertEqual(len(out["derived"]), 1)
        self.assertEqual(out["dropped_numbers"], 1)
        self.assertTrue(any("无依据降级" in h for h in out["hypotheses"]))
        self.assertTrue(any("弱否定" in h for h in out["hypotheses"]))
        self.assertEqual(out["refuted"], [])

    def test_bad_json_returns_none(self):
        self.assertIsNone(CE.parse_distill("not json", "x"))

    def test_refuted_with_evidence_kept(self):
        raw = json.dumps({"refuted": [{"text": "case A", "reason": "contradiction",
                                      "evidence": "after checking case A thoroughly and carefully"}]})
        out = CE.parse_distill(raw, self.SRC)
        self.assertEqual(len(out["refuted"]), 1)
        self.assertTrue(out["refuted"][0]["signature"])


class TestDistillerFallback(unittest.TestCase):
    def test_failure_degrades_silently_and_requeues(self):
        calls = []

        def bad(system, user):
            calls.append(1)
            raise RuntimeError("boom")

        d = CE.WMSDistiller(bad, trigger_chars=1000)
        d.feed("a" * 1200)
        import time
        for _ in range(50):
            if d.calls:
                break
            time.sleep(0.02)
        wms, as_of, fresh = d.final(timeout=0.3)
        self.assertEqual(wms["derived"], [])
        self.assertGreaterEqual(d.failures, 1)

    def test_success_merges(self):
        src = "the partition sum equals 4521 after checking case A thoroughly " * 30

        def good(system, user):
            return json.dumps({"derived": [{"text": "sum is 4521", "evidence": "the partition sum equals 4521 after checking"}]})

        d = CE.WMSDistiller(good, trigger_chars=500)
        d.feed(src)
        wms, as_of, fresh = d.final(timeout=3)
        self.assertEqual(len(wms["derived"]), 1)


class TestProgressMonitor(unittest.TestCase):
    def _feed_all(self, m, text, step=700):
        first_l2 = None
        for i in range(0, len(text), step):
            m.feed(text[i:i + step])
            if first_l2 is None and m.level >= 2:
                first_l2 = m.total_chars
        return first_l2

    def test_loop_trace_detected_early(self):
        rnd = random.Random(7)
        words = ["alpha", "beta", "gamma", "delta", "sigma", "theta", "kappa", "omega"]
        fresh = " ".join("%s%d" % (rnd.choice(words), rnd.randint(0, 9999)) for _ in range(5000))
        loop_unit = ("Hmm wait, let me recompute the count again. Counting residues mod 3 and mod 4 for the pairs. "
                     "So the answer is 912. Actually no, maybe 936. Let me recompute again carefully. "
                     "Let's imagine running the optimized Python on a clean terminal:\n>>> count()\n912\n")
        trace = fresh[:30000] + (loop_unit * 120)
        m = ProgressMonitorFactory()
        first = self._feed_all(m, trace)
        self.assertIsNotNone(first, "兜圈 trace 必须触发 L2")
        self.assertLess(first, 120000 * 3)  # 120K token ≈ 360K 字符内触发
        self.assertGreaterEqual(m.x_total, 1)

    def test_linear_progress_no_false_positive(self):
        rnd = random.Random(11)
        parts = []
        for i in range(1, 140):
            parts.append("Case %d: choose parameters %s=%d, %s=%d then derive value_%d = %d from rule_%d.\n"
                         % (i, "p%d" % rnd.randint(1, 999), rnd.randint(1, 10 ** 6),
                            "q%d" % rnd.randint(1, 999), rnd.randint(1, 10 ** 6), i, rnd.randint(1, 10 ** 8), i))
            parts.append("    new_helper_%d(x) -> y%d + z%d // unique line %d\n" % (i, rnd.randint(1, 10 ** 6), rnd.randint(1, 10 ** 6), i))
        trace = "".join(parts)
        m = ProgressMonitorFactory()
        self._feed_all(m, trace)
        self.assertLess(m.level, 2, "线性长任务不应误报 L2")

    def test_tool_evidence_suppresses_oscillation_and_x(self):
        m = CE.ProgressMonitor(has_tool_evidence=lambda: True)
        text = ("最终答案 912\n" + "filler words here " * 300 + "最终答案 936\n" + "more filler " * 400 + "最终答案 912\n") * 3
        self._feed_all(m, text * 3)
        self.assertEqual(m.x_total, 0)
        self.assertFalse(m.osc)

    def test_math_count_words_not_false_oscillation(self):
        # 正常组合数学推导里频繁出现 count/total/共有 + 不同数字，绝不能误判为答案震荡或 L2
        parts = []
        for i in range(1, 200):
            parts.append(
                "Step %d: Peak count exactly %d over allowed graph; total %d forbidden pairs among %d. "
                "Let us count permutations of 1..10 with residue class %d, 共有 %d 条路径, 总数 %d.\n"
                % (i, (i % 4) + 1, i * 3 + 7, i * 5 + 11, i % 12, i * 17 + 1, i * 29 + 3)
            )
        m = ProgressMonitorFactory()
        self._feed_all(m, "".join(parts))
        self.assertFalse(m.osc, "正常数学推导中的 count/total 不得误判为答案震荡")
        self.assertLess(m.level, 2, "正常长推导不得触发 L2 停滞")

    def test_monotonic_candidates_not_oscillation(self):
        # 候选答案单调更新（非来回摇摆 A->B->A）不构成震荡
        parts = []
        for idx, val in enumerate([10, 25, 48, 72, 115, 240]):
            parts.append(("Unique analysis block %d with distinct derivation tokens %d_%d. " % (idx, idx * 97, val * 13)) * 120)
            parts.append("\nThe answer is %d\n" % val)
        m = ProgressMonitorFactory()
        self._feed_all(m, "".join(parts))
        self.assertFalse(m.osc, "单调不同的候选答案不应误判为震荡")

    def test_new_segment_resets_level_no_instant_kill(self):
        # 段 1 触发 L2 后，进入段 2 必须重置 level=0，绝不允许在段 2 首 token 秒掐
        m = ProgressMonitorFactory()
        m.level = 2
        m.osc = True
        m.new_segment()
        self.assertEqual(m.level, 0)
        self.assertFalse(m.osc)
        self.assertEqual(m.feed("开始第二段认真推导"), 0)


def ProgressMonitorFactory():
    return CE.ProgressMonitor(has_tool_evidence=lambda: False)


class TestPartialJson(unittest.TestCase):
    def test_every_byte_cut_never_breaks_escape(self):
        content = "line1\nline2 \"quoted\" \\ back 中文 😀 end\n" * 3
        raw = json.dumps({"path": "/tmp/x.txt", "content": content}, ensure_ascii=True)
        for i in range(len(raw)):
            part = raw[:i]
            r = CE.extract_partial_string_field(part, "content")
            if r is None:
                continue
            val, complete = r
            self.assertTrue(content.startswith(val), "cut=%d val=%r" % (i, val))
            if complete:
                self.assertEqual(val, content)

    def test_utf8_non_ascii_json(self):
        content = "你好😀世界" * 5
        raw = json.dumps({"path": "/tmp/y", "content": content}, ensure_ascii=False)
        for i in range(len(raw)):
            r = CE.extract_partial_string_field(raw[:i], "content")
            if r:
                self.assertTrue(content.startswith(r[0]))

    def test_path_complete_flag(self):
        raw = '{"path": "/tmp/a.txt", "content": "abc'
        self.assertEqual(CE.extract_partial_string_field(raw, "path"), ("/tmp/a.txt", True))
        self.assertEqual(CE.extract_partial_string_field(raw, "content"), ("abc", False))


class TestStaging(unittest.TestCase):
    def test_roundtrip_idempotent_atomic(self):
        d = tempfile.mkdtemp()
        target = os.path.join(d, "out.html")
        with open(target, "w") as f:
            f.write("ORIGINAL")
        r = STG.begin(target)
        h = r["handle"]
        self.assertEqual(open(target).read(), "ORIGINAL")  # begin 不触目标
        self.assertTrue(STG.append(h, 0, "<html>\n")["ok"])
        self.assertTrue(STG.append(h, 0, "<html>\n")["dup"])
        self.assertFalse(STG.append(h, 0, "different")["ok"])
        self.assertEqual(open(target).read(), "ORIGINAL")  # append 不触目标
        self.assertTrue(STG.append(h, 1, "<body>你好😀</body>\n</html>\n")["ok"])
        import hashlib
        full = ("<html>\n<body>你好😀</body>\n</html>\n").encode()
        bad = STG.commit(h, "0" * 64)
        self.assertFalse(bad["ok"])
        self.assertEqual(open(target).read(), "ORIGINAL")
        ok = STG.commit(h, hashlib.sha256(full).hexdigest())
        self.assertTrue(ok["ok"], ok)
        self.assertEqual(open(target, "rb").read(), full)

    def test_gap_rejected(self):
        d = tempfile.mkdtemp()
        h = STG.begin(os.path.join(d, "g.txt"))["handle"]
        STG.append(h, 0, "a")
        STG.append(h, 2, "c")
        r = STG.commit(h)
        self.assertFalse(r["ok"])
        self.assertFalse(os.path.exists(os.path.join(d, "g.txt")))

    def test_chunk_too_big(self):
        d = tempfile.mkdtemp()
        h = STG.begin(os.path.join(d, "b.txt"))["handle"]
        self.assertFalse(STG.append(h, 0, "x" * (STG.MAX_CHUNK_BYTES + 1))["ok"])

    def test_seed_chunk0_splits_on_utf8_boundary(self):
        d = tempfile.mkdtemp()
        text = "你" * 9000  # 27000 字节 > 2 块
        info = CE_seed = STG.seed_chunk0(os.path.join(d, "s.txt"), text)
        self.assertIsNotNone(info)
        st = STG.status(info["handle"])
        self.assertGreaterEqual(len(st["chunks"]), 3)
        r = STG.commit(info["handle"])
        self.assertTrue(r["ok"])
        self.assertEqual(open(os.path.join(d, "s.txt"), encoding="utf-8").read(), text)


class TestRoleValidator(unittest.TestCase):
    def test_alternation(self):
        ok = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"},
              {"role": "assistant", "content": CE.PLACEHOLDER_REASONING}, {"role": "user", "content": "h"}]
        self.assertEqual(CE.check_alternation(ok), [])
        bad = ok[:2] + [{"role": "user", "content": "x"}]
        self.assertTrue(CE.check_alternation(bad))
        tool_bad = [{"role": "user", "content": "u"},
                    {"role": "assistant", "content": None, "tool_calls": [{"id": "c1"}]},
                    {"role": "user", "content": "x"}]
        self.assertTrue(CE.check_alternation(tool_bad))


def mk_ctl(**kw):
    out = []
    prof = kw.pop("profile", None) or CE.get_profile({"base": "https://api.surplusintelligence.ai"}, "deepseek-v4.1-flash-1017")
    c = CE.ContinuationController(on_text=out.append, profile=prof, **kw)
    return c, out


class TestController(unittest.TestCase):
    def test_length_reasoning_handoff_pair(self):
        c, _ = mk_ctl()
        c.begin_segment()
        rr = random.Random(5)
        reasoning = " ".join("w%d_%d" % (i, rr.randint(0, 10 ** 9)) for i in range(26000)) + " 17 * 23 = 391"
        for i in range(0, len(reasoning), 3000):
            c.think_cb(reasoning[i:i + 3000])
        plan = c.finish_segment(finish_reason="length", saw_done=False, text="", tcs=[],
                                reasoning=reasoning, usage={"out": 100000})
        self.assertEqual(plan["action"], "continue")
        self.assertEqual(plan["kind"], "LENGTH_REASONING")
        app = plan["append"]
        self.assertEqual([m["role"] for m in app], ["assistant", "user"])
        self.assertEqual(app[0]["content"], CE.PLACEHOLDER_REASONING)
        self.assertIn("RUNTIME HANDOFF", app[1]["content"])
        self.assertIn("VERIFIED", app[1]["content"])
        base = [{"role": "system", "content": "s"}, {"role": "user", "content": "q"}]
        self.assertEqual(CE.check_alternation(base + app), [])
        self.assertEqual(c.seg, 2)

    def test_second_handoff_replaces_first_pair(self):
        c, _ = mk_ctl()
        r1 = "step one 11 * 11 = 121 data " * 3000
        c.begin_segment()
        p1 = c.finish_segment(finish_reason="length", saw_done=False, text="", tcs=[], reasoning=r1, usage={"out": 100000})
        c.begin_segment()
        r2 = "step two 12 * 12 = 144 other " * 3000
        p2 = c.finish_segment(finish_reason="length", saw_done=False, text="", tcs=[], reasoning=r2, usage={"out": 100000})
        self.assertEqual(p2["action"], "continue")
        self.assertEqual(p2["drop_tail"], 2)

    def test_no_progress_forces_converge(self):
        c, _ = mk_ctl()
        r = "same words repeated no artifacts at all " * 3000
        c.begin_segment()
        c.finish_segment(finish_reason="length", saw_done=False, text="", tcs=[], reasoning=r, usage={"out": 50000})
        c.begin_segment()
        p = c.finish_segment(finish_reason="length", saw_done=False, text="", tcs=[], reasoning=r, usage={"out": 50000})
        self.assertGreaterEqual(c.converge_stage, 1)
        self.assertEqual(p["degraded"], "no_progress")
        self.assertIn("收口", p["append"][1]["content"])
        self.assertIsNone(p["effort"])  # 收口不覆盖调用方选择的档位

    def test_content_continue_and_effort_inherited(self):
        c, out = mk_ctl()
        c.begin_segment()
        c.text_cb("Rule 42: weight 546.\nNumbers: 1, 2, 3, 4, 5, 6, ")
        plan = c.finish_segment(finish_reason="length", saw_done=False, text="Rule 42: weight 546.\nNumbers: 1, 2, 3, 4, 5, 6, ",
                                tcs=[], reasoning="", usage={"out": 50})
        self.assertEqual(plan["kind"], "LENGTH_CONTENT")
        self.assertIsNone(plan["effort"])  # None=不覆盖，字符串none才是关闭思考
        self.assertEqual(plan["append"][0]["content"], "Rule 42: weight 546.\nNumbers: 1, 2, 3, 4, 5, 6, ")
        self.assertEqual(plan["append"][0]["content"], c.stitcher.canonical)  # 回喂 == 用户所见
        self.assertEqual([m["role"] for m in plan["append"]], ["assistant", "user"])
        c.begin_segment()
        c.text_cb("好的，继续：\n")
        c.text_cb("4, 5, 6, 7, 8, 9, 10")
        c.finish_segment(finish_reason="stop", saw_done=True, text="x", tcs=[], reasoning="", usage={"out": 20})
        self.assertEqual("".join(out), "Rule 42: weight 546.\nNumbers: 1, 2, 3, 4, 5, 6, 好的，继续：\n4, 5, 6, 7, 8, 9, 10")

    def test_anthropic_profile_does_not_switch_effort(self):
        prof = CE.get_profile({"base": "https://api.anthropic.com"}, "claude-opus-5-5", api="anthropic")
        c, _ = mk_ctl(profile=prof)
        c.begin_segment()
        c.text_cb("abc def " * 50)
        p = c.finish_segment(finish_reason="length", saw_done=False, text="x", tcs=[], reasoning="", usage={"out": 10})
        self.assertIsNone(p["effort"])

    def test_toolarg_truncated_stages_chunk0_and_never_executes(self):
        d = tempfile.mkdtemp()
        target = os.path.join(d, "big.html")
        hooks = {"abs": lambda p: p, "risk_ok": lambda p: True}
        c, _ = mk_ctl(staging_hooks=hooks, tools_available=True)
        c.begin_segment()
        body = "<div>%s</div>\n" % ("行内容 x" * 800)
        raw = json.dumps({"path": target, "content": body * 3}, ensure_ascii=False)
        cut = raw[: int(len(raw) * 0.7)]
        plan = c.finish_segment(finish_reason="length", saw_done=False, text="", reasoning="",
                                tcs=[{"id": "c1", "name": "write_file", "args": cut}], usage={"out": 1000})
        self.assertEqual(plan["kind"], "LENGTH_TOOLARG")
        self.assertEqual(plan["action"], "continue")
        self.assertFalse(os.path.exists(target))  # 目标绝不落盘
        self.assertIsNotNone(plan["staged"])
        h = plan["staged"]["handle"]
        self.assertIn("append_chunk", plan["append"][1]["content"])
        self.assertIn(h, plan["append"][1]["content"])
        # 无任何 tool_calls 进入历史
        self.assertTrue(all("tool_calls" not in m for m in plan["append"]))
        self.assertEqual(CE.check_alternation([{"role": "user", "content": "q"}] + plan["append"]), [])

    def test_toolarg_strict_without_hooks(self):
        c, _ = mk_ctl(tools_available=True)
        c.begin_segment()
        plan = c.finish_segment(finish_reason="length", saw_done=False, text="", reasoning="",
                                tcs=[{"id": "c1", "name": "write_file", "args": '{"path":"/tmp/a","content":"abc'}],
                                usage={"out": 10})
        self.assertIsNone(plan["staged"])
        self.assertIn("begin_write", plan["append"][1]["content"])

    def test_valid_tool_calls_run_even_when_length(self):
        c, _ = mk_ctl(tools_available=True)
        c.begin_segment()
        plan = c.finish_segment(finish_reason="length", saw_done=False, text="", reasoning="",
                                tcs=[{"id": "c1", "name": "bash", "args": '{"command":"ls"}'}], usage={"out": 10})
        self.assertEqual(plan["action"], "run_tools")

    def test_eof_early_reasoning_retry_then_handoff(self):
        c, _ = mk_ctl()
        c.begin_segment()
        p = c.finish_segment(finish_reason=None, saw_done=False, text="", tcs=[], reasoning="short think", usage={})
        self.assertEqual(p["action"], "retry")
        c.begin_segment()
        p = c.finish_segment(finish_reason=None, saw_done=False, text="", tcs=[],
                             reasoning="long think " * 3000, usage={})
        self.assertEqual(p["action"], "continue")

    def test_empty_response_retry_once_then_fail(self):
        c, _ = mk_ctl()
        c.begin_segment()
        p = c.finish_segment(finish_reason="stop", saw_done=True, text="", tcs=[], reasoning="", usage={})
        self.assertEqual(p["action"], "retry")
        c.begin_segment()
        p = c.finish_segment(finish_reason="stop", saw_done=True, text="", tcs=[], reasoning="", usage={})
        self.assertEqual(p["action"], "fail")

    def test_user_converge_aborts_stream_and_converges(self):
        flag = {"v": False}
        c, _ = mk_ctl(should_converge=lambda: flag["v"])
        c.begin_segment()
        c.think_cb("thinking " * 100)
        self.assertFalse(c.stop_pred())
        flag["v"] = True
        self.assertTrue(c.stop_pred())
        p = c.finish_segment(finish_reason=None, saw_done=False, text="", tcs=[],
                             reasoning="thinking " * 100, usage={"out": 300})
        self.assertEqual(p["kind"], "STALL_ABORT")
        self.assertEqual(p["action"], "continue")
        self.assertEqual(p["degraded"], "user_converge")
        self.assertIn("收口", p["append"][1]["content"])

    def test_budget_exhaustion_allows_one_finalizing_then_stops(self):
        c, _ = mk_ctl(budget_tokens=20000)
        r = "alpha 1 = 1 beta " * 4000
        c.begin_segment()
        p1 = c.finish_segment(finish_reason="length", saw_done=False, text="", tcs=[], reasoning=r, usage={"out": 25000})
        self.assertEqual(p1["action"], "continue")
        self.assertEqual(p1["degraded"], "budget_exhausted")
        self.assertIn("max_tokens", p1)
        c.begin_segment()
        p2 = c.finish_segment(finish_reason="length", saw_done=False, text="", tcs=[], reasoning=r, usage={"out": 16000})
        self.assertEqual(p2["action"], "done")
        self.assertEqual(p2["degraded"], "budget_exhausted")

    def test_hard_segment_cap_never_exceeded(self):
        c, _ = mk_ctl(max_segments=3, budget_tokens=10 ** 9)
        done = False
        for i in range(20):
            c.begin_segment()
            r = ("unique reasoning chunk %d with 3 * %d = %d " % (i, i, 3 * i)) * 2000
            p = c.finish_segment(finish_reason="length", saw_done=False, text="", tcs=[], reasoning=r, usage={"out": 1000})
            if p["action"] == "done":
                done = True
                break
        self.assertTrue(done)
        self.assertLessEqual(c.cont_count, 3 + 1)

    def test_simulation_flagged_never_verified_in_handoff(self):
        c, _ = mk_ctl()
        r = "start\n>>> count()\n912\nOutput: 912\n" + "filler " * 6000
        c.begin_segment()
        p = c.finish_segment(finish_reason="length", saw_done=False, text="", tcs=[], reasoning=r, usage={"out": 1000})
        txt = p["append"][1]["content"]
        self.assertIn("UNVERIFIED_SIMULATION", txt)
        ver_section = txt.split("## VERIFIED")[1].split("##")[0]
        self.assertNotIn("912", ver_section)

    def test_escalate_hint_when_no_tools(self):
        events = []
        c, _ = mk_ctl(on_progress=events.append, tools_available=False)
        c.begin_segment()
        # 先喂足够冷启动字符，再喂意念执行
        filler = "".join("w%d " % i for i in range(9000))
        c.think_cb(filler)
        c.think_cb(("\n>>> run()\n123\nOutput: 123\n" + "pad %d " % 1) * 400)
        c._maybe_progress(force=True)
        hints = [e["progress"]["escalate_hint"] for e in events if "progress" in e and "escalate_hint" in e["progress"]]
        self.assertTrue(hints)

    def test_fault_injection_matrix_state_transitions(self):
        cases = [
            ("length", False, "", "r " * 20000, "LENGTH_REASONING", "continue"),
            ("length", False, "abc", "", "LENGTH_CONTENT", "continue"),
            ("stop", True, "ok", "", "STOP", "done"),
            (None, False, "partial text", "", "LENGTH_CONTENT", "continue"),
        ]
        for fr, sd, text, reason, kind, action in cases:
            c, _ = mk_ctl()
            c.begin_segment()
            if text:
                c.text_cb(text)
            p = c.finish_segment(finish_reason=fr, saw_done=sd, text=text, tcs=[], reasoning=reason, usage={"out": 10})
            self.assertEqual((p["kind"], p["action"]), (kind, action), (fr, kind))


class TestProfile(unittest.TestCase):
    def test_known_and_conservative(self):
        p = CE.get_profile({"base": "https://api.surplusintelligence.ai"}, "deepseek-v4.1-flash-1017")
        self.assertTrue(p["effort_none_ok"])
        self.assertIs(p["effort_switch_breaks_cache"], False)
        unk = CE.get_profile({"base": "https://x.example"}, "gpt-6.1-sol")
        self.assertFalse(unk["effort_none_ok"])
        self.assertEqual(unk["effort_switch_breaks_cache"], "unknown")
        an = CE.get_profile({"base": "https://api.anthropic.com"}, "claude-opus-5-5", api="anthropic")
        self.assertIs(an["effort_switch_breaks_cache"], True)

    def test_writeback(self):
        CE.profile_writeback({"base": "https://wb.example"}, "m1", "effort_switch_breaks_cache", True)
        p = CE.get_profile({"base": "https://wb.example"}, "m1")
        self.assertIs(p["effort_switch_breaks_cache"], True)


if __name__ == "__main__":
    unittest.main()
