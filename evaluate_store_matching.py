"""Offline replay of store-customer decisions; no order or ERP calls."""
import argparse
import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from orders.customers import normalize
from orders.registration import excluded_manager, kairos_customer


def decision(status, code='', reason=''):
    return {'status': status, 'code': code, 'reason': reason}


class StoreMatcher:
    def __init__(self, customers, pairs):
        self.customers = customers
        self.codes = Counter(c['code'] for c in customers)
        self.official = defaultdict(list)
        self.alias = defaultdict(list)
        for c in customers:
            self.official[normalize(c['name'])].append(c)
        for name, short in pairs:
            if short and name:
                # Keep unlinked and ambiguous aliases visible to the decision.
                self.alias[normalize(short)].extend(self.official.get(normalize(name), [None]))
        self.patterns = [
            [(re.compile(r'(?<!\w)' + re.escape(term) + r'(?!\w)'), entries)
             for term, entries in index.items() if len(term) >= 2]
            for index in (self.official, self.alias)
        ]

    def predict(self, note):
        if excluded_manager(note) or kairos_customer(note):
            return decision('exclude', reason='오늘의집')
        text = normalize(note)
        for patterns in self.patterns:
            hits = [entry for pattern, entries in patterns if pattern.search(text) for entry in entries]
            if not hits:
                continue
            if None in hits or len({c['code'] for c in hits}) != 1:
                return decision('review', reason='미연결 또는 복수 후보')
            c = hits[0]
            if self.codes[c['code']] != 1 or not c['team'].strip() or c.get('active') is False:
                return decision('review', reason='중복 코드·팀 미상·사용 중단')
            if c['team'].strip() != '매장':
                return decision('exclude', reason='비매장')
            return decision('match', c['code'], '매장 코드 확정')
        return decision('review', reason='거래처 미식별')


def evaluate(snapshot, cases):
    matcher = StoreMatcher(snapshot['customers'], snapshot['aliases'])
    counts = Counter()
    errors = []
    matrix = defaultdict(Counter)
    ids = set()
    for case in cases:
        expected = case['status']
        code = case.get('code', '')
        if expected not in {'match', 'review', 'exclude'} or bool(code) != (expected == 'match'):
            raise ValueError('정답 상태 및 코드 확인: ' + case['id'])
        if case['id'] in ids:
            raise ValueError('중복 사례 ID: ' + case['id'])
        ids.add(case['id'])
        p = matcher.predict(case['note'])
        correct = (p['status'], p['code']) == (expected, code)
        matrix[expected][p['status']] += 1
        counts['correct'] += correct
        counts['predicted_matches'] += p['status'] == 'match'
        counts['expected_matches'] += expected == 'match'
        counts['correct_matches'] += correct and expected == 'match'
        counts['wrong_automatic'] += not correct and p['status'] == 'match'
        counts['wrong_exclusions'] += not correct and p['status'] == 'exclude'
        if not correct:
            errors.append(dict(id=case['id'], expected=[expected, code], predicted=p))
    def ratio(n, d):
        return n / d if d else None
    passed = bool(cases) and not errors and set(matrix) == {'match','exclude','review'}
    return dict(cases=len(cases), counts=dict(counts), matrix=dict(matrix),
                precision=ratio(counts['correct_matches'], counts['predicted_matches']),
                recall=ratio(counts['correct_matches'], counts['expected_matches']),
                passed=passed, errors=errors)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('snapshot', type=Path)
    parser.add_argument('cases', type=Path)
    args = parser.parse_args()
    blobs = [p.read_bytes() for p in (args.snapshot, args.cases)]
    result = evaluate(*(json.loads(b) for b in blobs))
    result['sha256'] = dict(zip(('snapshot','cases'), [hashlib.sha256(b).hexdigest() for b in blobs]))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
