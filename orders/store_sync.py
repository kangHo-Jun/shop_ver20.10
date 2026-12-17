"""Refresh the Mac's store customer list under the order worker lock."""
from datetime import datetime
import json
import os
from pathlib import Path
import tempfile

from .mac_schedule import SEOUL

SNAPSHOT = 'store_customers.json'


def read_export(path):
    from openpyxl import load_workbook
    book = load_workbook(path, read_only=True, data_only=True)
    try:
        sheet = book['거래처등록']
        sheet.reset_dimensions()  # Ecount exports A1 as the worksheet dimension.
        rows = iter(sheet.values)
        if next(rows)[0].strip() != '회사명 : (주)대산':
            raise ValueError('회사명 불일치')
        header = next(rows)
        indexes = [header.index(k) for k in ('거래처코드','거래처명','담당팀','정찰제 등급','사용구분')]
        data = list(rows)
        if len(data[-1]) != 1 or not str(data[-1][0]).startswith(datetime.now(SEOUL).strftime('%Y/%m/%d')):
            raise ValueError('거래처 내보내기 일자·끝행 확인 필요')
        stores, seen = [], set()
        for row in data[:-1]:
            code, name, team, grade, active = (str(row[i] or '').strip() for i in indexes)
            if not code or not name or code in seen or active not in ('YES','NO'):
                raise ValueError('거래처 코드·상호·사용구분 확인 필요')
            seen.add(code)
            if team == '매장' and active == 'YES':
                stores.append([code,name,team,'',grade])
        return stores, len(seen)
    finally:
        book.close()


def refresh(state, erp, *, now=None, export=None):
    from .report_check import run
    now = now or datetime.now(SEOUL)
    target = state / SNAPSHOT
    old = json.loads(target.read_text()) if target.exists() else {}
    slot = now.strftime('%Y%m%d') + ('-AM' if now.hour < 12 else '-PM')
    if old.get('slot') == slot:
        return False
    baseline = json.loads((erp / 'customers_lookup.json').read_text())
    previous = old.get('rows') or [r for r in baseline if r[2] == '매장']
    with tempfile.TemporaryDirectory(dir=state) as work:
        if export is None:
            path = Path(work)/'customers.xlsx'
            run('erp_screen.js', dict(YR_MODE='customers'))
            run('export_customers.js', dict(YR_OUTPUT=str(path)))
        else:
            path = Path(export)
        rows, total = read_export(path)
        if (not rows or total < old.get('total',len(baseline)) * .95
                or len(rows) < len(previous) * .95
                or len({r[0] for r in rows} & {r[0] for r in previous}) < len(previous) * .95):
            raise ValueError('거래처 목록 누락 확인 필요')
        snapshot = dict(slot=slot, synced=now.isoformat(), total=total, rows=rows)
        tmp = Path(work)/'new.json'
        tmp.write_text(json.dumps(snapshot,ensure_ascii=False))
        os.chmod(tmp,0o600)
        tmp.replace(target)
    print('매장 거래처 동기화',slot,len(rows),flush=True)
    return True
