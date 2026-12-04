import copy
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["AGWEB_STAGING_ROOT"] = tempfile.mkdtemp(prefix="agweb-stg-int-")

import providers as P  # noqa: E402
import continuation_engine as CE  # noqa: E402
import staging as STG  # noqa: E402

PROV = {"id": "t", "base": "https://api.surplusintelligence.ai", "key": "k", "distill": False}
MODEL = "deepseek-v4.1-flash-1017"


class FakeUpstream:
    def __init__(self, script):
        self.script = list(script)
        self.bodies = []

    def __call__(self, url, hdr, body, on_text, on_think, timeout=300, should_stop=None,
                 stop_pred=None, ping_cb=None, idempotency_key=None):
        self.bodies.append(copy.deepcopy(body))
        step = self.script.pop(0)
        think, text = [], []
        for t in step.get("think", []):
            on_think(t)
            think.append(t)
            if stop_pred and stop_pred():
                break
        else:
            for t in step.get("text", []):
                on_text(t)
                text.append(t)
        usage = {"in": step.get("in", 100), "out": step.get("out", 50),
                 "_finish_reason": step.get("finish"), "_saw_done": step.get("done", step.get("finish") == "stop")}
        if think:
            usage["_reasoning_content"] = "".join(think)
        tcs = step.get("tcs", [])
        return "".join(text), tcs, usage


def run(script, **kw):
    fake = FakeUpstream(script)
    orig = P._oai_stream
    P._oai_stream = fake
    out, think, tools, events = [], [], [], []
    try:
        kw.setdefault("confirm_enabled", False)
        total = P.agent_run(PROV, MODEL, [{"role": "user", "content": "q"}],
                            out.append, think.append, tools.append,
                            on_stage=lambda e: events.append(("stage", e)),
                            on_progress=lambda e: events.append(("prog", e)),
                            on_seam=lambda e: events.append(("seam", e)),
                            **kw)
    finally:
        P._oai_stream = orig
    return total, "".join(out), "".join(think), fake, events


def lines(n, tag="L"):
    return "".join("%s%d: value %d computed from rule %d\n" % (tag, i, i * 13, i) for i in range(n))


