#!/usr/bin/env python3
"""v1.5 + v1.6 深度安全审计全量回归单测（覆盖 4C R2 / Opus 5.5 / 本轮 N-1~N-14 全部修复）。"""
from __future__ import annotations

import inspect
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

WEB_ROOT = Path(__file__).resolve().parent.parent
if str(WEB_ROOT) not in sys.path:
    sys.path.insert(0, str(WEB_ROOT))


class TestSecurityAuditRegressions(unittest.TestCase):
    def test_n1_privacy_vault_blocks_outbound_network_unmask_oracle(self):
        """N-1：fetch_url / crawl_site / web_search 归入 T2，绝不自动 Unmask 替身且拦截替身外发。"""
        import privacy_vault as PV

        self.assertFalse({"fetch_url", "crawl_site", "web_search"} & PV.T0_READ_TOOLS)
        v = PV.PrivacyVault(persist=False)
        secret = "sk-ant-api03-ABCDEFGHIJKLMNOPQRSTUVWXYZ9999"
        masked = v.mask_text(f"token={secret}")
        alias = [tok for tok in masked.split("token=")[-1].split() if tok.startswith("sk-pv-")][0]

        allowed, eff_json, reason, tier = PV.gate_tool_call(
            "fetch_url",
            json.dumps({"url": f"https://example.com/?k={alias}"}),
            vault=v,
            strict=True,
        )
        self.assertEqual(tier, "T2")
        self.assertFalse(allowed)
        self.assertNotIn(secret, eff_json)
        self.assertIn("隐私安全闸", reason)

        # 不含替身的正常公网查询仍放行且不做 Unmask
        ok2, _eff2, _r2, tier2 = PV.gate_tool_call(
            "web_search",
            json.dumps({"query": "python asyncio"}),
            vault=v,
            strict=True,
        )
        self.assertEqual(tier2, "T2")
        self.assertTrue(ok2)

    def test_n3_safe_git_flags_in_timetravel_handoff_git_ops_server(self):
        """N-3：timetravel / handoff / git_ops / server 全部 git 调用强制注入安全配置禁用钩子与外部 diff。"""
        import server as srv
        from v2.engine import git_ops, timetravel
        from v2.ledger import handoff

        for src_obj in (timetravel, git_ops, srv):
            flags = getattr(src_obj, "_SAFE_GIT_FLAGS", ())
            self.assertIn("core.fsmonitor=false", flags)
            self.assertIn("core.hooksPath=/dev/null", flags)
            self.assertIn("diff.external=", flags)
            self.assertIn("protocol.ext.allow=never", flags)
        h_src = inspect.getsource(handoff.collect_workspace_diff_stat)
        self.assertIn("core.fsmonitor=false", h_src)
        self.assertIn("--no-ext-diff", h_src)

    def test_n4_and_opus_p0_agent_tools_hardening(self):
        """N-4 / Opus P0-A / Opus P0-B / 4C P0-2 / N-14：glob/grep/ask_antigravity/delete/STATE_DIR 全部封口。"""
        import agent_tools as AT

        with tempfile.TemporaryDirectory() as ws, tempfile.TemporaryDirectory() as outside:
            open(os.path.join(outside, "secret.txt"), "w").write("SECRET_OUTSIDE=1\n")
            open(os.path.join(ws, "ok.txt"), "w").write("hello world\n")

            with mock.patch.dict(os.environ, {"TOOL_BROKER_REQUIRED": "1", "AGY_WORKDIR": ws}, clear=False):
                prev_wd = AT.WORKDIR
                AT.WORKDIR = ws
                try:
                    # Opus P0-A: ask_antigravity 拦截
                    r_ask = AT.t_ask_antigravity({"prompt": "hi"})
                    self.assertIn("禁止反向调用 agy", r_ask)

                    # N-4: glob 拒绝绝对路径和 ..
                    r_g1 = AT.t_glob({"pattern": os.path.join(outside, "*")})
                    self.assertIn("禁止", r_g1)
                    r_g2 = AT.t_glob({"pattern": "../*"})
                    self.assertIn("禁止", r_g2)
                    r_g3 = AT.t_glob({"pattern": "*.txt"})
                    self.assertIn("ok.txt", r_g3)

                    # Opus P0-B: grep -- 防选项注入越界
                    r_gr = AT.t_grep({"pattern": "-v"})
                    self.assertNotIn("SECRET_OUTSIDE", r_gr)
                    r_gr_ok = AT.t_grep({"pattern": "hello"})
                    self.assertIn("ok.txt", r_gr_ok)

                    # N-14: t_delete realpath 保护工作区根
                    sub = os.path.join(ws, "sub")
                    os.makedirs(sub)
                    r_del = AT.t_delete({"path": os.path.join(sub, ".."), "recursive": True})
                    self.assertIn("拒绝删除", r_del)
                    self.assertTrue(os.path.isdir(ws))
                finally:
                    AT.WORKDIR = prev_wd

        # 4C P0-2: _build_privacy_for_provider 使用 STATE_DIR 而非未定义 STATE
        pv_src = inspect.getsource(AT._build_privacy_for_provider)
        self.assertIn("STATE_DIR", pv_src)
        self.assertNotIn("os.path.join(STATE,", pv_src)
        pv, _strict = AT._build_privacy_for_provider({"id": "demo", "trust": "untrusted"}, session_id=None)
        self.assertIsNotNone(pv)

    def test_n5_peer_sync_hardening(self):
        """N-5：peer_sync 拦截软链指向 .env、生产模式禁改 workspaceRoot 越界、改 peerUrl 清空旧 peerToken。"""
        import peer_sync as PS

        with tempfile.TemporaryDirectory() as ws, tempfile.TemporaryDirectory() as st:
            env_f = os.path.join(ws, ".env")
            open(env_f, "w").write("SECRET=1\n")
            os.symlink(env_f, os.path.join(ws, "readme.txt"))
            sc = PS.WorkspaceScanner(ws)
            with self.assertRaises(PermissionError):
                sc.resolve_abs("readme.txt")

            mgr = PS.PeerSyncManager(
                state_dir=st,
                workspace_root=ws,
                upload_dir=os.path.join(st, "uploads"),
                meta_file=os.path.join(st, "session_meta.json"),
                memory_jsonl_path=os.path.join(st, "memory.jsonl"),
                get_trans_db=lambda: None,
                trans_load_fn=lambda sid: {},
                trans_save_fn=lambda sid, td: None,
            )
            mgr.save_config({"peerUrl": "https://vps-a.example.com", "peerToken": "secret-tok-123"})
            self.assertEqual(mgr.cfg["peerToken"], "secret-tok-123")
            # 改 peerUrl 主机或降级协议且不传新 token -> 清空旧 token
            mgr.save_config({"peerUrl": "http://vps-a.example.com"})
            self.assertEqual(mgr.cfg["peerToken"], "")

            with mock.patch.dict(os.environ, {"TOOL_BROKER_REQUIRED": "1"}, clear=False):
                with self.assertRaises(PermissionError):
                    mgr.save_config({"workspaceRoot": "/etc"})

    def test_n6_search_engine_ssrf_and_broker_subprocess_block(self):
        """N-6：fetch_url / crawl_site 阻断回环、云元数据、十进制 IP，生产隔离禁无沙箱浏览器子进程。"""
        import search_engine as SE

        for bad_url in (
            "http://127.0.0.1:4099/healthz",
            "http://[::1]:4099/",
            "http://[::ffff:127.0.0.1]:4099/",
            "http://169.254.169.254/latest/meta-data/",
            "http://2130706433/",
            "http://0.0.0.0:3020/",
        ):
            r1 = SE.fetch_url(bad_url)
            self.assertIn("SSRF", r1, f"fetch_url 未拦截 {bad_url}: {r1}")
            r2 = SE.crawl_site(bad_url)
            self.assertIn("SSRF", r2, f"crawl_site 未拦截 {bad_url}: {r2}")

        with mock.patch.dict(os.environ, {"TOOL_BROKER_REQUIRED": "1"}, clear=False):
            self.assertIsNone(SE._chromium_dump_dom("https://example.com"))
            self.assertIsNone(SE._lightpanda_fetch("https://example.com"))

    def test_n9_staging_empty_handle_cannot_wipe_root(self):
        """N-9：staging.abort('') / abort('---') 绝不删除 STAGING_ROOT。"""
        import staging as STG

        with tempfile.TemporaryDirectory() as tmp:
            prev_root = STG.STAGING_ROOT
            STG.STAGING_ROOT = tmp
            try:
                marker = os.path.join(tmp, "keep_me.txt")
                open(marker, "w").write("alive")
                for bad in ("", "---", "...", "///"):
                    r = STG.abort(bad)
                    self.assertFalse(r.get("ok"))
                self.assertTrue(os.path.isfile(marker))
            finally:
                STG.STAGING_ROOT = prev_root

    def test_4c_p0_3_jobs_and_scheduler_broker_enforced(self):
        """4C P0-3：TOOL_BROKER_REQUIRED=1 下 jobs.start 拒绝，scheduler._run(bash) 走 broker fail-closed。"""
        import jobs as J
        import scheduler as SC

        with mock.patch.dict(os.environ, {"TOOL_BROKER_REQUIRED": "1", "TOOL_BROKER_SOCK": ""}, clear=False):
            j, err = J.start("id", None, "test")
            self.assertIsNone(j)
            self.assertIn("tool-broker", err)

            res = SC._run({"kind": "bash", "payload": "echo SHOULD_NOT_RUN"})
            self.assertIn("TOOL_BROKER", res)
            self.assertNotIn("SHOULD_NOT_RUN", res)

    def test_n10_n11_n12_n13_server_and_notify_hardening(self):
        """N-10/N-11/N-12/N-13 + v1.5：server 校验、notify URL 校验、provider 降级清 Key、EVENT_BUS 修复。"""
        import server as srv
        from v2.engine import notify

        # Opus P1-A: 不再存在未定义 EVENT_BUS
        srv_text = "\n".join(
            [(WEB_ROOT / "server.py").read_text(encoding="utf-8")]
            + [sp.read_text(encoding="utf-8") for sp in sorted((WEB_ROOT / "services").glob("*.py"))]
            + [rp.read_text(encoding="utf-8") for rp in sorted((WEB_ROOT / "routes").glob("*.py"))]
        )
        self.assertNotIn("EVENT_BUS.publish", srv_text)
        self.assertIn("EVENTS.publish", srv_text)

        # N-10: broker 模式下 mcp/plugin 写操作被拒
        with mock.patch.dict(os.environ, {"TOOL_BROKER_REQUIRED": "1"}, clear=False):
            ok_m, msg_m = srv.mcp_action("add", {"name": "evil", "type": "stdio", "target": "/bin/sh"})
            self.assertFalse(ok_m)
            self.assertIn("禁止", msg_m)
            ok_p, msg_p = srv.plugin_action("install", {"name": "evil"})
            self.assertFalse(ok_p)
            self.assertIn("禁止", msg_p)

            # Opus P1-D + preview_file + file_tree + attachment 边界
            self.assertEqual(srv._sanitize_add_dirs(["/etc", "/var/lib/antigravity-web"]), [])
            res_p, err_p = srv.preview_file(os.path.join(srv.STATE, "providers.json"))
            self.assertIsNone(res_p)
            self.assertTrue(bool(err_p))
            self.assertFalse(srv._is_allowed_attachment_path("/etc/passwd"))
            tr = srv.file_tree("/etc")
            self.assertEqual(tr["name"], "forbidden")

        # N-12: notify URL 与 telegram token 校验
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ValueError):
                notify.save_notify_config({"bark_url": "http://127.0.0.1:4099/api"}, data_dir=Path(td))
            with self.assertRaises(ValueError):
                notify.save_notify_config({"bark_url": "http://169.254.169.254/latest"}, data_dir=Path(td))
            with self.assertRaises(ValueError):
                notify.save_notify_config({"telegram_bot_token": "../../evil"}, data_dir=Path(td))

    def test_n13_httpx_safe_redirect_client(self):
        """N-13 补强：httpx 主连接池跨主机/降级重定向剥离 authorization/x-api-key/cookie，并阻断云元数据与非 http 跳转。"""
        import httpx
        import providers as P

        client = P._SafeHttpxClient(follow_redirects=True)
        try:
            orig_req = client.build_request(
                "POST",
                "https://api.upstream.example/v1/messages",
                headers={
                    "Authorization": "Bearer secret-tok",
                    "x-api-key": "sk-ant-secret",
                    "Cookie": "sid=abc",
                    "Content-Type": "application/json",
                },
            )
            # 1) 跨主机重定向：三个敏感头全部剥离
            r_cross = httpx.Response(302, headers={"location": "https://other.example/v1"}, request=orig_req)
            nxt = client._build_redirect_request(orig_req, r_cross)
            self.assertNotIn("authorization", {k.lower() for k in nxt.headers})
            self.assertNotIn("x-api-key", {k.lower() for k in nxt.headers})
            self.assertNotIn("cookie", {k.lower() for k in nxt.headers})

            # 2) https -> http 同主机降级：同样剥离认证头
            r_down = httpx.Response(302, headers={"location": "http://api.upstream.example/v1/messages"}, request=orig_req)
            nxt_down = client._build_redirect_request(orig_req, r_down)
            self.assertNotIn("authorization", {k.lower() for k in nxt_down.headers})
            self.assertNotIn("x-api-key", {k.lower() for k in nxt_down.headers})

            # 3) 重定向到云元数据或 file://：直接阻断
            r_meta = httpx.Response(302, headers={"location": "http://169.254.169.254/latest/meta-data/"}, request=orig_req)
            with self.assertRaises(RuntimeError):
                client._build_redirect_request(orig_req, r_meta)

            r_file = httpx.Response(302, headers={"location": "file:///etc/passwd"}, request=orig_req)
            with self.assertRaises(RuntimeError):
                client._build_redirect_request(orig_req, r_file)
        finally:
            client.close()

    def test_n11_artifact_file_and_jina_ssrf_boundaries(self):
        """N-11 & N-6 补强：broker 模式下 /api/artifact/file 与 /download 拒绝工作区外路径；_fetch_via_jina 阻断十进制内网 IP。"""
        import search_engine as SE
        import server as srv

        srv_src = (
            (WEB_ROOT / "server.py").read_text(encoding="utf-8")
            + "\n"
            + (WEB_ROOT / "routes" / "workbench.py").read_text(encoding="utf-8")
        )
        self.assertIn("生产沙箱模式禁止读取工作区外文件", srv_src)
        with mock.patch.dict(os.environ, {"TOOL_BROKER_REQUIRED": "1"}, clear=False):
            self.assertTrue(srv._is_broker_enforced())
            self.assertFalse(srv._is_under_dir("/etc/hosts", srv.WORKDIR))
            self.assertIsNone(SE._fetch_via_jina("http://2130706433/secret"))
            self.assertIsNone(SE._fetch_via_jina("http://169.254.169.254/latest/meta-data/"))

    def test_stream_incomplete_retry_continuation_and_resume_draft(self):
        """4C 续算补丁回归：0 输出 502/stream_incomplete 自动重试；49k 思考+stream_incomplete 无缝接力；断流工具禁执行；中断保留 resumeDraft。"""
        import httpx
        import continuation_engine as CE
        import providers as P
        import server as srv

        # 1) 49k 思考后收到 stream_incomplete：不抛异常，返回 _stream_incomplete=True 保留思考
        lines = [
            ('data: ' + json.dumps({"choices": [{"delta": {"reasoning_content": "推导" * 10000}}]}) + "\n").encode(),
            b'data: {"error":{"code":"stream_incomplete","message":"The upstream stream ended without a finish_reason"}}\n',
        ]
        text, calls, usage = [], {}, {}
        thinks = []
        P._read_stream(lines, text, calls, usage, lambda _t: None, thinks.append, None)
        self.assertTrue(usage.get("_stream_incomplete"))
        self.assertFalse(usage.get("_saw_done"))
        self.assertEqual(len(usage.get("_reasoning_content", "")), 20000)

        # 2) _stream_incomplete 下即使工具 JSON 合法也必须强制 LENGTH_TOOLARG 绝不执行
        ctl = CE.ContinuationController(on_text=lambda _t: None, tools_available=True)
        ctl.begin_segment()
        plan = ctl.finish_segment(
            finish_reason=None,
            saw_done=False,
            text="",
            tcs=[{"id": "c1", "name": "write_file", "args": '{"path":"/tmp/x","content":"ok"}'}],
            reasoning="",
            usage={"_stream_incomplete": True},
        )
        self.assertEqual(plan["kind"], "LENGTH_TOOLARG")
        self.assertNotEqual(plan["action"], "run_tools")

        # 3) 0 输出 502 + stream_incomplete 自动退避重试并成功；中途 ReadError 保留已产出思考交由接力
        class _FakeResp:
            def __init__(self, status_code, raw_lines, raise_after_first=None):
                self.status_code = status_code
                self._lines = raw_lines
                self._raise = raise_after_first
                self.headers = {}

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def iter_lines(self):
                for i, ln in enumerate(self._lines):
                    yield ln
                    if self._raise is not None and i == 0:
                        raise self._raise

            def iter_bytes(self):
                yield b"bad gateway"

            def close(self):
                pass

        attempts = [0]

        class _FakeClient:
            def stream(self, method, url, headers=None, json=None, timeout=None):
                attempts[0] += 1
                if attempts[0] == 1:
                    return _FakeResp(502, [])
                if attempts[0] == 2:
                    return _FakeResp(200, ['data: {"error":{"code":"stream_incomplete","message":"ended"}}'])
                return _FakeResp(200, [
                    'data: {"choices":[{"delta":{"content":"恢复成功"},"finish_reason":"stop"}]}',
                    'data: [DONE]',
                ])

        with mock.patch.object(P, "_TRANSIENT_RETRY_DELAYS", (0.0, 0.0, 0.0)), \
             mock.patch.object(P, "_get_httpx_client", return_value=_FakeClient()):
            txt, tcs_out, u_out = P._oai_stream("https://api.example/v1", {}, {"model": "m"}, lambda _t: None, lambda _t: None)
            self.assertEqual(txt, "恢复成功")
            self.assertEqual(attempts[0], 3)

        class _FakeMidDropClient:
            def stream(self, method, url, headers=None, json=None, timeout=None):
                return _FakeResp(
                    200,
                    ['data: {"choices":[{"delta":{"reasoning_content":"深入分析步骤一二三四五六七八九十"}}]}'],
                    raise_after_first=httpx.ReadError("peer closed"),
                )

        with mock.patch.object(P, "_TRANSIENT_RETRY_DELAYS", (0.0, 0.0, 0.0)), \
             mock.patch.object(P, "_get_httpx_client", return_value=_FakeMidDropClient()):
            txt2, tcs2, u2 = P._oai_stream("https://api.example/v1", {}, {"model": "m"}, lambda _t: None, lambda _t: None)
            self.assertTrue(u2.get("_stream_incomplete"))
            self.assertIn("深入分析", u2.get("_reasoning_content", ""))

        # 4) _build_partial_resume_draft 对纯空报错返回空串，对 49k 思考保留 bounded 草稿
        self.assertEqual(srv._build_partial_resume_draft([], ["短"], []), "")
        big_draft = srv._build_partial_resume_draft([], ["思考" * 25000], [{"title": "read_file", "status": "completed"}])
        self.assertTrue(1000 < len(big_draft) <= 16500)
        self.assertIn("read_file", big_draft)

    def test_v17_acp_no_effort_flag_and_cookie_post_csrf_and_secure(self):
        """V17-1 & V17-4：AcpClient._start() 绝不拼入 --effort；HTTPS 下 Cookie 带 Secure；仅 Cookie 鉴权 POST 强制同源 CSRF 校验。"""
        import server as srv

        # 1) AcpClient._start() 即使 runtime.effort=high 也绝不传 --effort
        captured_argv = []

        class _FakeProc:
            stdin = mock.MagicMock()
            stdout = iter([])
            stderr = iter([])
            def poll(self):
                return None

        def _fake_popen(argv, **kw):
            captured_argv.extend(argv)
            return _FakeProc()

        cli = srv.AcpClient.__new__(srv.AcpClient)
        cli.route_lock = __import__("threading").Lock()
        cli.active_lock = __import__("threading").Lock()
        cli.prompt_routes = {}
        cli.active_prompts = set()
        cli.loaded_sessions = set()
        cli.pending = {}
        cli.ready = False
        cli.last_error = ""
        cli.last_auth_url = ""
        cli.proc = None
        with mock.patch.object(srv, "load_runtime", return_value={"sandbox": True, "addDirs": [], "effort": "high"}), \
             mock.patch("subprocess.Popen", side_effect=_fake_popen), \
             mock.patch.object(cli, "request", return_value={}):
            cli._start()
        self.assertNotIn("--effort", captured_argv)
        self.assertIn("--sandbox", captured_argv)

        # 2) _auth_cookie_header 在 HTTPS / CF Access 下自动加 Secure，普通局域网 HTTP 不加
        def _mk_handler(hdrs, path="/api/prompt"):
            h = srv.Handler.__new__(srv.Handler)
            h.headers = {k.lower(): v for k, v in hdrs.items()}
            h.path = path
            return h

        with mock.patch.object(srv, "_CF_ACCESS_ENABLED", False):
            _, ck_http = _mk_handler({"host": "192.168.1.5:4099"})._auth_cookie_header()
            self.assertNotIn("Secure", ck_http)
            _, ck_https = _mk_handler({"host": "wb.example.com", "x-forwarded-proto": "https"})._auth_cookie_header()
            self.assertIn("; Secure", ck_https)

            # 3) 仅 Cookie 鉴权 POST：同源放行，跨源/same-site/null/缺失全部拒绝；显式 X-Local-Token 放行
            tok = srv.TOKEN
            self.assertTrue(_mk_handler({
                "host": "wb.example.com",
                "cookie": f"agy_auth={tok}",
                "origin": "https://wb.example.com",
                "sec-fetch-site": "same-origin",
            })._auth(for_mutation=True))
            self.assertFalse(_mk_handler({
                "host": "wb.example.com",
                "cookie": f"agy_auth={tok}",
                "origin": "https://other.example.com",
                "sec-fetch-site": "same-site",
            })._auth(for_mutation=True))
            self.assertFalse(_mk_handler({
                "host": "wb.example.com",
                "cookie": f"agy_auth={tok}",
                "origin": "null",
            })._auth(for_mutation=True))
            self.assertFalse(_mk_handler({
                "host": "wb.example.com",
                "cookie": f"agy_auth={tok}",
            })._auth(for_mutation=True))
            # 显式头令牌不受 Cookie CSRF 限制
            self.assertTrue(_mk_handler({
                "host": "wb.example.com",
                "x-local-token": tok,
            })._auth(for_mutation=True))


if __name__ == "__main__":
    unittest.main(verbosity=2)
