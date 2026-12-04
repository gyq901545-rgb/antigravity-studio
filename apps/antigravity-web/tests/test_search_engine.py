import io
import os
import sys
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import search_engine as se
import agent_tools as at


class SearchEngineUnitTests(unittest.TestCase):
    def setUp(self):
        se._STATE.reset()

    def test_url_normalization_and_tracking_strip(self):
        u1 = "https://www.GitHub.com/foo/bar/?utm_source=x&a=1&fbclid=999"
        u2 = "https://github.com/foo/bar?a=1"
        self.assertEqual(se.normalize_url(u1), se.normalize_url(u2))

    def test_bing_url_decode(self):
        raw = "https://github.com/trdl44/japan-vps-comparison"
        import base64
        b64 = "a1" + base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")
        ck = f"https://www.bing.com/ck/a?!&&p=123&u={b64}&ntb=1"
        self.assertEqual(se._extract_bing_url(ck), raw)

    def test_ddg_url_decode(self):
        href = "//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fdocs%3Fa%3D1&rut=abc"
        self.assertEqual(se._extract_ddg_url(href), "https://example.com/docs?a=1")

    def test_auto_failover_and_cooldown(self):
        """模拟 Exa SSL 失败时毫秒级自动切 Bing 并记 Exa 冷却。"""
        fake_bing = [{
            "title": "Japan VPS List",
            "url": "https://github.com/test/jp-vps",
            "snippet": "Cheap Tokyo VPS under $3/mo",
            "published": "2026-11-01",
            "engine": "bing",
        }]
        with mock.patch.dict(se._GENERAL_ENGINES, {
            "exa": mock.Mock(side_effect=se.EngineError("SSL Hostname mismatch", "tls_or_net")),
            "bing": mock.Mock(return_value=fake_bing),
        }):
            out = se.web_search("japan vps cheap", count=5)
            self.assertIn("搜索来源: bing", out)
            self.assertIn("已自动绕过: exa:tls_or_net", out)
            self.assertIn("https://github.com/test/jp-vps", out)
            self.assertTrue(se._STATE.is_cooling("exa"))

    def test_multi_mode_dedupe_and_cross_source_boost(self):
        """multi 模式并发融合去重，双引擎同时命中的结果应排第 1 并标注 [exa+bing]。"""
        exa_res = [
            {"title": "Only Exa", "url": "https://a.example.com/1", "snippet": "exa1", "published": "", "engine": "exa"},
            {"title": "Shared Repo", "url": "https://github.com/foo/bar?utm_source=exa", "snippet": "short", "published": "", "engine": "exa"},
        ]
        bing_res = [
            {"title": "Only Bing", "url": "https://b.example.com/2", "snippet": "bing1", "published": "", "engine": "bing"},
            {"title": "Shared Repo", "url": "https://www.github.com/foo/bar/", "snippet": "longer detailed snippet from bing", "published": "2026-11-20", "engine": "bing"},
        ]
        any_res = [
            {"title": "Only Any", "url": "https://c.example.com/3", "snippet": "any1", "published": "", "engine": "anysearch"},
        ]
        with mock.patch.dict(se._GENERAL_ENGINES, {
            "exa": mock.Mock(return_value=exa_res),
            "bing": mock.Mock(return_value=bing_res),
            "anysearch": mock.Mock(return_value=any_res),
        }):
            out = se.web_search("multi test query", count=5, mode="multi")
            self.assertIn("多引擎融合:", out)
            self.assertIn("去重结果: 4 条", out)
            # Shared Repo 同时命中 exa 和 bing，必须排在第 1 位
            first_item_line = [ln for ln in out.splitlines() if ln.startswith("1. ")][0]
            self.assertIn("Shared Repo", first_item_line)
            self.assertIn("longer detailed snippet from bing", out)

    def test_github_platform_auto_and_fallback(self):
        """site:github.com 自动直连 GitHub API；若 GitHub API 403 限流则无缝回落通用引擎。"""
        gh_items = [{
            "title": "trdl44/japan-vps-comparison",
            "url": "https://github.com/trdl44/japan-vps-comparison",
            "snippet": "⭐520 · Markdown | Cheap JP VPS",
            "published": "2026-11-15",
            "engine": "github",
        }]
        with mock.patch.dict(se._PLATFORM_ENGINES, {"github": (mock.Mock(return_value=gh_items), "site:github.com")}):
            out = se.web_search("site:github.com japan vps")
            self.assertIn("搜索来源: github API", out)
            self.assertIn("⭐520", out)

        se._STATE.reset()
        fb_items = [{
            "title": "Fallback Repo",
            "url": "https://github.com/fb/repo",
            "snippet": "from bing",
            "published": "",
            "engine": "bing",
        }]
        with mock.patch.dict(se._PLATFORM_ENGINES, {
            "github": (mock.Mock(side_effect=se.EngineError("403 rate limit", "rate_limit")), "site:github.com"),
        }), mock.patch.dict(se._GENERAL_ENGINES, {
            "exa": mock.Mock(side_effect=se.EngineError("down", "transient")),
            "bing": mock.Mock(return_value=fb_items),
        }):
            out2 = se.web_search("japan vps", platform="github")
            self.assertIn("搜索来源: bing", out2)
            self.assertIn("github:rate_limit", out2)
            self.assertIn("https://github.com/fb/repo", out2)

    def test_private_url_blocks_jina_leak(self):
        self.assertTrue(se._is_private_or_sensitive_url("http://127.0.0.1:8787/api/bootstrap"))
        self.assertTrue(se._is_private_or_sensitive_url("http://localhost:3000/"))
        self.assertTrue(se._is_private_or_sensitive_url("http://192.168.1.5/admin"))
        self.assertTrue(se._is_private_or_sensitive_url("https://example.com/view?token=secret123"))
        self.assertFalse(se._is_private_or_sensitive_url("https://github.com/openai/openai-python"))
        err = se.fetch_url("http://127.0.0.1:8787/", render="jina")
        self.assertIn("禁止经由外部 Jina Reader", err)

    def test_fetch_url_gbk_and_gzip_decode(self):
        import gzip
        html_str = (
            '<html><head><meta charset="gbk"><title>日本低价VPS测评</title></head>'
            '<body><article><h1>日本低价VPS测评</h1>'
            '<p>这是一段用于测试 GBK 编码与 gzip 压缩解压的完整中文正文内容，'
            '确保抓取工具不会出现乱码，并且能够通过本地 trafilatura 准确提取标题与段落。'
            '额外补充足够多的字数以便超过最短提取阈值，验证直连模式直接命中不走浏览器兜底。</p>'
            '</article></body></html>'
        )
        raw_gbk = html_str.encode("gb18030")
        gz_bytes = gzip.compress(raw_gbk)

        class _FakeResp:
            status = 200
            headers = {"Content-Encoding": "gzip", "Content-Type": "text/html; charset=gb2312"}

            def read(self, n=-1):
                return gz_bytes

            def geturl(self):
                return "https://example.com/gbk.html"

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        with mock.patch("urllib.request.urlopen", return_value=_FakeResp()):
            out = se.fetch_url("https://example.com/gbk.html")
            self.assertIn("日本低价VPS测评", out)
            self.assertIn("不会出现乱码", out)
            self.assertIn("方式: direct+", out)

    def test_fetch_url_js_shell_fallback_to_chromium_and_jina(self):
        js_shell = '<html><head><title>SPA</title></head><body><div id="root"></div><noscript>Enable JavaScript</noscript></body></html>'
        rendered = (
            '<html><head><title>Rendered Docs</title></head>'
            '<body><main><h1>Rendered Docs</h1><p>' + ("Useful rendered content. " * 20) + '</p></main></body></html>'
        )
        # 直连返回 JS 空壳 → 优先走超轻量 Lightpanda，不启动 Chromium
        with mock.patch.object(se, "_http_request", return_value=(200, "https://spa.example.com", "text/html", js_shell.encode())), \
             mock.patch.object(se, "_lightpanda_fetch", return_value="# Lightpanda Rendered\n\n" + ("Fast low-mem content. " * 15)), \
             mock.patch.object(se, "_chromium_dump_dom") as m_chrome:
            out_lp = se.fetch_url("https://spa.example.com")
            self.assertIn("lightpanda", out_lp)
            self.assertIn("Fast low-mem content.", out_lp)
            m_chrome.assert_not_called()

        # Lightpanda 失败 → 回退本机 Chromium
        with mock.patch.object(se, "_http_request", return_value=(200, "https://spa.example.com", "text/html", js_shell.encode())), \
             mock.patch.object(se, "_lightpanda_fetch", return_value=None), \
             mock.patch.object(se, "_chromium_dump_dom", return_value=rendered):
            out = se.fetch_url("https://spa.example.com")
            self.assertIn("chromium+", out)
            self.assertIn("Useful rendered content.", out)

        # 直连 403 且 Lightpanda + Chromium 均失败 → 降级 Jina
        with mock.patch.object(se, "_http_request", side_effect=urllib.error.HTTPError("https://cf.example.com", 403, "Forbidden", {}, None)), \
             mock.patch.object(se, "_lightpanda_fetch", return_value=None), \
             mock.patch.object(se, "_chromium_dump_dom", return_value=None), \
             mock.patch.object(se, "_fetch_via_jina", return_value="# Clean Jina Markdown\n\n" + ("article body " * 20)):
            out2 = se.fetch_url("https://cf.example.com")
            self.assertIn("jina", out2)
            self.assertIn("Clean Jina Markdown", out2)

    def test_crawl_site_llms_txt_and_sitemap_fallback(self):
        # 1. 优先命中 /llms-full.txt 或 /llms.txt
        with mock.patch.object(se, "_probe_llms_txt", return_value=("# Docs Index\n\nFull docs via llms.txt", "https://docs.example.com/llms.txt")):
            out = se.crawl_site("https://docs.example.com/")
            self.assertIn("方式: llms.txt 直读", out)
            self.assertIn("Full docs via llms.txt", out)

        # 2. 无 llms.txt 时走 sitemap 并发提取多页并合并
        page1 = "<html><head><title>Intro</title></head><body><main><h1>Intro</h1><p>" + ("Doc intro text. " * 20) + "</p></main></body></html>"
        page2 = "<html><head><title>Guide</title></head><body><main><h1>Guide</h1><p>" + ("Doc guide text. " * 20) + "</p></main></body></html>"

        def _fake_http(url, **kw):
            if url.endswith("sitemap.xml"):
                xml = "<urlset><url><loc>https://docs.example.com/guide</loc></url><url><loc>https://other.com/x</loc></url></urlset>"
                return 200, url, "application/xml", xml.encode()
            if url.endswith("/guide"):
                return 200, url, "text/html", page2.encode()
            return 200, url, "text/html", page1.encode()

        with mock.patch.object(se, "_probe_llms_txt", return_value=(None, "")), \
             mock.patch.object(se, "_http_request", side_effect=_fake_http):
            out2 = se.crawl_site("https://docs.example.com/", max_pages=4)
            self.assertIn("发现方式: sitemap", out2)
            self.assertIn("成功页数: 2/2", out2)
            self.assertIn("Doc intro text.", out2)
            self.assertIn("Doc guide text.", out2)

    def test_agent_tools_integration_schema(self):
        names = {t["function"]["name"]: t["function"]["parameters"]["properties"] for t in at.TOOLS}
        self.assertIn("mode", names["web_search"])
        self.assertIn("platform", names["web_search"])
        self.assertIn("time_range", names["web_search"])
        self.assertIn("render", names["fetch_url"])
        self.assertIn("crawl_site", names)
        self.assertIn("crawl_site", at.HANDLERS)
        self.assertIn("crawl_site", at.PROFILE_TOOLS["code"])
        with mock.patch.object(se, "web_search", return_value="[mocked ok]") as m:
            res = at.t_search({"query": "test", "count": 4, "mode": "multi", "platform": "github"})
            self.assertEqual(res, "[mocked ok]")
            m.assert_called_once()

    def test_fetch_url_curl_cffi_fallback(self):
        """直连 urllib 遇 TLS/403 失败时自动切换 curl_cffi (HTTP/2+现代TLS) 获取正文。"""
        html_page = (
            "<html><head><title>HTTP2 Strict Site</title></head>"
            "<body><article><h1>HTTP2 Strict Site</h1><p>"
            + ("Modern HTTP/2 content fetched cleanly via curl_cffi. " * 12)
            + "</p></article></body></html>"
        ).encode("utf-8")
        with mock.patch.object(se, "_http_request", side_effect=urllib.error.HTTPError("https://h2.example.com", 403, "Forbidden", {}, None)), \
             mock.patch.object(se, "_curl_cffi_request", return_value=(200, "https://h2.example.com", "text/html; charset=utf-8", html_page)), \
             mock.patch.object(se, "_lightpanda_fetch") as m_lp:
            out = se.fetch_url("https://h2.example.com")
            self.assertIn("方式: curl_cffi+", out)
            self.assertIn("Modern HTTP/2 content", out)
            m_lp.assert_not_called()

    def test_fetch_url_remote_pdf_and_office_doc(self):
        """远端 PDF / DOCX URL 直接由 PyMuPDF / MarkItDown 提取 Markdown，不经过浏览器兜底。"""
        if se._pymupdf is not None:
            doc = se._pymupdf.open()
            pg = doc.new_page()
            pg.insert_text((72, 72), "Antigravity Remote PDF Integration Verification 2026")
            pdf_bytes = doc.tobytes()
            doc.close()
            with mock.patch.object(se, "_http_request", return_value=(200, "https://papers.example.com/demo.pdf", "application/pdf", pdf_bytes)), \
                 mock.patch.object(se, "_lightpanda_fetch") as m_lp:
                out = se.fetch_url("https://papers.example.com/demo.pdf")
                self.assertIn("pdf:pymupdf", out)
                self.assertIn("Antigravity Remote PDF Integration Verification 2026", out)
                m_lp.assert_not_called()

        # DOCX via markitdown fallback
        fake_docx = b"PK\x03\x04fake-docx-zip-bytes"
        with mock.patch.object(se, "_http_request", return_value=(
                200,
                "https://docs.example.com/spec.docx",
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                fake_docx,
             )), \
             mock.patch.object(se, "_extract_document_markdown", return_value=("# Spec Title\n\nDetailed docx content.", "doc(docx):markitdown")):
            out_doc = se.fetch_url("https://docs.example.com/spec.docx")
            self.assertIn("doc(docx):markitdown", out_doc)
            self.assertIn("Detailed docx content.", out_doc)

    def test_fetch_url_honest_captcha_stop(self):
        """遇到明确 CAPTCHA / Turnstile 挑战页时应如实停止，严禁调用浏览器或 Jina 尝试绕过。"""
        challenge_html = (
            '<html><head><title>Just a moment...</title></head>'
            '<body><div class="cf-turnstile"></div>'
            '<script src="https://challenges.cloudflare.com/turnstile/v0/api.js"></script>'
            '<p>Verify you are human</p></body></html>'
        ).encode("utf-8")
        with mock.patch.object(se, "_http_request", return_value=(200, "https://gated.example.com", "text/html", challenge_html)), \
             mock.patch.object(se, "_curl_cffi_request") as m_cc, \
             mock.patch.object(se, "_lightpanda_fetch") as m_lp, \
             mock.patch.object(se, "_chromium_dump_dom") as m_ch, \
             mock.patch.object(se, "_fetch_via_jina") as m_jn:
            out = se.fetch_url("https://gated.example.com")
            self.assertIn("访问受阻", out)
            self.assertIn("不绕过人机验证", out)
            m_cc.assert_not_called()
            m_lp.assert_not_called()
            m_ch.assert_not_called()
            m_jn.assert_not_called()

    def test_arxiv_platform_search_and_health(self):
        atom_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<feed xmlns="http://www.w3.org/2005/Atom">'
            '<entry>'
            '<id>http://arxiv.org/abs/2611.01234v1</id>'
            '<published>2026-11-20T00:00:00Z</published>'
            '<title>Unified Agent Tooling</title>'
            '<summary>A paper about bridging search, PDF parsing, and micro-gates.</summary>'
            '<author><name>Alice Zhang</name></author>'
            '</entry>'
            '</feed>'
        ).encode("utf-8")
        with mock.patch.object(se, "_http_request", return_value=(200, "https://export.arxiv.org/api/query", "application/atom+xml", atom_xml)):
            out = se.web_search("unified agent", platform="arxiv", count=3)
            self.assertIn("搜索来源: arxiv API", out)
            self.assertIn("Unified Agent Tooling", out)
            self.assertIn("Alice Zhang", out)

        health = se.get_search_health()
        self.assertIn("arxiv", health["platforms"])
        self.assertIn("curl_cffi", health["extractors"])
        self.assertIn("pymupdf", health["extractors"])
        self.assertIn("markitdown", health["extractors"])

    def test_ag_toolkit_and_relay_plugin_parity(self):
        """验证官方 ag-toolkit MCP 与 relay-agents Worker 均已打通共享能力。"""
        import importlib.util
        tk_path = "/root/.gemini/config/plugins/ag-toolkit/server.py"
        spec = importlib.util.spec_from_file_location("ag_toolkit_srv", tk_path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        init_resp = mod.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertEqual(init_resp["result"]["serverInfo"]["name"], "ag-toolkit")
        list_resp = mod.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        tool_names = {t["name"] for t in list_resp["result"]["tools"]}
        for required in ("web_search", "fetch_url", "crawl_site", "session_history", "device_info", "notify_user", "micro_gate_check", "toolkit_health"):
            self.assertIn(required, tool_names)

        # device_info blocks sensitive sms kind
        sms_resp = mod.handle_tool("device_info", {"kind": "sms"})
        self.assertIn("仅允许只读设备信息", sms_resp)

        # micro_gate_check works on search_engine.py
        mg_raw = mod.handle_tool("micro_gate_check", {
            "path": os.path.abspath(se.__file__),
            "compare_git_head": False,
        })
        self.assertIn('"ok": true', mg_raw)

        # relay-agents worker includes web_search & fetch_url
        ra_path = "/root/.gemini/config/plugins/relay-agents/server.py"
        spec2 = importlib.util.spec_from_file_location("relay_agents_srv", ra_path)
        mod2 = importlib.util.module_from_spec(spec2)
        spec2.loader.exec_module(mod2)
        worker_tools = {t["function"]["name"] for t in mod2.WORKER_TOOLS_OAI}
        self.assertIn("web_search", worker_tools)
        self.assertIn("fetch_url", worker_tools)


if __name__ == "__main__":
    unittest.main()
