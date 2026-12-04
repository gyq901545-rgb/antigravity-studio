import tempfile
from pathlib import Path
from unittest.mock import patch

import providers
import server
from session_titles import safe_session_title
from transcript_db import TranscriptDB


def test_title_redacts_credential_before_truncation_and_preserves_original():
    sentinel = 'sk-' + 'exampleSyntheticOnly12345678'
    prompt = 'https://example.invalid ' + sentinel + ' 源码检查'
    assert sentinel not in safe_session_title(prompt)
    with tempfile.TemporaryDirectory() as tmp:
        db = TranscriptDB(str(Path(tmp) / 'test.db'))
        db.append_message('fixture', {'role': 'user', 'text': prompt})
        info = dict(db.list_session_index())['fixture']
        assert 'sk-' not in info['title']
        assert db.load_transcript('fixture')['messages'][0]['text'] == prompt
        # Old rows displayed by the index are masked too, without rewriting raw history.
        db._conn.execute('update sessions set title=? where sid=?', (prompt, 'fixture'))
        assert 'sk-' not in dict(db.list_session_index())['fixture']['title']


def test_context_excludes_prior_tool_rounds_and_openai_cache_not_double_counted():
    total = {'in': 1_900_000, 'cacheRead': 1_600_000}
    providers._record_round_context(total, {'_ctx_input': providers._context_input({'in': 200_000, 'cacheRead': 160_000})})
    assert total['lastCtxIn'] == 200_000
    assert total['in'] == 1_900_000
    providers._record_round_context(total, {'_ctx_input': providers._context_input({'in': 12_000, 'cacheRead': 6_000, 'cacheWrite': 2_000}, 'cacheRead', 'cacheWrite')})
    assert total['lastCtxIn'] == 20_000
    providers._record_round_context(total, {})
    assert total['lastCtxIn'] == 0


def test_invalid_legacy_context_is_estimated_without_overwriting_a_concurrent_report():
    with tempfile.TemporaryDirectory() as tmp:
        db = TranscriptDB(str(Path(tmp) / 'test.db'))
        sid = 'fixture'
        db.update_session_extras(sid, {'lastCtx': {'used': 2_630_000, 'size': 1_048_576}})
        with patch.object(server, '_get_trans_db', return_value=db), patch.object(server, '_clean_history_for_compact', return_value=[{'text': '普通测试'}]), patch.object(server.compress_mod, 'get_valid_record', return_value=None), patch.object(server.compress_mod, 'count_tokens', return_value=10):
            old = db.load_session_meta(sid)
            assert server._resolve_session_ctx(sid, old) == {'used': 10, 'size': 1_048_576, 'source': 'estimate'}
            server._save_session_ctx_meta(sid, 200_000, 0, source='reported', model='relay:fixture:new-model')
            assert server._resolve_session_ctx(sid, old) == {'used': 200_000, 'size': 0, 'source': 'reported', 'model': 'relay:fixture:new-model'}


def test_missing_usage_does_not_restore_old_history_estimate(tmp_path):
    db = TranscriptDB(str(tmp_path / 'test.db'))
    sid = 'fixture'
    db.update_session_extras(sid, {'lastCtx': {'used': 54_033, 'size': 1_048_576, 'source': 'estimate'}})
    with patch.object(server, '_get_trans_db', return_value=db), patch.object(server, '_clean_history_for_compact') as history:
        missing = server._save_session_ctx_meta(sid, 0, force=True, source='unreported', model='relay:fixture:model')
        assert missing == {'used': 0, 'size': 0, 'source': 'unreported', 'model': 'relay:fixture:model'}
        assert server._resolve_session_ctx(sid, db.load_session_meta(sid)) == missing
        assert server._save_session_ctx_meta(sid, 54_033, source='estimate', only_if_legacy=True) == missing
        history.assert_not_called()
        reported = server._save_session_ctx_meta(sid, 123_456, 1_048_576, source='reported', model='relay:fixture:model')
        assert server._resolve_session_ctx(sid, db.load_session_meta(sid)) == reported
