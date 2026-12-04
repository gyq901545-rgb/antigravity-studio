"""Offline regressions for quality-preserving quota optimizations. No upstream calls."""
import ast
from datetime import datetime, timezone
import json
from pathlib import Path
import os
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from usage_ledger import OfficialUsageLedger
import agent_tools as AT


class TestOfficialUsageLedger(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)
        self.now = time.time()
        self.ledger = OfficialUsageLedger(self.root / 'state', self.root / 'gemini', scan_interval=0)

    def tearDown(self):
        self.td.cleanup()

    def item(self, step=1, **kw):
        return dict(type='PLANNER_RESPONSE', step_index=step,
                    created_at=datetime.fromtimestamp(self.now - 30 + step, timezone.utc).isoformat(),
                    model='same-high', input_tokens=100, cache_read_tokens=900,
                    output_tokens=50, content='PRIVATE_BODY_DO_NOT_PERSIST',
                    **kw)

    def log(self, cid, records, slot=1, raw=None):
        app = 'antigravity-cli' if slot == 1 else 'antigravity-cli-slot' + str(slot)
        p = self.root / 'gemini' / app / 'brain' / cid / '.system_generated/logs/transcript.jsonl'
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(raw if raw is not None else '\n'.join(json.dumps(x) for x in records) + '\n')
        return p

    def test_repeat_scan_and_rewrite_do_not_double_bill(self):
        row = self.item()
        p = self.log('a', [row, row])
        first = self.ledger.report(now=self.now)
        self.assertEqual(first['total']['rounds'], 1)
        p.write_text(p.read_text() + json.dumps(self.item(2)) + '\n')
        self.assertEqual(self.ledger.report(now=self.now)['total']['rounds'], 2)
        self.assertEqual(self.ledger.report(now=self.now)['total']['rounds'], 2)

    def test_unknown_is_not_reported_as_zero(self):
        row = self.item(); row.pop('cache_read_tokens'); row.pop('output_tokens')
        self.log('a', [row])
        data = self.ledger.report(now=self.now)['total']
        self.assertIsNone(data['cache_read']); self.assertIsNone(data['output'])
        self.assertEqual(data['cache_read_unknown_rounds'], 1)
        self.assertIsNone(data['cache_rate'])

    def test_broken_line_and_partial_append_do_not_hide_following_records(self):
        p = self.log('a', [], raw=json.dumps(self.item()) + '\nBROKEN\n' + json.dumps(self.item(2)) + '\n{"type":')
        self.assertEqual(self.ledger.report(now=self.now)['total']['rounds'], 2)
        p.write_text(p.read_text() + '"GENERIC"}\n' + json.dumps(self.item(3)) + '\n')
        self.assertEqual(self.ledger.report(now=self.now)['total']['rounds'], 3)

    def test_output_includes_thinking_not_added_twice(self):
        row = self.item(); row['thought_tokens'] = 40
        self.log('a', [row])
        total = self.ledger.report(now=self.now)['total']
        self.assertEqual(total['output'], 50); self.assertEqual(total['cache_rate'], 90)

    def test_session_tree_transitive_cycle_and_slot_isolation(self):
        def edge(cid):
            return {'type': 'GENERIC', 'content': 'Created the following subagent: ' + json.dumps({'conversationId': cid})}
        self.log('parent', [self.item(), edge('child')])
        self.log('child', [self.item(), edge('grand')])
        self.log('grand', [self.item(), edge('parent')])
        self.log('child', [self.item()], slot=3)
        d = self.ledger.report(now=self.now, root_cids=['parent'])
        self.assertEqual(d['total']['rounds'], 3)
        self.assertEqual(set(d['by_slot']), {'slot-1'})

    def test_large_miss_observation_does_not_claim_cause(self):
        row = self.item(2); row['input_tokens'] = 200000; row['cache_read_tokens'] = 0
        self.log('a', [self.item(), row])
        d = self.ledger.report(now=self.now)
        self.assertEqual(d['total']['large_zero_cache_rounds'], 1)
        self.assertTrue(d['alerts'][0]['same_model_as_previous'])
        self.assertEqual(d['alerts'][0]['previous_cache_read'], 900)
        self.assertIn('unknown', d['alerts'][0]['cause'])

    def test_no_body_or_tool_arguments_are_persisted(self):
        row = self.item(); row['tool_calls'] = [{'name': 'bash', 'args': {'command': 'ANOTHER_SECRET'}}]
        self.log('a', [row])
        self.ledger.report(now=self.now)
        raw = self.ledger.db_path.read_bytes()
        self.assertNotIn(b'PRIVATE_BODY_DO_NOT_PERSIST', raw)
        self.assertNotIn(b'ANOTHER_SECRET', raw)
        self.assertEqual(self.ledger.db_path.stat().st_mode & 0o777, 0o600)

    def test_quota_snapshot_whitelist_and_idempotency(self):
        q = {'ok': True, 'fetchedAt': int(self.now), 'rawError': 'PRIVATE_QUOTA_ERROR',
             'quotas': [{'group': 'Gemini', 'label': 'five', 'pct': 20, 'resetAt': 'future', 'secret': 'RAW_SECRET'}]}
        self.ledger.record_quota('slot-3', q); self.ledger.record_quota('slot-3', q)
        d = self.ledger.report(now=self.now)
        self.assertEqual(len(d['quota_snapshots']), 1)
        self.assertNotIn('RAW_SECRET', json.dumps(d))
        self.assertNotIn(b'PRIVATE_QUOTA_ERROR', self.ledger.db_path.read_bytes())

    def test_scan_signature_caching(self):
        self.log('a', [self.item()]); self.ledger.refresh(force=True, now=self.now)
        self.assertEqual(self.ledger.refresh(force=True, now=self.now)['changed_files'], 0)

    def test_empty_and_window_filter(self):
        d = self.ledger.report(now=self.now)
        self.assertEqual(d['total']['rounds'], 0)
        row = self.item(); row['created_at'] = datetime.fromtimestamp(self.now - 7200, timezone.utc).isoformat()
        self.log('a', [row])
        self.assertEqual(self.ledger.report(hours=1, now=self.now)['total']['rounds'], 0)
        self.assertEqual(self.ledger.report(hours=6, now=self.now)['total']['rounds'], 1)

    def test_prompt_stable_and_does_not_change_model_or_effort(self):
        p1 = AT.system_prompt(profile='code', include_memory=False)
        p2 = AT.system_prompt(profile='code', include_memory=False)
        self.assertEqual(p1, p2)
        self.assertIn('不擅自降低用户所选模型、思考档位', p1)
        self.assertNotIn('【保质节额】', AT.system_prompt(profile='chat', include_memory=False))

    def test_legacy_quota_generation_helper_is_removed(self):
        srv_src = ast.parse((ROOT / 'server.py').read_text())
        adm_src = ast.parse((ROOT / 'routes' / 'admin_quota.py').read_text())
        for tree in (srv_src, adm_src):
            names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
            functions = {n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
            self.assertNotIn('fetch_agy_quota', functions)
            self.assertNotIn('_QUOTA_CACHE', names)
            self.assertNotIn('_QUOTA_LOCK', names)
        get = next(n for n in adm_src.body if isinstance(n, ast.FunctionDef) and n.name == 'handle_get')
        route = next(n for n in ast.walk(get) if isinstance(n, ast.If)
                     and isinstance(n.test, ast.Compare)
                     and any(isinstance(c, ast.Constant) and c.value == '/api/quota'
                             for c in n.test.comparators))
        route_names = {n.id for n in ast.walk(route) if isinstance(n, ast.Name)}
        route_attrs = {n.attr for n in ast.walk(route) if isinstance(n, ast.Attribute)}
        self.assertIn('QUOTA_DASHBOARD', route_names | route_attrs)
        self.assertNotIn('fetch_agy_quota', route_names | route_attrs)
        self.assertNotIn('subprocess', route_names | route_attrs)


    def test_malformed_fields_are_unknown_without_hiding_good_rows(self):
        row = self.item(); row['tool_calls'] = 3; row['input_tokens'] = 'not-a-number'
        self.log('a', [row, self.item(2)])
        d = self.ledger.report(now=self.now)
        self.assertEqual(d['total']['rounds'], 2)
        self.assertEqual(d['total']['input_uncached_unknown_rounds'], 1)

    def test_official_api_auth_and_session_aliases(self):
        from urllib.parse import urlparse, parse_qs
        from routes import UNHANDLED, admin_quota
        import re
        src = ast.parse((ROOT / 'server.py').read_text())
        cls = next(x for x in src.body if isinstance(x, ast.ClassDef) and x.name == 'Handler')
        fn = next(x for x in cls.body if isinstance(x, ast.FunctionDef) and x.name == 'do_GET')
        noop_mod = SimpleNamespace(handle_get_public=lambda *a, **k: UNHANDLED,
                                   handle_get_authed=lambda *a, **k: UNHANDLED,
                                   handle_get=lambda *a, **k: UNHANDLED)
        ctx = SimpleNamespace(STATE=str(self.root / 'state'),
                              trans_load_meta=lambda sid: {'acpSessionId': 'current', 'acpSessionHistory': ['older']})
        ns = dict(urlparse=urlparse, parse_qs=parse_qs, re=re, _UNHANDLED=UNHANDLED, _ROUTE_CTX=ctx,
                  _pages_static=noop_mod, _chat_stream=noop_mod, _workbench=noop_mod, _admin_quota=admin_quota)
        exec(compile(ast.Module(body=[fn], type_ignores=[]), '<real GET handler>', 'exec'), ns)
        h = SimpleNamespace(path='/api/usage/official?session=web-id&hours=6',
                            _prefix=lambda: '', _auth=lambda: False, _json=lambda code, d: (code, d))
        self.assertEqual(ns['do_GET'](h)[0], 401)
        h._auth = lambda: True
        called = []
        fake = SimpleNamespace(report=lambda **kw: called.append(kw) or {'total': {}})
        with patch('usage_ledger.get_ledger', return_value=fake):
            self.assertEqual(ns['do_GET'](h)[0], 200)
        self.assertEqual(called[0]['root_cids'], ['web-id', 'current', 'older'])
        h.path = '/api/usage/official?hours=invalid'
        self.assertEqual(ns['do_GET'](h)[0], 400)
        h.path = '/api/usage/official?session=../private'
        self.assertEqual(ns['do_GET'](h)[0], 400)


if __name__ == '__main__':
    unittest.main()
