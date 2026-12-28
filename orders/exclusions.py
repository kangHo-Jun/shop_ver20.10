"""Confirmed, reversible non-store rules. Canceled lines are evidence, not votes."""
from collections import Counter, defaultdict
from contextlib import closing
import json
import re
import sqlite3
import unicodedata

from .customers import normalize

TAB = '매장제외학습'
PREFIXES = ('슬로', '네스', '모드')


def supports(rule, label):
    return rule == label or (rule in PREFIXES and (label or '').startswith(rule))

HEADER = ['취소 일시', '견적번호', '원장 No', '구분', '업체 표기', '취소 사유', '적용 상태',
          '취소 행 수', '견적 수', '상단 비고', '품목 비고', '원본 버전']
MODES = {'once':'이번만 취소', 'always':'앞으로 계속 제외', 'duplicate':'중복 주문',
         'missing':'업체명 없음', 'legacy':'기존 수동 취소'}
_GENERIC = re.compile(r'발주건|견적건|주문건|재고용|가스켓|키홈|실타|프레임|몰딩|대리점|김은선|두현숙|강덕훈|기타매출처|^처sun|^성준$|^매장$|^업체명',re.I)
_ROOM = re.compile(r'(?:안방|거실|주방|입구|거화|안화|입좌|입우|안욕|거욕|공욕|작은방|현관|입구방|거실욕|안건|중)$')


def clean(text):
    text = unicodedata.normalize('NFKC',text or '').strip()
    return re.sub(r'^(김은선|두현숙|강덕훈)\s*/\s*','',text).strip()


def valid(term):
    return bool(re.fullmatch(r'[가-힣A-Za-z][가-힣A-Za-z0-9 &().+-]{1,39}',term)
                and not _GENERIC.search(term) and len(normalize(term))>=2)


def matches(term, note):
    key, text = normalize(term), normalize(clean(note))
    if not key or not text.startswith(key):
        return False
    if key in PREFIXES:
        return True
    rest = text[len(key):]
    if not rest or rest[0] in ' /,(':
        return True
    suffix=rest.split()[0]
    return bool(_ROOM.fullmatch(suffix) or (key=='아빈벽산' and suffix in ('1','2','3','4'))
                or (key=='디티' and suffix in ('안방화','슬라이','전열방','공용화'))
                or (key=='모드롯' and suffix in ('안욕','거욕'))
                or (key=='지노아' and suffix=='거화'))


def candidate(header, note):
    if valid(header):
        return header
    token = clean(note).split(' ')[0]
    # These site labels are for grouping past evidence only, never auto-approval.
    if matches('네스세',token):
        return '네스세'
    for term in ('슬로현','도아홈','뷰가야','델라상','담다','모드롯','모드삼','지노아','아빈벽산','디티'):
        if token.startswith(term):
            return term
    return token if valid(token) else ''


def setup(db):
    db.execute('''create table if not exists exclusion_log(
        file,version,no,mode,term,header,note,stamp,primary key(file,version,no))''')
    db.execute('''create table if not exists exclusion_rules(
        id integer primary key, term, enabled, stamp, existing)''')


def has(db, table):
    return db.execute("select 1 from sqlite_master where type='table' and name=?",(table,)).fetchone()


def backfill(state, quotes):
    path = state/'orders.sqlite'
    if not path.exists():
        return
    with closing(sqlite3.connect(path,timeout=8)) as db, db:
        setup(db)
        if not has(db,'store_reviews'):
            return
        missing = db.execute('''select r.file,r.version,r.no,r.name,r.stamp from store_reviews r
            left join exclusion_log e using(file,version,no) where r.canceled=1 and e.file is null''').fetchall()
        if not missing:
            return
        sources = {(q['file_key'],q['source_sha256']):q for q in quotes}
        for f,v,n,label,stamp in missing:
            q = sources.get((f,v),{})
            header = (q.get('header_note') or label or '').strip()
            note = next((l.get('note','') for l in q.get('lines',[]) if str(l['no'])==n),None)
            if note is not None:
                db.execute('insert or ignore into exclusion_log values(?,?,?,?,?,?,?,?)',
                           (f,v,n,'legacy',candidate(header,note),header,note,stamp))


