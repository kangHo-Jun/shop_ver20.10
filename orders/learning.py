"""Rebuild verified store aliases from active order history. No ERP writes."""
from collections import defaultdict
from contextlib import closing
import json
import re
import sqlite3

from .customers import normalize
from .registration import excluded_manager, kairos_customer, store_exclusion

TAB = '매장거래처학습'
HEADER = ['ERP 거래처코드', '매장 거래처명', '확인된 비고 별칭', '정찰제 등급', '전표 수',
          '최근 전표의 견적번호', '최근 ERP 전표', '적용 기준']


def history(db):
    ignored = {k: set(json.loads(v)) for k, v in db.execute(
        "select k,v from meta where k in ('superseded','inactive_lines')")}
    orders, lines = {}, []
    for tab, key, value in db.execute("select tab,k,v from entries where tab in ('주문처리현황','주문품목상세')"):
        if tab == '주문처리현황':
            if key not in ignored.get('superseded', ()):
                orders[key] = json.loads(value)
        elif key not in ignored.get('inactive_lines', ()):
            lines.append(json.loads(value))
    return orders, lines


def learn(customers, orders, lines):
    stores = {}
    owners = defaultdict(set)
    for c in customers:
        code = c['code']
        name = normalize(c['name']).replace(' ', '')
        for term in c.get('short_names', ()):
            owners[term].add(code)
        for n in range(3, len(name)+1):
            owners[name[:n]].add(code)
        if c.get('team') == '매장' and c.get('active') is not False and not re.search('폐업|사용중단|사용안함', name):
            stores[code] = c

    evidence, slips, latest = defaultdict(set), defaultdict(set), {}
    for row in lines:
        order = orders.get(row[3])
        if not order or order[6] not in ('등록 완료', '기존 전표 확인') or not order[8]:
            continue
        code = str(order[4])
        if code not in stores or row[7] != code or row[21] != order[8] or row[19] != order[6]:
            continue
        slip = order[8]
        slips[code].add(slip)
        day, _, number = slip.partition('-')
        latest[code] = max(latest.get(code, ()), (day, number.zfill(8), order[2], slip))
        # A manual decision has its own alias scope, including once-only decisions.
        if (*row[3].split('|')[:2],str(row[4])) in stores[code].get('assigned_lines',()):
            continue
        note = (row[5] or '').strip()
        if not note or excluded_manager(note) or kairos_customer(note) or store_exclusion(note):
            continue
        # Never promote a site, an employee, a one-off assignment or a catch-all account.
        note = re.sub(r'^(?:김은선|두현숙|강덕훈)\s*/\s*', '', note)
        term = normalize(note).partition(' ')[0]
        if re.fullmatch('[가-힣a-z][가-힣a-z0-9]{2,}', term):
            evidence[term].add(code)

    learned = defaultdict(set)
    for term, codes in evidence.items():
        if len(codes) != 1 or owners[term] != codes:
            continue
        code = next(iter(codes))
        c = stores[code]
        full = normalize(c['name'])
        if ('기타매출처' not in full and term != full and full.replace(' ', '').startswith(term)
                and term not in c.get('ambiguous_aliases', ())):
            if not any(other['code'] != code and term in other.get('manual_names',()) for other in customers):
                learned[code].add(term)
    table = [HEADER]
    manual = {k for k,c in stores.items() if c.get('manual_names')}
    for code in sorted(set(slips) | manual, key=lambda k: stores[k]['name']):
        c = stores[code]
        name = c['name'].split('---')[0]
        aliases = ', '.join(sorted(set(learned.get(code, ())) | c.get('manual_names',set())))
        mode = '기존 담당자 규칙' if '기타매출처' in name else ('상호 및 별칭' if aliases else '기존 매칭 기준')
        if code in manual:
            mode = '수동 지정 · ' + ', '.join(sorted(c['manual_names']))
        table.append([code, name, aliases, c.get('grade', ''), len(slips[code]), *latest.get(code, ('','','',''))[2:], mode])
    return learned, table


def apply_history(customers, state):
    path = state / 'dashboard.sqlite'
    if not path.exists():
        return
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro', uri=True)) as db:
        if db.execute("select count(*) from sqlite_master where type='table' and name in ('entries','meta')").fetchone()[0] != 2:
            return
        db.execute('BEGIN')
        learned, _ = learn(customers, *history(db))
    for c in customers:
        if c['code'] in learned:
            c['learned_names'] = learned[c['code']]
