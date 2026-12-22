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
    assert calculate_unit_price('125,000', '1단가') == 128400
    assert calculate_unit_price('39.9', '3단가') == 0
    assert calculate_unit_price('167,000', '1단가 -2%') == 171500
    assert calculate_unit_price('3320', '2단가 -4%/석고,PF 제외') == 3900
    assert calculate_unit_price('59000', '3단가 +2%') == 73800
    grouped = {'orders': [{'customer': {'grade': '1단가 -2%'}, 'lines': [{'unit_price': '167000'}]}]}
    assert preview_prices(grouped)['orders'][0]['lines'][0]['preview_unit_price'] == 171500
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
        dict(no='5', note='휴네트웍스', unit_price='100'),
    ]
    preview = preview_prices(group_estimate({'lines': lines}, CUSTOMERS))
    assert [r['no'] for r in preview['excluded']] == ['1', '2', '3', '4']
    assert preview['reviews'] == []
    assert [r['no'] for r in preview['orders'][0]['lines']] == ['5']
    defaults = preview['orders'][0]['registration']
    assert defaults['api_fields'] == dict(EMP_CD='002', WH_CD='100', ADD_TXT_04_T='매장')
    assert defaults['expected']['진행상태'] == 'Ai'
    assert group_estimate({'lines': lines[:3]}, CUSTOMERS)['status'] == '등록대상없음'


def test_mixed_quote_retains_saved_customer_and_releases_new_matches():
    quote = dict(file_key='산업', source_sha256='v', lines=[
        dict(no='1', note='사랑종합목재'),
        dict(no='2', note='사랑종합목재'),
        dict(no='3', note='미상'),
        dict(no='4', note='카이로스'),
    ])
    saved = {('산업', 'v', 'A'): [('A', ['1'])]}
    result = group_estimate(quote, CUSTOMERS, portions=saved)
    assert result['status'] == '미리보기'
    assert [(o['customer_code'], [l['no'] for l in o['lines']]) for o in result['orders']] == [
        ('A', ['1']), ('B', ['2'])]
    assert [r['no'] for r in result['reviews']] == ['3']
    assert [r['no'] for r in result['excluded']] == ['4']


def test_store_exclusions_and_odi_disambiguation():
    cs = [dict(code='5638102304',name='(주)오디',team='매장'),
          dict(code='7121102539',name='오디',team='매장')]
    notes = ['유쾌청현관','카이카페A','카이 9조','마음디자인 소형','슬로센발코','슬로벽거욕',
             '공간죽06','이보크전1','모르종각','신우민락1','대산재고용','카이목양사','김은선 / 신우']
    lines = [dict(no=str(i),note=n) for i,n in enumerate(notes+['오디 실타','오디인테리어','공간디자인','실타상좌'])]
    g = group_estimate(dict(lines=lines),cs)
    assert [l['note'] for l in g['excluded']] == notes
    assert len(g['reviews']) == 3
    assert [o['customer_code'] for o in g['orders']] == ['5638102304']


def test_445_exclude_only_approved_rows_and_revision():
    numbers = [27, *range(75, 83)]
    q = dict(file_key='2026-12-16_261216-445_산업',
             source_sha256='43f4d97deecec5a22f2d7759719fd0ea1a3c1045440cc49a88aba576241c9559',
             lines=[dict(no=str(i), note='') for i in numbers + [74]])
    result = group_estimate(q, CUSTOMERS)
    assert [int(l['no']) for l in result['excluded']] == numbers
    assert [l['no'] for l in result['reviews']] == ['74']
    assert not group_estimate(dict(q, source_sha256='another'), CUSTOMERS)['excluded']


def test_135_exclusion_applies_to_confirmed_original_only():
    q = dict(file_key='2026-12-16_261216-135_임업',
             source_sha256='dc8ab2cf5743c70e930bdd21116abbfced2a02957d0e8699bdb3fc5b45fc5c07',
             lines=[dict(no='1', note='')])
    result = group_estimate(q, CUSTOMERS)
    assert len(result['excluded']) == 1 and not result['reviews'] and not result['orders']
    assert group_estimate(dict(q, source_sha256='changed'), CUSTOMERS)['reviews']


def test_sheet_prefix_is_unique_in_store_and_typo_is_review_only():
    from orders.customers import store_match
    store = dict(code='1', name='유연인테리어디자인', short_names={'유연'}, team='매장')
    customers = [store, dict(code='2', name='유연디자인', team='특판')]
    for note in ['유연','유연인테','두현숙 / 유연인테','유연인테리어디자인']:
        assert store_match(note, customers)['code'] == '1'
    assert not store_match('유연디자인', customers)['code']
    typo = store_match('유연인테리어디쟈인', customers)
    assert not typo['code'] and typo['candidates'] == ['1']
    customers.append(dict(store,code='3',name='유연인테리어'))
    assert not store_match('유연인테', customers)['code']


