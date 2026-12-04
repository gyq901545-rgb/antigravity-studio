"""Offline regressions for neutral review inputs and quality-preserving exam policy."""
import copy
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import agent_tools as AT

SKILL = Path(os.environ.get('AGY_REVIEW_SKILL_PATH', '/root/.gemini/config/skills/quality-preserving-review'))
SCRIPT = SKILL / 'scripts/blind_packet.py'
if SCRIPT.exists():
    spec = importlib.util.spec_from_file_location('blind_packet_tested', SCRIPT)
    BP = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(BP)


@unittest.skipUnless(SCRIPT.exists(), 'optional local review skill not installed')
class ReviewPacketTests(unittest.TestCase):
    def setUp(self):
        self.p = {'task_id': 'q02', 'question': '完整原题和选项',
                  'sources': [{'id': 'raw', 'kind': 'question_image',
                               'path': '/tmp/original-q02.png', 'locator': 'page 1 q2'}],
                  'common_conditions': [], 'restrictions': ['不得降档'],
                  'review_scope': '本题既定独立核验', 'visual_risks': ['near_far']}

    def result(self, answer='A'):
        return {'task_id': 'q02', 'packet_hash': BP.packet_hash(self.p), 'answer': answer,
                'basis': ['关键依据与适用条件'], 'source_refs': ['raw'],
                'checks': ['代入及量纲一致'], 'uncertainties': [],
                'visual_check': {'method': 'mapping', 'observations': ['P/Q各自位置核对'],
                                 'evidence_refs': ['raw']},
                'details_ref': 'inline:完整推导'}

    def test_neutral_input_has_no_initial_result_or_parent_context(self):
        out = BP.prepare(self.p)
        self.assertIn('只读', out['task'])
        self.assertIn('不读取父会话', out['task'])
        self.assertNotIn('initial_answer', out['task'])
        self.assertEqual(out['packet_hash'], BP.packet_hash(self.p))
        self.assertNotIn('model', out)
        self.assertNotIn('effort', out)

    def test_top_level_initial_solution_or_thread_is_rejected(self):
        for key in ('initial_answer', 'draft', 'history', 'plan', 'thread_id', 'model', 'effort'):
            with self.subTest(key=key), self.assertRaises(ValueError):
                BP.prepare({**self.p, key: 'DO_NOT_LEAK_B'})

    def test_nested_initial_result_is_not_silently_retained(self):
        p = copy.deepcopy(self.p); p['sources'][0]['answer'] = 'DO_NOT_LEAK_B'
        with self.assertRaises(ValueError): BP.prepare(p)

    def test_solution_script_is_not_an_allowed_source_kind(self):
        p = copy.deepcopy(self.p); p['sources'][0]['kind'] = 'solution_script'
        with self.assertRaises(ValueError): BP.prepare(p)

    def test_missing_question_and_relative_source_are_rejected(self):
        for change in ('question', 'path'):
            p = copy.deepcopy(self.p)
            if change == 'question': p['question'] = ''
            else: p['sources'][0]['path'] = 'relative.png'
            with self.assertRaises(ValueError): BP.prepare(p)

    def test_duplicate_source_and_invalid_hash_are_rejected(self):
        p = copy.deepcopy(self.p); p['sources'].append(dict(p['sources'][0]))
        with self.assertRaises(ValueError): BP.prepare(p)
        p = copy.deepcopy(self.p); p['sources'][0]['sha256'] = 'not-a-sha'
        with self.assertRaises(ValueError): BP.prepare(p)

    def test_unknown_visual_risk_is_rejected(self):
        with self.assertRaises(ValueError): BP.prepare({**self.p, 'visual_risks': ['confident_enough']})

    def test_prepare_preserves_long_question_and_tail_restriction(self):
        p = copy.deepcopy(self.p)
        p['question'] = '原题条件' * 25000 + '末尾限定：仅在得到明确确认后'
        p['restrictions'].append('完整保留用户限制，不压缩历史')
        out = BP.prepare(p)['task']
        self.assertIn(p['question'], out)
        self.assertIn(p['restrictions'][-1], out)

    def test_hash_stable_for_key_order_but_changes_for_conditions(self):
        rev = dict(reversed(list(self.p.items())))
        self.assertEqual(BP.packet_hash(self.p), BP.packet_hash(rev))
        p = copy.deepcopy(self.p); p['restrictions'].append('新增条件')
        self.assertNotEqual(BP.packet_hash(self.p), BP.packet_hash(p))

    def test_matching_answers_never_auto_approve(self):
        d = BP.compare(self.p, self.result(), self.result())
        self.assertEqual(d['state'], 'agreement_needs_lead_check')
        self.assertFalse(d['auto_approved'])

    def test_conflict_is_targeted_not_automatic_full_redo(self):
        d = BP.compare(self.p, self.result('A'), self.result('B'))
        self.assertEqual(d['state'], 'conflict_requires_targeted_review')
        self.assertFalse(d['auto_approved'])

    def test_agreement_without_actual_visual_evidence_is_incomplete(self):
        for kind in ('missing', 'confidence_only', 'empty_observation'):
            r = self.result()
            if kind == 'missing': r.pop('visual_check')
            elif kind == 'confidence_only': r['visual_check']['method'] = 'confident'
            else: r['visual_check']['observations'] = []
            with self.subTest(kind=kind):
                self.assertEqual(BP.compare(self.p, self.result(), r)['state'], 'incomplete_do_not_accept')

    def test_uncertainty_and_missing_proof_prevent_acceptance(self):
        for field, value in [('uncertainties', ['方向尚未确认']), ('basis', []), ('checks', []), ('details_ref', '')]:
            r = self.result(); r[field] = value
            with self.subTest(field=field):
                self.assertEqual(BP.compare(self.p, self.result(), r)['state'], 'incomplete_do_not_accept')

    def test_stale_packet_and_unknown_source_prevent_acceptance(self):
        for field, value in [('packet_hash', 'stale'), ('task_id', 'another'), ('source_refs', ['solution-not-raw'])]:
            r = self.result(); r[field] = value
            with self.subTest(field=field):
                self.assertEqual(BP.compare(self.p, self.result(), r)['state'], 'incomplete_do_not_accept')

    def test_no_visual_risk_does_not_force_extra_crop_or_simulation(self):
        self.p['visual_risks'] = []
        a = self.result(); a.pop('visual_check')
        self.assertEqual(BP.compare(self.p, a, a)['state'], 'agreement_needs_lead_check')

    def test_missing_report_returns_incomplete_instead_of_success(self):
        self.assertEqual(BP.compare(self.p, self.result(), None)['state'], 'incomplete_do_not_accept')

    def test_save_is_owner_only_atomic_and_refuses_overwrite(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 'blind-input.json'
            BP.save_new(p, BP.prepare(self.p))
            self.assertEqual(p.stat().st_mode & 0o777, 0o600)
            original = p.read_bytes()
            with self.assertRaises(FileExistsError): BP.save_new(p, {'changed': True})
            self.assertEqual(p.read_bytes(), original)
            self.assertEqual(list(Path(td).glob('.review-*')), [])
    def test_cli_prepare_and_compare_use_only_local_files(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for name, content in [('neutral.json', self.p), ('a.json', self.result()), ('b.json', self.result())]:
                (root / name).write_text(json.dumps(content, ensure_ascii=False))
            commands = [
                ['prepare', str(root/'neutral.json'), str(root/'review-input.json')],
                ['compare', str(root/'neutral.json'), str(root/'a.json'), str(root/'b.json'), str(root/'compared.json')]]
            for command in commands:
                proc = subprocess.run([sys.executable, str(SCRIPT), *command], capture_output=True, text=True, timeout=5)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertTrue(json.loads(proc.stdout)['ok'])
            self.assertEqual(json.loads((root/'compared.json').read_text())['state'], 'agreement_needs_lead_check')

    def test_cli_rejects_leakage_without_publishing_packet(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)/'neutral.json'; out = Path(td)/'review.json'
            p.write_text(json.dumps({**self.p, 'initial_answer': 'DO_NOT_LEAK_B'}))
            proc = subprocess.run([sys.executable, str(SCRIPT), 'prepare', str(p), str(out)], capture_output=True, text=True, timeout=5)
            self.assertEqual(proc.returncode, 2)
            self.assertFalse(out.exists())
            self.assertNotIn('DO_NOT_LEAK_B', proc.stdout + proc.stderr)

    def test_existing_output_is_not_replaced_through_symlink(self):
        with tempfile.TemporaryDirectory() as td:
            target = Path(td)/'primary.json'; target.write_text('original-proof')
            link = Path(td)/'review.json'; link.symlink_to(target)
            with self.assertRaises(FileExistsError): BP.save_new(link, BP.prepare(self.p))
            self.assertEqual(target.read_text(), 'original-proof')
            self.assertTrue(link.is_symlink())


class ExecutionPolicyTests(unittest.TestCase):
    def test_runtime_policy_preserves_quality_and_requires_input_isolation(self):
        s = AT.system_prompt(profile='code')
        for term in ('不擅自降低用户所选模型、思考档位', '全新子会话', '输入排除初解答案',
                     '小图含密集字母', '不机械叠加', '实际可用的聚合等待'):
            self.assertIn(term, s)
        self.assertEqual(s, AT.system_prompt(profile='code'))
        self.assertNotIn('【保质节额】', AT.system_prompt(profile='chat'))

    @unittest.skipUnless(SKILL.exists(), 'optional local review skill not installed')
    def test_on_demand_skill_has_no_fake_workflow_or_unconditional_pass(self):
        s = (SKILL / 'SKILL.md').read_text()
        for term in ('不编造', '不能声称已经修改官方闭源调度器', '相同模型可能同错',
                     '不是文件系统沙箱', '不意味着每题多开一路'):
            self.assertIn(term, s)


if __name__ == '__main__':
    unittest.main()
