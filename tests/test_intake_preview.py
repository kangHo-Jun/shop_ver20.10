import json
from estimate_source import publish_estimate
from orders.intake import preview_rows, read_batches

class Sheet:
    def __init__(self): self.rows = []
    def get(self, _): return self.rows[:]
    def append_rows(self, rows, **kwargs): self.rows.extend(rows)

def quote():
    return {'file_key': 'one', 'source_sha256': 'hash', 'lines': [
        {'no': '1', 'note': '휴네트웍스 가공', 'unit_price': '167000'},
        {'no': '2', 'note': '사랑종합목재', 'unit_price': '3320'}]}

def test_sheet_to_preview():
    sheet = Sheet()
    publish_estimate(sheet, quote())
    customers = [{'code': 'a', 'name': '휴네트웍스', 'grade': '1단가 -2%'},
                 {'code': 'b', 'name': '사랑종합목재', 'grade': '2단가'}]
    result = preview_rows(sheet.rows, customers)
    assert not result['rejected']
    assert [x['lines'][0]['preview_unit_price'] for x in result['previews'][0]['orders']] == [171500, 3900]

def test_incomplete_duplicate_and_tampered_batches_are_rejected():
    sheet = Sheet()
    publish_estimate(sheet, quote())
    assert not read_batches(sheet.rows[:-1])[0]
    assert not read_batches(sheet.rows + [sheet.rows[-1]])[0]
    sheet.rows[0][3] = json.dumps({'no': '1', 'unit_price': '1'})
    assert not read_batches(sheet.rows)[0]

def test_changed_versions_do_not_auto_select():
    sheet = Sheet()
    publish_estimate(sheet, quote())
    other = quote()
    other['source_sha256'] = 'new'
    publish_estimate(sheet, other)
    assert not read_batches(sheet.rows)[0]
