import sqlite3
import pytest
from dashboard.review import display,save
from dashboard.history import records
from orders.review import partition,read_reviews

KEY='estimate|v1|미식별'
Q=dict(file_key='estimate',source_sha256='v1',estimate_date='2026-12-17',
       estimate_number='261217-376',lines=[dict(no=str(i),note='가공') for i in (1,2)])


def view(folder):
    row=dict(id=KEY,details=[dict(no=str(i),name='') for i in (1,2)],status='보류',slip='')
    return dict(rows=display([row],folder))


def test_cancel_selection_and_replay(tmp_path):
    state=lambda:view(tmp_path)
    data=dict(id=KEY,details=state()['rows'][0]['details'],action='name',numbers=['1'],name='도란디자인')
    save(tmp_path,state,data)
    with pytest.raises(ValueError):
        save(tmp_path,state,dict(data,action='cancel'))
    data.update(action='cancel',details=state()['rows'][0]['details'])
    save(tmp_path,state,data)
    reviews=read_reviews(tmp_path)
    active,canceled=partition(Q,reviews)
    assert [l['no'] for l in active['lines']]==['2']
    assert not partition(dict(Q,source_sha256='v2'),reviews)[1]
    assert len(canceled)==1
    orders,lines=records([Q],[],[],{}, {},{},reviews=reviews)
    assert orders[KEY][5:7]==[1,'보류']
    assert orders['estimate|v1|취소'][3:7]==['도란디자인','',1,'취소']
    assert len(lines)==2
    assert sorted(r['status'] for r in state()['rows'])==['보류','취소']
    with pytest.raises(ValueError):
        save(tmp_path,state,data)


def test_already_sent_or_invalid_selection(tmp_path):
    state=lambda:view(tmp_path)
    body=dict(id=KEY,details=state()['rows'][0]['details'],action='cancel',numbers=['1'])
    with sqlite3.connect(tmp_path/'orders.sqlite') as db:
        db.execute('create table source_portions(file_key,version,customer,token,rows)')
        db.execute('insert into source_portions values(?,?,?,?,?)',('estimate','v1','A','A','["1"]'))
    for payload in (body,dict(body,numbers=['3']),dict(body,action='name',name='=1+1')):
        with pytest.raises(ValueError):
            save(tmp_path,state,payload)
    assert not read_reviews(tmp_path)


def test_original_numbers_for_group_and_partial_cancel():
    from dashboard.server import source_numbers
    by_order = {'k': [str(i) for i in [2,1,*range(56,25,-1)]]}
    assert source_numbers(dict(id='k',count=33),by_order)=='1~2, 26~56'
    assert source_numbers(dict(id='k',count=1,details=[dict(no='26')]),by_order)=='26'
    assert source_numbers(dict(id='k',count=32),by_order)==''
    assert source_numbers(dict(id='k',count=3),{'k':['1','3','4']})=='1, 3~4'
