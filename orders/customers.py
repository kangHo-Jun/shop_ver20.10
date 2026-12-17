"""Find customer names in estimate notes without modifying the original text."""
import json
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


def operational_customers(erp, state):
    customers = from_lookup(json.loads((erp / 'customers_lookup.json').read_text()))
    from .store_sync import SNAPSHOT
    snapshot = state / SNAPSHOT
    if snapshot.exists():
        stores = from_lookup(json.loads(snapshot.read_text())['rows'])
        codes = {c['code'] for c in stores}
        customers = [c for c in customers if c['team'] != '매장' and c['code'] not in codes] + stores
    pairs = json.loads((state / 'customer_aliases.json').read_text())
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
    return customers


def resolve(note, customers, aliases=None):
    text = normalize(note)
    matches = {}
    for short in (False, True):
        for customer in customers:
            names = customer.get('short_names', ()) if short else [customer.get('name', '')]
            names = list(names) + [name for name, code in (aliases or {}).items() if short and str(code) == str(customer['code'])]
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
