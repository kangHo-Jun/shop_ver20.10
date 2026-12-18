"""Project per-line decisions even while the Sheets connection is offline."""
import fcntl
import json
import sqlite3
from collections import defaultdict
from datetime import datetime
from orders.mac_schedule import SEOUL
from orders.source_rows import load_portions
from orders.review import read_reviews

REASON = '매장 외 거래처 · 수동 취소'


def customer_label(names):
    unique = list(dict.fromkeys(names))
    if not unique or unique == ['']:
        return ''
    if len(unique) == 1:
        return unique[0]
    return '여러 거래처 · 행별 확인'


def display(parts, state):
    reviews = read_reviews(state)
    result = []
    for row in parts:
        if not row.get('details'):
            result.append(row)
            continue
        file, version, _ = row['id'].split('|')
        notes = reviews.get((file, version), {})
        groups = defaultdict(list)
        for detail in row['details']:
            name, skip, stamp = notes.get(detail['no'], ('',False,''))
            groups[skip].append(dict(detail, name=name or detail['name'], stamp=stamp))
        for skip, items in groups.items():
            view = dict(row, details=items,count=len(items),customer=customer_label([i['name'] for i in items]))
            if skip:
                view.update(status='취소',reason=REASON,at=max(i['stamp'] for i in items))
            result.append(view)
    return result


def save(state, get_state, body):
    if not isinstance(body,dict) or body.get('action') not in ('name','cancel'):
        raise ValueError('처리 방식을 확인하세요.')
    selected = body.get('numbers')
    name = body.get('name','')
    cancel = body['action']=='cancel'
    if (not isinstance(selected,list) or not selected or not all(isinstance(n,str) for n in selected)
            or not isinstance(name,str) or len(name)>80 or (not cancel and not name.strip())
            or name.strip().startswith(('=','+','-','@')) or any(ord(c)<32 for c in name)):
        raise ValueError('거래처명과 선택한 품목을 확인하세요.')
    with (state/'worker.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        row = next((x for x in get_state()['rows'] if x['id']==body.get('id')
                    and x['status']=='보류' and x.get('details') and not x['slip']),None)
        if not row or row['details'] != body.get('details'):
            raise ValueError('처리 내역이 변경됐습니다. 새로고침 후 확인하세요.')
        file, version, token = row['id'].split('|')
        labels = {i['no']:i['name'] for i in row['details']}
        if token!='미식별' or not set(selected)<=labels.keys():
            raise ValueError('거래처 미확정 행만 처리할 수 있습니다.')
        db=sqlite3.connect(state/'orders.sqlite')
        try:
            with db:
                db.execute('BEGIN IMMEDIATE')
                for (f,v,_), portions in load_portions(db).items():
                    if (file,version)==(f,v) and any(set(selected).intersection(nums) for _,nums in portions):
                        raise ValueError('전송 이력이 있는 품목입니다. 다시 확인하세요.')
                db.execute('''create table if not exists store_reviews(
                    file text,version text,no text,name text,canceled integer,stamp text,
                    primary key(file,version,no))''')
                stamp = datetime.now(SEOUL).isoformat(timespec='microseconds')
                db.executemany('insert or replace into store_reviews values(?,?,?,?,?,?)',
                               [(file,version,n,labels[n] if cancel else name.strip(),int(cancel),stamp)
                                for n in set(selected)])
        finally:
            db.close()
