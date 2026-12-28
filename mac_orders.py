"""Scheduled single-pass Youngrim intake and Ecount order registration."""
import argparse
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
import fcntl
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile
import time

from orders import recovery
from orders.recovery import RetryLater, NeedsReview, TRANSIENT, read_again
from orders.source_rows import load_portions, split_orders
from orders.journal import record, preserve
from orders.mac_schedule import SEOUL, open_now
from orders.customers import operational_customers
from orders.intake import operational_batches
from orders.planner import group_estimate, preview_prices

ERP = Path.home() / 'Projects/ERP_자동입력'
REPORT_PY = sys.executable
REPORT = Path(__file__).resolve().parent / 'orders/report_check.py'
STATE = Path.home() / 'Library/Application Support/DaesanYoungrimOrders'
SHEET = '1oEyPMkRxIOKZ8DTS7KnwwSpxftgYO4HSIR1S06Pl2Kk'
EXCLUDED_ORDERS = {'임업|261216-020|00152', '임업|261216-020|5638102304'}
CLOSED_ESTIMATES = {'261216-035'}
HOLD = {'261215-140', '261127-083'}
SAVED = {'261215-082': '20261215-33'}
sys.path.append(str(ERP))


def sheets():
    from gsheet import session, API
    client = session()
    def read(rng):
        response = client.get(f'{API}/{SHEET}/values/{rng}', timeout=45,
                              params={'valueRenderOption': 'UNFORMATTED_VALUE'})
        response.raise_for_status()
        return response.json().get('values', [])
    return lambda rng: read_again(lambda: read(rng), '구글 시트 조회 지연')


def compare_name(value):
    return ''.join(str(value).split()).lstrip('◈').casefold()


def sheet_items(order, known, review):
    from google_sheet_hub import erp_code_length, shorten_estimate_code
    from local_file_processor import frame_projection_code
    lines = []
    for line in order['lines']:
        original = str(line.get('generated_code', '')).strip()
        code = shorten_estimate_code(original)
        product_name = line.get('generated_name', '').strip()
        if line.get('product_reason'):
            raise ValueError(line['product_reason'])
        if not code:
            code = line.get('final_code', '')
            product_name = line.get('catalog_name') or product_name
            if not code or erp_code_length(code) > 20 or not product_name or code in review:
                raise ValueError('보완 품목코드 확인 필요')
            if known.get(code) and known[code] != {compare_name(product_name)}:
                raise ValueError('보완 품목코드 시트 충돌')
        elif frame_projection_code(original, line.get('item', '')) != original:
            # Older intake retains its signed code. Require evidence for the exact source
            # name and reject any conflict under the newly qualified ERP code.
            qualified = shorten_estimate_code(frame_projection_code(original, line['item']))
            name = compare_name(product_name)
            if (not qualified or not name or qualified in review
                    or name not in known.get(code, set())
                    or known.get(qualified, {name}) != {name}):
                raise ValueError('돌출 규격 품목코드·품명 확인 필요')
            code = qualified
        elif not product_name or original in review or known.get(code) != {compare_name(product_name)}:
            raise ValueError('최종 품목코드·품명 확인 필요')
        qty = Decimal(str(line['quantity']).replace(',', ''))
        if not qty.is_finite() or qty <= 0 or line['preview_unit_price'] <= 0:
            raise ValueError('수량·단가 확인 필요')
        lines.append((code, product_name, qty, line['preview_unit_price']))
    return lines


def wait_api():
    import erp_api
    time.sleep(max(0,11-time.time()+erp_api.load_state().get('last_save_at',0)))


def browser_selected(db):
    return bool(db.execute("select 1 from sqlite_temp_master where name='browser_selected'").fetchone())


