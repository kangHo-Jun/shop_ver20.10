import json
import os
import threading
import time
from datetime import datetime,timedelta
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from mac_orders import SHEET, STATE
from orders.intake import ignored_original
from orders.mac_schedule import SEOUL,open_now,slots
from .sync import connect,readmeta,sync,ORDERS,LINES,source

PAGE=Path(__file__).with_name('index.html')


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
        detail={}
        for v,n in db.execute('select v,remote_row from entries where tab=? order by remote_row',(LINES,)):
            r=json.loads(v)
            if n:detail.setdefault(r[3],n)
        superseded=set(m.pop('superseded',[]))
        receipts = m.pop('receipts', {})
        rows=[]
        for v,n in db.execute('select v,remote_row from entries where tab=?',(ORDERS,)):
            r=json.loads(v)
            if r[0] in superseded or ignored_original(r[1],r[2],r[0]):continue
            received = receipts.get(r[0].split('|', 1)[0], '')
            rows.append(dict(id=r[0],received_at=received,day=r[1],num=r[2],customer=r[3],count=r[5],status=r[6],reason=r[7],slip=r[8],total=r[11],
                             at=r[12],url=link(ORDERS,n) if n else None,items=link(LINES,detail[r[0]]) if r[0] in detail else None))
    finally:db.close()
    latest,attempts,events=source()
    ev=events.get('@worker',[])
    run=ev[-1] if ev else []
    return dict(rows=sorted(rows,key=lambda x:(x['received_at'],x['num'],x['at']),reverse=True),meta=m,today=t.date().isoformat(),open=open_now(t),
                next=next_tick.isoformat(),now=t.isoformat(),latest=latest.get('at'),worker=run[:2],
                active=sorted([(v[-1][0],k,v[-1][1]) for k,v in events.items() if k!='@worker' and not ignored_original(key=k) and run and run[1]=='조회 시작' and v[-1][0]>=run[0]],reverse=True)[:1],
                ordersUrl=link(ORDERS),linesUrl=link(LINES))


class Handler(BaseHTTPRequestHandler):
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
