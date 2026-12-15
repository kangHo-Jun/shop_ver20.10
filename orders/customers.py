"""Find customer names in estimate notes without modifying the original text."""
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


def resolve(note, customers, aliases=None):
    text = normalize(note)
    matches = {}
    for customer in customers:
        names = [customer.get('name', '')]
        names += [name for name, code in (aliases or {}).items() if str(code) == str(customer['code'])]
        for name in names:
            term = normalize(name)
            if len(term) < 2:
                continue
            pattern = r'(?<![\w])' + re.escape(term).replace(r'\ ', r'\s+') + r'(?![\w])'
            if re.search(pattern, text):
                matches.setdefault(str(customer['code']), []).append(customer)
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
