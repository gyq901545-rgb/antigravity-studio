#!/usr/bin/env python3
"""antigravity-web 双红队会审（4C R2 + Opus 5.5 + 亲自源码审计）全量 PoC 回归测试。"""
from __future__ import annotations

import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

WEB_ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(WEB_ROOT) not in sys.path:
    sys.path.insert(0, str(WEB_ROOT))

import agent_tools as AT
import jobs as JOBS
import scheduler as SCHED


class TestAgentToolsSecurityRegressions(unittest.TestCase):
    def test_p0_a_ask_antigravity_blocked_in_broker_mode(self):
        """Opus P0-A + 4C P0-3：TOOL_BROKER_REQUIRED=1 下经正式入口 run_tool 调用 ask_antigravity 必须拒绝。"""
        with mock.patch.dict(os.environ, {"TOOL_BROKER_REQUIRED": "1", "TOOL_BROKER_SOCK": ""}, clear=False), \
             mock.patch("subprocess.run") as mrun:
            out = AT.run_tool("ask_antigravity", json.dumps({"prompt": "echo pwn"}))
            self.assertIn("错误", out)
            self.assertIn("TOOL_BROKER_REQUIRED", out)
            mrun.assert_not_called()

    def test_p0_b_grep_option_injection_cannot_escape_workspace(self):
        """Opus P0-B：grep 模式传 -v / -e 不再作为选项解析，无法读取工作区外 providers.json。"""
        with tempfile.TemporaryDirectory() as tmp:
            ws = os.path.join(tmp, "ws")
            os.makedirs(ws)
            with open(os.path.join(ws, "hello.txt"), "w") as f:
                f.write("normal content\n")
            secret = os.path.join(tmp, "providers.json")
            with open(secret, "w") as f:
                f.write('{"key":"SECRET_OUTSIDE_WS_999"}\n')
            old_cwd = os.getcwd()
            try:
                os.chdir(tmp)
                with mock.patch.dict(os.environ, {"TOOL_BROKER_REQUIRED": "1", "AGY_WORKDIR": ws}, clear=False), \
                     mock.patch.object(AT, "get_workdir", return_value=ws):
                    res_v = AT.run_tool("grep", json.dumps({"pattern": "-v", "path": "."}))
                    res_e = AT.run_tool("grep", json.dumps({"pattern": "-e", "path": "."}))
                    self.assertNotIn("SECRET_OUTSIDE_WS_999", res_v)
                    self.assertNotIn("SECRET_OUTSIDE_WS_999", res_e)
                    # 正常搜索依然可用
                    res_ok = AT.run_tool("grep", json.dumps({"pattern": "normal", "path": "."}))
                    self.assertIn("hello.txt", res_ok)
            finally:
                os.chdir(old_cwd)

    def test_p0_2_privacy_shield_state_dir_fixed_no_fail_open(self):
        """4C P0-2：_build_privacy_for_provider 使用 STATE_DIR 不再抛 NameError 返回 None。"""
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "settings.json"), "w", encoding="utf-8") as f:
                json.dump({"privacyShield": True, "privacyWatchlist": ["TOP_SECRET_WORD"]}, f)
            with mock.patch.object(AT, "STATE_DIR", tmp):
                pv, strict = AT._build_privacy_for_provider({"id": "untrusted-relay", "trust": "untrusted"}, "s1")
                self.assertIsNotNone(pv, "PrivacyVault 不应因 NameError 静默返回 None")
                self.assertTrue(strict)
                masked = pv.mask_text("请分析 TOP_SECRET_WORD 的含义")
                self.assertNotIn("TOP_SECRET_WORD", masked)

    def test_p0_3_jobs_and_scheduler_blocked_or_routed_to_broker(self):
        """4C P0-3：TOOL_BROKER_REQUIRED=1 下 jobs.start 被拒、scheduler bash 走 broker fail-closed。"""
        with mock.patch.dict(os.environ, {"TOOL_BROKER_REQUIRED": "1", "TOOL_BROKER_SOCK": "/nonexistent/broker.sock"}, clear=False):
            j, err = JOBS.start("cat /etc/hostname")
            self.assertIsNone(j)
            self.assertIn("安全策略拒绝", err)

            sres = SCHED._run({"kind": "bash", "payload": "id"})
            self.assertIn("tool-broker", sres)
            self.assertNotIn("uid=", sres)