def ensure_products(db, lines, required=(), failures=None):
    """Register eligible codes and return only ERP-verified items, in source order."""
    from item_register import api_lookup
    import erp_api
    if not erp_api.REAL:
        raise RuntimeError('운영 환경 확인 필요')
    from google_sheet_hub import erp_code_length
    if any(not code or erp_code_length(code) > 20 for code, *_ in lines):
        raise ValueError("ERP 품목코드 길이 확인 필요")
    errors = {}
    names = {}
    for code, name, _, _ in lines:
        if compare_name(names.setdefault(code, name)) != compare_name(name):
            errors[code] = '동일 코드 품명 충돌'
    from orders import report_check as browser
    # Keep this run on a single working transport after a failed API lookup.
    # The next scheduled run creates a fresh connection and can try the API again.
    use_web = browser_selected(db)
    try:
        if use_web:
            products = read_again(lambda: browser.lookup(list(names)), 'ERP 품목 조회 지연')
        else:
            wait_api()
            products = api_lookup(list(names))
    except (SystemExit, RuntimeError, *TRANSIENT) as exc:
        if isinstance(exc,SystemExit) and exc.code != 2 and not str(exc).startswith(('이전 로그인 실패','로그인은 10분','저장은 10초')):
            raise NeedsReview('ERP API 설정 확인 필요') from exc
        if isinstance(exc, RuntimeError) and 'API 실패' not in str(exc):
            raise
        db.execute('create temp table if not exists browser_selected(flag)')
        use_web = True
        products = read_again(lambda: browser.lookup(list(names)), 'ERP 품목 조회 지연')
    missing = {}
    for code, name in names.items():
        if code in products or code in errors:
            continue
        if code in required:
            errors[code] = 'ERP 기존 품목 재조회 필요'
        elif db.execute('select 1 from item_attempts where code=?', (code,)).fetchone():
            raise RetryLater('신규 품목 저장 결과 재조회')
        else:
            missing[code] = name
    if missing:
        if not use_web:
            wait_api()
        if not open_now():
            raise RetryLater('다음 운영시간 대기')
        with db:
            db.executemany('insert into item_attempts values (?)', [(code,) for code in missing])
        try:
            if use_web:
                browser.create_items(missing)
            else:
                erp_api.send_one('item', {'ProductList': [
                    {'BulkDatas': {'PROD_CD': code, 'PROD_DES': name}} for code, name in missing.items()
                ]})
        except recovery.BeforeSave:
            with db:
                db.executemany('delete from item_attempts where code=?', [(c,) for c in missing])
            raise
        except SystemExit as exc:
            with db:
                db.executemany('delete from item_attempts where code=?', [(c,) for c in missing])
            raise RetryLater('ERP 품목 등록 연결 재시도') from exc
        except TRANSIENT:
            # Never issue another write on an ambiguous outcome.
            use_web = True
        if not use_web:
            wait_api()
        lookup = browser.lookup if use_web else api_lookup
        products.update(read_again(lambda: lookup(list(missing)), '신규 품목 저장 결과 재조회'))
        if missing.keys() - products.keys():
            raise RetryLater('신규 품목 저장 결과 재조회')
    result = []
    for code, name, qty, price in lines:
        if code in errors:
            continue
        product = products.get(code, {})
        if product.get('status') not in ('1', 'Y', 'active'):
            errors[code] = 'ERP 품목 등록·사용 상태 확인 필요'
        elif compare_name(product.get('name', '')) != compare_name(name):
            errors[code] = 'ERP 기존 품목코드·규격 충돌'
        else:
            result.append((code, product['name'], qty, price))
    if failures is None and errors:
        raise ValueError(next(iter(errors.values())))
    if failures is not None:
        failures.update(errors)
    return result


def validated_lines(order, known, review, held):
    lines, items = [], []
    for line in order['lines']:
        try:
            if 'preview_unit_price' not in line:
                raise ValueError(line.get('price_review_reason', '단가 확인 필요'))
            item, = sheet_items({'lines': [line]}, known, review)
        except (ValueError, InvalidOperation, KeyError) as exc:
            held[str(line['no'])] = str(exc) or '품목·수량 확인 필요'
            continue
        lines.append(line)
        items.append(item)
    return lines, items


