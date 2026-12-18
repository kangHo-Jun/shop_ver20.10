import json
from datetime import datetime
import pytest
from orders import report_check, store_sync
from orders.customers import operational_customers
from orders.mac_schedule import SEOUL


def test_refresh_once_per_session_and_retain_on_short_export(tmp_path,monkeypatch):
    rows=[[str(i),'매장'+str(i),'매장','','1단가'] for i in range(50)]
    old=rows + [['B','기타','특판','','']]
    (tmp_path/'customers_lookup.json').write_text(json.dumps(old))
    (tmp_path/'customer_aliases.json').write_text('[]')
    rows.append(['001','대명기업','매장','','3단가'])
    monkeypatch.setattr(report_check,'run',lambda *args:['YR_CUSTOMER_PAGE=p1'])
    monkeypatch.setattr(store_sync,'read_pages',lambda p:(rows,52))
    now=datetime(2026,12,17,8,0,tzinfo=SEOUL)
    assert store_sync.refresh(tmp_path,tmp_path,now=now)
    assert not store_sync.refresh(tmp_path,tmp_path,now=now.replace(hour=11))
    monkeypatch.setattr(store_sync,'read_pages',lambda p:(rows[:20],52))
    with pytest.raises(ValueError):
        store_sync.refresh(tmp_path,tmp_path,now=now.replace(hour=12))
    customers=operational_customers(tmp_path,tmp_path)
    assert len(customers)==52
    assert customers[-1]['code']=='001' and customers[-1]['grade']=='3단가'
    assert json.loads((tmp_path/'customers_lookup.json').read_text())==old


def test_pages_and_active_store_only(tmp_path):
    path = tmp_path/'pages.json'
    good = [dict(number=1,total=2,rows=[['001','가','매장','3단가','YES'],['002','나','매장','','NO']]),
            dict(number=2,total=2,rows=[['003','다','특판','','YES']])]
    path.write_text(json.dumps(good))
    assert store_sync.read_pages(path) == ([['001','가','매장','','3단가']],3)
    for broken in ([], good[:1], good[::-1], [good[0],dict(good[1],rows=[])],
                   [good[0],dict(good[1],rows=good[0]['rows'])]):
        path.write_text(json.dumps(broken))
        with pytest.raises(ValueError):
            store_sync.read_pages(path)


def test_reject_wrong_company_even_when_codes_match(tmp_path,monkeypatch):
    rows=[['001','매장가','매장','','3단가']]
    (tmp_path/'customers_lookup.json').write_text(json.dumps(rows))
    monkeypatch.setattr(store_sync,'read_export',lambda path:([['001','타사','매장','','3단가']],1))
    with pytest.raises(ValueError,match='일치율'):
        store_sync.refresh(tmp_path,tmp_path,export='wrong.xlsx')
    assert not (tmp_path/store_sync.SNAPSHOT).exists()
