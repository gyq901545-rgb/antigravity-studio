import copy
import sys
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = Path(__file__).resolve().parent
for _p in (str(ROOT), str(TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import quota_dashboard as Q
from _frontend_helpers import load_edition_runtime_view


class TestPhase1BugB8QuotaSafeSpeedup(unittest.TestCase):
    def _make_dashboard(self, tmp_dir, rows, now_ref, query_fn=None):
        calls = []

        def ask(row):
            calls.append(row["id"])
            if query_fn:
                return query_fn(row)
            return {
                "ok": True,
                "quotas": [{"group": "Gemini Models", "window": "5h", "pct": 88}],
                "fetchedAt": now_ref[0],
            }

        m = Q.QuotaDashboard(tmp_dir, lambda: copy.deepcopy(rows), ask, clock=lambda: now_ref[0])
        return m, calls

    def test_active_slot_is_prioritized_first_while_strictly_sequential(self):
        import tempfile

        rows = [
            {"id": "slot-1", "name": "账号 1", "loggedIn": True, "active": False, "email": "a1@ex.invalid", "_slot": {"appDataDir": "s1"}},
            {"id": "slot-2", "name": "账号 2", "loggedIn": True, "active": False, "email": "a2@ex.invalid", "_slot": {"appDataDir": "s2"}},
            {"id": "slot-3", "name": "账号 3", "loggedIn": True, "active": True, "email": "a3@ex.invalid", "_slot": {"appDataDir": "s3"}},
        ]
        now = [10000]
        active_conc = [0]
        peak_conc = [0]

        def slow_query(row):
            active_conc[0] += 1
            peak_conc[0] = max(peak_conc[0], active_conc[0])
            active_conc[0] -= 1
            return {"ok": True, "quotas": [{"group": "Gemini Models", "window": "5h", "pct": 75}], "fetchedAt": now[0]}

        with tempfile.TemporaryDirectory() as td:
            m, calls = self._make_dashboard(td, rows, now, query_fn=slow_query)
            snap = m.refresh()
            if m.worker:
                m.worker.join(3)
            self.assertEqual(calls, ["slot-3", "slot-1", "slot-2"], "active slot must jump to front of serial queue")
            self.assertEqual(peak_conc[0], 1, "multi-account quota query must remain strictly sequential")
            self.assertGreaterEqual(snap["queryGen"], 1)

    def test_manual_cooldown_35s_while_auto_stays_180s(self):
        import tempfile

        rows = [
            {"id": "slot-1", "name": "账号 1", "loggedIn": True, "active": True, "email": "a1@ex.invalid", "_slot": {"appDataDir": "s1"}},
        ]
        now = [20000]
        with tempfile.TemporaryDirectory() as td:
            m, calls = self._make_dashboard(td, rows, now)
            m.refresh()
            if m.worker:
                m.worker.join(3)
            self.assertEqual(len(calls), 1)
            gen1 = m.snapshot()["queryGen"]

            # 10s later: both auto and manual must be debounced
            now[0] += 10
            snap_10 = m.refresh("slot-1", manual=True)
            if m.worker:
                m.worker.join(3)
            self.assertEqual(len(calls), 1)
            self.assertGreater(snap_10["slots"][0]["manualRetryAfter"], 0)
            self.assertEqual(snap_10["queryGen"], gen1)

            # 40s later: auto (180s) still blocked, manual (35s) succeeds
            now[0] += 30
            m.refresh("slot-1", manual=False)
            if m.worker:
                m.worker.join(3)
            self.assertEqual(len(calls), 1, "auto refresh must respect 180s cooldown")

            snap_40 = m.refresh("slot-1", manual=True)
            if m.worker:
                m.worker.join(3)
            self.assertEqual(len(calls), 2, "manual click after 35s debounce must refresh")
            self.assertGreater(snap_40["queryGen"], gen1)

    def test_frontend_quota_bounded_polling_and_compact_large_numbers(self):
        html = load_edition_runtime_view("index.html", root=ROOT)
        self.assertIn("function fmtCompactN", html)
        self.assertIn("abs >= 1e9", html)
        self.assertIn("精确值：", html)
        self.assertIn("startGen = qd.queryGen", html)
        self.assertIn("tries < 12", html)

        usage_js = (ROOT / "static/usage-ledger.js").read_text(encoding="utf-8")
        self.assertIn("abs >= 1e9", usage_js)
        self.assertIn("精确值：", usage_js)


if __name__ == "__main__":
    unittest.main()
