"""Find customer names in estimate notes without modifying the original text."""
import json
from difflib import SequenceMatcher
from pathlib import Path
import re
import unicodedata


def normalize(value):
    value = unicodedata.normalize('NFKC', str(value or ''))
    value = re.sub(r'주식\s*회사|\(\s*주\s*\)', ' ', value)
    return re.sub(r'\s+', ' ', value).strip().casefold()


def from_lookup(rows):
    """Legacy lookup has no active-status column, so leave status unknown."""
    return [dict(code=str(r[0]), name=r[1], team=r[2], grade=r[4] if len(r) > 4 else '', active=None)
            for r in rows if len(r) >= 3]


def sheet_aliases(rows):
    rows = iter(rows)
    if not any(r == ['거래처명/1차검색', '2차검색'] for r in rows):
        raise ValueError('업체별명 헤더 확인 필요')
    return [(str(r[0]).strip(), str(r[1]).strip()) for r in rows
            if len(r) == 2 and all(str(x).strip() for x in r)]


def operational_customers(erp, state, alias_rows=None):
    customers = from_lookup(json.loads((erp / 'customers_lookup.json').read_text()))
    from .store_sync import SNAPSHOT
    snapshot = state / SNAPSHOT
    if snapshot.exists():
        stores = from_lookup(json.loads(snapshot.read_text())['rows'])
        codes = {c['code'] for c in stores}
        customers = [c for c in customers if c['team'] != '매장' and c['code'] not in codes] + stores
    pairs = json.loads((state / 'customer_aliases.json').read_text())
    if alias_rows is not None:
        live = sheet_aliases(alias_rows)
        live_terms = {normalize(short) for _, short in live}
        live_names = {normalize(name) for name, _ in live}
        # Keep locally confirmed pairs missing from both columns of the sheet.
        pairs = live + [(name, short) for name, short in pairs
                        if normalize(short) not in live_terms and normalize(name) not in live_names]
    by_name = {}
    for customer in customers:
        by_name.setdefault(normalize(customer['name']), []).append(customer)
    by_alias = {}
    for name, alias in pairs:
        if len(normalize(alias)) >= 2 and re.fullmatch(r'[\w &./+-]+', normalize(alias)):
            by_alias.setdefault(normalize(alias), set()).add(normalize(name))
    for alias, names in by_alias.items():
        targets = [c for name in names for c in by_name.get(name, [])]
        for customer in targets:
            customer.setdefault('short_names', set()).add(alias)
            if any(name not in by_name for name in names):
                customer.setdefault('ambiguous_aliases', set()).add(alias)
    decisions = state / 'confirmed_customer_lines.json'
    if decisions.exists():
        approved = json.loads(decisions.read_text())
        for customer in customers:
            customer['confirmed_lines'] = {tuple(row[:4]) for row in approved if row[4] == customer['code']}
    from .learning import apply_history
    from .manual_aliases import apply
    apply(customers, state)
    apply_history(customers, state)
    return customers


def resolve(note, customers, aliases=None):
    text = normalize(note)
    matches = {}
    for short in (False, True):
        for customer in customers:
            names = [customer.get('name', '')]
            if short:
                names = list(customer.get('short_names', ()))
                names.extend(customer.get('learned_names', ()))
                names.extend(name for name, code in (aliases or {}).items()
                             if str(code) == str(customer['code']))
            for name in names:
                term = normalize(name)
                if len(term) < 2:
                    continue
                pattern = r'(?<![\w])' + re.escape(term).replace(r'\ ', r'\s+') + r'(?![\w])'
                if re.search(pattern, text):
                    if short and term in customer.get('ambiguous_aliases', ()):
                        return dict(code=None, reason='거래처 복수 후보', candidates=[])
                    matches.setdefault(str(customer['code']), []).append(customer)
        if matches:
            break
    candidates = sorted(matches)
    if len(candidates) != 1:
        return dict(code=None, reason='거래처 미식별' if not candidates else '거래처 복수 후보', candidates=candidates)
    entries = matches[candidates[0]]
    customer = entries[0]
    if len({id(entry) for entry in entries}) > 1:
        return dict(code=None, reason='거래처 코드 중복', candidates=candidates)
    if customer.get('active') is False:
        return dict(code=None, reason='사용중단 거래처', candidates=candidates)
    return dict(code=candidates[0], reason='', customer=customer, candidates=candidates)


def store_match(note, customers, aliases=None, *, source=None):
    """Exact names, sheet aliases, then a unique abbreviated prefix."""
    stores = [c for c in customers if (c.get('team', '매장') or '').strip() == '매장']
    result = resolve(note, stores, aliases)
    if result['code'] or result['reason'] != '거래처 미식별':
        return result
    # A full non-store name must not be reinterpreted as a store prefix.
    if resolve(note, [c for c in customers if (c.get('team', '매장') or '').strip() != '매장'])['candidates']:
        return dict(code=None, reason='비매장 거래처 확인 필요', candidates=[])
    from .manual_aliases import token as leading
    key = leading(note)
    assigned = [c for c in stores if key in c.get('manual_names', ())
                and source not in c.get('manual_origins',{}).get(key,())]
    if len(assigned) == 1:
        c = assigned[0]
        return dict(code=c['code'],customer=c,candidates=[c['code']],reason='수동 지정 별칭')
    text = normalize(note)
    token = re.match(r'^(?:[가-힣]{3}\s*/\s*)?([가-힣a-z0-9]{3,})(?=\s|$)', text)
    if not token:
        return result
    term = token[1]
    hits = [c for c in stores if normalize(c['name']).replace(' ', '').startswith(term)]
    exact = [c for c in hits if normalize(c['name']).replace(' ', '') == term]
    if exact:
        if len(exact) != 1:
            return dict(code=None, reason='거래처 복수 후보', candidates=sorted({c['code'] for c in exact}))
        return resolve(exact[0]['name'], exact)
    if not hits:
        # Spelling similarity alone is a suggestion, never permission to submit.
        similar = set()
        for c in stores:
            names = [normalize(c['name']), *c.get('short_names', ())]
            for name in names:
                name = name.replace(' ', '')
                if (len(name) >= 4 and name[:2] == term[:2]
                        and SequenceMatcher(None, term, name).ratio() >= 0.85):
                    similar.add(c['code'])
        if similar:
            return dict(code=None, reason='유사 상호 확인 필요', candidates=sorted(similar))
        return result
    codes = sorted({c['code'] for c in hits})
    if len(hits) != 1:
        return dict(code=None, reason='약칭 복수 후보', candidates=codes)
    c = hits[0]
    # Require both ends of the abbreviation to be anchored in the same sheet row.
    short = [a for a in c.get('short_names', ()) if len(a) >= 2 and term.startswith(a)]
    if not short or c.get('active') is False or any(
            a in c.get('ambiguous_aliases', ()) or
            any(other is not c and a in other.get('short_names', ()) for other in stores)
            for a in short):
        return dict(code=None, reason='유사 상호 확인 필요', candidates=codes)
    return dict(code=c['code'], customer=c, candidates=codes, reason='별명 및 정식 상호 접두어 일치')
