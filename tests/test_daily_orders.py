from datetime import date
from decimal import Decimal

import pytest

from mac_orders import daily_target, body, append_order
from orders.registration import order_defaults

DAY = date(2026,12,17)
QUOTE = {'estimate_number':'261217-001','_customer':'우리매장'}
ROW = ('2026/12/17 -2','','OLD','다른 품목',1,50,50,'우리매장','')


def target(rows, managed=()):
    return daily_target(rows,QUOTE,DAY,{'NEW'},{'품목'},managed)


def test_day_groups_and_ambiguous_or_missing_slips():
    assert target([]) is None
    assert target([ROW,ROW])=='20261217-2'
    assert target([('2026/12/16 -2',*ROW[1:])]) is None
    with pytest.raises(ValueError,match='복수'):
        target([ROW,('2026/12/17 -3',*ROW[1:])])
    with pytest.raises(ValueError,match='재조회'):
        target([],['20261217-2'])
    with pytest.raises(ValueError,match='기존 주문 후보'):
        target([(*ROW[:2],'NEW',*ROW[3:])])


def test_blank_remarks_and_uncertain_append_is_not_repeated(monkeypatch):
    import sqlite3
    from orders import report_check
    order=dict(registration=order_defaults(),customer_code='00001')
    payload=body(QUOTE,order,[('NEW','품목',Decimal(2),500)],DAY)
    assert 'REMARKS' not in payload['SaleOrderList'][0]['BulkDatas']
    db=sqlite3.connect(':memory:')
    db.execute('create table attempts(id primary key, version,status,slip)')
    def lost(*args):
        raise RuntimeError('lost')
    monkeypatch.setattr(report_check,'edit_order',lost)
    with pytest.raises(RuntimeError):
        append_order(db,'source','v','20261217-2',payload,'우리매장')
    assert db.execute('select status,slip from attempts').fetchone()==('저장확인필요','20261217-2')
    with pytest.raises(sqlite3.IntegrityError):
        append_order(db,'source','v','20261217-2',payload,'우리매장')


def test_later_approval_only_appends_new_rows():
    from orders.source_rows import split_orders
    q=dict(file_key='산업', source_sha256='v')
    order=dict(customer_code='007',lines=[{'no':'1'},{'no':'2'},{'no':'3'}])
    portions={('산업','v','007'):[('007',['1','3'])]}
    batches=list(split_orders(q,[order],portions))
    assert [(o['portion'],[l['no'] for l in o['lines']]) for o in batches]==[('007',['1','3']),('007~2',['2'])]


def test_worker_links_two_estimates_to_one_voucher(monkeypatch,tmp_path):
    import json
    import sqlite3
    import mac_orders as worker
    from orders import report_check
    import erp_api
    erp=tmp_path/'erp'
    erp.mkdir()
    (erp/'customers_lookup.json').write_text(json.dumps([['00001','우리매장','매장','','1단가']]))
    (tmp_path/'customer_aliases.json').write_text('[]')
    quotes=[dict(file_key=f'2026-12-17_261217-00{i}_임업',source_sha256=str(i),estimate_number=f'261217-00{i}',
                 estimate_date='2026-12-17',lines=[dict(no='1',note='우리매장',quantity='1',unit_price='1000',
                                                       generated_code='NEW',generated_name='품목')]) for i in (1,2)]
    monkeypatch.setattr(worker,'STATE',tmp_path)
    monkeypatch.setattr(worker,'ERP',erp)
    monkeypatch.setattr(worker,'open_now',lambda:True)
    monkeypatch.setattr(worker,'sheets',lambda:lambda sheet:[['NEW','품목']] if sheet=='Sheet1!O5:P' else [])
    monkeypatch.setattr(worker,'operational_batches',lambda rows:(quotes,[]))
    monkeypatch.setattr(worker,'wait_api',lambda:None)
    monkeypatch.setattr(worker,'ensure_products',lambda db,items,required,failures:items)
    monkeypatch.setattr(worker,'report',lambda *args:None)
    slip=worker.datetime.now(worker.SEOUL).strftime('%Y%m%d')+'-1'
    new=[]
    edits=[]
    def save(kind,payload):
        new.append(payload)
        return 200,{'Data':{'FailCnt':0,'SuccessCnt':1,'SlipNos':[slip]}}
    monkeypatch.setattr(erp_api,'send_one',save)
    monkeypatch.setattr(erp_api,'REAL',True)
    monkeypatch.setattr(report_check,'edit_order',lambda *args:edits.append(args))
    monkeypatch.setattr(worker,'duplicate_check',lambda q,items,date,managed: next(iter(managed),None))
    for _ in range(2):
        assert all(r[1:] == ['완료',slip] for r in worker.run()['results'])
    assert len(new)==len(edits)==1
    assert edits[0][:2]==(slip,'우리매장')
    with sqlite3.connect(tmp_path/'orders.sqlite') as db:
        assert db.execute('select count(*) from attempts where slip=?',(slip,)).fetchone()[0]==2


