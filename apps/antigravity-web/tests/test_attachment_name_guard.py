"""No guessed historical replacement for missing named files. Offline only."""
from unittest.mock import Mock
import pytest
import attachment_pipeline as A

REQUEST = ('巴蜀中学11月月考_数学第19题规范解答.pdf 看一下，'
           '这是他最终给出的答题方法，这个题你应该写过，你当时写了一个很满意的。'
           '你觉得她写的和你一样吗？')

@pytest.fixture
def old(tmp_path):
    path = tmp_path / 'upload_1796131330565.pdf'
    path.write_bytes(b'fake pdf: selection must never reach rendering')
    f = dict(name=path.name, path=str(path), mime='application/pdf')
    return tmp_path, f, [dict(role='user', files=[f])]

@pytest.mark.parametrize('query', [REQUEST, '请看 missing.pdf',
    '请阅读 /tmp/missing.docx', '对比missing.png与刚才的图片',
    'missing.pdf 查看第2页', 'Please read missing.PDF',
    '请看《规范 解答.pdf》', '查看不存在.xlsx'])
def test_unmatched_named_file_never_selects_latest(old, query):
    root, _, hist = old
    assert A.select_history(hist, [], query, str(root), lambda p: True)[0] == []


def test_missing_named_file_reports_without_extracting(old, monkeypatch):
    root, _, hist = old
    extract = Mock(side_effect=AssertionError('must not read/render old PDF'))
    monkeypatch.setattr(A.TE, 'extract_document_text', extract)
    out = A.assemble(hist, [], REQUEST, upload_dir=str(root), allowed=lambda p: True)
    assert out['images'] == []
    assert any(r.get('reason') == 'named_file_not_found' for r in out['reports'])
    assert any('未用其他历史附件替代' in n for n in out['notes'])
    extract.assert_not_called()
    assert not A.acp_blocks(out)
    assert isinstance(A.relay_content('question', out), str)

@pytest.mark.parametrize('query', ['请查看PDF', '看看附件', '请看第2页', '看看这份文件'])
def test_current_attachment_is_not_license_to_select_old(old, query):
    root, _, hist = old
    current = [dict(name='new.pdf', path=str(root/'new.pdf'), mime='application/pdf')]
    assert A.select_history(hist, current, query, str(root), lambda p: True)[0] == []


def test_known_named_file_still_selectable(old):
    root, f, hist = old
    selected, _ = A.select_history(hist, [], '请看'+f['name'], str(root), lambda p: True)
    assert [x['name'] for x in selected] == [f['name']]


def test_explicit_old_reference_with_current_still_selectable(old):
    root, f, hist = old
    selected, _ = A.select_history(hist, [{'name':'new.pdf'}], '对比之前的PDF', str(root), lambda p: True)
    assert [x['name'] for x in selected] == [f['name']]


def test_new_named_upload_does_not_fallback_to_old(old):
    root, _, hist = old
    current = [dict(name='answer.pdf', path=str(root/'answer.pdf'), mime='application/pdf')]
    assert A.select_history(hist, current, 'answer.pdf 看一下', str(root), lambda p: True)[0] == []


def test_mixed_known_and_missing_keeps_known_without_substitution(old):
    root, f, hist = old
    selected, _ = A.select_history(hist, [], '查看'+f['name']+'和missing.pdf', str(root), lambda p: True)
    assert [x['name'] for x in selected] == [f['name']]


def test_meta_question_does_not_warn_as_read_request(old):
    root, _, hist = old
    out = A.assemble(hist, [], 'missing.pdf为什么每次都发送？', upload_dir=str(root), allowed=lambda p: True)
    assert out['images'] == []
    assert not out['reports']
