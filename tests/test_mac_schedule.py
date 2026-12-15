from datetime import datetime
import sqlite3
from unittest.mock import Mock
from decimal import Decimal
import pytest

from orders.mac_schedule import SEOUL, calendar, open_now
import mac_orders


def test_weekdays_saturday_and_holidays():
    entries = calendar()
    assert len(entries) == 270
    assert len(set(tuple(x.values()) for x in entries)) == 270
    cases = [('2026-12-16 07:59',False), ('2026-12-16 08:00',True),
             ('2026-12-16 16:00',True), ('2026-12-16 16:01',False),
             ('2026-12-19 12:00',True), ('2026-12-19 12:01',False),
             ('2026-12-20 10:00',False), ('2026-12-25 10:00',False),
             ('2026-08-17 10:00',False)]
    for text,expected in cases:
        assert open_now(datetime.fromisoformat(text).replace(tzinfo=SEOUL)) is expected


def test_lost_response_blocks_second_call(monkeypatch):
    import erp_api
    db=sqlite3.connect(':memory:')
    db.execute('create table attempts(id text primary key,version text,status text,slip text)')
    api=Mock(side_effect=TimeoutError())
    monkeypatch.setattr(erp_api,'send_one',api)
    with pytest.raises(TimeoutError):
        mac_orders.submit(db,'key','v',{'SaleOrderList':[{}]})
    with pytest.raises(sqlite3.IntegrityError):
        mac_orders.submit(db,'key','v',{'SaleOrderList':[{}]})
    assert api.call_count==1
    assert db.execute('select status from attempts').fetchone()[0]=='저장확인필요'


def test_verified_defaults_in_request():
    from orders.registration import order_defaults
    b=mac_orders.body({'estimate_number':'261215-999'},
        {'registration':order_defaults(), 'customer_code':'0007'},
        [('CODE','품목',Decimal('2.0'),3851)],datetime(2026,12,15).date())['SaleOrderList'][0]['BulkDatas']
    assert (b['EMP_CD'],b['ADD_TXT_04_T'],b['WH_CD'])==('002','매장','100')
    assert (b['SUPPLY_AMT'],b['VAT_AMT'],b['ADD_NUM_01'])==('7702','770','8472')


def test_new_item_is_registered_then_verified_before_use(monkeypatch):
    import item_register, erp_api
    inputs=[('P','품목',Decimal(2),100)]
    db=sqlite3.connect(':memory:')
    db.execute('create table item_attempts(code text primary key)')
    read=Mock(side_effect=[{}, {'P':{'name':'품목','status':'1'}}])
    send=Mock()
    monkeypatch.setattr(mac_orders,'open_now',lambda:True)
    monkeypatch.setattr(mac_orders,'wait_api',lambda:None)
    monkeypatch.setattr(item_register,'api_lookup',read)
    monkeypatch.setattr(erp_api,'send_one',send)
    assert mac_orders.ensure_products(db,inputs)==inputs
    assert read.call_count==2
    send.assert_called_once_with('item',{'ProductList':[{'BulkDatas':{'PROD_CD':'P','PROD_DES':'품목'}}]})
