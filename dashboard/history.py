from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
import json
import sqlite3

from mac_orders import STATE, SAVED, HOLD, CLOSED_ESTIMATES, EXCLUDED_ORDERS
from orders.source_rows import split_orders
from orders.planner import group_estimate, preview_prices

ORDERS='주문처리현황'
LINES='주문품목상세'
OH=['기록 ID','원본일','원본번호','거래처','거래처코드','품목 행 수','상태','사유','ERP 주문번호','공급가액','부가세','합계','상태 확인 시각','ERP 전송 시각','Ai 확인 시각','단계 이력']
LH=['기록 ID','원본일','원본번호','주문 기록 ID','NO','비고 원문','거래처','ERP 거래처코드','원본 품목코드','최종 품목코드','품명','규격','수량','영림단가','등급','배율','적용 단가','공급가액','부가세','상태','사유','ERP 주문번호']


def money(v):
    return int(Decimal(str(v)).quantize(Decimal('1'),rounding=ROUND_HALF_UP))


def records(quotes,rejected,customers,latest,attempts,events,portions=None,reviews=None):
    from orders.review import partition
    from .review import REASON, customer_label
    reviews = reviews or {}
    results={r[0]:r[1:] for r in latest.get('results',[])}
    orders,lines={},{}
    for q in quotes:
        num=q['estimate_number']; day=q.get('estimate_date',''); stem=q['file_key'].rsplit('_',1)[-1]+'|'+num
        notes = reviews.get((q['file_key'],q['source_sha256']), {})
        q, canceled = partition(q, reviews)
        group = preview_prices(group_estimate(q, customers, portions=portions))
        parts = []
        for order in split_orders(q, group['orders'], portions or {}):
            customer = order['customer']
            hold_token = '품목보류-' + customer['code']
            hold = results.get(stem + '|' + hold_token, [])
            reasons = hold[2] if len(hold) >= 4 and hold[3] == q['source_sha256'] else {}
            if stem + '|' + order['portion'] in attempts:
                reasons = {}
            ready, pending = [], []
            for line in order['lines']:
                reason = reasons.get(str(line['no']))
                if reason:
                    pending.append(dict(line, reason=reason))
                else:
                    ready.append(line)
            if ready:
                parts.append((order['portion'], customer['name'], customer.get('grade', ''), ready, ''))
            if pending:
                parts.append((hold_token, customer['name'], customer.get('grade', ''), pending, hold[1]))
        duplicates = defaultdict(list)
        for entry in group['excluded']:
            if entry.get('duplicate_customer'):
                duplicates[entry['duplicate_customer']].append(entry)
        for customer_code, entries in duplicates.items():
            parts.append((customer_code, entries[0]['duplicate_name'], '', entries, entries[0]['reason']))
        exclusions = [e for e in group['excluded'] if not e.get('duplicate_customer')]
        for label,entries in [('제외',exclusions),('미식별',group['reviews'])]:
            reasons={e['no']:e['reason'] for e in entries}
            items=[dict(l,reason=reasons[l['no']]) for l in q['lines'] if l['no'] in reasons]
            if items: parts.append((label,'','',items, ' / '.join(dict.fromkeys(reasons.values())) if label=='제외' else '거래처 확인 필요'))
        if canceled:
            parts.append(('취소','','',canceled,' / '.join(dict.fromkeys(l['cancel_reason'] for l in canceled))))
        held = defaultdict(list)
        for item in group['held_items']:
            held[item['customer']['code']].append(item)
        for customer_code, items in held.items():
            parts.append(('품목보류-'+customer_code, items[0]['customer']['name'], '', items, ' / '.join(dict.fromkeys(l['reason'] for l in items))))
        for code,name,grade,items,reason in parts:
            key=stem+'|'+code
            identity=q['file_key']+'|'+q['source_sha256']+'|'+code
            result=results.get(key) or results.get(num) or []
            state=result[0] if result else '접수'
            if num in HOLD: state='보류'; reason='지정 보류 견적'
            if code == '미식별':
                state = '보류'
            elif result and state == '보류' and len(result) > 1:
                reason = result[1]
            elif state == '확인필요' and group['reviews'] and not reason and len(result) == 1:
                state = '등록 대기'
            if code=='제외':state='제외'
            elif result and state in ('확인필요','자동 재시도') and len(result)>1:
                reason=result[1]
                if state=='확인필요' and ('ERP 주문현황 조회 실패' in reason or '이전 로그인 실패 기록' in reason):
                    state,reason='자동 재시도','ERP 연결 및 전표 재조회'
            if state=='등록대상없음':state='제외'
            if code.startswith('품목보류-'):state='보류';reason=' / '.join(dict.fromkeys(l['reason'] for l in items))
            slip=''
            history=[e for e in events.get(key,[]) if e[1]!='조회 종료']
            sent=[e for e in history if e[1]=='ERP 전송']
            sent_at=sent[-1][0] if sent else ''
            pricing = [e for e in history if e[1] in ('ERP 전송', 'ERP 단가 수정 확인')]
            payload = [x['BulkDatas'] for x in pricing[-1][2].get('SaleOrderList', [])] if pricing else []
            attempt=attempts.get(key)
            if attempt and attempt[0]==q['source_sha256']:
                state,slip=attempt[1:]
                state={'Ai확인대기':'Ai 확인 대기','저장확인필요':'저장 확인 필요','완료':'등록 완료'}.get(state,state)
                if attempt[1] in ('Ai확인대기','저장확인필요') and result and result[0]=='자동 재시도':
                    state='자동 재시도'
            elif num in SAVED:
                state='등록 확인';slip=SAVED[num]
            elif history and history[-1][0]>latest.get('at','') and not attempt:
                state=history[-1][1]
            if attempt and attempt[0]==q['source_sha256'] and state=='등록 완료':
                reason=''
            elif attempt and attempt[0]==q['source_sha256'] and state in ('기존 전표 확인','확인필요'):
                reason=next((data['reason'] for _,stage,data in reversed(history)
                             if stage==state and data.get('version')==attempt[0] and data.get('reason')), '')
            elif '기존 주문 후보' in reason:state='기존 주문 후보'
            existing_slip = (num=='261216-035' and q['source_sha256']=='892e2d8325922741fd50d0a377c5a2c7e443c2232750e380ff59945fe9734cb8'
                             and code.removeprefix('품목보류-')=='3780702439')
            if existing_slip:
                state,slip,reason='기존 전표 확인','20261218-13','기존 전표 품목·수량 대조 완료'
            closed_unmatched = num in CLOSED_ESTIMATES and code=='미식별'
            if closed_unmatched:
                state,reason='제외','업체명 미확인 · 사용자 지정 제외'
            user_excluded = key in EXCLUDED_ORDERS and not attempt
            if user_excluded:
                state,reason='제외','사용자 지정 등록 제외'
            if items[0].get('duplicate_customer') and not attempt:
                state,reason,slip='제외',items[0]['reason'],''
            manual = code in ('미식별','취소')
            def label(item):
                return notes.get(str(item['no']), ('',))[0] or q.get('header_note','')
            if manual:
                name = customer_label([label(item) for item in items])
                if code == '취소':
                    state,slip='취소',''
            totals=[]
            for i,l in enumerate(items):
                b=payload[i] if i<len(payload) else {}
                price=b.get('PRICE',l.get('preview_unit_price',''))
                supply=vat=''
                if price!='':
                    supply=money(Decimal(str(price))*Decimal(str(l['quantity']).replace(',','')))
                    vat=money(Decimal(supply)/10)
                    totals.append((supply,vat))
                line_id=identity+'|'+str(l['no'])
                import re
                tier=re.search(r'(?<!\d)([123])\s*단가',grade)
                mult={'1':1.027,'2':1.16,'3':1.25}[tier[1]] if price!='' and tier else ''
                if code.startswith('품목보류-') and num == '261216-035':
                    line_id=q['file_key']+'|'+q['source_sha256']+'|'+l['customer']['code']+'|'+str(l['no'])
                line_reason = reason if user_excluded or closed_unmatched or existing_slip or state=='등록 완료' else l.get('reason',reason)
                if state=='취소':
                    line_reason=l.get('cancel_reason',reason)
                elif l.get('product_reason') and not b.get('PROD_CD'):
                    line_reason = ' / '.join(filter(None, (line_reason, l['product_reason'])))
                lines[line_id]=[line_id,day,num,identity,l['no'],l.get('note',''),label(l) if manual else name,code.split('~')[0].removeprefix('품목보류-') if name and not manual else '',
                    l.get('generated_code',''),b.get('PROD_CD') or l.get('confirmed_code') or l.get('final_code',''),l.get('generated_name') or l.get('item',''),
                    l.get('spec',''),l.get('quantity',''),l.get('unit_price',''),grade,mult,price,supply,vat,state,line_reason,slip]
            complete_sum=len(totals)==len(items) and bool(items)
            sums=[sum(x[n] for x in totals) for n in (0,1)]
            ai=next((e[0] for e in reversed(history) if e[1]=='완료'),'')
            orders[identity]=[identity,day,num,name,code.split('~')[0].removeprefix('품목보류-') if name and not manual else '',len(items),state,reason,slip,
                *(sums+[sum(sums)] if complete_sum else ['','','']), '',sent_at,ai,
                '\n'.join(e[0]+' '+e[1] for e in history[-30:])]
    for r in rejected:
        k='접수검증|'+str(r.get('file_key') or r.get('row'))+'|'+str(r.get('version',''))
        orders[k]=[k,'',r.get('file_key',''),'','',0,'접수 오류',r['reason'],'','','','','','','','']
    return orders,lines