def test_partial_order_only_sends_verified_rows_and_resumes(monkeypatch, tmp_path):
    import json
    import sqlite3
    import mac_orders as worker
    import item_register
    import erp_api
    from dashboard.history import records
    from orders.source_rows import load_portions
    from orders import report_check

    (tmp_path/'customers_lookup.json').write_text(json.dumps([['A','소망','매장','','3단가']]))
    (tmp_path/'customer_aliases.json').write_text('[]')
    quote = dict(file_key='2026-12-16_261216-445_산업', source_sha256='v',
                 estimate_number='261216-445', estimate_date='2026-12-16',
                 lines=[dict(no=str(i), note='소망' if i < 3 else '', quantity='1',
                             generated_code=code, generated_name=code, unit_price='1000')
                        for i, code in enumerate(['ONE','TWO','THREE'], 1)])
    monkeypatch.setattr(worker, 'STATE', tmp_path)
    monkeypatch.setattr(worker, 'ERP', tmp_path)
    monkeypatch.setattr(worker, 'open_now', lambda: True)
    monkeypatch.setattr(worker, 'operational_batches', lambda rows: ([quote], []))
    monkeypatch.setattr(worker, 'sheets', lambda: lambda s: [['ONE','ONE'],['TWO','TWO']] if s=='Sheet1!O5:P' else [])
    monkeypatch.setattr(worker, 'wait_api', lambda: None)
    monkeypatch.setattr(worker, 'report', lambda *args: None)
    monkeypatch.setattr(worker, 'duplicate_check', lambda q,items,date,managed: next(iter(managed),None))
    monkeypatch.setattr(erp_api, 'REAL', True)
    catalog = {'ONE':dict(name='ONE',status='1'), 'TWO':dict(name='다른 규격',status='1')}
    monkeypatch.setattr(item_register, 'api_lookup', lambda codes: catalog)
    sent = []
    slip = worker.datetime.now(worker.SEOUL).strftime('%Y%m%d')+'-7'
    def submit(kind, payload):
        sent.extend(x['BulkDatas']['PROD_CD'] for x in payload['SaleOrderList'])
        return 200, {'Data':dict(SlipNos=[slip], FailCnt=0, SuccessCnt=1)}
    monkeypatch.setattr(erp_api,'send_one',submit)
    monkeypatch.setattr(report_check,'edit_order',lambda slip,name,items: sent.extend(i['PROD_CD'] for i in items))
    summary = worker.run()
    with sqlite3.connect(tmp_path/'orders.sqlite') as db:
        attempts = {k:(v,s,n) for k,v,s,n in db.execute('select * from attempts')}
        customers = worker.operational_customers(tmp_path,tmp_path)
        _, detail = records([quote], [], customers, summary, attempts, {}, load_portions(db))
    assert {row[4]:row[19] for row in detail.values()} == {'1':'등록 완료','2':'보류','3':'보류'}
    assert sent == ['ONE']
    catalog['TWO']['name'] = 'TWO'
    worker.run()
    worker.run()
    assert sent == ['ONE','TWO']
