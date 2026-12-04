import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import providers as P


class TestSurplusControls(unittest.TestCase):
    def test_surplus_controls_applied_for_surplus_provider(self):
        pr = {
            "id": "surplus-deepseek",
            "kind": "openai",
            "base": "https://api.surplusintelligence.ai/v1",
            "key": "inf_dummy",
            "providersBlocked": ["dashscope-cn", "moonshot-cn", "dashscope-cn"],
            "maskSecrets": True,
        }
        body = P.build_payload(pr, "kimi-k3", [{"role": "user", "content": "hi"}], max_tokens=32)
        self.assertEqual(body.get("providers_blocked"), ["dashscope-cn", "moonshot-cn"])

        url, hdr = P.endpoint_and_headers(pr)
        self.assertEqual(url, "https://api.surplusintelligence.ai/v1/chat/completions")
        self.assertEqual(hdr.get("X-SI-Mask-Secrets"), "on")

    def test_non_surplus_provider_untouched(self):
        pr = {
            "id": "other",
            "kind": "openai",
            "base": "https://example.com/v1",
            "key": "sk-dummy",
            "providersBlocked": ["dashscope-cn"],
            "maskSecrets": True,
        }
        body = P.build_payload(pr, "gpt-4o", [{"role": "user", "content": "hi"}])
        self.assertNotIn("providers_blocked", body)
        _url, hdr = P.endpoint_and_headers(pr)
        self.assertNotIn("X-SI-Mask-Secrets", hdr)

    def test_header_dedup_and_list_cap(self):
        pr = {
            "base": "https://api.surplusintelligence.ai/min80/v1",
            "providersBlocked": ",".join(f"p{i}" for i in range(40)),
            "maskSecrets": True,
        }
        body = {}
        hdr = {"x-si-mask-secrets": "ON"}
        P._apply_surplus_controls(pr, body=body, hdr=hdr)
        self.assertEqual(len(body["providers_blocked"]), 32)
        self.assertEqual(hdr["X-SI-Mask-Secrets"], "on")
        self.assertEqual(sum(1 for k in hdr if k.lower() == "x-si-mask-secrets"), 1)

    def test_public_view_exposes_controls(self):
        pv = P.public_view([{
            "id": "surplus-deepseek",
            "name": "Surplus",
            "kind": "openai",
            "base": "https://api.surplusintelligence.ai/v1",
            "key": "inf_1234567890abcdef",
            "models": ["kimi-k3"],
            "providersBlocked": ["dashscope-cn", "moonshot-cn"],
            "maskSecrets": True,
        }])
        self.assertEqual(pv[0]["providersBlocked"], ["dashscope-cn", "moonshot-cn"])
        self.assertTrue(pv[0]["maskSecrets"])


if __name__ == "__main__":
    unittest.main()
