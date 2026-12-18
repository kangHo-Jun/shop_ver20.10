"""Manual decisions use the immutable source revision and original line number."""
import sqlite3
from collections import defaultdict


def decisions(db):
    result = defaultdict(dict)
    if db.execute("select 1 from sqlite_master where type='table' and name='store_reviews'").fetchone():
        for file, version, no, name, canceled, stamp in db.execute(
                'select file,version,no,name,canceled,stamp from store_reviews'):
            result[(file,version)][no] = (name, bool(canceled), stamp)
    return result


def read_reviews(state):
    path = state / 'orders.sqlite'
    if not path.exists():
        return {}
    db = sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)
    try:
        return decisions(db)
    finally:
        db.close()


def partition(quote, reviews):
    notes = reviews.get((quote['file_key'],quote['source_sha256']), {})
    active, canceled = [], []
    for line in quote['lines']:
        _, skip, _ = notes.get(str(line['no']), ('',False,''))
        (canceled if skip else active).append(line)
    return dict(quote, lines=active), canceled