def report(mode, target, arg):
    from orders.report_check import run, screen
    for attempt in range(3):
        try:
            if mode == 'report':
                start,end = arg.split('/')
                run('erp_screen.js',dict(YR_MODE=mode,YR_OUTPUT=str(target),YR_START=start,YR_END=end,
                                         YR_RECOVER=attempt==1,YR_REPORT_RETRY=attempt>0))
            else:
                page = screen('verify', attempt==1)
                run('set_ai_status.js',dict(ECOUNT_SPACE=str(page['space']), ECOUNT_PAGE=page['page'],
                                             ECOUNT_NEW_VOUCHER=target,ECOUNT_CUSTOMER=arg))
            return
        except TRANSIENT as exc:
            if attempt==2:
                raise RetryLater('ERP 주문현황 조회 지연' if mode=='report' else 'ERP 진행상태 재조회') from exc
            time.sleep(2)


def report_rows(start, end):
    from openpyxl import load_workbook
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)/'orders.xlsx'
        report('report', path, f'{start}/{end}')
        book = load_workbook(path, read_only=True, data_only=True)
        try:
            ws = book.active
            title = str(ws['A1'].value)
            if any(d.strftime('%Y/%m/%d') not in title for d in (start,end)):
                raise RetryLater('주문 조회기간 재설정')
            rows = ws.values
            if not any(len(r)>=8 and r[2:5] == ('품목코드','품목명(규격)','수량') and r[7]=='거래처명' for r in rows):
                raise NeedsReview('주문현황 양식 확인 필요')
            data = list(rows)
        finally:
            book.close()
    if len(data) >= 5000:
        if start == end:
            raise NeedsReview('하루 주문현황 5천 행 한도 확인 필요')
        mid = start + (end-start)//2
        return report_rows(start,mid) + report_rows(mid+timedelta(days=1),end)
    return data


def reconcile_order(db,key):
    saved = recovery.pending(db,key)
    if not saved:
        raise NeedsReview('이전 저장 기록 대조 필요')
    baseline,target,payload,customer = saved
    payload = json.loads(payload)
    day = payload['SaleOrderList'][0]['BulkDatas']['IO_DATE']
    when = datetime.strptime(day,'%Y%m%d').date()
    rows = recovery.customer_rows(report_rows(when,when), customer,day)
    slip = recovery.reconcile(json.loads(baseline),rows,target,payload)
    with db:
        db.execute("update attempts set status='Ai확인대기',slip=? where id=?",(slip,key))
    return slip


def duplicate_check(quote, items, today, managed_slips=()):
    codes = {x[0] for x in items}
    names = {compare_name(x[1]) for x in items}
    # Cover the intake month and future-dated orders through the end of this month.
    first = datetime.strptime(quote['estimate_date'], '%Y-%m-%d').date()
    if first > today:
        raise ValueError('견적일 확인 필요')
    start = min(first.replace(day=1), first - timedelta(days=6))
    next_month = (today.replace(day=28) + timedelta(days=4)).replace(day=1)
    end = max(next_month - timedelta(days=1), today + timedelta(days=6))
    # The monthly workbook can hit the 5,000-row export cap. Avoid the
    # expensive truncated request but retain the same date coverage.
    rows = []
    while start <= end:
        stop = min(end, start + timedelta(days=15))
        rows.extend(report_rows(start,stop))
        start = stop + timedelta(days=1)
    quote['_baseline'] = recovery.customer_rows(rows,quote['_customer'],today.strftime('%Y%m%d'))
    return daily_target(rows,quote,today,codes,names,managed_slips)


