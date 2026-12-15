from orders.customers import resolve, from_lookup
from orders.planner import group_estimate

CUSTOMERS = [dict(code='A', name='주식회사 휴네트웍스', active=True),
             dict(code='B', name='사랑종합목재', active=True)]


def test_grouping_and_original_notes():
    lines = [dict(no=str(i), note='휴네트웍스 두께변경') for i in range(1, 6)]
    lines.append(dict(no='6', note='김원경 사랑종합목재'))
    result = group_estimate(dict(file_key='one', lines=lines), CUSTOMERS)
    assert [(o['customer_code'], len(o['lines'])) for o in result['orders']] == [('A', 5), ('B', 1)]
    assert result['status'] == '미리보기'
    assert result['orders'][1]['lines'][0]['note'] == '김원경 사랑종합목재'


def test_ambiguity_missing_and_boundaries():
    assert resolve('휴네트웍스 사랑종합목재', CUSTOMERS)['reason'] == '거래처 복수 후보'
    assert resolve('휴네트웍스확장', CUSTOMERS)['code'] is None
    assert group_estimate({'lines': [{'no': '1', 'note': ''}]}, CUSTOMERS)['status'] == '확인필요'


def test_duplicate_inactive_and_legacy():
    duplicate = CUSTOMERS + [dict(code='C', name='휴네트웍스', active=True)]
    assert resolve('휴네트웍스', duplicate)['code'] is None
    assert resolve('휴네트웍스', [dict(code='A', name='휴네트웍스', active=False)])['reason'] == '사용중단 거래처'
    assert from_lookup([['001', '상호', '팀', '', '1단가 -2%']])[0]['active'] is None
