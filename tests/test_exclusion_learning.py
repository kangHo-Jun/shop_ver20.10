import sqlite3
import pytest
from dashboard import review
from orders import exclusions as ex
from orders.review import read_reviews,partition
from orders.planner import group_estimate


def quote(key='new',note='도아홈안방',header='22발주건'):
    return dict(file_key=key,source_sha256='v',header_note=header,
                lines=[dict(no='1',note=note),dict(no='2',note='기타현장')])

def cancel(path,mode='always',term='도아홈',numbers=None):
    row=dict(id='old|v|미식별',status='보류',slip='',details=[
        dict(no='1',name='22발주건',header='22발주건',note='도아홈안방'),
        dict(no='2',name='22발주건',header='22발주건',note='다른업체')])
    review.save(path,lambda:dict(rows=[row]),dict(id=row['id'],details=row['details'],
                action='cancel',numbers=numbers or ['1'],mode=mode,term=term))


@pytest.mark.parametrize('mode',['once','missing','duplicate'])
def test_temporary_does_not_teach(path_fixture,mode):
    cancel(path_fixture,mode)
    table,choices=ex.project(path_fixture,[])
    assert len(table)==2 and not choices and table[1][5]==ex.MODES[mode]
    reviews=read_reviews(path_fixture)
    assert partition(quote('old'),reviews)[1][0]['cancel_reason']==ex.MODES[mode]
    assert not partition(quote(),reviews)[0]['exclusion_terms']


@pytest.fixture
def path_fixture(tmp_path,monkeypatch):
    monkeypatch.setattr(review,'customers_for_rules',lambda s:[])
    return tmp_path


def test_scope_conflict_and_disable(path_fixture):
    path=path_fixture
    cancel(path)
    rev=read_reviews(path)
    assert not partition(quote('old'),rev)[0]['exclusion_terms']
    future=partition(quote(),rev)[0]
    out=group_estimate(future,[])
    assert [r['no'] for r in out['excluded']]==['1']
    assert [r['no'] for r in out['reviews']]==['2']
    assert not group_estimate(partition(quote(note='도아홈디자인'),rev)[0],[])['excluded']
    assert len(group_estimate(partition(quote(header='도아홈'),rev)[0],[])['excluded'])==2
    shop=dict(code='A',team='매장',name='도아홈',grade='1단가')
    assert not group_estimate(future,[shop])['excluded']
    assert group_estimate(future,[shop],portions={('new','v','A'):[('A',['1'])]})['orders']
    stamp=ex.snapshot(path)[1]['도아홈'][0]
    with pytest.raises(ValueError):
        review.manage(path,dict(action='disable',term='도아홈',stamp='stale'))
    review.manage(path,dict(action='disable',term='도아홈',stamp=stamp))
    assert not ex.snapshot(path)[1]
    assert len(partition(quote('old'),read_reviews(path))[1])==1


def test_mixed_and_generic_refused(path_fixture,monkeypatch):
    for args in [dict(numbers=['1','2']),dict(term='22발주건'),dict(term=''),dict(mode='arbitrary')]:
        with pytest.raises(ValueError):
            cancel(path_fixture,**args)
    monkeypatch.setattr(review,'customers_for_rules',lambda s:[dict(team='매장',name='우리매장',short_names={'도아홈'})])
    with pytest.raises(ValueError):
        cancel(path_fixture)
    assert not read_reviews(path_fixture)
    assert not ex.snapshot(path_fixture)[0]


def test_history_repeat_and_manual_promotion(path_fixture):
    path=path_fixture
    with sqlite3.connect(path/'orders.sqlite') as db:
        db.execute('create table store_reviews(file,version,no,name,canceled,stamp)')
        db.executemany('insert into store_reviews values(?,?,?,?,?,?)',[(f,'v','1','',1,'stamp') for f in ['old','old2']]+[('old','v','2','',0,'stamp')])
    for _ in range(2):
        ex.backfill(path,[quote('old'),quote('old2')])
    table,options=ex.project(path,[])
    assert len(table)==3 and len(options)==1 and options[0]['files']==2 and options[0]['count']==2
    assert not ex.snapshot(path)[1]
    review.manage(path,dict(action='enable',term='도아홈'))
    assert '도아홈' in ex.snapshot(path)[1]
    assert not ex.valid('성준') and not ex.valid('김은선 / 견적건')
    assert not ex.valid('21발주건') and not ex.valid('실타상좌950')


@pytest.mark.parametrize('root,label,new', [
    ('슬로','슬로현','슬로새현장'), ('네스','네스세','네스베리트'), ('모드','모드롯','모드삼입구')])
def test_approved_prefix(path_fixture,root,label,new):
    path=path_fixture
    with sqlite3.connect(path/'orders.sqlite') as db:
        ex.setup(db)
        db.execute('insert into exclusion_log values(?,?,?,?,?,?,?,?)',
                   ('f','v','1','legacy',label,'',label,'stamp'))
    assert not ex.snapshot(path)[1]
    review.manage(path,dict(action='enable',term=root))
    table,choices=ex.project(path,[])
    assert len(table)==2 and '공통 명칭 '+root in table[1][5]
    assert [r['term'] for r in choices if r['prefix'] and r['active']]==[root]
    future=partition(quote(note=new),read_reviews(path))[0]
    assert [r['no'] for r in group_estimate(future,[])['excluded']]==['1']
    assert not ex.matches(root,'위'+new)
    assert ex.conflicts(root,[dict(name=new,team='매장')])
    review.manage(path,dict(action='disable',term=root,stamp=choices[0]['stamp']))
    assert not ex.snapshot(path)[1]


def test_site_four():
    assert ex.matches('아빈벽산','아빈벽산4 가스켓 앙카 조립')