def manual_history():
    # Confirmed 12/15 ERP voucher prior to automatic Ai tagging.
    k='수동|261215-082|3038800455'; day='2026-12-15'; num='261215-082'; cust='주식회사 글로벌하우징'; slip='20261215-33'
    order=[k,day,num,cust,'3038800455',3,'등록 확인','기존 실전표 재조회 · Ai 도입 전',slip,1971410,197141,2168551,'2026-12-15T15:55:08+09:00','2026-12-15T15:55:08+09:00','','']
    lines={}
    for no,(code,item,qty,unit,price) in enumerate([('Y89평60','영림89 평60(60*9)',230,3320,3851),('Y89걸레90','영림89 901걸레받이(90*9)',160,4490,5208),('Y89코너20인코너','영림89 코너기둥20 (20*20*9) 인코너랩핑',80,2720,3155)],1):
        key=k+'|'+str(no)
        lines[key]=[key,day,num,k,no,'김원경 / 글로벌하우징'+('  주문재기둥(20*20*9T) 인사이드래핑 기둥' if no==3 else ''),cust,'3038800455',code if no<3 else '',code,item,'/',qty,unit,'2단가',1.16,price,price*qty,money(Decimal(price*qty)/10),'등록 확인','기존 전표',slip]
    return {k:order},lines
