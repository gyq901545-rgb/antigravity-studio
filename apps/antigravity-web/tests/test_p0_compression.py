import json
import os
import tempfile
import unittest
from unittest.mock import patch
import compress as C
import providers as P

class CompressionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = patch.object(C, 'STATE', os.path.join(self.tmp.name, 'compress.json'))
        self.state.start()
    def tearDown(self):
        self.state.stop()
        self.tmp.cleanup()
    def test_short_and_old_rule_never_compress(self):
        msgs = [{'role':'user' if i%2 == 0 else 'assistant','text':'原文'*5000} for i in range(20)]
        with patch.object(C.threading, 'Thread') as thread:
            summary, kept, compressed = C.build('s', msgs)
            self.assertIs(kept, msgs)
            self.assertFalse(compressed)
            thread.assert_not_called()
    def test_threshold_boundary(self):
        msgs = [{'role':'user' if i%2 == 0 else 'assistant','text': str(i)} for i in range(40)]
        def count(v):
            return 256000 if v is msgs else 1000 if isinstance(v, dict) else 0
        with patch.object(C, 'count_tokens', side_effect=count), patch.object(C.threading, 'Thread') as thread:
            C.build('s', msgs)
            thread.assert_called_once()
        C._BG_INFLIGHT.discard('s')
    def test_old_policy_ignored_and_reset_invalidates(self):
        msgs = [{'role':'user', 'text':'keep exact'}]
        C._save({'s': {'covered':1,'summary':'lossy'}})
        self.assertEqual(C.build('s', msgs), ('',msgs,False))
        C.reset('s')
        self.assertEqual(C.info('s')['generation'], 1)
    def test_no_same_turn_masking(self):
        seq = [{'role':'tool','content':'x'*30000} for _ in range(8)]
        self.assertIs(P._mask_old_tool_outputs(seq, kind='chat'), seq)
    def test_reasoning_survives_usage(self):
        events = [b'data: {"choices":[{"delta":{"reasoning_content":"plan"}}]}',
                  b'data: {"choices":[],"usage":{"prompt_tokens":3}}', b'data: [DONE]']
        usage = {}
        P._read_stream(events, [], {}, usage, lambda x:None, lambda x:None, None)
        self.assertEqual(usage['_reasoning_content'], 'plan')
    def test_responses_eof_blocks_tools(self):
        class Response:
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def __iter__(self):
                return iter([b'data: {"type":"response.output_item.done","item":{"type":"function_call","id":"1","name":"bash","arguments":"{}"}}'])
        with patch.object(P.urllib.request, 'urlopen', return_value=Response()):
            with self.assertRaisesRegex(RuntimeError, '提前结束'):
                P._responses_stream('https://example.com', {}, {}, lambda x:None, lambda x:None)
    def test_barrier_and_hard_deny(self):
        order = []
        class Tools:
            @staticmethod
            def assess_risk_info(name,args): return {'unallowable':name == 'denied'}
            @staticmethod
            def run_tool(name,args): order.append(name); return 'ok'
        calls = [{'id':str(i),'name':name,'args':'{}'} for i,name in enumerate(['write_file','read_file','bash','read_file','denied'])]
        out = P._run_tools_parallel(calls, 0, Tools, lambda x:None, None, confirm_enabled=False)
        self.assertEqual(order, ['write_file','read_file','bash','read_file'])
        self.assertIn('禁止',out[-1][1])

if __name__ == '__main__': unittest.main()