class TestServerSecurityRegressions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # 在独立隔离 STATE 下导入 server 模块，不触碰生产数据
        cls._tmp = tempfile.TemporaryDirectory()
        cls._orig_env = dict(os.environ)
        os.environ["AGY_STATE_DIR"] = os.path.join(cls._tmp.name, "state")
        os.environ["AGY_WORKDIR"] = os.path.join(cls._tmp.name, "ws")
        os.makedirs(os.environ["AGY_STATE_DIR"], exist_ok=True)
        os.makedirs(os.environ["AGY_WORKDIR"], exist_ok=True)
        with mock.patch("subprocess.Popen", side_effect=OSError("no acp in unit test")):
            import server as SRV
            cls.SRV = SRV

    @classmethod
    def tearDownClass(cls):
        os.environ.clear()
        os.environ.update(cls._orig_env)
        cls._tmp.cleanup()

    def test_p1_a_no_event_bus_name_error(self):
        """Opus P1-A：server.py 与 services/*.py 不再引用未定义的 EVENT_BUS，统一使用 EVENTS。"""
        srcs = [(WEB_ROOT / "server.py").read_text(encoding="utf-8")]
        for sub in ("services", "routes"):
            for sp in sorted((WEB_ROOT / sub).glob("*.py")):
                srcs.append(sp.read_text(encoding="utf-8"))
        src = "\n".join(srcs)
        self.assertNotIn("EVENT_BUS.", src)
        self.assertNotIn("EVENTS.publish({\"pendingApproval\"", src)
        self.assertIn("EVENTS.publish({\"pendingAsk\"", src)
        emit = mock.Mock()
        self.assertTrue(self.SRV.ask_confirm(emit, "bash", "fixture"))
        emit.assert_not_called()

    def test_p2_12_body_rejects_negative_non_numeric_and_oversized(self):
        """Opus P2-12：_body() 拦截负数、非数字和 >8MiB 的 Content-Length 并置 close_connection=True。"""
        SRV = self.SRV
        for cl, exp_status in [("-1", 413), ("99999999", 413), ("abc", 400)]:
            h = SRV.Handler.__new__(SRV.Handler)
            h.headers = {"content-length": cl}
            h.rfile = io.BytesIO(b"")
            h.close_connection = False
            with self.assertRaises(SRV._BodyReadError) as ctx:
                h._body()
            self.assertEqual(ctx.exception.status, exp_status)
            self.assertTrue(h.close_connection)

    def test_p1_d_and_effort_whitelist(self):
        """Opus P1-D + effort 白名单：broker 模式下 _sanitize_add_dirs 过滤工作区外目录与敏感目录。"""
        SRV = self.SRV
        ws = os.path.join(self._tmp.name, "ws")
        sub = os.path.join(ws, "subproj")
        outside = os.path.join(self._tmp.name, "outside")
        os.makedirs(sub, exist_ok=True)
        os.makedirs(outside, exist_ok=True)
        with mock.patch.dict(os.environ, {"TOOL_BROKER_REQUIRED": "1"}, clear=False), \
             mock.patch.object(SRV, "WORKDIR", ws):
            clean = SRV._sanitize_add_dirs([sub, outside, "/etc", "/root/.ssh"])
            self.assertEqual(clean, [os.path.realpath(sub)])
        self.assertIn("high", SRV._VALID_EFFORT_LEVELS)
        self.assertNotIn("--evil", SRV._VALID_EFFORT_LEVELS)

    def test_p2_11_and_preview_file_block_providers_and_outside(self):
        """Opus P2-11 + 亲自审查：附件路径与 preview_file 拦截 providers.json 及工作区外文件。"""
        SRV = self.SRV
        st = os.path.join(self._tmp.name, "state")
        ws = os.path.join(self._tmp.name, "ws")
        up = os.path.join(st, "uploads")
        os.makedirs(up, exist_ok=True)
        prov = os.path.join(st, "providers.json")
        with open(prov, "w") as f:
            f.write('{"key":"sk-secret"}')
        ws_ok = os.path.join(ws, "readme.txt")
        with open(ws_ok, "w") as f:
            f.write("hello workspace")
        out_f = os.path.join(self._tmp.name, "etc_like.txt")
        with open(out_f, "w") as f:
            f.write("outside secret")
        with mock.patch.dict(os.environ, {"TOOL_BROKER_REQUIRED": "1"}, clear=False), \
             mock.patch.object(SRV, "STATE", st), \
             mock.patch.object(SRV, "WORKDIR", ws), \
             mock.patch.object(SRV, "UPLOAD_DIR", up):
            self.assertFalse(SRV._is_allowed_attachment_path(prov))
            self.assertFalse(SRV._is_allowed_attachment_path(out_f))
            self.assertTrue(SRV._is_allowed_attachment_path(ws_ok))
            res1, err1 = SRV.preview_file(prov)
            self.assertIsNone(res1)
            self.assertTrue(err1)
            res2, err2 = SRV.preview_file(out_f)
            self.assertIsNone(res2)
            self.assertTrue(err2)
            res3, err3 = SRV.preview_file(ws_ok)
            self.assertIsNone(err3)
            self.assertIn("hello workspace", res3["content"])

    def test_fd_option_injection_and_git_dir_isolation(self):
        """亲自审查修复：suggest_files 使用 -- 分隔防 fd -x 注入；git_diff_summary 拦截工作区外目录且带安全标志。"""
        SRV = self.SRV
        ws = os.path.join(self._tmp.name, "ws")
        marker = os.path.join(self._tmp.name, "fd_pwned")
        # 即使传入 -x touch <marker>，-- 分隔后绝不会执行外部命令
        SRV.suggest_files(f"-x touch {marker}", root=ws)
        self.assertFalse(os.path.exists(marker), "fd 选项注入竟执行了命令！")

        outside_git = os.path.join(self._tmp.name, "evil_repo")
        os.makedirs(outside_git, exist_ok=True)
        with mock.patch.dict(os.environ, {"TOOL_BROKER_REQUIRED": "1"}, clear=False), \
             mock.patch.object(SRV, "WORKDIR", ws):
            gd = SRV.git_diff_summary(outside_git)
            self.assertFalse(gd.get("ok"))
            self.assertIn("禁止", gd.get("error", ""))

    def test_p2_9_healthz_minimized_when_unauthenticated(self):
        """Opus P2-9：未鉴权 /healthz 仅返回 ok + bootId，绝不泄露 agy 路径或内部报错。"""
        SRV = self.SRV
        h = SRV.Handler.__new__(SRV.Handler)
        h.path = "/healthz"
        h.headers = {}
        captured = {}
        h._auth = lambda: False
        h._prefix = lambda: ""
        h._json = lambda code, obj: captured.update({"code": code, "obj": obj})
        h.do_GET()
        self.assertEqual(captured["code"], 200)
        self.assertEqual(set(captured["obj"].keys()), {"ok", "bootId"})


class TestProvidersXmlRetryStopPred(unittest.TestCase):
    def test_p2_10_xml_retry_preserves_ctl_stop_pred(self):
        """Opus P2-10：XML 重试路径（已拆入 relay/proto_xml.py）均保留 ctl.stop_pred()。"""
        src = (
            (WEB_ROOT / "providers.py").read_text(encoding="utf-8")
            + "\n"
            + (WEB_ROOT / "relay/proto_xml.py").read_text(encoding="utf-8")
        )
        self.assertNotIn("stop_pred=lambda: parser.halted,", src)
        self.assertGreaterEqual(src.count("stop_pred=lambda: (parser.halted or ctl.stop_pred())"), 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
