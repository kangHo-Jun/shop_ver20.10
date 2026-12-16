"""Read the configured alias sheet and local ERP lookup into a private evaluation file."""
import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from orders.customers import from_lookup


def read_snapshot():
    from mac_orders import ERP, SHEET
    from gsheet import session, API
    client = session()
    url = f'{API}/{SHEET}'
    res = client.get(url, params={'fields':'sheets(properties(sheetId,title))'}, timeout=45)
    res.raise_for_status()
    title, = [s['properties']['title'] for s in res.json()['sheets']
              if s['properties']['sheetId'] == 1705439709]
    res = client.get(f"{url}/values/'{title}'!A:B", timeout=45)
    res.raise_for_status()
    rows = iter(res.json()['values'])
    if not any(row == ['거래처명/1차검색', '2차검색'] for row in rows):
        raise ValueError('업체별명 헤더 확인 필요')
    pairs = [row for row in rows if len(row)==2 and all(str(v).strip() for v in row)]
    customers = from_lookup(json.loads((ERP/'customers_lookup.json').read_text()))
    if not pairs or not customers:
        raise ValueError('평가 자료가 비어 있음')
    return dict(customers=customers, aliases=pairs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    snapshot = read_snapshot()
    os.umask(0o077)
    with args.output.open('x') as out:
        json.dump(snapshot, out, ensure_ascii=False)
    print(f'거래처 {len(snapshot["customers"])}개 · 별칭 {len(snapshot["aliases"])}쌍')


if __name__ == '__main__':
    main()
