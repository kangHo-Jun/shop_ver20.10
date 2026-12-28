import json
import os
import sqlite3
import threading
from .review import display, save
from orders import exclusions as ex
import time
from datetime import datetime,timedelta
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from mac_orders import SHEET, STATE
from orders.intake import ignored_original
from orders.mac_schedule import SEOUL,open_now,slots
from .sync import connect,readmeta,sync,ORDERS,LINES,source

PAGE=Path(__file__).with_name('index.html')


def source_numbers(row, by_order):
    """Original estimate NO, scoped to this view after partial cancellation."""
    numbers = ([d['no'] for d in row['details']] if row.get('details')
               else by_order.get(row['id'], []))
    if not numbers or len(numbers) != row['count'] or len(set(numbers)) != len(numbers):
        return ''
    if not all(n.isascii() and n.isdecimal() and len(n) < 10 and str(int(n)) == n for n in numbers):
        return ', '.join(numbers)
    ranges = []
    for number in sorted(map(int, numbers)):
        if ranges and number == ranges[-1][1] + 1:
            ranges[-1][1] = number
        else:
            ranges.append([number, number])
    return ', '.join(str(a) if a == b else f'{a}~{b}' for a,b in ranges)


def state():
    t=datetime.now(SEOUL);next_tick=t.replace(second=0,microsecond=0)+timedelta(minutes=1)
    while next_tick.hour*60+next_tick.minute not in slots(next_tick.weekday()) or not open_now(next_tick):
        next_tick+=timedelta(minutes=1)
    db=connect()
    try:
        m=readmeta(db);g=m.get('gids',{})
        if ignored_original(key=m.get('last_source')):m['last_source']=None
        base='https://docs.google.com/spreadsheets/d/'+SHEET+'/edit'
        def link(tab,n=None):
            return base+'#gid='+str(g[tab])+('&range=A'+str(n) if n else '') if tab in g else None
        inactive=set(m.pop('inactive_lines',[]))
        numbers={}
        detail={}
        held={}
        superseded=set(m.pop('superseded',[]))
        for v,n in db.execute('select v,remote_row from entries where tab=? order by remote_row',(LINES,)):
            r=json.loads(v)
            if r[0] in inactive or r[19].startswith('이전 기록'): continue
            numbers.setdefault(r[3],[]).append(str(r[4]))
            if n:detail.setdefault(r[3],n)
            if r[19]=='보류' and r[3].endswith('|미식별') and not r[21]:
                held.setdefault(r[3],[]).append(dict(no=str(r[4]),name=r[6],note=r[5],item=r[10]))
        receipts = m.pop('receipts', {})
        headers=m.pop('source_headers',{})
        rows=[]
        for v,n in db.execute('select v,remote_row from entries where tab=?',(ORDERS,)):
            r=json.loads(v)
            if r[0] in superseded or ignored_original(r[1],r[2],r[0]):continue
            received = receipts.get(r[0].split('|', 1)[0], '')
            details=held.get(r[0],[])
            if r[6]!='보류' or len(details)!=r[5] or r[8] or r[7]=='지정 보류 견적':
                details=[]
            for item in details:
                item['header']=headers.get(r[0].rsplit('|',1)[0],'')
            rows.append(dict(details=details,id=r[0],received_at=received,day=r[1],num=r[2],customer=r[3],count=r[5],status=r[6],reason=r[7],slip=r[8],total=r[11],
                             at=r[12],url=link(ORDERS,n) if n else None,items=link(LINES,detail[r[0]]) if r[0] in detail else None))
    finally:db.close()
    rows=display(rows,STATE)
    for row in rows:
        row["sourceNos"]=source_numbers(row,numbers)
    latest,attempts,events=source()
    evidence,active_rules=ex.snapshot(STATE)
    options={x['term']:x for x in m.pop('exclusion_choices',[])}
    for term in active_rules:
        options.setdefault(term,dict(term=term,count=1,files=1,status='자동 제외'))
    for term,x in options.items():
        x['active']=term in active_rules
        x['stamp']=active_rules.get(term,('',))[0]
        if '충돌' not in x['status']:
            x['status']='자동 제외' if x['active'] else '검토 후보'
        x['examples']=list(dict.fromkeys(f.split('_')[1] if '_' in f else f
                           for f,v,n,mode,t,*_ in evidence if ex.supports(term,t)))[:3]
    ev=events.get('@worker',[])
    run=ev[-1] if ev else []
    return dict(rows=sorted(rows,key=lambda x:(x['received_at'],x['num'],x['at']),reverse=True),meta=m,today=t.date().isoformat(),open=open_now(t),
                next=next_tick.isoformat(),now=t.isoformat(),latest=latest.get('at'),worker=run[:2],
                active=sorted([(v[-1][0],k,v[-1][1]) for k,v in events.items() if k!='@worker' and not ignored_original(key=k) and run and run[1]=='조회 시작' and v[-1][0]>=run[0]],reverse=True)[:1],
                exclusionsUrl=link(ex.TAB),exclusionRows=len(evidence),rules=list(options.values()),
                ordersUrl=link(ORDERS),linesUrl=link(LINES))


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path!='/api/review':
            return self.send_error(404)
        host=self.headers.get('Host','')
        if (host not in {f'{h}:{self.server.server_port}' for h in ('127.0.0.1','localhost')}
                or self.headers.get('Origin')!='http://'+host
                or self.headers.get_content_type()!='application/json'):
            return self.send_error(403)
        try:
            length=int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 524288:
                return self.send_error(413)
            save(STATE,state,json.loads(self.rfile.read(length)))
            status,msg=200,'저장했습니다.'
        except BlockingIOError:
            status,msg=409,'자동 등록 작업 중입니다. 잠시 후 다시 시도하세요.'
        except ValueError as e:
            status,msg=409,str(e)
        except (sqlite3.Error,OSError):
            status,msg=503,'저장하지 못했습니다. 다시 확인하세요.'
        body=json.dumps(dict(message=msg),ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header('Content-Type','application/json')
        self.send_header('Content-Length',str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path=='/':body=PAGE.read_bytes();mime='text/html'
        elif self.path=='/api/state':body=json.dumps(state(),ensure_ascii=False).encode();mime='application/json'
        else:self.send_error(404);return
        self.send_response(200);self.send_header('Content-Type',mime+'; charset=utf-8');self.send_header('Cache-Control','no-store')
        self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
    def log_message(self,*args):pass


def background():
    while True:
        try:sync()
        except Exception as exc:print('동기화 지연',type(exc).__name__,flush=True)
        time.sleep(90)


if __name__=='__main__':
    os.umask(0o077);STATE.mkdir(parents=True,exist_ok=True)
    srv=ThreadingHTTPServer(('127.0.0.1',5083),Handler)
    threading.Thread(target=background,daemon=True).start()
    srv.serve_forever()
