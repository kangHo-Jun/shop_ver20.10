import json
import sqlite3
import pytest
from dashboard import review
from orders import manual_aliases as manual
from orders.customers import operational_customers,store_match
from orders.learning import learn
from orders.planner import group_estimate
from orders.review import partition,read_reviews


@pytest.fixture
def stores(tmp_path,monkeypatch):
    (tmp_path/'customers_lookup.json').write_text(json.dumps([
        ['001','(주)하늘인테리어','매장'],['002','다른업체','매장'],['003','외부','특판']]))
    (tmp_path/'customer_aliases.json').write_text('[]')
    def customers():
        return operational_customers(tmp_path,tmp_path)
    monkeypatch.setattr(review,'customers_for_rules',lambda _:customers())
    return customers


def assign(path,note='김은선 / 파랑 현장',name='(주)하늘인테리어',**kwargs):
    row=dict(id='old|v|미식별',status='보류',slip='',details=[dict(no='1',name='',note=note)])
    state=lambda:dict(rows=review.display([row],path))
    review.save(path,state,dict(id=row['id'],details=state()['rows'][0]['details'],numbers=['1'],
                               name=name,action='name',assign=True,**kwargs))


def test_manual_scope_and_replay(tmp_path,stores):
    assign(tmp_path)
    customers=stores()
    q=dict(file_key='old',source_sha256='v',lines=[dict(no=n,note='파랑 문틀') for n in ('1','2')])
    current=group_estimate(partition(q,read_reviews(tmp_path))[0],customers)
    assert [x['no'] for x in current['reviews']]==['2']
    assert current['orders'][0]['customer_code']=='001'
    assert len(group_estimate(dict(q,file_key='next'),customers)['orders'][0]['lines'])==2
    assert not store_match('파랑새',customers)['code']
    assert store_match('다른업체 파랑',customers)['code']=='002'
    assert group_estimate(dict(q,file_key='next',header_note='김원경'),customers)['excluded']
    assert learn(customers,{},[])[1][1][7]=='수동 지정 · 파랑'
    (tmp_path/'customer_aliases.json').write_text(json.dumps([['다른업체','파랑']]))
    assert not stores()[0].get('manual_names')


@pytest.mark.parametrize('note',['유리X','김은선 / 견적건','키홈상','강덕훈 / 식기25','', '100*9t','김원경 / 하늘'])
def test_generic(note):
    assert not manual.candidate(note)


def test_once_and_conflict(tmp_path,stores):
    for args in [dict(name='외부'),dict(name='미등록'),dict(note='다른업체')]:
        with pytest.raises(ValueError):
            assign(tmp_path,**args)
    assign(tmp_path,learn=False)
    assert not store_match('파랑',stores())['code']
    assert read_reviews(tmp_path).assigned=={('old','v','1'):'001'}
    with sqlite3.connect(tmp_path/'orders.sqlite') as db:
        db.execute("update store_reviews set canceled=1")
    assert not read_reviews(tmp_path).assigned


def test_import_confirmed(tmp_path,stores):
    (tmp_path/'customer_aliases.json').write_text(json.dumps([['하늘인테리어','파랑']]))
    (tmp_path/'confirmed_customer_lines.json').write_text(json.dumps([
        ['old','v','1','파랑 문틀','001'],['old','v','2','유리X','001']]))
    assert stores()[0]['manual_names']=={'파랑'}
