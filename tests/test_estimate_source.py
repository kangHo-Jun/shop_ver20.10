import json
from unittest.mock import patch

import pytest

from estimate_source import parse_estimate, preserve_estimate, publish_estimate
from local_file_processor import parse_html_table


def document(note="휴네트웍스", number="261127-083"):
    return f"""<html><body>
      <div>견적번호 : {number}</div><div>견적일자 : 2026-11-27</div>
      <table class="table-item"><tbody>
      <tr><td>1</td><td>영림195 PS170</td><td>M/D 민무늬</td>
      <td>849*2198/</td><td>1.0</td><td>167,000</td><td>167,000</td>
      <td><div>{note}</div><div>모티스락 가공</div><div>양면 포장</div></td></tr>
      </tbody></table></body></html>"""


def test_preserves_all_cell_contents_and_estimate_identity():
    quote = parse_estimate(document(), "2026-12-15_261127-083_임업")
    assert quote["estimate_number"] == "261127-083"
    assert quote["estimate_date"] == "2026-11-27"
    assert quote["lines"][0]["unit_price"] == "167,000"
    assert quote["lines"][0]["amount"] == "167,000"
    assert quote["lines"][0]["note"] == "휴네트웍스 모티스락 가공 양면 포장"
    assert parse_html_table(document())[0][8] == quote["lines"][0]["note"]


def test_idempotent_preservation_and_changed_versions(tmp_path):
    first = preserve_estimate(document(), "one", tmp_path)
    assert first == preserve_estimate(document(), "one", tmp_path)
    changed = preserve_estimate(document("사랑종합목재"), "one", tmp_path)
    other = preserve_estimate(document(), "two", tmp_path)
    assert len({first, changed, other}) == 3
    assert json.loads(first.read_text(encoding="utf-8"))["lines"][0]["no"] == "1"


def test_converted_item_identity_is_attached_to_original_row(tmp_path):
    row = [""] * 14 + ["Y195MD8492198", "영림195 민무늬"]
    saved = preserve_estimate(document(), "one", tmp_path, [row])
    line = json.loads(saved.read_text(encoding="utf-8"))["lines"][0]
    assert line["generated_code"] == row[14]
    assert line["generated_name"] == row[15]
    with pytest.raises(ValueError):
        preserve_estimate(document(), "other", tmp_path, [])


def test_empty_document_and_failed_write_do_not_create_record(tmp_path):
    with pytest.raises(ValueError):
        preserve_estimate("<html></html>", "one", tmp_path)
    with patch("estimate_source.os.replace", side_effect=OSError("failed")):
        with pytest.raises(OSError):
            preserve_estimate(document(), "one", tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_publish_full_quote_atomically_and_retry():
    class Sheet:
        rows = []

        def get(self, _):
            return self.rows[:]

        def append_rows(self, rows, value_input_option):
            assert value_input_option == "RAW"
            self.rows += rows

    sheet = Sheet()
    quote = parse_estimate(document(), "one")
    assert publish_estimate(sheet, quote)
    assert len(sheet.rows) == 2 and sheet.rows[-1][2] == "완료"
    assert not publish_estimate(sheet, quote)
    sheet.rows[0][3] = "변조"
    with pytest.raises(ValueError):
        publish_estimate(sheet, quote)


def test_large_quote_written_in_single_call_and_incomplete_copy_rejected():
    class Sheet:
        def __init__(self):
            self.rows = []
            self.calls = 0

        def get(self, _):
            return self.rows[:]

        def append_rows(self, rows, value_input_option):
            self.calls += 1
            self.rows.extend(rows)

    quote = parse_estimate(document(), "large")
    quote["lines"] = [dict(quote["lines"][0], no=str(i)) for i in range(1, 302)]
    sheet = Sheet()
    assert publish_estimate(sheet, quote)
    assert sheet.calls == 1 and len(sheet.rows) == 302
    sheet.rows.pop()
    with pytest.raises(ValueError):
        publish_estimate(sheet, quote)


def test_header_note_is_separate_and_verified_in_intake():
    from orders.intake import read_batches
    html = document('가공').replace('<table class=', '<table><tr><td>비고사항 : </td><td>도란디자인</td></tr></table><table class=')
    q = parse_estimate(html, 'source')
    assert q['header_note'] == '도란디자인'
    assert q['lines'][0]['note'].startswith('가공')
    sheet = type('Sheet', (), {'get': lambda self, _: [], 'append_rows': lambda self, rows, **kw: setattr(self, 'rows', rows)})()
    publish_estimate(sheet, q)
    assert read_batches(sheet.rows)[0][0]['header_note'] == '도란디자인'
    sheet.rows[-1][3] = sheet.rows[-1][3].replace('도란디자인', '다른상호')
    assert read_batches(sheet.rows)[1]
    assert 'header_note' not in parse_estimate(html.replace('도란디자인',''), 'source')


def test_header_in_same_cell_and_legacy_archive_is_immutable(tmp_path):
    html = document('업체별 품목 비고').replace('<table class=', '<table><tr><td>비고사항： 도란디자인</td></tr></table><table class=')
    path = preserve_estimate(html, 'same', tmp_path)
    old = json.loads(path.read_text(encoding='utf-8'))
    assert old.pop('header_note') == '도란디자인'
    path.write_text(json.dumps(old), encoding='utf-8')
    assert preserve_estimate(html, 'same', tmp_path) == path
    assert json.loads(path.read_text(encoding='utf-8')) == old