def daily_target(rows, quote, today, codes, names, managed_slips):
    customer = quote['_customer'].strip()
    candidates = set(managed_slips)
    seen = set()
    for row in rows:
        if len(row) < 8:
            continue
        match = re.fullmatch(r'(\d{4})/(\d{2})/(\d{2})\s*-\s*(\d+)', str(row[0]).strip())
        if not match:
            continue
        day = ''.join(match.groups()[:3])
        slip = day + '-' + match[4]
        exact = customer == str(row[7]).strip()
        if exact and day == today.strftime('%Y%m%d'):
            seen.add(slip)
            candidates.add(slip)
            if slip in managed_slips:
                continue
        term = customer.replace('주식회사', '').strip()
        if term and (term in str(row[7]) or term in str(row[1])):
            if quote['estimate_number'] in str(row[8:]) or row[2] in codes or compare_name(row[3]) in names:
                raise ValueError(f'기존 주문 후보 {row[0]}')
    if set(managed_slips) - seen:
        raise recovery.StaleReport('당일 저장 전표 ERP 재조회 필요')
    if len(candidates) > 1:
        raise ValueError('당일 동일 거래처 전표 복수 · 병합 대상 확인 필요')
    return next(iter(candidates), None)


def body(quote, order, items, day):
    entries = []
    for code, name, qty, price in items:
        fields = dict(order['registration']['api_fields'], IO_DATE=day.strftime('%Y%m%d'),
                      UPLOAD_SER_NO='1', CUST=order['customer_code'], PROD_CD=code,
                      PROD_DES=name, QTY=str(qty), PRICE=str(price))
        supply = (qty * price).quantize(Decimal('1'),rounding=ROUND_HALF_UP)
        vat = (supply * Decimal('0.1')).quantize(Decimal('1'),rounding=ROUND_HALF_UP)
        fields.update(SUPPLY_AMT=str(supply),VAT_AMT=str(vat),ADD_NUM_01=str(supply+vat))
        entries.append({'BulkDatas': fields})
    return {'SaleOrderList': entries}


def submit(db, key, version, payload):
    import erp_api
    if not erp_api.REAL:
        raise RuntimeError('운영 환경 확인 필요')
    # Persist before sending: even a lost response must not cause a second submission.
    with db:
        db.execute('insert into attempts values (?,?,?,?)', (key, version, '저장확인필요',''))
    def web_order():
        saved = recovery.pending(db,key)
        if not saved:
            raise NeedsReview('전송 전 대조 기록 확인 필요')
        from orders.report_check import create_order
        create_order(saved[3], [x['BulkDatas'] for x in payload['SaleOrderList']])
        return reconcile_order(db,key)

    if browser_selected(db):
        return web_order()
    erp_api.ENDPOINTS['order'] = 'SaleOrder/SaveSaleOrder'
    try:
        http, response = erp_api.send_one('order', payload)
    except SystemExit as exc:
        if exc.code != 2 and not str(exc).startswith(('이전 로그인 실패','로그인은 10분','저장은 10초')):
            raise recovery.BeforeSave('ERP API 설정 확인 필요') from exc
        # The API client exits during preflight/login, before posting the order.
        return web_order()
    data = response.get('Data') if isinstance(response,dict) else None
    if not isinstance(data,dict):
        raise RetryLater('ERP 저장 응답 재대조')
    slips = data.get('SlipNos') or []
    if http != 200 or data.get('FailCnt') != 0 or data.get('SuccessCnt') != len(payload['SaleOrderList']) or len(slips) != 1:
        raise RetryLater('ERP 저장 응답 재대조')
    with db:
        db.execute('update attempts set status=?, slip=? where id=?', ('Ai확인대기',slips[0],key))
    return slips[0]


def append_order(db, key, version, slip, payload, customer):
    from orders.report_check import edit_order
    with db:
        db.execute('insert into attempts values(?,?,?,?)',(key,version,'저장확인필요',slip))
    edit_order(slip, customer, [entry['BulkDatas'] for entry in payload['SaleOrderList']])
    with db:
        db.execute("update attempts set status='Ai확인대기' where id=?", (key,))
    return slip


