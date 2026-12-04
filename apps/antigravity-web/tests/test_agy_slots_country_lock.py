import os, json, tempfile, unittest
from unittest.mock import patch
import server as srv


class TestAgySlotsCountryLock(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.orig_file = srv.AGY_SLOTS_FILE
        self.orig_state = srv.STATE
        srv.STATE = self.tmp.name
        srv.AGY_SLOTS_FILE = os.path.join(self.tmp.name, "agy_slots.json")

    def tearDown(self):
        srv.AGY_SLOTS_FILE = self.orig_file
        srv.STATE = self.orig_state
        self.tmp.cleanup()

    def test_default_four_slots_two_us_two_jp(self):
        with patch.object(srv, "_gemini_root_dir", return_value=os.path.join(self.tmp.name, "gem")):
            with patch.object(srv, "_agy_proxy_reachable", return_value=True):
                data = srv.load_agy_slots()
                self.assertEqual(len(data["slots"]), 4)
                countries = [s["lockedCountry"] for s in data["slots"]]
                self.assertEqual(countries, ["US", "US", "JP", "JP"])
                iids = {srv._slot_installation_id(s["appDataDir"]) for s in data["slots"]}
                self.assertEqual(len(iids), 4)

    def test_jp_proxy_offline_fail_closed_no_us_fallback(self):
        with patch.object(srv, "_gemini_root_dir", return_value=os.path.join(self.tmp.name, "gem")):
            with patch.object(srv, "_agy_proxy_reachable", side_effect=lambda u: False if "10809" in u else True):
                data = srv.load_agy_slots()
                data["activeSlot"] = "slot-3"  # JP locked
                srv.save_agy_slots(data)
                env = srv._agy_subprocess_env()
                # Must keep JP proxy (fail-closed) rather than falling back to US direct IP!
                self.assertIn("10809", env.get("HTTPS_PROXY", ""))
                pub = srv.get_agy_slots_public()
                self.assertIsNotNone(pub["activeAlert"])
                self.assertEqual(pub["activeAlert"]["code"], "PROXY_OFFLINE_BLOCKED")

    def test_country_mismatch_hard_blocks_outbound_and_alerts(self):
        with patch.object(srv, "_gemini_root_dir", return_value=os.path.join(self.tmp.name, "gem")):
            with patch.object(srv, "_agy_proxy_reachable", return_value=True):
                data = srv.load_agy_slots()
                # Simulate corrupted config where US slot points to jp
                data["slots"][0]["region"] = "jp"
                srv.save_agy_slots(data)
                env = srv._agy_subprocess_env()
                self.assertEqual(env.get("HTTPS_PROXY"), "http://127.0.0.1:9")
                pub = srv.get_agy_slots_public()
                self.assertIsNotNone(pub["activeAlert"])
                self.assertEqual(pub["activeAlert"]["code"], "COUNTRY_MISMATCH")


if __name__ == "__main__":
    unittest.main()
