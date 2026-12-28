"""Resolve missing Youngrim codes on validated copies of intake lines."""
from collections import defaultdict
from decimal import Decimal, InvalidOperation
import hashlib
import json
import re

from google_sheet_hub import erp_code_length, shorten_estimate_code
from local_file_processor import frame_projection_code, generate_brand_color_code, generate_product_code


def normalized(name):
    return re.sub(r'[\s◈★\[\]]', '', name).casefold()


# Exact catalogue spellings for accessories sold under abbreviated source names.
CATALOG_NAMES = {
    '영림 사각 하프 풀핸들': '영림 사각 하프 풀핸들 (1면)',
    '영림 경첩-이지실버': '영림 이지경첩 실버 1조',
    '영림 풀핸들02 실버': '영림 풀핸들 02S 실버',
    '영림 에어타이트832mm이하': '영림 에어타이트 832',
    '영림 에어타이트1000mm이하': '영림 에어타이트 1000',
    '영림 YDH-023실버 도어핸들': '영림 YDH-023S실버 도어핸들',
    '영림 YDH-025실버 도어핸들': '영림 YDH-025S실버 도어핸들',
}


def proposed_code(line):
    color, item, spec = (str(line.get(k) or '').strip() for k in ('color', 'item', 'spec'))
    if not item:
        return ''
    code = generate_product_code(color, item, spec, line.get('note', ''), 'Y')
    if not code:
        prefix = generate_brand_color_code(color, 'Y', item) or 'Y'
        if item == '엣지필름':
            prefix = 'Y' + color.split('(')[0].strip().replace('PX', 'X')
        if item == '주문재':
            size = re.search(r'\d+(?:[*xX]\d+)+T?', line.get('note', ''))
            if size:
                spec = size.group()
        model = item.replace('분리형 발포문틀', 'BSD').replace('돌출10(PS,PW)', 'D10')
        code = re.sub(r'[^가-힣a-zA-Z0-9-]', '', prefix) + re.sub(r'[^가-힣a-zA-Z0-9-]', '', model + spec)
    return code if len(code) > 1 else ''


def resolve_codes(quotes, catalog):
    by_name = defaultdict(dict)
    packs = defaultdict(list)
    used = defaultdict(set)
    for code, name, *_ in catalog:
        used[code.casefold()].add(normalized(name))
        if code and erp_code_length(code) <= 20 and ',' not in code:
            by_name[normalized(name)][code] = name
            pack = re.fullmatch(r'(.+?)\s*\[1조\s*=\s*(\d+)(?:P|개)\]', name, re.I)
            if pack:
                packs[normalized(pack[1])].append((int(pack[2]), code, name))
    for quote in quotes:
        for line in quote['lines']:
            code = shorten_estimate_code(str(line.get('generated_code') or '').strip())
            if code:
                used[code.casefold()].add(normalized(line.get('generated_name', '')))

    def resolve(line):
        result = dict(line, final_code='', product_reason='', catalog_name='')
        original = str(line.get('generated_code') or '').strip()
        name = str(line.get('generated_name') or '').strip()
        if original:
            result['final_code'] = shorten_estimate_code(frame_projection_code(original, line.get('item', '')))
            if not result['final_code']:
                result['product_reason'] = '기존 코드 축약 확인 필요'
            return result
        if not name:
            result['product_reason'] = '품목명 확인 필요'
            return result
        matches = by_name.get(normalized(name)) or by_name.get(normalized(CATALOG_NAMES.get(name, name)))
        if matches:
            if len(matches) == 1:
                result['final_code'], result['catalog_name'] = next(iter(matches.items()))
            else:
                result['product_reason'] = '동일 품명 ERP 코드 복수 후보'
            return result
        variants = packs.get(normalized(name))
        if variants:
            result['product_reason'] = '포장 규격과 ERP 수량 단위 확인 필요'
            sets = re.findall(r'(?<![\d.])([1-9]\d*)\s*조(?!\w)', line.get('note') or '')
            try:
                quantity = Decimal(str(line.get('quantity', '')).replace(',', ''))
            except InvalidOperation:
                return result
            if len(sets) == 1:
                candidates = [(code, title) for size, code, title in variants
                              if size * int(sets[0]) == quantity]
                if len(candidates) == 1:
                    result['final_code'], result['catalog_name'] = candidates[0]
            return result
        raw = proposed_code(line)
        if not raw:
            result['product_reason'] = '모델·규격 확인 필요'
            return result
        code = shorten_estimate_code(raw)
        identity = normalized(name)
        if not code or used[code.casefold()] - {identity}:
            suffix = hashlib.sha256(identity.encode()).hexdigest()[:6].upper()
            stem = code or raw
            tail = stem[-5:]
            head = stem[:-5]
            while erp_code_length(head + tail + suffix) > 20:
                head = head[:-1]
            code = head + tail + suffix
        if used[code.casefold()] - {identity}:
            result['product_reason'] = '품목코드 충돌 확인 필요'
            return result
        used[code.casefold()].add(identity)
        result['final_code'] = code
        return result

    return [dict(q, lines=[resolve(line) for line in q['lines']]) for q in quotes]


def prepare_products(quotes, erp):
    if all(str(line.get('generated_code') or '').strip() for q in quotes for line in q['lines']):
        return resolve_codes(quotes, [])
    catalog = json.loads((erp / 'items_lookup.json').read_text())
    if not catalog:
        raise ValueError('ERP 품목 목록 확인 필요')
    return resolve_codes(quotes, catalog)
