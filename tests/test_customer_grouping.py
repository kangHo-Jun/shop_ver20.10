from orders.customers import resolve, from_lookup
from orders.planner import group_estimate

CUSTOMERS = [dict(code='A', name='주식회사 휴네트웍스', active=True),
             dict(code='B', name='사랑종합목재', active=True)]


def test_grouping_and_original_notes():
    lines = [dict(no=str(i), note='휴네트웍스 두께변경') for i in range(1, 6)]
    lines.append(dict(no='6', note='강덕훈 사랑종합목재'))
    result = group_estimate(dict(file_key='one', lines=lines), CUSTOMERS)
    assert [(o['customer_code'], len(o['lines'])) for o in result['orders']] == [('A', 5), ('B', 1)]
    assert result['status'] == '미리보기'
    assert result['orders'][1]['lines'][0]['note'] == '강덕훈 사랑종합목재'


def test_ambiguity_missing_and_boundaries():
    assert resolve('휴네트웍스 사랑종합목재', CUSTOMERS)['reason'] == '거래처 복수 후보'
    assert resolve('휴네트웍스확장', CUSTOMERS)['code'] is None
    assert group_estimate({'lines': [{'no': '1', 'note': ''}]}, CUSTOMERS)['status'] == '확인필요'


def test_duplicate_inactive_and_legacy():
    duplicate = CUSTOMERS + [dict(code='C', name='휴네트웍스', active=True)]
    assert resolve('휴네트웍스', duplicate)['code'] is None
    assert resolve('휴네트웍스', [dict(code='A', name='휴네트웍스', active=False)])['reason'] == '사용중단 거래처'
    assert from_lookup([['001', '상호', '팀', '', '1단가 -2%']])[0]['active'] is None


def test_pricing_ignores_extra_annotations_and_preserves_input():
    from orders.planner import calculate_unit_price, preview_prices
    assert calculate_unit_price('167,000', '1단가 -2%') == 171509
    assert calculate_unit_price('3320', '2단가 -4%/석고,PF 제외') == 3851
    assert calculate_unit_price('59000', '3단가 +2%') == 73750
    grouped = {'orders': [{'customer': {'grade': '1단가 -2%'}, 'lines': [{'unit_price': '167000'}]}]}
    assert preview_prices(grouped)['orders'][0]['lines'][0]['preview_unit_price'] == 171509
    assert 'preview_unit_price' not in grouped['orders'][0]['lines'][0]


def test_invalid_price_and_ambiguous_grade_are_flagged():
    from orders.planner import calculate_unit_price, preview_prices
    import pytest
    for unit, grade in [('100', ''), ('100', '1단가 2단가'), ('NaN', '1단가'), ('', '1단가')]:
        with pytest.raises(ValueError):
            calculate_unit_price(unit, grade)
    grouped = {'orders': [{'customer': {'grade': ''}, 'lines': [{'unit_price': '100'}]}]}
    assert preview_prices(grouped)['orders'][0]['price_status'] == '확인필요'


def test_exclusion_precedes_matching_and_pricing():
    from orders.planner import preview_prices
    lines = [
        dict(no='1', note='김원경 / 미등록업체'),
        dict(no='2', note='변소영 금빛스마트'),
        dict(no='3', note='이종흠/점선면스튜디오'),
        dict(no='4', note='휴네트웍스 김원경', unit_price='100'),
    ]
    preview = preview_prices(group_estimate({'lines': lines}, CUSTOMERS))
    assert [r['no'] for r in preview['excluded']] == ['1', '2', '3']
    assert preview['reviews'] == []
    assert [r['no'] for r in preview['orders'][0]['lines']] == ['4']
    defaults = preview['orders'][0]['registration']
    assert defaults['api_fields'] == dict(EMP_CD='002', WH_CD='100', ADD_TXT_04_T='매장')
    assert defaults['expected']['진행상태'] == 'Ai'
    assert group_estimate({'lines': lines[:3]}, CUSTOMERS)['status'] == '등록대상없음'
