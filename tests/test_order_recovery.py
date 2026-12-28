import sqlite3
import subprocess
from unittest.mock import Mock
import pytest
import mac_orders as w
from orders import recovery as r, report_check as web
from dashboard.history import records

SLIP='20261223-45'
PAYLOAD={'SaleOrderList':[{'BulkDatas':dict(PROD_CD='A',QTY='8.0',PRICE='11300',SUPPLY_AMT='90400',IO_DATE='20261223')}]}
ROW=['A',8,11300,90400]


def test_lost_new_save_exact_match_only():
    assert r.reconcile({}, {SLIP:[ROW]}, None, PAYLOAD)==SLIP
    for actual in ([], [ROW,ROW], [['A',7,11300,79100]], [['A',8,11000,88000]]):
        with pytest.raises(r.RetryLater):
            r.reconcile({}, {SLIP:actual}, None, PAYLOAD)
    with pytest.raises(r.NeedsReview):
        r.reconcile({}, {SLIP:[ROW],'20261223-46':[ROW]}, None, PAYLOAD)


def test_append_needs_existing_rows_plus_increment():
    before={SLIP:[ROW]}
    with pytest.raises(r.RetryLater):
        r.reconcile(before,before,SLIP,PAYLOAD)
    assert r.reconcile(before,{SLIP:[ROW,ROW]},SLIP,PAYLOAD)==SLIP


def test_read_timeout_forces_browser_recovery(monkeypatch,tmp_path):
    run=Mock(side_effect=[subprocess.TimeoutExpired('read',1),[]])
    monkeypatch.setattr(web,'run',run)
    monkeypatch.setattr(w.time,'sleep',lambda t:None)
    w.report('report',tmp_path/'r.xlsx','2026-12-23/2026-12-23')
    assert [a.args[1]['YR_RECOVER'] for a in run.call_args_list]==[False,True]


def test_failed_login_switches_to_web_without_resending(monkeypatch):
    import erp_api
    db=sqlite3.connect(':memory:')
    db.execute('create table attempts(id primary key, version,status,slip)')
    r.remember(db,'k',{},None,PAYLOAD,'고객')
    monkeypatch.setattr(erp_api,'REAL',True)
    monkeypatch.setattr(erp_api,'send_one',Mock(side_effect=SystemExit('이전 로그인 실패 기록')))
    send=Mock()
    monkeypatch.setattr(web,'create_order',send)
    report=Mock(side_effect=[[],[('2026/12/23 -45','', 'A','품목',8,11300,90400,'고객')]])
    monkeypatch.setattr(w,'report_rows',report)
    with pytest.raises(r.RetryLater):
        w.submit(db,'k','v',PAYLOAD)
    assert w.reconcile_order(db,'k')==SLIP
    assert db.execute('select status,slip from attempts').fetchone()==('Ai확인대기',SLIP)
    send.assert_called_once()


def test_browser_product_fallback(monkeypatch):
    import erp_api,item_register
    db=sqlite3.connect(':memory:')
    db.execute('create table item_attempts(code primary key)')
    monkeypatch.setattr(erp_api,'REAL',True)
    monkeypatch.setattr(w,'wait_api',lambda:None)
    monkeypatch.setattr(w,'open_now',lambda:True)
    monkeypatch.setattr(item_register,'api_lookup',Mock(side_effect=SystemExit(2)))
    monkeypatch.setattr(web,'lookup',Mock(side_effect=[{}, {'A':dict(name='상품',status='active')}]))
    save=Mock()
    monkeypatch.setattr(web,'create_items',save)
    rows=[('A','상품',8,11300)]
    assert w.ensure_products(db,rows)==rows
    save.assert_called_once_with({'A':'상품'})
    assert w.browser_selected(db)
    assert not w.browser_selected(sqlite3.connect(":memory:"))


def test_retry_display_and_completion_priority():
    q=dict(file_key='2026-12-16_261216-001_임업',estimate_date='2026-12-16',estimate_number='261216-001',source_sha256='v',
           lines=[dict(no='1',note='거래처테스트',unit_price='100',quantity='1',generated_code='A')])
    cs=[dict(code='009',name='거래처테스트',grade='2단가',active=True)]
    k='임업|261216-001|009'
    latest={'results':[[k,'자동 재시도','주문 재조회']]}
    for status,expected in [('저장확인필요','자동 재시도'),('Ai확인대기','자동 재시도'),('완료','등록 완료')]:
        orders,lines=records([q],[],cs,latest,{k:('v',status,SLIP)},{})
        assert next(iter(orders.values()))[6]==expected
        assert next(iter(lines.values()))[19]==expected
    assert r.classify(ValueError('품목 충돌'))[0]=='확인필요'
    assert r.classify(TimeoutError())[0]=='자동 재시도'


def test_cap_splits_report_and_preserves_both_dates(monkeypatch):
    from datetime import date
    import openpyxl
    calls=[]
    def export(mode,path,dates):
        calls.append(dates)
        start,end=dates.split('/')
        wb=openpyxl.Workbook(write_only=True)
        ws=wb.create_sheet()
        ws.append([dates.replace('-','/')])
        ws.append(['','','품목코드','품목명(규격)','수량','','','거래처명'])
        for _ in range(5000 if start!=end else 1):
            ws.append([start])
        wb.save(path)
    monkeypatch.setattr(w,'report',export)
    assert w.report_rows(date(2026,12,1),date(2026,12,2))==[('2026-12-01',),('2026-12-02',)]
    assert len(calls)==3


