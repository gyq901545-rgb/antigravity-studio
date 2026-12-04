"""Per-turn usage uses full-turn time, never buffered content-chunk gaps."""
import math
from pathlib import Path

import pytest
import server
from transcript_db import TranscriptDB
from _frontend_helpers import load_edition_runtime_view


@pytest.mark.parametrize('route', ['official', 'relay'])
def test_full_turn_scope_not_content_gap_scope(route):
    r = server._build_turn_usage_record(route, 'model-x',
        {'in': 120, 'out': 80, 'total': 200}, 10.0, .05, first_content_sec=2.5)
    assert r['schemaVersion'] == 2
    assert r['route'] == route and r['model'] == 'model-x'
    assert (r['inputTokens'], r['outputTokens'], r['totalTokens']) == (120, 80, 200)
    assert r['generationSec'] is None
    assert r['elapsedSec'] == 10.0 and r['firstContentSec'] == 2.5
    assert r['outputTps'] == 8.0  # Not 1600 from the obsolete .05 second gap.
    assert r['tpsKind'] == 'turn_average'
    assert r['upstreamModelVerified'] is False
    assert r['tokenSource'] == 'upstream_reported'


def test_real_inflated_record_reproduction():
    r = server._build_turn_usage_record('relay', 'request-alias',
        {'in': 406706, 'out': 4598}, 127.2, 28.241)
    assert r['outputTps'] == 36.1
    assert r['outputTps'] != 162.8
    assert r['modelSource'] == 'request_alias'


@pytest.mark.parametrize('gap', [0, .001, .05, 1, 999, None])
def test_buffered_or_single_chunk_does_not_change_average(gap):
    r = server._build_turn_usage_record('official', 'm', {'out': 800}, 100, gap)
    assert r['outputTps'] == 8.0
    assert r['generationSec'] is None


@pytest.mark.parametrize('elapsed', [0, -1, None, True, '5', math.nan, math.inf])
def test_invalid_elapsed_does_not_fabricate_tps(elapsed):
    r = server._build_turn_usage_record('relay', 'm', {'out': 80}, elapsed, 1)
    assert r['elapsedSec'] is None and r['outputTps'] is None


@pytest.mark.parametrize('first', [None, -1, True, '3', 11, math.nan, math.inf])
def test_invalid_first_content_is_unknown(first):
    r = server._build_turn_usage_record('official', 'm', {'out': 80}, 10, first_content_sec=first)
    assert r['firstContentSec'] is None
    assert r['outputTps'] == 8.0


def test_no_token_guess_and_no_thought_double_count():
    missing = server._build_turn_usage_record('relay', 'm', {'in': 0, 'out': 0}, 8)
    assert missing['inputTokens'] is missing['outputTokens'] is None
    assert missing['totalTokens'] is missing['outputTps'] is None
    assert missing['tokenSource'] == 'unreported'
    r = server._build_turn_usage_record('relay', 'm', {'out': 80, 'think': 50}, 10)
    assert r['outputTokens'] == 80 and r['outputTps'] == 8.0


def test_generation_meter_only_observes_first_content(monkeypatch):
    ticks = iter((1.0, 10.0, 12.0, 100.0, 103.0))
    monkeypatch.setattr(server.time, 'monotonic', lambda: next(ticks))
    meter = server._new_generation_meter()
    server._mark_generation_chunk(meter)
    server._mark_generation_chunk(meter)
    server._pause_generation_meter(meter)
    server._mark_generation_chunk(meter)
    server._mark_generation_chunk(meter)
    assert meter['first'] == 10.0 and meter['started'] == 1.0
    r = server._build_turn_usage_record('relay', 'm', {'out': 800}, 110,
        meter['seconds'], first_content_sec=meter['first'] - meter['started'])
    assert r['outputTps'] == 7.3 and r['firstContentSec'] == 9.0


def test_usage_record_persists_on_transcript_message(tmp_path, monkeypatch):
    db = TranscriptDB(str(tmp_path / 'transcripts.db'))
    monkeypatch.setattr(server, '_get_trans_db', lambda: db)
    monkeypatch.setattr(server, '_notify_peer_sync', lambda: None, raising=False)
    r = server._build_turn_usage_record('official', 'test-alias',
        {'in': 10, 'out': 5}, 2.0, first_content_sec=.5)
    server.trans_add('usage-test', 'assistant', 'hello', {'in': 10, 'out': 5},
        'test-alias', usage_record=r)
    assert db.load_transcript('usage-test')['messages'][-1]['usageRecord'] == r
    db.close()


def test_both_frontends_render_live_and_persisted_records_safely():
    for name in ('index.html', 'index_classic.html'):
        html = load_edition_runtime_view(name, root=Path(server.HERE))
        assert 'function appendUsageRecord(w, record)' in html
        assert 'm.usageRecord' in html and 'ev.usageRecord' in html
        assert ("row.textContent = bits.join(' · ')" in html or 'row.textContent = bits.join(" · ")' in html)
        assert 'output / elapsed' in html
        assert 'Number(record.outputTps).toFixed' not in html
        assert 'Number(record.generationSec)' not in html
        assert '旧记录口径已纠正' in html
