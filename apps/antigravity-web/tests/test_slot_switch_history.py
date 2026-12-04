"""Read-only/isolated regressions for account-switch history disappearance.

No live server import, ACP request, production state writes or provider calls.
"""
import ast
from datetime import datetime
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import unittest

SOURCE = Path(__file__).resolve().parents[1] / 'server.py'
FUNCTIONS = {'_parse_iso_ts', '_fmt_tool_call', '_file_stat_sig',
             '_agy_transcript_path', '_load_agy_transcript',
             'trans_messages_for_ui', '_trim_live_tail_for_ui'}


def namespace(source=SOURCE):
    root = Path(source).resolve().parent
    trees = [
        ast.parse((root / 'services' / 'transcript_repo.py').read_text(encoding='utf-8')),
        ast.parse((root / 'services' / 'interaction_service.py').read_text(encoding='utf-8')),
        ast.parse(source.read_text(encoding='utf-8')),
    ]
    ns = dict(os=os, re=re, json=json, datetime=datetime,
              _USER_REQ_RE=re.compile(r'<USER_REQUEST>\s*([\s\S]*?)\s*</USER_REQUEST>'),
              _strip_relay_sync_prefix=lambda text: text,
              _UI_TRANS_CACHE_LOCK=threading.RLock(), _UI_TRANS_CACHE={},
              _UI_TRANS_CACHE_MAX=64, _LIVE_LOCK=threading.RLock(), _LIVE_RUNS={})
    functions = []
    seen = set()
    for tree in trees:
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name in FUNCTIONS and node.name not in seen:
                seen.add(node.name)
                functions.append(node)
    exec(compile(ast.Module(body=functions, type_ignores=[]), str(source), 'exec'), ns)
    return ns


class SwitchHistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ns = namespace()
        self.ns['AGY_BRAIN_DIR'] = os.path.join(self.tmp.name, 'brain')
        self.ns['_trans_path'] = lambda sid: os.path.join(self.tmp.name, sid + '.json')
        self.doc = {'messages': [], 'acpSessionId': 'new-account-native'}
        self.ns['trans_load'] = lambda sid: self.doc
        self.old = {'role': 'assistant', 'text': '这是旧账号已经完成且应始终保留的一份重要回答。', 'ts': 1000}

    def prepare(self, native, web=None):
        self.doc['messages'] = list(web if web is not None else [self.old])
        self.ns['_agy_transcript_path'] = lambda sid: '/fake/trajectory' if sid == 'new-account-native' else ''
        self.ns['_file_stat_sig'] = lambda path: (1, 100)
        self.ns['_load_agy_transcript'] = lambda sid: list(native)
        self.ns['_UI_TRANS_CACHE'].clear()

    def merged(self):
        return self.ns['trans_messages_for_ui']('visible-window')

    def test_empty_native_tool_response_cannot_cover_old_answer(self):
        self.prepare([{'role': 'assistant', 'text': '', 'ts': 1100,
                       'tools': [{'id': 'call-1', 'title': 'read_file'}]}])
        self.assertIn(self.old, self.merged())

    def test_whitespace_native_response_cannot_cover_old_answer(self):
        self.prepare([{'role': 'assistant', 'text': ' \n\t', 'ts': 1100, 'think': 'working'}])
        self.assertIn(self.old, self.merged())

    def test_new_tool_only_turn_cannot_hide_multiple_prior_answers(self):
        older = [dict(self.old, text=self.old['text'] + str(i), ts=1000 + i * 100) for i in range(6)]
        self.prepare([{'role': 'assistant', 'text': '', 'ts': 2000, 'tools': [{'id': 'x'}]}], older)
        merged = self.merged()
        for old in older:
            self.assertIn(old, merged)

    def test_live_tail_trims_only_current_placeholder_not_prior_answers(self):
        self.prepare([{'role': 'user', 'text': '继续', 'ts': 2000},
                      {'role': 'assistant', 'text': '', 'ts': 2005, 'tools': [{'id': 'x'}]}])
        self.ns['_LIVE_RUNS']['visible-window'] = {'startedAt': 2000}
        merged = self.merged()
        self.assertIn(self.old, merged)
        self.assertFalse(any(m.get('tools') and m.get('ts') == 2005 for m in merged))

    def test_real_identical_native_reply_still_deduplicates(self):
        self.prepare([dict(self.old, ts=1002)])
        self.assertEqual([m for m in self.merged() if m['role'] == 'assistant'], [dict(self.old, ts=1002)])

    def test_empty_record_does_not_block_legitimate_match_after_it(self):
        self.prepare([{'role': 'assistant', 'text': '', 'ts': 1001, 'tools': [{'id': 'x'}]},
                      dict(self.old, ts=1002)])
        self.assertEqual(sum(m.get('text') == self.old['text'] for m in self.merged()), 1)

    def test_native_async_prefix_cleanup_still_works(self):
        reply = '接下来冻结改动，并通过逐项验收确保全部结果可以追溯，这是本轮完整结论。'
        self.prepare([{'role': 'assistant', 'text': reply, 'ts': 1002}],
                     [{'role': 'assistant', 'text': '上轮异步残片内容……\n\n' + reply, 'ts': 1003}])
        self.assertEqual([m['text'] for m in self.merged()], [reply])

    def test_relay_message_not_dropped_by_empty_official_response(self):
        relay = dict(self.old, relay=True, model='relay:model')
        self.prepare([{'role': 'assistant', 'text': '', 'ts': 1100, 'tools': [{'id': 'x'}]}], [relay])
        self.assertIn(relay, self.merged())

    def test_native_growth_invalidates_cache_without_losing_history(self):
        path = Path(self.ns['AGY_BRAIN_DIR']) / 'new-account-native/.system_generated/logs/transcript_full.jsonl'
        path.parent.mkdir(parents=True)
        self.doc['messages'] = [self.old]
        events = [{'type': 'USER_INPUT', 'content': '继续', 'created_at': '1970-01-01T00:30:00Z'},
                  {'type': 'PLANNER_RESPONSE', 'content': '', 'created_at': '1970-01-01T00:30:01Z',
                   'tool_calls': [{'id': 'x', 'name': 'read_file'}]}]
        path.write_text(''.join(json.dumps(e) + '\n' for e in events))
        self.assertIn(self.old, self.merged())
        self.assertIn(self.old, self.merged())
        with path.open('a') as f:
            f.write(json.dumps({'type': 'PLANNER_RESPONSE', 'content': '新任务已经完成。',
                                'created_at': '1970-01-01T00:30:02Z'}) + '\n')
        result = self.merged()
        self.assertIn(self.old, result)
        self.assertTrue(any(m['text'] == '新任务已经完成。' for m in result))

    def test_rewound_native_history_is_still_excluded(self):
        self.doc['acpRewoundNativeSids'] = ['new-account-native']
        self.prepare([{'role': 'assistant', 'text': '这是已经回滚的内容，不允许恢复。', 'ts': 1100}])
        self.assertEqual(self.merged(), [self.old])


if __name__ == '__main__':
    unittest.main()
