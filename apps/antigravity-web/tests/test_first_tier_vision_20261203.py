"""Lossless local-vision and non-dropping queue contracts. Synthetic images only."""
import base64
import copy
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest
from PIL import Image
import agent_tools as AT
import providers as P


@pytest.fixture(autouse=True)
def isolated_context():
    prev = AT.capture_execution_context()
    AT.reset_pending_images()
    AT.restore_run_context(None)
    AT.set_stoptest(None)
    AT._DEPTH_LOCAL.depth = 0
    yield
    AT.restore_execution_context(prev)


@pytest.mark.parametrize('suffix', ['png', 'jpg', 'webp'])
def test_large_dimensions_keep_original_bytes_and_resolution(tmp_path, suffix):
    p = tmp_path / ('dense.' + suffix)
    Image.new('RGB', (2400, 3200), 'white').save(p)
    original = p.read_bytes()
    fp, w, h = AT._prepare_image_for_vision(str(p))
    assert (w, h) == (2400, 3200)
    assert Path(fp).read_bytes() == original
    assert p.read_bytes() == original


def test_above_old_byte_threshold_does_not_transcode(tmp_path):
    p = tmp_path / 'large.png'
    Image.new('RGB', (512, 512), 'white').save(p, compress_level=0)
    assert p.stat().st_size > 220 * 1024
    original = p.read_bytes()
    fp, w, h = AT._prepare_image_for_vision(str(p))
    assert (w, h) == (512, 512) and Path(fp).read_bytes() == original


def test_read_reports_queued_original_not_confirmed_delivery(tmp_path):
    p = tmp_path / 'exam.png'
    Image.new('RGB', (2400, 3200), 'white').save(p)
    text = AT.t_read({'path': str(p)})
    assert '已排队' in text and '2400x3200' in text and '变换=无' in text
    assert '尚未确认上游接收' in text
    assert AT.pop_pending_images() == [(str(p), str(p))]


def test_oversized_image_rejected_visibly_without_lossy_fallback(tmp_path):
    p = tmp_path / 'too_big.png'
    Image.new('RGB', (8, 8), 'white').save(p)
    with p.open('ab') as out:
        out.truncate(8 * 1024 * 1024 + 1)
    result = AT.t_read({'path': str(p)})
    assert result.startswith('错误：') and '8 MiB' in result
    assert AT.pop_pending_images() == []


def test_invalid_image_rejected_instead_of_queued(tmp_path):
    p = tmp_path / 'broken.png'; p.write_bytes(b'not an image')
    result = AT.t_read({'path': str(p)})
    assert result.startswith('错误：') and AT.pop_pending_images() == []


@pytest.mark.parametrize('limit', [1, 2, 6])
def test_eight_images_are_drained_fifo_without_loss(tmp_path, limit):
    files = []
    for i in range(8):
        p = tmp_path / ('image%d.png' % i)
        Image.new('RGB', (10, 10), 'white').save(p)
        files.append((str(p), str(i)))
        AT.queue_pending_image(str(p), str(i))
    received = []
    for _ in range(9):
        received.extend(AT.pop_pending_images(limit))
    assert received == files
    assert AT.pop_pending_images(limit) == []


def test_zero_limit_preserves_queue(tmp_path):
    p = tmp_path / 'image.png'; p.write_bytes(b'fixture queue item')
    AT.queue_pending_image(str(p))
    assert AT.pop_pending_images(0) == []
    assert AT.pop_pending_images(1) == [(str(p), str(p))]


def test_shared_queue_threaded_producers_and_thread_local_isolation(tmp_path):
    snap = AT.capture_execution_context()
    files = []
    for i in range(8):
        p = tmp_path / ('item%d.png' % i); p.write_bytes(b'fixture')
        files.append(str(p))
    def produce(path):
        prev = AT.apply_execution_context(snap)
        AT.queue_pending_image(path)
        AT.restore_execution_context(prev)
    threads = [threading.Thread(target=produce, args=(p,)) for p in files]
    for t in threads: t.start()
    for t in threads: t.join()
    received = AT.pop_pending_images(6) + AT.pop_pending_images(6)
    assert sorted(p for p, _ in received) == sorted(files)
    isolated = []
    def other():
        AT.reset_pending_images(); isolated.extend(AT.pop_pending_images())
    t = threading.Thread(target=other); t.start(); t.join()
    assert isolated == []


