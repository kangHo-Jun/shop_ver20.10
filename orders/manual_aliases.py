"""User-selected ERP codes, scoped to immutable source lines and verified note labels."""
from collections import defaultdict
from contextlib import closing
import re
import sqlite3

from . import exclusions as ex
from .customers import normalize
from .registration import excluded_manager, kairos_customer, store_exclusion


def eligible(c):
    return (c.get('team') == '매장' and c.get('active') is not False
            and not re.search('폐업|사용중단|사용안함|기타매출처', c['name']))


def target(name, customers):
    text = name.strip()
    exact = [c for c in customers if text in (c['code'], c['name'].split('---')[0].strip())]
    matches = exact or [c for c in customers if normalize(text) in
                        {normalize(c['name'].split('---')[0]), *c.get('short_names', ())}]
    if len(matches) != 1 or not eligible(matches[0]):
        raise ValueError('사용 중인 매장 거래처의 정확한 상호 또는 ERP 코드를 입력하세요.')
    return matches[0]


def token(note):
    return normalize(ex.clean(note)).split(' ')[0]


def candidate(note):
    key = token(note)
    if (not re.fullmatch('[가-힣a-z][가-힣a-z0-9]{1,39}', key) or not ex.valid(key)
            or excluded_manager(note) or kairos_customer(note) or store_exclusion(note)
            or re.search('현장|가공|발주|견적|주문|가스켓|포장|변경|유리|안방|주방|거실|현관|욕실|입구|배송|식기|타공|도어|손잡이|센터좌|센터우|저녁|^매장$', key)):
        return ''
    return key


def safe(term, code, customers, exclusions):
    if not term or any(ex.matches(t, term) for t in exclusions):
        return False
    for c in customers:
        if term in c.get('ambiguous_aliases', ()):
            return False
        if c['code'] == code:
            continue
        if (normalize(c['name'].split('---')[0]).replace(' ', '') == term
                or any(term in c.get(k, ()) for k in ('short_names','learned_names','manual_names'))):
            return False
    return True


def record(db, file, version, numbers, code, term):
    db.execute('''create table if not exists manual_assignments(
        file,version,no,code,term,primary key(file,version,no))''')
    db.executemany('insert or replace into manual_assignments values(?,?,?,?,?)',
                   [(file, version, n, code, term) for n in numbers])


def assignments(db):
    if not ex.has(db, 'manual_assignments'):
        return []
    return db.execute('''select file,version,no,code,term from manual_assignments
                         join store_reviews using(file,version,no) where canceled=0''').fetchall()


def apply(customers, state):
    links = defaultdict(set)
    origins = defaultdict(set)
    active = {}
    by_code = {c['code']:c for c in customers}
    path = state/'orders.sqlite'
    if path.exists():
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro', uri=True)) as db:
            db.execute('begin')
            active = ex.rules(db)
            for file, version, no, code, term in assignments(db):
                origins[term].add(file)
                if code in by_code:
                    by_code[code].setdefault('assigned_lines',set()).add((file,version,no))
                if term:
                    links[term].add(code)
    stores = {c['code']: c for c in customers if eligible(c)}
    # Previously confirmed immutable lines. Do not generalize unrelated one-off labels.
    for code, c in stores.items():
        for _, _, _, note in c.get('confirmed_lines', ()):
            term = candidate(note)
            if term and term in c.get('short_names', ()):
                links[term].add(code)
    for term, codes in links.items():
        if len(codes) != 1:
            continue
        code = next(iter(codes))
        if code not in stores:
            continue
        # The planner already resolves the two identical 오디 legal names by ERP code.
        odi = (term == '오디' and code == '5638102304' and stores[code]['name'] == '(주)오디'
               and {c['code'] for c in customers if normalize(c['name']) == term}
               == {'5638102304','7121102539'} and not any(ex.matches(t,term) for t in active))
        if odi or safe(term, code, customers, active):
            stores[code].setdefault('manual_names',set()).add(term)
            stores[code].setdefault('manual_origins',{})[term] = origins[term]
