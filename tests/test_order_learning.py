import json
import sqlite3

from orders.customers import operational_customers, store_match
from orders.learning import learn
from orders.planner import group_estimate


def fixture(note='방산중앙 실타상좌', status='등록 완료', slip='20261222-49'):
    order = ['id','2026-12-21','261221-390','방산중앙(BJ)인테리어','001',1,status,'',slip]
    row = ['line',order[1],order[2],'id','37',note,order[3],'001'] + ['']*11 + [status,'',slip]
    return {'id':order}, [row]


def test_history_and_unrelated_notes(tmp_path):
    stores = [dict(code='001',name='방산중앙(BJ)인테리어',team='매장')]
    orders, lines = fixture()
    learned, table = learn(stores,orders,lines*2)
    assert learned == {'001':{'방산중앙'}}
    assert len(table) == 2 and table[1][4] == 1
    for text in ('김원경 / 방산중앙','유리X','키홈상','김은선 / 성준','', '방산'):
        assert not learn(stores,*fixture(text))[0]
    assert not learn(stores,*fixture(status='보류'))[0]
    assert not learn(stores,*fixture(slip=''))[0]
    assert not learn(stores+[dict(code='002',name='방산중앙목재',team='매장')],orders,lines)[0]
    assert not learn([dict(stores[0],name='방산중앙(폐업)')],orders,lines)[0]
    assert not learn([dict(stores[0],team='특판')],orders,lines)[0]


def test_next_order_uses_confirmed_code_without_reusing_shared_alias(tmp_path):
    names = ['방산중앙(BJ)인테리어','방산종합설비']
    (tmp_path/'customers_lookup.json').write_text(json.dumps([[f'00{i}',n,'매장'] for i,n in enumerate(names,1)]))
    (tmp_path/'customer_aliases.json').write_text(json.dumps([[n,'방산'] for n in names]))
    orders, lines = fixture()
    db = sqlite3.connect(tmp_path/'dashboard.sqlite')
    db.executescript('create table entries(tab,k,v);create table meta(k,v);')
    with db:
        db.executemany('insert into entries values(?,?,?)',[
            ('주문처리현황','id',json.dumps(orders['id'])),('주문품목상세','line',json.dumps(lines[0]))])
    customers = operational_customers(tmp_path,tmp_path)
    q = dict(header_note='몰딩 발주건',lines=[dict(no='7',note='김은선 / 방산중앙 현장')])
    assert group_estimate(q,customers)['orders'][0]['customer_code']=='001'
    assert not store_match('방산',customers)['code']
    assert group_estimate(dict(q,header_note='이종흠'),customers)['excluded']
    with db:
        db.execute('insert into meta values(?,?)',('inactive_lines','["line"]'))
    assert not store_match('방산중앙',operational_customers(tmp_path,tmp_path))['code']
    db.close()
