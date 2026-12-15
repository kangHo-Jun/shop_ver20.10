from dashboard.history import records,manual_history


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