def test_common_customer_precedes_individual_names_and_respects_exclusions():
    q = dict(header_note='휴네트웍스', lines=[dict(no='1',note='사랑종합목재'),
             dict(no='2',note='키홈상'),dict(no='3',note='김원경 / 카이로스')])
    result = group_estimate(q, CUSTOMERS)
    assert [(o['customer_code'],len(o['lines'])) for o in result['orders']] == [('A',2)]
    assert len(result['excluded']) == 1
    unknown = group_estimate(dict(q, header_note='도란디자인'), CUSTOMERS)
    assert [o['customer_code'] for o in unknown['orders']] == ['B']
    assert [r['no'] for r in unknown['reviews']] == ['2']
    assert [r['no'] for r in unknown['excluded']] == ['3']
    assert len(group_estimate(dict(q, header_note='오늘의집'), CUSTOMERS)['excluded']) == 3


def test_compact_store_name_and_local_prefix_with_sheet(tmp_path):
    import json
    from orders.customers import operational_customers, store_match
    (tmp_path/'customers_lookup.json').write_text(json.dumps([
        ['A','두산종합보수인테리어','매장'],['B','두산종합건설','특판'],['C','쓱싹 플러스','매장']]))
    (tmp_path/'customer_aliases.json').write_text(json.dumps([['두산종합보수인테리어','두산']]))
    cs=operational_customers(tmp_path,tmp_path,[['거래처명/1차검색','2차검색'],['쓱싹 플러스','쓱싹']])
    assert store_match('두산종합 키홈상1050좌',cs)['code']=='A'
    assert store_match('쓱싹플러스 ★대리점제공',cs)['code']=='C'
    assert store_match('쓱싹플러스', [dict(name='쓱싹 플러스',code='C',team='매장')])['code']=='C'
    assert not store_match('쓱싹플러스확장',cs)['code']
    assert not store_match('유리X 타공만150*1670',cs)['code']


def test_quote_only_header_uses_store_notes_and_preserves_ambiguity():
    customers = CUSTOMERS + [dict(code='C', name='특판업체', team='특판', active=True),
                             dict(code='D', name='유연인테리어디자인', short_names=['유연'], active=True)]
    notes = ['', '특판업체', '휴네트웍스', '사랑목재', '유연인테', '휴네트웍스 사랑종합목재']
    lines = [dict(no=str(i), note=note) for i, note in enumerate(notes)]
    for header in ('김은선/견적건', '강덕훈 / 견적건 / 변경', '두현숙 / 견적 건'):
        group = group_estimate(dict(header_note=header, lines=lines), customers, {'사랑목재':'B'})
        assert [o['customer_code'] for o in group['orders']] == ['A','B','D']
        assert [l['no'] for l in group['excluded']] == ['0','1']
        assert [l['no'] for l in group['reviews']] == ['5']
        empty = group_estimate(dict(header_note=header, lines=lines[:2]), customers)
        assert empty['status'] == '등록대상없음'
        assert not empty['reviews'] and not empty['orders']
        assert {l['reason'] for l in empty['excluded']} == {'견적 전용 건 · 매장 거래처 없음'}
    for header in ('김은선 / 성준', '다른담당 / 견적건', ''):
        assert group_estimate(dict(header_note=header, lines=lines[:1]), customers)['reviews']


def test_manager_anywhere_and_molding_batch():
    lines = [dict(no='1', note='22저녁 변소영 / 워크사이트'),
             dict(no='2', note='김원경'), dict(no='3', note='담당:이종흠님'),
             dict(no='4', note='휴네트웍스'), dict(no='5', note='미상')]
    q = dict(file_key='2026-12-21_261221-139_임업', header_note='21몰딩발주건', lines=lines)
    result = group_estimate(q, CUSTOMERS)
    assert [e['manager'] for e in result['excluded']] == ['변소영','김원경','이종흠']
    assert result['orders'][0]['customer_code'] == 'A'
    assert [r['no'] for r in result['reviews']] == ['5']
    for name in ('변소영','김원경','이종흠'):
        assert len(group_estimate(dict(q, header_note='휴네트웍스 / '+name), CUSTOMERS)['excluded']) == 5


def test_unresolved_header_retries_each_line_across_estimates():
    customers = CUSTOMERS + [dict(code='X', name='특판거래처', team='특판', active=True)]
    lines = [dict(no='1', note='휴네'), dict(no='2', note='사랑종합목재'),
             dict(no='3', note='22저녁 변소영 휴네트웍스'), dict(no='4', note='')]
    for header in ('일괄몰딩발주', '특판거래처', '휴네트웍스 사랑종합목재'):
        result = group_estimate(dict(header_note=header, lines=lines), customers, {'휴네':'A'})
        assert [o['customer_code'] for o in result['orders']] == ['A', 'B']
        assert [r['no'] for r in result['reviews']] == ['4']
        assert [r['no'] for r in result['excluded']] == ['3']
