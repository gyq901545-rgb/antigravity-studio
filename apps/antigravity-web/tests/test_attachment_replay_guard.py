"""Historical media replay is explicit, bounded and identical for both protocols.
Offline only: temporary uploads, no provider requests and no browser needed.
"""
from pathlib import Path
import copy
from unittest.mock import Mock
import pytest
from PIL import Image
import attachment_pipeline as A


@pytest.fixture
def catalog(tmp_path):
    def file(name, mime='image/png'):
        p = tmp_path / name
        if mime.startswith('image/'):
            Image.new('RGB', (32, 32), 'blue').save(p)
        else:
            p.write_text('FULL_CONDITION_ONLY_AFTER_CONFIRMATION', encoding='utf-8')
        return {'path': str(p), 'name': name, 'mime': mime}
    old = file('old.png')
    latest = [file('new1.png'), file('new2.png')]
    history = [{'role': 'user', 'files': [old]}, {'role': 'user', 'files': latest}]
    def select(q, current=()):
        return A.select_history(history, current, q, str(tmp_path), lambda p: True)[0]
    return tmp_path, file, history, select


@pytest.mark.parametrize('q', [
    '你好', '继续', '请继续吧！', '接着', 'Please continue.',
    '对比一下两个模型哪个便宜', '比较Neon与Hydrogen的思考能力',
    '之前说的缓存问题能解决吗', '刚才你说的技术是什么',
    '上一个账号的剩余额度是多少', '上次部署还没生效',
    'same model, previous account', '他什么时候完成',
    '不要继续发图片', '不用看之前的图片，解释缓存就行',
    '之前的图片为什么反复发送', '刚才的截图每次都会带上吗',
    '图片装配机制应该怎么修', 'old.png为什么每次都发送',
    '不要看old.png，只讨论代码',
    '继续\n[本会话其他附件索引（仅索引，非正文）]\nold.png\nnew1.png',
    '解释这段代码\n```\n读取old.png\n```',
])
def test_plain_questions_and_generated_manifests_do_not_replay(catalog, q):
    _, _, _, select = catalog
    assert select(q) == []


@pytest.mark.parametrize('q,expected', [
    ('请重看old.png', ['old.png']),
    ('请查看old.png，排查图片重发问题', ['old.png']),
    ('查看old.png和new2.png', ['old.png', 'new2.png']),
    ('请查看刚才的图片', ['new1.png', 'new2.png']),
    ('继续分析之前的截图', ['new1.png', 'new2.png']),
    ('看看刚才的图', ['new1.png', 'new2.png']),
    ('和上一张对比', ['new2.png']),
    ('请看这张图', ['new2.png']),
    ('compare previous images', ['new1.png', 'new2.png']),
    ('look at last screenshot', ['new2.png']),
])
def test_explicit_reference_is_recoverable(catalog, q, expected):
    _, _, _, select = catalog
    assert [f['name'] for f in select(q)] == expected


def test_new_upload_does_not_implicitly_add_history(catalog):
    root, file, history, _ = catalog
    fresh = file('fresh.png')
    out = A.assemble(history, [fresh], '继续', upload_dir=str(root), allowed=lambda p: True)
    assert [i['label'] for i in out['images']] == ['fresh.png']
    assert not any(r['history'] for r in out['reports'])
    compared = A.assemble(history, [fresh], '和上一张对比', upload_dir=str(root), allowed=lambda p: True)
    assert [i['label'] for i in compared['images']] == ['fresh.png', 'new2.png']


def test_optout_overrides_named_reference(catalog):
    _, _, _, select = catalog
    assert select('不用重发old.png，只讨论费用') == []


def test_mixed_batch_filters_kind(catalog):
    root, file, history, select = catalog
    doc = file('rules.txt', 'text/plain')
    history[-1]['files'].append(doc)
    assert [f['name'] for f in select('请查看刚才的图片')] == ['new1.png', 'new2.png']
    assert [f['name'] for f in select('请读取之前的文档')] == ['rules.txt']
    assert [f['name'] for f in select('读取之前的附件')] == ['new1.png', 'new2.png', 'rules.txt']


def test_page_reference_selects_pdf_not_last_screenshots(catalog):
    root, file, history, select = catalog
    pdf = file('exam.pdf', 'application/pdf')  # selector does not render this fixture
    history.insert(1, {'role': 'user', 'files': [pdf]})
    assert [f['name'] for f in select('请看第14页')] == ['exam.pdf']
    assert select('这个计划需要14页说明') == []


def test_unselected_history_never_extracted_and_index_is_bounded(catalog, monkeypatch):
    root, file, history, _ = catalog
    for n in range(60):
        history.append({'role': 'user', 'files': [file('img%02d.png' % n)]})
    before = copy.deepcopy(history)
    extract = Mock(side_effect=AssertionError('must not extract history'))
    monkeypatch.setattr(A.TE, 'format_attachment_for_prompt', extract)
    out = A.assemble(history, [], '对比两个模型价格', upload_dir=str(root), allowed=lambda p: True, chat_only=False)
    assert out['images'] == out['reports'] == out['user_files'] == []
    assert A.acp_blocks(out) == []
    assert isinstance(A.relay_content(A.prompt_text('对比两个模型价格', out), out), str)
    assert A.image_budget(out) == 0
    note = '\n'.join(out['notes'])
    assert len(note) < 600 and str(root) not in note
    assert '63份历史附件' in note
    assert 'old.png' not in note
    assert history == before
    assert len(A.history_files(history, str(root), lambda p: True)) == 62
    # Oldest file remains addressable; compact index is not deletion.
    selected, _ = A.select_history(history, [], '请看old.png', str(root), lambda p: True)
    assert [f['name'] for f in selected] == ['old.png']
    extract.assert_not_called()


def test_protocols_receive_same_explicit_images(catalog):
    root, _, history, _ = catalog
    out = A.assemble(history, [], '看看刚才的图片', upload_dir=str(root), allowed=lambda p: True)
    acp = [b['data'] for b in A.acp_blocks(out) if b['type'] == 'image']
    relay = [b['image_url']['url'].split(',', 1)[1] for b in A.relay_content('look', out) if b['type'] == 'image_url']
    assert acp == relay and len(acp) == 2