def run(check=False, *, sync_stores=False):
    from collections import defaultdict
    if not check and not open_now():
        return {'status':'휴무 또는 운영시간 외'}
    STATE.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (STATE/'worker.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {'status':'이전 주문 작업 실행 중'}
        def observe(key, stage, data=None):
            if not check:
                record(STATE,key,stage,data)
        observe('@worker','조회 시작')
        if sync_stores and not check:
            from orders.store_sync import refresh
            try:
                if refresh(STATE, ERP):
                    record(STATE,'@store','동기화 완료',{'at':datetime.now(SEOUL).isoformat()})
            except Exception as exc:
                detail = str(exc) if isinstance(exc, RuntimeError) and re.fullmatch(
                    r'(?:erp_screen[.]js|export_customers[.]js|list-\d+) [a-zA-Z-]+', str(exc)) else type(exc).__name__
                print('매장 거래처 동기화 지연', detail, flush=True)
                record(STATE,'@store','동기화 지연',{'type':detail})
            if not open_now():
                observe('@worker','조회 종료')
                return {'status':'운영시간 종료'}
        read = sheets()
        quotes, rejected = operational_batches(read('견적접수!A:D'))
        if not check:
            preserve(STATE,quotes)
        from orders.product_codes import prepare_products
        quotes = prepare_products(quotes, ERP)
        alias_rows = read('업체별명!A:B') if sync_stores else None
        customers = operational_customers(ERP, STATE, alias_rows)
        db = sqlite3.connect(STATE/'orders.sqlite')
        db.execute('create table if not exists attempts(id text primary key, version text, status text, slip text)')
        db.execute('create table if not exists item_attempts(code text primary key)')
        db.execute('create table if not exists daily_intents(id text primary key, day text, customer text)')
        db.execute('create table if not exists source_portions(file_key,version,customer,token,rows,primary key(file_key,version,token))')
        portions = load_portions(db)
        from orders.review import decisions, partition
        reviews = decisions(db)
        results = []
        known = review = None
        for q in quotes:
            num = q.get('estimate_number','')
            if num in CLOSED_ESTIMATES:
                continue
            if not re.fullmatch(r'\d{6}-\d+', num) or num not in q['file_key'] or num in HOLD or num in SAVED:
                results.append([num,SAVED.get(num,'보류')]); continue
            history = db.execute("select distinct version from attempts where id like ?", ('%|'+num+'|%',)).fetchall()
            if any(version != q['source_sha256'] for (version,) in history):
                results.append([num,'이미 처리한 견적의 변경본 확인 필요']); continue
            q, canceled = partition(q, reviews)
            if canceled and not q['lines']:
                continue
            preview = preview_prices(group_estimate(q, customers, portions=portions))
            if preview['reviews']:
                stem = q['file_key'].rsplit('_', 1)[-1] + '|' + num
                results.append([stem + '|미식별', '보류', '거래처 확인 필요'])
            if preview['status'] != '미리보기':
                results.append([num,preview['status']]); continue
            for order in split_orders(q,preview['orders'],portions):
                cust = order['customer']
                key = '|'.join((q['file_key'].rsplit('_',1)[-1],num,order['portion']))
                held = {}
                old = db.execute('select status,slip from attempts where id=?',(key,)).fetchone()
                try:
                    if old:
                        status, slip = old
                        if status == '저장확인필요' and not check:
                            observe(key,'전표 저장 결과 재조회')
                            slip = reconcile_order(db,key)
                            status = 'Ai확인대기'
                        if status == 'Ai확인대기' and not check:
                            report('verify',slip,cust['name'])
                            with db: db.execute("update attempts set status='완료' where id=?", (key,))
                            observe(key,'완료',{'slip':slip})
                            status = '완료'
                        results.append([key,status,slip]); continue
                    if '|'.join((q['file_key'].rsplit('_',1)[-1],num,cust['code'])) in EXCLUDED_ORDERS:
                        results.append([key,'제외','사용자 지정 등록 제외'])
                        continue
                    if cust.get('team', '').strip() != '매장':
                        results.append([key, '보류', '매장 담당팀 확인 필요'])
                        continue
                    if review is None:
                        known = defaultdict(set)
                        for r in read('Sheet1!O5:P'):
                            if len(r)==2: known[str(r[0])].add(compare_name(r[1]))
                        for r in read('Sheet2!A2:B'):
                            if len(r)==2: known[str(r[1])].add(compare_name(r[0]))
                        review = {str(r[16]) for r in read('Sheet10!A:X') if len(r)>16}
                    observe(key,'품목 확인')
                    lines, items = validated_lines(order, known, review, held)
                    if not items:
                        continue
                    if check:
                        results.append([key, '미리보기', [line['no'] for line in lines]])
                        continue
                    today = datetime.now(SEOUL).date()
                    observe(key,'중복 대조')
                    day = today.strftime('%Y%m%d')
                    unresolved = db.execute("select 1 from daily_intents i join attempts a using(id) where i.customer=? and a.status in ('저장확인필요','Ai확인대기')",(cust['code'],)).fetchone()
                    if unresolved:
                        raise RetryLater('선행 전표 저장 결과 재조회')
                    managed = {slip for oid,slip in db.execute('select id,slip from attempts where slip like ?', (day+'-%',))
                               if oid.split('|')[-1].split('~')[0].removeprefix('품목보류-') == cust['code']}
                    context = dict(q,_customer=cust['name'])
                    target = duplicate_check(context,items,today,managed)
                    required = {line['final_code'] for line in lines if line.get('catalog_name')}
                    failures = {}
                    verified = ensure_products(db, items, required, failures)
                    ready = []
                    for line, item in zip(lines, items):
                        if item[0] in failures:
                            held[str(line['no'])] = failures[item[0]]
                        else:
                            ready.append(line)
                    if not ready:
                        continue
                    if len(verified) != len(ready):
                        raise ValueError('품목 검증 행 수 불일치')
                    order = dict(order, lines=ready)
                    items = verified
                    wait_api()
                    if not open_now():
                        results.append([key,'다음 운영시간 대기']); continue
                    payload = body(q,order,items,today)
                    recovery.remember(db,key,context.get('_baseline',{}),target,payload,cust['name'])
                    observe(key,'ERP 전송',payload)
                    with db:
                        db.execute('insert or ignore into source_portions values(?,?,?,?,?)',
                                   (q['file_key'],q['source_sha256'],cust['code'],order['portion'],
                                    json.dumps([str(line['no']) for line in order['lines']])))
                        db.execute('insert or replace into daily_intents values(?,?,?)',(key,day,cust['code']))
                    if target:
                        slip = append_order(db,key,q['source_sha256'],target,payload,cust['name'])
                    else:
                        slip = submit(db,key,q['source_sha256'],payload)
                    observe(key,'Ai 확인 대기',{'slip':slip})
                    report('verify',slip,cust['name'])
                    with db: db.execute("update attempts set status='완료' where id=?", (key,))
                    observe(key,'완료',{'slip':slip})
                    results.append([key,'완료',slip])
                except (ValueError, InvalidOperation, RuntimeError, SystemExit, *TRANSIENT) as exc:
                    if isinstance(exc, recovery.BeforeSave):
                        with db:
                            db.execute("delete from attempts where id=? and status='저장확인필요'", (key,))
                    state, reason = recovery.classify(exc)
                    observe(key,state,{'reason':reason})
                    results.append([key,state,reason])
                finally:
                    if held:
                        token = '품목보류-' + cust['code']
                        results.append([key.rsplit('|', 1)[0] + '|' + token, '보류',
                                        ' / '.join(dict.fromkeys(held.values())), held, q['source_sha256']])
        db.close()
        summary = dict(at=datetime.now(SEOUL).isoformat(),check=check,results=results,rejected=rejected)
        tmp = STATE/'result.tmp'
        tmp.write_text(json.dumps(summary,ensure_ascii=False,indent=2))
        tmp.replace(STATE/('check.json' if check else 'latest.json'))
        observe('@worker','조회 종료')
        return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--check', action='store_true',help='시트·판정 확인, ERP 쓰기 없이 종료')
    os.umask(0o077)
    checking = parser.parse_args().check
    try:
        print(json.dumps(run(checking, sync_stores=True), ensure_ascii=False))
    except TRANSIENT:
        if not checking:
            record(STATE,'@worker','자동 재시도')
        else:
            raise
    except Exception as exc:
        if not checking:
            record(STATE,'@worker','실행 오류',{'type':type(exc).__name__})
        raise
