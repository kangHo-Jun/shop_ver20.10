"""Build a review-only grouping from one preserved estimate."""
from .customers import resolve, normalize, store_match
from .registration import excluded_manager, kairos_customer, order_defaults, store_exclusion


# Partial release approved for this immutable estimate revision only.
_PARTIAL_VERSION = '892e2d8325922741fd50d0a377c5a2c7e443c2232750e380ff59945fe9734cb8'
_CONFIRMED_HELD_CODES = {
    '10': '(2)700영연동용피봇',
    '55': '(2)700영에어타832',
    '56': '(2)700영에어타1000',
}
_APPROVED_ROWS = {
    '3780702439': {2, 3, 4, 5, 6, 8}, '1080867903-001': {11, 28, 29},
    '5627800282': {30, 31}, '4054500486': {46}, '7601302513': {47, 48},
    '1388130716': set(range(50, 55)),
}


def group_estimate(quote, customers, aliases=None, portions=None):
    orders = {}
    reviews = []
    excluded = []
    held_items = []

    def add_line(customer, line):
        code = customer['code']
        if code not in orders:
            orders[code] = dict(customer_code=code, customer=customer, registration=order_defaults(), lines=[])
        orders[code]['lines'].append(dict(line))

    def match_customer(note, confirmed=None):
        result = store_match(note, confirmed or customers, aliases, source=quote.get('file_key'))
        # 업체별명 A18:B18. Both ERP names normalize to 오디.
        if (not confirmed and result.get('reason') == '거래처 복수 후보'
                and set(result['candidates']) == {'5638102304', '7121102539'}
                and '오디' in normalize(note).split()):
            preferred = [c for c in customers if c['code'] == '5638102304'
                         and c['name'] == '(주)오디' and c.get('team') == '매장']
            if len(preferred) == 1:
                result = resolve(note, preferred)
        return result

    header = (quote.get('header_note') or '').strip()
    header_exclusion = store_exclusion(header)
    if excluded_manager(header) or kairos_customer(header) or '오늘의집' in header.replace(' ', ''):
        header_exclusion = '상단 비고 오늘의집 제외'
    # These headers describe the request, so the customer comes from each line.
    compact = ''.join(header.split())
    quote_only = any(name + '/견적건' in compact for name in ('김은선', '강덕훈', '두현숙'))
    from . import exclusions as ex
    terms = quote.get('exclusion_terms',())
    blocked = ex.conflicting_terms(terms,customers)
    terms = [t for t in terms if t not in blocked]
    common = match_customer(header) if header and not (quote_only or header_exclusion) else None
    partial = (quote.get('file_key') == '2026-12-16_261216-035_산업'
               and quote.get('source_sha256') == _PARTIAL_VERSION)
    # A prior submission owns its source rows even if aliases change later.
    saved = {}
    for (file_key, version, code), batches in (portions or {}).items():
        if (file_key, version) != (quote.get('file_key'), quote.get('source_sha256')):
            continue
        customer = next((c for c in customers if c['code'] == code), None)
        for _, numbers in batches:
            for number in numbers:
                saved[number] = customer
    for line in quote['lines']:
        number = str(line['no'])
        if number in saved:
            customer = saved[number]
            if customer is None:
                reviews.append(dict(no=line['no'], note=line.get('note', ''), reason='기등록 거래처 확인 필요', candidates=[]))
            else:
                add_line(customer, line)
            continue
        if (quote.get('file_key'), quote.get('source_sha256')) in {
            ('2026-12-18_261218-215_산업', '81237b5dacb8e3767141219b6b164d54207921c501373fd4526dee8ddee10dcb'),
            ('2026-12-18_261218-216_산업', 'f1372b69109af1a8f4bb1d81ca2a06ee7a11a9026db6418a9a6baa87a060a682'),
        }:
            excluded.append(dict(line, manager='김원경', reason='상단 비고 김원경 · 오늘의집 담당 건으로 제외'))
            continue
        if (quote.get('file_key') == '2026-12-16_261216-135_임업'
                and quote.get('source_sha256') == 'dc8ab2cf5743c70e930bdd21116abbfced2a02957d0e8699bdb3fc5b45fc5c07'):
            excluded.append(dict(line, manager=None, reason='업체명 미기재 · 사용자 지정 제외'))
            continue
        if (quote.get('file_key') == '2026-12-16_261216-445_산업'
                and quote.get('source_sha256') == '43f4d97deecec5a22f2d7759719fd0ea1a3c1045440cc49a88aba576241c9559'
                and number in {'27', '75', '76', '77', '78', '79', '80', '81', '82'}):
            excluded.append(dict(line, manager=None, reason='업체명 미기재 · 사용자 지정 제외'))
            continue
        if (quote.get('file_key') == '2026-12-16_261216-152_임업'
                and quote.get('source_sha256') == 'cd4916209e8cb7640a71a520f61ec4650e42dc3c2f863ae7e4f97119e865b38d'
                and number in {'5', '6'}):
            excluded.append(dict(line, manager=None, reason='중복 제외 · 기존 전표 2026/12/11-21 유지',
                                 duplicate_customer='6186600277', duplicate_name='신흥목재'))
            continue
        manager = excluded_manager(line.get('note'))
        note_words = (line.get('note') or '').split()
        if (quote.get('file_key') == '2026-12-16_261216-035_산업' and str(line.get('no')) == '57'
                and note_words[:1] == ['네스예안방']):
            excluded.append(dict(line, manager=None, reason='사용자 지정 매장 등록 제외'))
            continue
        if kairos_customer(line.get('note')):
            excluded.append(dict(line, manager=manager, reason='오늘의집 고객 카이로스 제외'))
            continue
        if manager:
            excluded.append(dict(line, manager=manager, reason='오늘의집 담당 건으로 제외'))
            continue
        reason = header_exclusion or store_exclusion(line.get('note'))
        if reason:
            excluded.append(dict(line, manager=None, reason=reason))
            continue
        assigned = quote.get('manual_codes',{}).get(number)
        if assigned:
            from .manual_aliases import eligible
            matches = [c for c in customers if c['code']==assigned and eligible(c)]
            if len(matches)==1:
                add_line(matches[0],line)
            else:
                reviews.append(dict(no=line['no'],note=line.get('note',''),reason='수동 지정 매장 거래처 확인 필요',candidates=[]))
            continue
        identity = (quote.get('file_key'), quote.get('source_sha256'), str(line.get('no')), line.get('note'))
        confirmed = [c for c in customers if identity in c.get('confirmed_lines', ())]
        result = common
        if not common or not common['code']:
            result = match_customer(line.get('note', ''), confirmed)
            if common and result['reason'] == '거래처 미식별':
                result = common
        if terms and result['reason'] in ('거래처 미식별','비매장 거래처 확인 필요'):
            term = next((t for t in terms if ex.matches(t,header) or ex.matches(t,line.get('note'))),None)
            if term:
                excluded.append(dict(line,manager=None,reason='매장제외학습 · '+term))
                continue
        if quote_only and result['reason'] in ('거래처 미식별', '비매장 거래처 확인 필요'):
            excluded.append(dict(line, manager=None, reason='견적 전용 건 · 매장 거래처 없음'))
            continue
        from_header = result is common
        if result['reason'] == '유사 상호 확인 필요':
            suggestions = sorted({c['name'] for c in customers if c['code'] in result['candidates']})
            result = dict(result, reason='유사 상호 확인 필요 · ' + ', '.join(suggestions[:3]))
        if from_header and not result['code']:
            result = dict(result, reason='상단 비고 ' + result['reason'] + ' · ' + header)
        if result['code'] is None:
            reviews.append(dict(no=line.get('no'), note=line.get('note', ''), reason=result['reason'], candidates=result['candidates']))
            continue
        code = result['code']
        if partial and int(line['no']) in {7, 9, 10, 55, 56}:
            confirmed_code = _CONFIRMED_HELD_CODES.get(str(line['no']), '')
            reason = 'ERP 품목코드 확정 · 미전송' if confirmed_code else '원본 품목코드 미기재'
            held_items.append(dict(line, customer=result['customer'], confirmed_code=confirmed_code, reason=reason))
            continue
        if partial and int(line['no']) not in _APPROVED_ROWS.get(code, set()):
            reviews.append(dict(no=line['no'], note=line.get('note'), reason='부분 등록 승인 범위 외', candidates=[code]))
            continue
        add_line(result['customer'], line)
    status = '미리보기' if orders else '등록대상없음'
    if not quote['lines'] or (reviews and not orders):
        status = '확인필요'
    if partial and {code: {int(l['no']) for l in o['lines']} for code, o in orders.items()} != _APPROVED_ROWS:
        status = '확인필요'
    return dict(file_key=quote.get('file_key'), orders=list(orders.values()), reviews=reviews,
                excluded=excluded, held_items=held_items, status=status)