@pytest.mark.parametrize('api,runner', [('chat', 'agent_run'), ('responses', 'agent_run_responses'), ('anthropic', 'agent_run_anthropic')])
def test_subagent_initial_image_is_original_and_effort_is_preserved(tmp_path, api, runner):
    p = tmp_path / 'original.png'
    Image.new('RGB', (2400, 3200), 'white').save(p)
    pr = {'id': 'fixture', 'kind': 'anthropic' if api == 'anthropic' else 'openai', 'api': api}
    AT.set_run_context('parent', pr, 'model', effort='high')
    rec = SimpleNamespace(id='child', on_text=lambda _: None, on_think=lambda _: None,
        on_tool=lambda _: None, finish=lambda *a, **k: None)
    seen = []
    def fake(pr, mdl, msgs, on_text, on_think, on_tool, **kw):
        seen.extend(copy.deepcopy(msgs))
        assert kw['effort'] == 'high'
        on_text('fixture result')
        return {'in': 0, 'out': 0}
    with mock.patch.object(AT, '_resolve_relay_target', return_value=(pr, 'model', True, None)), \
         mock.patch.object(AT, 'SubRunRecorder', return_value=rec), \
         mock.patch.object(AT, '_build_privacy_for_provider', return_value=(None, False)), \
         mock.patch.object(P, runner, side_effect=fake):
        result = AT.t_subagent({'plan': 'mock plan', 'task': 'mock', 'mode': 'agent', 'images': [str(p)]})
    assert 'fixture result' in result
    images = [part for msg in seen if isinstance(msg.get('content'), list)
        for part in msg['content'] if part.get('type') == 'image_url']
    assert len(images) == 1
    assert base64.b64decode(images[0]['image_url']['url'].split(',', 1)[1]) == p.read_bytes()


@pytest.mark.parametrize('images,vision', [(['1'] * 7, True), (['1'], False), (['/missing/image.png'], True)])
def test_subagent_does_not_silently_omit_requested_images(images, vision):
    pr = {'id': 'fixture', 'vision': vision}
    with mock.patch.object(AT, '_resolve_relay_target', return_value=(pr, 'model', True, None)), \
         mock.patch.object(AT, 'SubRunRecorder') as recorder, \
         mock.patch.object(P, 'agent_run') as runner:
        result = AT.t_subagent({'plan': 'mock plan', 'task': 'mock', 'mode': 'agent', 'images': images})
    assert result.startswith('错误：')
    runner.assert_not_called()


@pytest.mark.parametrize('api', ['chat', 'responses'])
@pytest.mark.parametrize('count', [1, 8])
def test_actual_tool_loop_delivers_original_images_across_batches(tmp_path, monkeypatch, api, count):
    import json
    paths = []
    expected = set()
    for i in range(count):
        p = tmp_path / ('original%d.png' % i)
        Image.new('RGB', (2400, 3200), (i, i + 1, i + 2)).save(p)
        paths.append(p)
        expected.add(p.read_bytes())
    bodies = []
    def fake_transport(url, hdr, body, on_text, on_think, *args, **kw):
        bodies.append(copy.deepcopy(body))
        if len(bodies) == 1:
            tcs = [{'id': 'read%d' % i, 'call_id': 'read%d' % i, 'name': 'read_file',
                'args': json.dumps({'path': str(p)})} for i, p in enumerate(paths)]
            return '', tcs, {'out': 30, '_finish_reason': 'tool_calls', '_saw_done': True}
        if len(bodies) == 2 and count > 6:
            return '', [{'id': 'next-batch', 'call_id': 'next-batch', 'name': 'list_dir',
                'args': json.dumps({'path': str(tmp_path)})}], {
                'out': 10, '_finish_reason': 'tool_calls', '_saw_done': True}
        on_text('fixture complete')
        return 'fixture complete', [], {'out': 10, '_finish_reason': 'stop', '_saw_done': True}
    monkeypatch.setattr(AT, 'memory_context_block', lambda: '')
    monkeypatch.setattr(AT, 'system_prompt', lambda *a, **k: 'fixture system')
    monkeypatch.setattr(P, '_responses_stream' if api == 'responses' else '_oai_stream', fake_transport)
    pr = {'id': 'fixture', 'base': 'https://fixture.invalid', 'kind': 'openai',
        'vision': True, 'distill': False, 'stallMonitor': False}
    runner = P.agent_run_responses if api == 'responses' else P.agent_run
    runner(pr, 'fixture-model', [{'role': 'user', 'content': 'read synthetic fixture'}],
        lambda _: None, lambda _: None, lambda _: None, confirm_enabled=False)
    data_urls = []
    def walk(value):
        if isinstance(value, dict):
            for val in value.values(): walk(val)
        elif isinstance(value, list):
            for val in value: walk(val)
        elif isinstance(value, str) and value.startswith('data:image/') and ';base64,' in value:
            data_urls.append(value)
    for body in bodies: walk(body)
    delivered = {base64.b64decode(s.split(';base64,', 1)[1]) for s in data_urls}
    assert delivered == expected
    assert AT.pop_pending_images() == []