class TestChatEngineIntegration(unittest.TestCase):
    def test_reasoning_length_then_handoff_then_answer_prefix_immutable(self):
        think_a = [lines(400, "T%d" % i)[:3000] for i in range(40)]
        script = [
            {"think": think_a, "finish": "length", "out": 100000},
            {"think": ["quick wrap up 17 * 23 = 391"], "text": ["最终答案：391"], "finish": "stop", "out": 300},
        ]
        total, out, think, fake, events = run(script, no_tools=True)
        self.assertEqual(out, "最终答案：391")
        self.assertEqual(len(fake.bodies), 2)
        b1, b2 = fake.bodies
        n = len(b1["messages"])
        self.assertEqual(json.dumps(b2["messages"][:n]), json.dumps(b1["messages"]))  # PrefixLedger：前缀逐字节一致
        tail = b2["messages"][n:]
        self.assertEqual([m["role"] for m in tail], ["assistant", "user"])
        self.assertEqual(tail[0]["content"], CE.PLACEHOLDER_REASONING)
        self.assertIn("RUNTIME HANDOFF", tail[1]["content"])
        self.assertEqual(CE.check_alternation(b2["messages"]), [])
        self.assertNotIn("tools", b2)
        self.assertEqual(total["segments"], 2)
        self.assertNotIn("_truncated_think", total)

    def test_content_length_preserves_unverified_repeat_and_greeting(self):
        full = lines(60)
        cut = 500
        seg1 = full[:cut]
        ds = cut - 60
        while not CE._is_boundary(full, ds):
            ds += 1
        dup = full[ds:cut]
        seg2_raw = "好的，继续：\n" + dup + full[cut:]
        script = [
            {"text": [seg1[i:i + 37] for i in range(0, len(seg1), 37)], "finish": "length", "out": 200},
            {"text": [seg2_raw[i:i + 29] for i in range(0, len(seg2_raw), 29)], "finish": "stop", "out": 900},
        ]
        total, out, think, fake, events = run(script, no_tools=True, effort="high")
        self.assertEqual(out, seg1 + seg2_raw)  # 无可核验重放位置，不裁正文
        b2 = fake.bodies[1]
        # 回喂给模型的 assistant partial == 用户所见字节
        self.assertEqual(b2["messages"][-2], {"role": "assistant", "content": seg1})
        self.assertEqual(b2["messages"][-1]["role"], "user")
        self.assertIn("接", b2["messages"][-1]["content"])
        self.assertEqual(fake.bodies[0].get("reasoning_effort"), "high")
        self.assertEqual(b2.get("reasoning_effort"), "high")  # 续写保持所选档位
        seams = [e for k, e in events if k == "seam"]
        self.assertTrue(seams and seams[0]["overlap_chars"] == 0)
        self.assertEqual(seams[0]['policy'], 'preserve_unverified')
        self.assertEqual(total.get("seamTrimmed"), seams[0]["overlap_chars"])
        self.assertEqual(CE.check_alternation(b2["messages"]), [])

    def test_toolarg_truncated_staged_then_model_appends_and_commits(self):
        d = tempfile.mkdtemp()
        target = os.path.join(d, "big.html")
        body = "<p>" + "内容行 abc " * 60 + "</p>\n"
        full = body * 12
        raw = json.dumps({"path": target, "content": full}, ensure_ascii=False)
        cut_raw = raw[: int(len(raw) * 0.55)]
        res0 = CE.extract_partial_string_field(cut_raw, "content")[0]
        script = [
            {"tcs": [{"id": "c1", "name": "write_file", "args": cut_raw}], "finish": "length", "out": 4000},
        ]
        # 模型第二步：读 handoff 后用 append_chunk 续写（用 staging 真实 handle，运行时才知道 → 第二步用惰性生成）
        state = {}

        class Lazy(FakeUpstream):
            def __call__(self, url, hdr, body, on_text, on_think, *a, **k):
                n = len(self.bodies)
                if n == 1:
                    handoff = body["messages"][-1]["content"]
                    import re
                    h = re.search(r'handle=`(\w+)`', handoff).group(1)
                    state["h"] = h
                    rest = full[len(res0):]
                    chunks = [rest[i:i + 8000] for i in range(0, len(rest), 8000)]
                    calls = []
                    nxt = int(re.search(r"下一块 seq=(\d+)", handoff).group(1))
                    for j, ch in enumerate(chunks):
                        calls.append({"id": "a%d" % j, "name": "append_chunk",
                                      "args": json.dumps({"handle": h, "seq": nxt + j, "content": ch}, ensure_ascii=False)})
                    self.script = [
                        {"tcs": calls, "finish": "tool_calls", "out": 3000},
                        {"tcs": [{"id": "cm", "name": "commit_write", "args": json.dumps({"handle": h})}],
                         "finish": "tool_calls", "out": 50},
                        {"text": ["已写入完成"], "finish": "stop", "out": 20},
                    ]
                return super().__call__(url, hdr, body, on_text, on_think, *a, **k)

        fake = Lazy(script)
        import agent_tools as AT
        orig = P._oai_stream
        orig_wd = AT.WORKDIR
        P._oai_stream = fake
        AT.WORKDIR = d
        out = []
        try:
            total = P.agent_run(PROV, MODEL, [{"role": "user", "content": "写一个大 html"}],
                                out.append, lambda t: None, lambda t: None, confirm_enabled=False)
        finally:
            P._oai_stream = orig
        self.assertEqual("".join(out), "已写入完成")
        self.assertTrue(os.path.exists(target))
        with open(target, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), full)  # 最终文件逐字节等于完整内容
        # 截断的 tool_call 绝不进入后续请求历史
        for b in fake.bodies[1:]:
            for m in b["messages"]:
                for tc in (m.get("tool_calls") or []):
                    self.assertNotEqual(tc["function"]["name"], "write_file")

    def test_user_converge_midstream_aborts_and_degrades(self):
        flag = {"v": False}

        def conv():
            return flag["v"]

        class Streamer(FakeUpstream):
            def __call__(self, url, hdr, body, on_text, on_think, timeout=300, should_stop=None,
                         stop_pred=None, **kw):
                self.bodies.append(copy.deepcopy(body))
                if len(self.bodies) == 1:
                    for i in range(30):
                        on_think("thinking piece %d with some words " % i)
                        if i == 5:
                            flag["v"] = True
                        if stop_pred and stop_pred():
                            break
                    return "", [], {"in": 10, "out": 500, "_finish_reason": None, "_saw_done": False,
                                    "_reasoning_content": "thinking " * 400}
                on_text("基于当前进度的结论：42")
                return "基于当前进度的结论：42", [], {"in": 10, "out": 20, "_finish_reason": "stop", "_saw_done": True}

        fake = Streamer([])
        orig = P._oai_stream
        P._oai_stream = fake
        out = []
        try:
            total = P.agent_run(PROV, MODEL, [{"role": "user", "content": "q"}], out.append, lambda t: None,
                                lambda t: None, no_tools=True, should_converge=conv, confirm_enabled=False, effort="high")
        finally:
            P._oai_stream = orig
        self.assertEqual("".join(out), "基于当前进度的结论：42")
        self.assertEqual(total.get("degraded"), "user_converge")
        self.assertIn("收口", fake.bodies[1]["messages"][-1]["content"])
        self.assertEqual(fake.bodies[0].get("reasoning_effort"), "high")
        self.assertEqual(fake.bodies[1].get("reasoning_effort"), "high")

    def test_stall_trace_aborts_early_and_hands_off(self):
        import random
        rr = random.Random(3)
        fresh = [" ".join("f%d_%d" % (i, rr.randint(0, 10 ** 8)) for i in range(400)) for _ in range(20)]
        loop = ("Hmm wait, recompute count again. answer is 912. Actually maybe 936. recompute.\n"
                ">>> count()\n912\nOutput: 912\nimagine running the optimized python on a clean terminal.\n") * 40
        pieces = fresh + [loop] * 60
        script = [
            {"think": pieces, "finish": None, "done": False, "out": 5000},
            {"text": ["结论：需要工具验证，暂定 912（未验证）"], "finish": "stop", "out": 40},
        ]
        total, out, think, fake, events = run(script, no_tools=True)
        self.assertEqual(len(fake.bodies), 2)
        handoff = fake.bodies[1]["messages"][-1]["content"]
        self.assertIn("UNVERIFIED_SIMULATION", handoff)
        hints = [e["progress"].get("escalate_hint") for k, e in events if k == "prog" and "progress" in e and e["progress"].get("escalate_hint")]
        self.assertTrue(hints, "纯对话意念跑代码必须下发 escalate_hint")

    def test_eof_midstream_content_continues(self):
        full = lines(40)
        cut = 400
        script = [
            {"text": [full[:cut]], "finish": None, "done": False, "out": 100},
            {"text": [full[cut - 30:]], "finish": "stop", "out": 100},
        ]
        total, out, think, fake, events = run(script, no_tools=True)
        self.assertEqual(out, full[:cut] + full[cut - 30:])


    def test_natural_repeated_stream_is_preserved_through_three_requests(self):
        bodies = {
            'table': '| same condition | 0 | unchanged |\n' * 40,
            'derivation': '$$a=a+0$$\n' * 80,
            'code': '```python\n' + '    values.append(0)\n' * 40 + '```\n',
            'greeting': '继续分析这个条件。\n' * 60,
            'partial': ('prefix ABCDEFGHIJKLMN suffix ' * 35),
        }
        for kind, full in bodies.items():
            for chunk in (1, 13, 10000):
                with self.subTest(kind=kind, chunk=chunk):
                    cut1, cut2 = len(full) // 3, 2 * len(full) // 3
                    parts = [full[:cut1], full[cut1:cut2], full[cut2:]]
                    script = [{'text': [part[i:i+chunk] for i in range(0, len(part), chunk)],
                               'finish': 'stop' if n == 2 else 'length', 'out': 100}
                              for n, part in enumerate(parts)]
                    total, out, _, fake, events = run(script, no_tools=True, effort='high')
                    self.assertEqual(len(fake.bodies), 3)
                    self.assertEqual(out, full)
                    # Every already-emitted assistant character must reach the
                    # subsequent request exactly once; runtime users are separate.
                    for n in (1, 2):
                        history_text = ''.join(m.get('content') or ''
                            for m in fake.bodies[n]['messages'] if m['role'] == 'assistant')
                        self.assertEqual(history_text, ''.join(parts[:n]))
                    self.assertEqual(total.get('seamTrimmed'), 0)
                    self.assertTrue(all(e['overlap_chars'] == 0 for k, e in events if k == 'seam'))


if __name__ == "__main__":
    unittest.main()