def calculate_unit_price(unit_price, grade):
    """Preview unit price in won. Extra grade annotations do not change the multiplier."""
    import re
    from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

    grades = set(re.findall(r'(?<!\d)([123])\s*단가', str(grade or '')))
    if len(grades) != 1:
        raise ValueError('정찰제 등급 확인필요')
    try:
        unit = Decimal(str(unit_price).replace(',', '').strip())
    except InvalidOperation as exc:
        raise ValueError('영림 단가 확인필요') from exc
    if not unit.is_finite() or unit < 0:
        raise ValueError('영림 단가 확인필요')
    multiplier = {'1': Decimal('1.027'), '2': Decimal('1.16'), '3': Decimal('1.25')}[grades.pop()]
    return int((unit * multiplier).quantize(Decimal('1E2'), rounding=ROUND_HALF_UP))


def preview_prices(grouped):
    """Add provisional unit prices to customer groups, preserving source fields."""
    import copy
    result = copy.deepcopy(grouped)
    for order in result['orders']:
        order['price_status'] = '미리보기'
        for line in order['lines']:
            try:
                line['preview_unit_price'] = calculate_unit_price(line.get('unit_price', ''), order['customer'].get('grade', ''))
            except ValueError as exc:
                order['price_status'] = '확인필요'
                line['price_review_reason'] = str(exc)
    return result
