from dashboard.history import records,manual_history
from dashboard.sync import receipt_times


def test_receipts_split_batches_and_keep_first_korean_archive_time():
    first = '2026-12-16_261216-151_임업'
    second = '2026-12-16_261216-152_임업'
    rows = [
        [46373.5, 19, first + ', ' + second],
        ['2026-12-16T15:30:00+00:00', 12, first],
        [46373.6, 1, '원장'],
    ]
    receipts = receipt_times(rows, {first, second}, {})
    assert receipts == {first: '2026-12-17T00:30:00+09:00', second: '2026-12-17T12:00:00+09:00'}
    assert receipt_times([[46374, 12, first]], {first}, receipts) == receipts


def test_saved_attempt_survives_failed_ai_check():
    q=dict(file_key='2026-12-16_261216-001_임업',estimate_date='2026-12-16',estimate_number='261216-001',source_sha256='version',
           lines=[dict(no='1',note='거래처테스트',unit_price='100',quantity='1',generated_code='A')])
    cs=[dict(code='009',name='거래처테스트',grade='2단가',active=True)]
    k='임업|261216-001|009'
    orders,lines=records([q],[],cs,{'results':[[k,'확인필요','UI 지연']]},{k:('version','Ai확인대기','20261216-01')},{})
    r=next(iter(orders.values()))
    assert r[6:9]==['Ai 확인 대기','UI 지연','20261216-01']
    assert next(iter(lines.values()))[9]==''


def test_pre_ai_order_is_not_counted_as_ai_verified():
    orders,lines=manual_history()
    row=next(iter(orders.values()))
    assert row[6]=='등록 확인' and row[14]==''
    assert sum(x[17] for x in lines.values())==row[9]


def test_shinheung_duplicate_excluded_only_for_confirmed_revision():
    from orders.planner import group_estimate
    from dashboard.history import records
    customer = dict(code='6186600277', name='신흥목재', active=True, grade='1단가')
    q = dict(file_key='2026-12-16_261216-152_임업', estimate_number='261216-152',
             source_sha256='cd4916209e8cb7640a71a520f61ec4650e42dc3c2f863ae7e4f97119e865b38d',
             lines=[dict(no=n, note='김은선 / 신흥목재') for n in ['5','6']])
    assert not group_estimate(q,[customer])['orders']
    assert group_estimate(dict(q,source_sha256='new'),[customer])['orders']
    latest = dict(results=[['임업|261216-152|6186600277','확인필요','기존 주문 후보 2026/12/11 -21']])
    orders,lines = records([q],[],[customer],latest,{}, {})
    row, = orders.values()
    assert row[3:7] == ['신흥목재','6186600277',2,'제외']
    assert '2026/12/11-21' in row[7] and len(lines)==2
