"""Independent read-only replay. Stores decisions in the central Mac's private SQLite DB."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
from datetime import datetime

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from evaluate_store_matching import StoreMatcher, decision
from evaluation.export_store_snapshot import read_snapshot
from orders.customers import operational_customers, resolve
from orders.registration import excluded_manager, kairos_customer
from orders.intake import operational_batches
from orders.mac_schedule import SEOUL, open_now

STATE = Path.home()/'Library/Application Support/DaesanYoungrimOrders'


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False,
                                     default=sorted).encode()).hexdigest()


def baseline(note, customers):
    if excluded_manager(note) or kairos_customer(note):
        return decision('exclude', reason='오늘의집')
    result = resolve(note, customers)
    return decision('match', result['code']) if result['code'] else decision('review', reason=result['reason'])


def difference(old, new):
    if (old['status'], old['code']) == (new['status'], new['code']):
        return '동일'
    if new['status'] == 'exclude':
        return '제외 검토'
    if old['status'] == 'review' and new['status'] == 'match':
        return '보류 해소 후보'
    if old['status'] == new['status'] == 'match':
        return '거래처 변경'
    return '판정 변경'


def replay(db, quotes, customers, snapshot):
    # Include both implementations so code or lookup changes start a fresh comparison.
    root = Path(__file__).resolve().parents[1]
    revision = digest([snapshot, customers, [hashlib.sha256((root/p).read_bytes()).hexdigest()
                      for p in ('evaluation/shadow.py','evaluate_store_matching.py','orders/customers.py','orders/registration.py')]])
    matcher = StoreMatcher(snapshot['customers'], snapshot['aliases'])
    db.execute('create table if not exists decisions(revision, file_key, version, row_no, note, old, new, category, primary key(revision,file_key,version,row_no))')
    db.execute('create table if not exists runs(id integer primary key, at, revision, sources, rows_seen, rows_added, rejected)')
    added = total = 0
    for q in quotes:
        prefix = (revision, q['file_key'], q['source_sha256'])
        seen = {r[0] for r in db.execute('select row_no from decisions where revision=? and file_key=? and version=?', prefix)}
        for line in q['lines']:
            total += 1
            no = str(line['no'])
            if no in seen:
                continue
            note = line.get('note') or ''
            old, new = baseline(note, customers), matcher.predict(note)
            db.execute('insert into decisions values(?,?,?,?,?,?,?,?)', (*prefix, no, note,
                       json.dumps(old,ensure_ascii=False), json.dumps(new,ensure_ascii=False), difference(old,new)))
            added += 1
    return revision,total,added


def run(db):
    from mac_orders import ERP, sheets
    quotes, rejected = operational_batches(sheets()('견적접수!A:D'))
    customers = operational_customers(ERP,STATE)
    snapshot = read_snapshot()
    with db:
        revision,total,added = replay(db,quotes,customers,snapshot)
        db.execute('insert into runs(at,revision,sources,rows_seen,rows_added,rejected) values(?,?,?,?,?,?)',
                   (datetime.now(SEOUL).isoformat(),revision,len(quotes),total,added,len(rejected)))


def report(db, details):
    last = db.execute('select at,revision,sources,rows_seen,rows_added,rejected from runs order by id desc limit 1').fetchone()
    if not last:
        raise SystemExit('평가 실행 기록 없음')
    counts = Counter()
    changes = []
    for key,no,note,old,new,category in db.execute(
            'select file_key,row_no,note,old,new,category from decisions where revision=? order by file_key,cast(row_no as integer)',(last[1],)):
        counts[category] += 1
        if details and category != '동일':
            changes.append(dict(source=key,row=no,note=note,baseline=json.loads(old),candidate=json.loads(new),category=category))
    result = dict(last_run=last[0],sources_read=last[2],rows_read=last[3],rows_added=last[4],
                  rejected_batches=last[5],revision=last[1],revision_counts=counts)
    if details:
        result['differences'] = changes
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('run','scheduled','report'))
    parser.add_argument('--details',action='store_true')
    args = parser.parse_args()
    if args.action=='scheduled' and not open_now():
        sys.exit(0)
    os.umask(0o077)
    path = STATE/'store_matching_shadow.sqlite'
    if args.action=='report' and not path.exists():
        raise SystemExit('평가 실행 기록 없음')
    db = sqlite3.connect(path.as_uri()+'?mode=ro',uri=True) if args.action=='report' else sqlite3.connect(path,timeout=60)
    try:
        if args.action!='report':
            run(db)
        report(db,args.details)
    finally:
        db.close()
