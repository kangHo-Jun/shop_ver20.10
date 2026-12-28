"""Project per-line decisions even while the Sheets connection is offline."""
import fcntl
import json
import sqlite3
from collections import defaultdict
from datetime import datetime
from orders.mac_schedule import SEOUL
from orders.source_rows import load_portions
from orders.review import read_reviews
from orders import exclusions as ex, manual_aliases as manual
from orders.customers import operational_customers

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
            groups[skip].append(dict(detail, name=name or detail['name'], stamp=stamp,
                suggestion=manual.candidate(detail.get('note','')) or
                    (manual.candidate(detail.get('header','')) if not detail.get('note','').strip() else '')))
        for skip, items in groups.items():
            view = dict(row, details=items,count=len(items),customer=customer_label([i['name'] for i in items]))
            if skip:
                reasons=[ex.MODES.get(reviews.modes.get((file,version,i['no'])),REASON) for i in items]
                view.update(status='취소',reason=' / '.join(dict.fromkeys(reasons)),at=max(i['stamp'] for i in items))
            result.append(view)
    return result


def customers_for_rules(state):
    from mac_orders import ERP
    return operational_customers(ERP,state)


def manage(state,body):
    term=body.get('term')
    if not isinstance(term,str) or not term or len(term)>40:
        raise ValueError('업체 표기를 확인하세요.')
    with (state/'worker.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        db=sqlite3.connect(state/'orders.sqlite')
        try:
            with db:
                db.execute('BEGIN IMMEDIATE')
                if body['action']=='disable' and ex.rules(db).get(term,('',))[0]!=body.get('stamp'):
                    raise ValueError('변경된 규칙입니다. 새로고침하세요.')
                ex.change(db,state,term,body['action']=='enable',datetime.now(SEOUL).isoformat(),customers_for_rules(state))
        finally:
            db.close()


def save(state, get_state, body):
    if isinstance(body,dict) and body.get('action') in ('enable','disable'):
        return manage(state,body)
    if not isinstance(body,dict) or body.get('action') not in ('name','cancel'):
        raise ValueError('처리 방식을 확인하세요.')
    selected = body.get('numbers')
    name = body.get('name','')
    cancel = body['action']=='cancel'
    mode=body.get('mode','once')
    term=body.get('term','')
    if mode not in ('once','always','duplicate','missing') or not isinstance(term,str):
        raise ValueError('취소 사유를 확인하세요.')
    term=term.strip() if mode=='always' else ''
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
                if cancel:
                    ex.setup(db)
                    targets=[i for i in row['details'] if i['no'] in selected]
                    if mode=='always' and (not ex.valid(term) or not all(
                            ex.matches(term,i.get('note','')) or ex.matches(term,i.get('header','')) for i in targets)):
                        raise ValueError('선택한 모든 행의 원본 비고에 공통으로 있는 업체명을 입력하세요.')
                    db.executemany('insert into exclusion_log values(?,?,?,?,?,?,?,?)',
                        [(file,version,i['no'],mode,term,i.get('header',''),i.get('note',''),stamp) for i in targets])
                    if mode=='always':
                        ex.change(db,state,term,True,stamp,customers_for_rules(state),[file])
                elif body.get('assign') is True:
                    customers=customers_for_rules(state)
                    c=manual.target(name,customers)
                    selected_rows=[i for i in row['details'] if i['no'] in selected]
                    keys={i.get('suggestion','') for i in selected_rows}
                    if body.get('learn',True) and len(keys)>1:
                        raise ValueError('비고가 서로 다릅니다. 같은 업체 표기끼리 선택하거나 이번만 지정하세요.')
                    alias=next(iter(keys)) if body.get('learn',True) else ''
                    if alias and any(alias not in (manual.candidate(i.get('note','')),manual.candidate(i.get('header',''))) for i in selected_rows):
                        raise ValueError('비고 표기가 변경되었습니다. 새로고침하세요.')
                    if alias and not manual.safe(alias,c['code'],customers,ex.rules(db)):
                        raise ValueError('기존 거래처 또는 제외 규칙과 겹치는 별칭입니다. 업체 표기를 다시 확인하세요.')
                    manual.record(db,file,version,selected,c['code'],alias)
                    name=c['name'].split('---')[0]
                db.executemany('insert or replace into store_reviews values(?,?,?,?,?,?)',
                               [(file,version,n,labels[n] if cancel else name.strip(),int(cancel),stamp)
                                for n in set(selected)])
        finally:
            db.close()
