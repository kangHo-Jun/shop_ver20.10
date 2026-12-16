"""Keep a submitted portion of an estimate separate from its later approvals."""
import json


def load_portions(db):
    if not db.execute("select 1 from sqlite_master where type='table' and name='source_portions'").fetchone():
        return {}
    portions = {}
    for file_key, version, customer, token, rows in db.execute(
            'select file_key, version, customer, token, rows from source_portions order by rowid'):
        portions.setdefault((file_key,version,customer), []).append((token,json.loads(rows)))
    return portions


def split_orders(quote, orders, portions):
    for order in orders:
        code = order['customer_code']
        history = portions.get((quote['file_key'],quote['source_sha256'],code), [])
        remaining = {str(line['no']):line for line in order['lines']}
        for token, numbers in history:
            items = [remaining.pop(no) for no in numbers if no in remaining]
            if items:
                yield dict(order, portion=token, lines=items)
        if remaining:
            token = code if not history else code+'~'+','.join(remaining)
            yield dict(order, portion=token, lines=list(remaining.values()))
