"""Local observations for the read-only dashboard. Never invoke ERP from here."""
import json
import sqlite3
from datetime import datetime
from .mac_schedule import SEOUL


def record(state, key, stage, data=None):
    try:
        with sqlite3.connect(state/'workflow.sqlite', timeout=1) as db:
            db.execute('create table if not exists events(id integer primary key, at text, k text, stage text, data text)')
            value = json.dumps(data or {},ensure_ascii=False,sort_keys=True)
            last = db.execute('select stage,data from events where k=? order by id desc limit 1',(key,)).fetchone()
            if last != (stage,value) or key == '@worker':
                db.execute('insert into events(at,k,stage,data) values(?,?,?,?)',
                           (datetime.now(SEOUL).isoformat(timespec='seconds'), key, stage, value))
    except (OSError,sqlite3.Error) as exc:
        print('대시보드 이력 기록 지연', type(exc).__name__, flush=True)



def preserve(state, quotes):
    try:
        with sqlite3.connect(state/'workflow.sqlite', timeout=2) as db:
            db.execute('create table if not exists sources(k,v,p,primary key(k,v))')
            db.executemany('insert or ignore into sources values(?,?,?)',
                           [(q['file_key'],q['source_sha256'],json.dumps(q,ensure_ascii=False)) for q in quotes])
    except sqlite3.Error as exc:
        print('대시보드 원본 기록 지연',type(exc).__name__,flush=True)
