"""Project ERP results into two Google Sheets tabs; no ERP write access here."""
import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from mac_orders import ERP, SHEET, STATE
from orders.mac_schedule import SEOUL
from orders import exclusions as ex
from orders.learning import TAB, HEADER, history, learn
from orders.customers import operational_customers
from orders.source_rows import load_portions
from orders.intake import operational_batches, ignored_original
from .history import OH,LH,ORDERS,LINES,records

DB=STATE/'dashboard.sqlite'


def now():
    return datetime.now(SEOUL).isoformat(timespec='seconds')


def connect():
    db=sqlite3.connect(DB,timeout=12)
    db.execute('create table if not exists entries(tab,k,v,remote_row integer,primary key(tab,k))')
    db.execute('create table if not exists meta(k primary key,v)')
    return db


def meta(db,k,value):
    db.execute('insert or replace into meta values(?,?)',(k,json.dumps(value,ensure_ascii=False)))


def readmeta(db):
    return {k:json.loads(v) for k,v in db.execute('select k,v from meta')}


def receipt_times(rows, file_keys, previous):
    """Keep the first Windows archive time for each estimate, including batch uploads."""
    receipts = dict(previous)
    for row in rows:
        if len(row) < 3 or not row[0]:
            continue
        try:
            if isinstance(row[0], (int, float)):
                stamp = datetime(1899, 12, 30) + timedelta(days=row[0])
            else:
                stamp = datetime.fromisoformat(str(row[0]))
        except (ValueError, OverflowError):
            continue
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=SEOUL)
        at = stamp.astimezone(SEOUL).isoformat(timespec='seconds')
        for name in str(row[2]).split(','):
            key = name.strip()
            if key in file_keys:
                receipts[key] = min(at, receipts.get(key, at))
    return receipts


def source():
    latest_path=STATE/'latest.json'
    latest=json.loads(latest_path.read_text()) if latest_path.exists() else {}
    attempts={}
    if (STATE/'orders.sqlite').exists():
        with sqlite3.connect((STATE/'orders.sqlite').as_uri()+'?mode=ro',uri=True) as d:
            attempts={k:(v,s,n) for k,v,s,n in d.execute('select id,version,status,slip from attempts')}
    events={}
    if (STATE/'workflow.sqlite').exists():
        with sqlite3.connect((STATE/'workflow.sqlite').as_uri()+'?mode=ro',uri=True) as d:
            for t,k,s,p in d.execute('select at,k,stage,data from events order by id'):
                events.setdefault(k,[]).append((t,s,json.loads(p)))
    return latest,attempts,events


