"""Manual decisions use the immutable source revision and original line number."""
import sqlite3
from collections import defaultdict


from . import exclusions as ex


class Decisions(defaultdict):
    pass


def decisions(db):
    result = Decisions(dict)
    from .manual_aliases import assignments
    result.assigned={(f,v,n):code for f,v,n,code,_ in assignments(db)}
    result.rules=ex.rules(db)
    result.modes={}
    if ex.has(db,'exclusion_log'):
        result.modes={(f,v,n):mode for f,v,n,mode in db.execute('select file,version,no,mode from exclusion_log')}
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
        if skip:
            mode=getattr(reviews,'modes',{}).get((quote['file_key'],quote['source_sha256'],str(line['no'])))
            canceled.append(dict(line,cancel_reason=ex.MODES.get(mode,'기존 수동 취소')))
        else:
            active.append(line)
    terms=[term for term,(_,seen) in getattr(reviews,'rules',{}).items() if quote['file_key'] not in seen]
    codes={n:code for (f,v,n),code in getattr(reviews,'assigned',{}).items()
           if (f,v)==(quote['file_key'],quote['source_sha256'])}
    return dict(quote, lines=active, exclusion_terms=terms, manual_codes=codes), canceled
