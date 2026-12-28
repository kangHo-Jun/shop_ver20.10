"""Only retry reads. A lost write response is reconciled with a persisted baseline."""
from collections import Counter, defaultdict
from decimal import Decimal
import json
import urllib.error
import re
import subprocess
import time
from zipfile import BadZipFile

from requests.exceptions import RequestException


class RetryLater(RuntimeError):
    pass


class StaleReport(RetryLater, ValueError):
    pass


class NeedsReview(ValueError):
    pass


TRANSIENT = (RetryLater, urllib.error.URLError, TimeoutError, ConnectionError, RequestException,
             subprocess.SubprocessError, BadZipFile, json.JSONDecodeError)


def read_again(read, reason):
    for attempt in range(2):
        try:
            return read()
        except TRANSIENT as exc:
            if attempt:
                raise RetryLater(reason) from exc
            time.sleep(1)


def customer_rows(rows, customer, day):
    result = defaultdict(list)
    for r in rows:
        if len(r) < 8 or str(r[7]).strip() != customer.strip():
            continue
        slip = re.sub(r'[/\s]', '', str(r[0]))
        if re.fullmatch(day + r'-\d+', slip):
            result[slip].append([str(r[2]), *map(str, r[4:7])])
    return dict(result)


def signature(rows):
    return Counter((code, *(Decimal(str(n).replace(',', '')) for n in numbers))
                   for code, *numbers in rows)


def reconcile(before, after, target, payload):
    added = signature([[b[k] for k in ('PROD_CD','QTY','PRICE','SUPPLY_AMT')]
                       for b in (r['BulkDatas'] for r in payload['SaleOrderList'])])
    if not added or (target and target not in before):
        raise NeedsReview('저장 전 전표 기준 확인 필요')
    matches = [slip for slip, rows in after.items()
               if (slip == target if target else slip not in before)
               and signature(rows) == signature(before.get(slip, [])) + added]
    if len(matches) > 1:
        raise NeedsReview('저장 결과와 일치하는 전표 복수')
    if matches:
        return matches[0]
    raise RetryLater('전표 저장 결과 재조회 중 · 중복 전송 방지')


def remember(db, key, before, target, payload, customer):
    with db:
        db.execute('create table if not exists order_checks(id primary key, baseline, target, payload, customer)')
        db.execute('insert or replace into order_checks values(?,?,?,?,?)',
                   (key, json.dumps(before), target, json.dumps(payload), customer))


def pending(db, key):
    if not db.execute("select 1 from sqlite_master where name='order_checks'").fetchone():
        return None
    return db.execute('select baseline,target,payload,customer from order_checks where id=?',(key,)).fetchone()


class BeforeSave(RetryLater):
    """The browser has explicitly reported a failure before clicking Save."""


def classify(exc):
    if isinstance(exc, BeforeSave) and '필요' in str(exc):
        return '확인필요',str(exc)
    if isinstance(exc, RetryLater):
        return '자동 재시도', str(exc) if not '.js' in str(exc) else 'ERP 화면 재연결'
    if isinstance(exc, (*TRANSIENT, SystemExit)) or '품목 조회 API 실패' in str(exc):
        return '자동 재시도', 'ERP 연결 및 전표 재조회'
    return '확인필요', str(exc)[:180]
