"""Offline panel repairs. Pytest conftest isolates HOME/state and disables official CLI."""
import copy
import json
import os
from pathlib import Path
import socket
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
import compress as C
import providers as P
import server as S


@pytest.fixture
def comp(tmp_path, monkeypatch):
    monkeypatch.setattr(C, 'STATE', str(tmp_path / 'compress.json'))
    monkeypatch.setattr(C, '_BG_INFLIGHT', set())
    return tmp_path


@pytest.mark.parametrize('text', [
    '⚠ Individual quota reached. Please try later.', '⚠️ Individual quota reached',
    'HTTP 429: quota exceeded', 'Unauthorized', 'INVALID_API_KEY',
    '{"error":{"code":"insufficient_quota"}}', '<html><title>502 Bad Gateway</title>',
    '请求失败：服务异常', '', '   ',
])
def test_invalid_response_is_not_success(comp, text):
    with patch.object(C, '_ACP_SUMMARIZER', return_value=(text, 'same-model')):
        assert C._call([]) == ''
        assert C._LAST_CALL_ERR[0]
        assert not C._LAST_SUMMARIZER_LABEL[0]


@pytest.mark.parametrize('text', [
    '故障分析：HTTP 429 是历史证据，用户禁止更换模型。',
    '用户要求保留原图。\n> ⚠ Individual quota reached（历史报错原文）',
    '排查结论：认证失败来自旧密钥，尚未修复。',
])
def test_quoted_error_evidence_is_preserved(comp, text):
    assert not C.summary_error_reason(text)
    with patch.object(C, '_ACP_SUMMARIZER', return_value=(text, 'same-model')):
        assert C._call([]) == text


def test_old_invalid_record_quarantined_without_deleting_history(comp):
    msgs = [{'role':'user','text':'full source and permission only after confirmation'}]
    record = {'summary':'原始历史归档：artifact_id=context_saved\n\n⚠ Individual quota reached',
              'covered':1, 'policy':C.POLICY_VERSION, 'fingerprint':C._fingerprint(msgs),
              'archive':'context_saved', 'generation':2}
    C._save({'bad':record, 'good':{'summary':'故障分析：HTTP 429 曾出现，原文仍保留。'}})
    assert C.get_valid_record('bad', msgs) is None
    assert C.build('bad', msgs) == ('', msgs, False)
    assert C.quarantine_invalid_records() == 1
    rec = C.info('bad')
    assert rec['quarantined'] and rec['generation'] == 3
    assert rec['summary'] == record['summary'] and rec['archive'] == record['archive']
    backup = comp / 'compress_quarantine' / rec['quarantineBackup']
    assert json.loads(backup.read_text())['bad'] == record
    assert backup.stat().st_mode & 0o777 == 0o600
    assert C.quarantine_invalid_records() == 0
    assert not C.info('good').get('quarantined')


def test_failed_chunk_does_not_advance_previous_record(comp):
    msgs = [{'role':'user' if i%2==0 else 'assistant','text':'evidence '*100} for i in range(24)]
    previous = {'summary':'完整旧摘要', 'covered':2, 'policy':C.POLICY_VERSION,
                'fingerprint':C._fingerprint(msgs[:2]), 'generation':3, 'archive':'old'}
    C._save({'s':previous})
    with patch.object(C, '_compute_rolling_cut', return_value=8), \
         patch.object(C, '_summarize_head', side_effect=ValueError('invalid response')):
        with pytest.raises(ValueError):
            C.compact_now('s', msgs)
    assert C.info('s') == previous
    with patch.object(C, '_summarize_head', side_effect=ValueError('invalid response')):
        C._bg_summarize('s', msgs[:8], 3)
    after = C.info('s')
    for key in ('summary', 'covered', 'archive', 'fingerprint'):
        assert after[key] == previous[key]
    assert after['lastError'] and after['retryAfter']


def test_partial_block_error_cannot_replace_old_summary(comp):
    msgs = [{'role':'user' if i%2==0 else 'assistant','text':'source '*500} for i in range(24)]
    previous = {'summary':'完整旧摘要', 'covered':2, 'policy':C.POLICY_VERSION,
                'fingerprint':C._fingerprint(msgs[:2]), 'generation':3, 'archive':'old'}
    C._save({'s':previous})
    import agent_tools as AT
    with patch.object(AT, 'save_artifact', return_value=('full-original-archive', '')), \
         patch.object(C, '_compute_rolling_cut', return_value=8), \
         patch.object(C, '_split_utf8_blocks', return_value=iter(['block-one','block-two'])), \
         patch.object(C, '_call', side_effect=['valid first block', '⚠ Individual quota reached']) as call:
        with pytest.raises(ValueError):
            C.compact_now('s', msgs, route={'kind':'relay'})
    assert call.call_count == 2
    assert C.info('s') == previous


def test_save_failure_is_not_reported_success(comp):
    with patch.object(C.os, 'replace', side_effect=OSError('synthetic disk failure')):
        with pytest.raises(OSError):
            C._save({'s':{'summary':'valid'}})


