import json
from unittest.mock import patch

import pytest

from estimate_source import parse_estimate, preserve_estimate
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


def test_empty_document_and_failed_write_do_not_create_record(tmp_path):
    with pytest.raises(ValueError):
        preserve_estimate("<html></html>", "one", tmp_path)
    with patch("estimate_source.os.replace", side_effect=OSError("failed")):
        with pytest.raises(OSError):
            preserve_estimate(document(), "one", tmp_path)
    assert list(tmp_path.iterdir()) == []