def test_report_window_has_no_missing_or_repeated_dates(monkeypatch):
    from datetime import date
    intervals=[]
    def read(a,b):
        intervals.append((a,b))
        return []
    monkeypatch.setattr(w,'report_rows',read)
    w.duplicate_check(dict(estimate_date='2026-12-23',_customer='매장',estimate_number='261222-461'),
                      [],date(2026,12,23))
    assert intervals==[(date(2026,12,1),date(2026,12,16)),(date(2026,12,17),date(2026,12,31))]


@pytest.mark.parametrize('scenario', ['clear', 'duplicate', 'timeout', 'auth'])
def test_report_retry_through_worker(monkeypatch,tmp_path,scenario):
    import json
    import erp_api
    import openpyxl
    day=w.datetime.now(w.SEOUL).date()
    num=day.strftime('%y%m%d')+'-101'
    slip=day.strftime('%Y%m%d')+'-2'
    quote=dict(file_key=f'{day}_{num}_산업',source_sha256='v',estimate_number=num,
               estimate_date=str(day),lines=[dict(no='1', note='우리매장', quantity='1',
               unit_price='1000', generated_code='NEW',generated_name='품목')])
    (tmp_path/'customers_lookup.json').write_text(json.dumps([['00001','우리매장','매장','','1단가']]))
    (tmp_path/'customer_aliases.json').write_text('[]')
    monkeypatch.setattr(w,'STATE',tmp_path)
    monkeypatch.setattr(w,'ERP',tmp_path)
    monkeypatch.setattr(w,'open_now',lambda:True)
    monkeypatch.setattr(w,'sheets',lambda:lambda s:[['NEW','품목']] if s=='Sheet1!O5:P' else [])
    monkeypatch.setattr(w,'operational_batches',lambda rows:([quote],[]))
    monkeypatch.setattr(w,'ensure_products',lambda db,items,*args:items)
    monkeypatch.setattr(w,'wait_api',lambda:None)
    monkeypatch.setattr(w.time,'sleep',lambda _:None)
    monkeypatch.setattr(erp_api,'REAL',True)
    save=Mock(return_value=(200,dict(Data=dict(FailCnt=0,SuccessCnt=1,SlipNos=[slip]))))
    monkeypatch.setattr(erp_api,'send_one',save)
    monkeypatch.setattr(web,'screen',lambda *args:dict(space=1,page='p2'))
    calls=[]
    def export(script,env):
        if script=='set_ai_status.js':
            assert env['ECOUNT_NEW_VOUCHER']==slip
            return []
        assert script=='erp_screen.js' and env['YR_MODE']=='report'
        assert env['YR_REPORT_RETRY'] == (env['YR_RECOVER'] or scenario=='timeout' and len(calls)==2)
        calls.append((env['YR_START'],env['YR_END'],env['YR_RECOVER']))
        if scenario=='auth':raise r.NeedsReview('ERP 인증 확인 필요')
        if len(calls)==1 or scenario=='timeout':raise subprocess.TimeoutExpired('read',1)
        book=openpyxl.Workbook()
        ws=book.active
        ws.append(['/'.join(calls[-1][:2]).replace('-','/')])
        ws.append(['','','품목코드','품목명(규격)','수량','','','거래처명'])
        if scenario=='duplicate' and env['YR_START']<=str(day)<=env['YR_END']:
            ws.append([day.strftime('%Y/%m/%d')+' -5','','NEW','품목',1,1000,1000,'우리매장'])
        book.save(env['YR_OUTPUT'])
        return []
    monkeypatch.setattr(web,'run',export)
    result=w.run()['results'][0]
    if scenario=='auth':
        assert len(calls)==1
    else:
        assert calls[1]==(*calls[0][:2],True)
        assert sum(c[2] for c in calls)==1
    if scenario=='clear':
        assert result[1:]==['완료',slip]
        w.run()
        save.assert_called_once()
    else:
        save.assert_not_called()
        if scenario=='timeout':assert len(calls)==3 and result[1]=='자동 재시도'
        if scenario=='duplicate':assert '기존 주문 후보' in result[2]


def test_report_tab_switch_is_read_only():
    """Run the actual tab selection code without a browser or a live ERP."""
    import shutil
    node=shutil.which('node')
    if not node:
        pytest.skip('node unavailable')
    script=(web.BASE/'erp_screen.js').read_text()
    prefix=script.split('if (!(await page.url())')[0]
    subprocess.run([node,'--input-type=module'],input="""
import assert from 'node:assert/strict';
const old={url:async()=>{throw Error('stuck renderer')}},fresh={};
let opened=0;
const listTaskSpaces=async()=>[],taskSpace=async()=>({
  pages:async()=>[old],newPage:async()=>{opened++;return fresh}
});
async function select(mode,recover){
 process.env.YR_MODE=mode;
 if(recover)process.env.YR_RECOVER='1';else delete process.env.YR_RECOVER;
""" + prefix + """
 return page;
}
assert.equal(await select('report',false),old);
assert.equal(await select('report',true),fresh);
assert.equal(await select('new',false),old);
assert.equal(opened,1);
""",check=True,text=True)