@pytest.mark.parametrize('api,payload', [
    ('chat', {'error':{'message':'quota'}}),
    ('chat', {'choices':[{'finish_reason':'length','message':{'content':'partial'}}]}),
    ('chat', {'choices':[{'finish_reason':'stop','message':{'content':'⚠ Individual quota reached'}}]}),
    ('responses', {'status':'failed','error':{'code':'rate_limit'}}),
    ('responses', {'status':'completed','output':[{'content':[{'type':'output_text','text':'Unauthorized'}]}]}),
])
def test_relay_http200_error_or_partial_rejected(comp, api, payload):
    class Response:
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def read(self,*args): return json.dumps(payload).encode()
    with patch.object(C.urllib.request, 'urlopen', return_value=Response()):
        with pytest.raises((ValueError, RuntimeError)):
            C._call_one({'api':api,'model':'chosen','key':'synthetic','base':'https://invalid.test'}, [])


@pytest.mark.parametrize('result,text', [
    ({'stopReason':'end_turn'}, '⚠ Individual quota reached'),
    ({'error':{'code':429}}, 'partial'),
    ({'stopReason':'max_tokens'}, 'partial'), ({}, 'partial'),
])
def test_official_summary_requires_terminal_success_and_valid_body(comp, result, text):
    acp = S.AcpClient.__new__(S.AcpClient)
    acp.ready=True; acp.logged_out=False; acp.internal_sessions=set()
    acp._pick_official_summary_model=lambda model: 'same-model'
    acp.new_session=lambda **kwargs:'tmp-summary'
    acp.close_session=Mock()
    def request(method, params, **kwargs):
        kwargs['on_update']({'params':{'update':{'sessionUpdate':'agent_message_chunk','content':{'text':text}}}})
        return result
    acp.request=request
    with patch.object(S, '_meta', return_value={}), patch.object(S, '_save_meta'):
        with pytest.raises((ValueError, RuntimeError)):
            acp.summarize_text([{'role':'user','content':'source'}])
    acp.close_session.assert_called_once_with('tmp-summary')


def test_model_rpc_failure_does_not_fabricate_confirmation():
    acp = S.AcpClient.__new__(S.AcpClient)
    acp.confirmed_session_models={'native':'old-high'}
    acp.request=Mock(side_effect=RuntimeError('synthetic rejection'))
    with pytest.raises(RuntimeError): acp.set_model('native','new-high')
    assert acp.confirmed_session_models['native']=='old-high'
    acp.request=Mock(return_value={})
    acp.set_model('native','new-high')
    assert acp.confirmed_session_models['native']=='new-high'


def test_official_message_persists_model_and_provenance(tmp_path, monkeypatch):
    monkeypatch.setattr(S,'TRANS_DIR',str(tmp_path / 'transcripts'))
    S.trans_add('model-fixture','assistant','done',model='same-high',
                model_info={'requested':'same-high','accepted':'same-high','source':'acp_session','upstreamVerified':False})
    msg=S.trans_load('model-fixture')['messages'][-1]
    assert msg['model']=='same-high' and msg['modelInfo']['source']=='acp_session'
    assert msg['modelInfo']['upstreamVerified'] is False
    assert Path(S.STATE).is_relative_to(Path(os.environ['HOME']).parent)


def test_provider_local_down_is_warning_not_deletion_or_model_switch(monkeypatch):
    P._PROVIDER_HEALTH.clear()
    providers=[{'id':'a','name':'same','base':'http://127.0.0.1:8046','key':'PRIVATE_KEY','models':['chosen']},
               {'id':'b','name':'same','base':'https://unprobed.invalid','key':'other','models':['same-model']}]
    before=copy.deepcopy(providers)
    with patch.object(socket,'create_connection',side_effect=ConnectionRefusedError) as call:
        first=P.public_view(providers); second=P.public_view(providers)
    assert call.call_count==1
    assert first[0]['health']['state']=='unavailable'
    assert first[1]['health']['state']=='unknown'
    assert first[0]['displayName'] != first[1]['displayName']
    assert first[0]['models']==['chosen'] and providers==before
    assert 'PRIVATE_KEY' not in json.dumps(first)


def test_provider_observed_auth_error_expires_when_key_changes():
    P._PROVIDER_HEALTH.clear()
    provider={'id':'p','base':'https://unprobed.invalid','key':'old'}
    P.note_provider_result(provider,False,status=401)
    assert P.provider_health(provider)['state']=='unavailable'
    assert P.provider_health({**provider,'key':'new'})['state']=='unknown'
    P.note_provider_result(provider,True)
    assert P.provider_health(provider)['state']=='reachable'


def test_handoff_rejects_error_body_without_new_session():
    with pytest.raises(ValueError):
        S._build_compacted_sync_prefix('⚠ Individual quota reached', [{'role':'user','text':'keep original'}])