def rules(db):
    if not has(db,'exclusion_rules'):
        return {}
    active = {}
    for term,enabled,stamp,existing in db.execute('select term,enabled,stamp,existing from exclusion_rules order by id'):
        if enabled:
            active[term] = (stamp,set(json.loads(existing)))
        else:
            active.pop(term,None)
    return active


def conflicting_terms(terms, customers):
    keys = {term: normalize(term).replace(' ','') for term in terms}
    if not keys:
        return set()
    result = set()
    for c in customers:
        if c.get('team','매장') != '매장':
            continue
        names = [c['name'],*c.get('short_names',()),*c.get('learned_names',()),*c.get('manual_names',())]
        for name in names:
            label = normalize(name).replace(' ','')
            result.update(t for t,key in keys.items() if label.startswith(key))
    return result


def conflicts(term,customers):
    return term in conflicting_terms([term],customers)


def change(db,state,term,enabled,stamp,customers,extra=()):
    setup(db)
    active = rules(db)
    if enabled:
        if not valid(term) or conflicts(term,customers):
            raise ValueError('매장 거래처와 겹치거나 업체 구분이 어려운 표기입니다. 이번만 취소를 선택하세요.')
        if any(normalize(t)==normalize(term) for t in active):
            raise ValueError('이미 적용 중인 업체입니다.')
        evidence = db.execute("select distinct term from exclusion_log where mode in ('legacy','always')")
        if not any(supports(term, label) for label, in evidence):
            raise ValueError('취소 근거가 없는 업체입니다.')
    elif term not in active:
        raise ValueError('이미 해제된 업체입니다.')
    seen = set(extra)
    if enabled:
        for filename,sql in [('workflow.sqlite','select distinct k from sources'),
                             ('dashboard.sqlite',"select k from entries where tab='주문처리현황'")]:
            path=state/filename
            if path.exists():
                with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as src:
                    seen.update(k.split('|')[0] for k, in src.execute(sql))
    db.execute('insert into exclusion_rules(term,enabled,stamp,existing) values(?,?,?,?)',
               (term,int(enabled),stamp,json.dumps(sorted(seen),ensure_ascii=False)))


def snapshot(state):
    path=state/'orders.sqlite'
    if not path.exists():
        return [],{}
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
        db.execute('begin')
        if not has(db,'exclusion_log'):
            return [],{}
        return db.execute('select * from exclusion_log order by stamp,file,cast(no as integer)').fetchall(),rules(db)


def project(state,customers):
    rows,active=snapshot(state)
    totals=Counter()
    files=defaultdict(set)
    suggestions=set()
    for f,v,n,mode,term,*_ in rows:
        if term and mode in ('legacy','always'):
            for rule in {term, *(p for p in PREFIXES if supports(p,term))}:
                totals[rule]+=1
                files[rule].add(f)
                suggestions.add(rule)
    blocked = conflicting_terms(suggestions,customers)
    status={t:('매장 충돌 · 적용 안 함' if t in blocked else
               '자동 제외' if t in active else '검토 후보') for t in suggestions}
    table=[HEADER]
    for f,v,n,mode,term,header,note,stamp in rows:
        tracked=mode in ('legacy','always') and term
        reason=MODES[mode]
        if tracked:
            for prefix in PREFIXES:
                if supports(prefix,term) and status[prefix]=='자동 제외':
                    reason+=' · 공통 명칭 '+prefix
        table.append([stamp[:19].replace('T',' '),f.split('_')[1] if '_' in f else f,n,f.rsplit('_',1)[-1],
                      term,reason,status[term] if tracked else '해당 행만',
                      totals[term] if tracked else '',len(files[term]) if tracked else '',header,note,v])
    choices=[dict(term=t, prefix=t in PREFIXES, count=totals[t], files=len(files[t]), status=status[t],
                  active=t in active, stamp=active.get(t,('',))[0])
             for t in sorted(suggestions,key=lambda t:(t not in active,-len(files[t]),-totals[t],t))]
    return table,choices