def sync():
    from gsheet import session,API
    db=connect()
    try:
        client=session()
        url=f'{API}/{SHEET}'
        def call(method,path,**args):
            r=client.request(method,url+path,timeout=40,**args);r.raise_for_status();return r.json()
        raw=call('GET','/values/견적접수!A:D').get('values',[])
        quotes,rejected=operational_batches(raw)
        latest,attempts,events=source()
        last_source=quotes[-1]['file_key'] if quotes else None
        if (STATE/'workflow.sqlite').exists():
            with sqlite3.connect((STATE/'workflow.sqlite').as_uri()+'?mode=ro',uri=True) as d:
                if d.execute("select 1 from sqlite_master where name='sources'").fetchone():
                    current={(q['file_key'],q['source_sha256']):q for q in quotes}
                    for k,v,p in d.execute('select k,v,p from sources'):
                        q=json.loads(p)
                        if not ignored_original(q.get("estimate_date"),q.get("estimate_number"),k):
                            current.setdefault((k,v),q)
                    quotes=list(current.values())
        ex.backfill(STATE,quotes)
        from orders.product_codes import prepare_products
        quotes = prepare_products(quotes, ERP)
        alias_rows = call('GET', '/values/업체별명!A:B').get('values', [])
        customers=operational_customers(ERP, STATE, alias_rows)
        portions={}
        if (STATE/'orders.sqlite').exists():
            with sqlite3.connect((STATE/'orders.sqlite').as_uri()+'?mode=ro',uri=True) as ledger:
                portions=load_portions(ledger)
        from orders.review import read_reviews
        orders,lines=records(quotes,rejected,customers,latest,attempts,events,portions,read_reviews(STATE))
        archive = call('GET', '/values/Sheet5!A2:C', params={
            'valueRenderOption': 'UNFORMATTED_VALUE', 'dateTimeRenderOption': 'SERIAL_NUMBER'
        }).get('values', [])
        receipts = receipt_times(archive, {q['file_key'] for q in quotes},
                                 readmeta(db).get('receipts', {}))
        stamp=now()
        with db:
            meta(db, 'receipts', receipts)
            meta(db,'source_headers',{q['file_key']+'|'+q['source_sha256']:q.get('header_note','') for q in quotes})
            for tab,data in [(ORDERS,orders),(LINES,lines)]:
                for key,row in data.items():
                    old=db.execute('select v from entries where tab=? and k=?',(tab,key)).fetchone()
                    if tab==ORDERS and not row[12]:
                        previous=json.loads(old[0]) if old else []
                        row[12]=previous[12] if previous and previous[:12]==row[:12] and previous[13:]==row[13:] else stamp
                    db.execute('insert into entries(tab,k,v) values(?,?,?) on conflict(tab,k) do update set v=excluded.v',
                               (tab,key,json.dumps(row,ensure_ascii=False)))
            source_versions={(q['file_key'],q['source_sha256']) for q in quotes}
            superseded=[key for key, in db.execute('select k from entries where tab=?',(ORDERS,))
                        if tuple(key.split('|')[:2]) in source_versions and key not in orders]
            meta(db,'superseded',superseded)
            meta(db,'inactive_lines',[key for key, in db.execute('select k from entries where tab=?',(LINES,))
                                      if tuple(key.split('|')[:2]) in source_versions and key not in lines])
            meta(db,'latest',latest.get('at'))
            meta(db,'last_source',last_source)
            meta(db,'worker_event',events.get('@worker',[])[-1:] )
            meta(db,'sync_state','기록 중')
        props=call('GET','',params={'fields':'sheets.properties(sheetId,title,gridProperties)'} )['sheets']
        props={x['properties']['title']:x['properties'] for x in props}
        add=[{'addSheet':{'properties':{'title':tab,'gridProperties':{'frozenRowCount':1}}}} for tab in (ORDERS,LINES,TAB,ex.TAB) if tab not in props]
        if add:
            for rep in call('POST',':batchUpdate',json={'requests':add})['replies']:
                p=rep['addSheet']['properties'];props[p['title']]=p
        current=call('GET','/values:batchGet',params=[('ranges',f"'{t}'!A:V") for t in (ORDERS,LINES)]+[('valueRenderOption','UNFORMATTED_VALUE')])['valueRanges']
        updates=[];formatting=[];positions=[]
        # This tab mirrors the same confirmed history used by the worker.
        # The manually curated 업체별명 tab is never overwritten.
        _, learned = learn(customers, *history(db))
        previous = call('GET', f'/values/{TAB}!A:H', params={'valueRenderOption':'UNFORMATTED_VALUE'}).get('values', [])
        if previous and previous[0] != HEADER:
            raise ValueError(f'{TAB} 열 구성 확인 필요')
        if learned != previous:
            updates.append({'range':f"'{TAB}'!A1",'values':learned + [[''] * len(HEADER)] * max(0,len(previous)-len(learned))})
        if len(learned) > props[TAB]['gridProperties']['rowCount']:
            formatting.append({'appendDimension':{'sheetId':props[TAB]['sheetId'],'dimension':'ROWS',
                'length':len(learned)-props[TAB]['gridProperties']['rowCount']}})
        evidence,choices=ex.project(STATE,customers)
        gid=props[ex.TAB]['sheetId']
        grid=props[ex.TAB]['gridProperties']
        before=call('GET',f"/values/{ex.TAB}!A1:L{grid['rowCount']}",
                    params={'valueRenderOption':'UNFORMATTED_VALUE'}).get('values',[])
        if before and before[0]!=ex.HEADER:
            raise ValueError('매장제외학습 열 구성 확인 필요')
        if not before:
            formatting.extend([
                {'updateSheetProperties':{'properties':{'sheetId':gid,'gridProperties':{'frozenColumnCount':2}},
                    'fields':'gridProperties.frozenColumnCount'}},
                {'repeatCell':{'range':{'sheetId':gid,'startRowIndex':0,'endRowIndex':1,'endColumnIndex':len(ex.HEADER)},
                    'cell':{'userEnteredFormat':{'backgroundColor':{'red':.08,'green':.23,'blue':.25},
                    'textFormat':{'bold':True,'foregroundColor':{'red':1,'green':1,'blue':1}}}},'fields':'userEnteredFormat'}}])
            for start,end,width in [(0,1,174),(1,2,120),(2,4,85),(4,7,168),(7,9,95),(9,11,235),(11,12,140)]:
                formatting.append({'updateDimensionProperties':{'range':{'sheetId':gid,'dimension':'COLUMNS',
                    'startIndex':start,'endIndex':end},'properties':{'pixelSize':width},'fields':'pixelSize'}})
        if len(evidence)>grid['rowCount']:
            formatting.append({'appendDimension':{'sheetId':gid,'dimension':'ROWS','length':len(evidence)-grid['rowCount']}})
        if evidence!=before:
            updates.append({'range':f"'{ex.TAB}'!A1",'values':evidence})
        for tab,cols,remote in zip((ORDERS,LINES),(OH,LH),current):
            vals=remote.get('values',[])
            if vals and vals[0]!=cols:raise ValueError(f'{tab} 열 구성 확인 필요')
            gid=props[tab]['sheetId']
            if not vals:
                updates.append({'range':f"'{tab}'!A1",'values':[cols]})
                formatting.append({'repeatCell':{'range':{'sheetId':gid,'startRowIndex':0,'endRowIndex':1},
                    'cell':{'userEnteredFormat':{'backgroundColor':{'red':.08,'green':.23,'blue':.25},'textFormat':{'bold':True,'foregroundColor':{'red':1,'green':1,'blue':1}}}},'fields':'userEnteredFormat'}})
            where={str(r[0]):n for n,r in enumerate(vals[1:],2) if r}
            if len(where)!=sum(bool(r) for r in vals[1:]):raise ValueError(f'{tab} 기록 ID 중복')
            last=max(1,len(vals))
            for key,encoded in db.execute('select k,v from entries where tab=? order by rowid',(tab,)):
                row=json.loads(encoded);n=where.get(key)
                active = orders if tab==ORDERS else lines
                if tuple(key.split('|')[:2]) in source_versions and key not in active:
                    status_col = 6 if tab==ORDERS else 19
                    row[status_col] = '이전 기록(집계 제외) · ' + row[status_col]
                if n is None:last+=1;n=last
                existing=vals[n-1] if n<=len(vals) else []
                if existing+['']*(len(row)-len(existing))!=row:
                    updates.append({'range':f"'{tab}'!A{n}",'values':[row]})
                positions.append((n,tab,key))
            if last>props[tab]['gridProperties']['rowCount']:
                formatting.append({'appendDimension':{'sheetId':gid,'dimension':'ROWS','length':last-props[tab]['gridProperties']['rowCount']}})
        if formatting:call('POST',':batchUpdate',json={'requests':formatting})
        for i in range(0,len(updates),250):
            call('POST','/values:batchUpdate',json={'valueInputOption':'RAW','data':updates[i:i+250]})
        with db:
            db.executemany('update entries set remote_row=? where tab=? and k=?',positions)
            meta(db,'gids',{t:props[t]['sheetId'] for t in (ORDERS,LINES,ex.TAB)})
            meta(db,'exclusion_choices',choices)
            meta(db,'synced',now());meta(db,'sync_state','기록 완료')
    except Exception as e:
        with db:meta(db,'sync_state','시트 기록 대기');meta(db,'sync_error',type(e).__name__+' '+str(e)[:180] if isinstance(e,ValueError) else type(e).__name__)
        raise
    finally:db.close()
