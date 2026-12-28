"""Operate the dedicated Ecount browser with the existing Mac login."""
import json
import os
from pathlib import Path
import subprocess
import re
import sys
if __package__:
    from .recovery import RetryLater, NeedsReview, BeforeSave
else:
    from recovery import RetryLater, NeedsReview, BeforeSave
from datetime import date,timedelta

BASE = Path(__file__).resolve().parent
EGO = Path.home()/'.local/bin/ego-browser'


def run(script, env):
    source = 'const job = Object.freeze(' + json.dumps(env) + ');\n' + (BASE/script).read_text().replace('process.env', 'job')
    if script in ('append_order.js','browser_items.js'):
        if source.count('console.log("YR_STAGE=save");') != 1:
            raise BeforeSave('ERP 저장 단계 검증 필요')
        source = ('let clicked=false;try{\n' + source.replace('console.log("YR_STAGE=save");','clicked=true;') +
                  '\n}catch(err){if(!clicked) console.log("YR_BEFORE_SAVE");throw err;}')
    result = subprocess.run([str(EGO),'nodejs','-e',source],
                            env=os.environ.copy(), text=True, capture_output=True, timeout=180)
    if result.returncode:
        # Browser diagnostics may contain session URLs. Only report the error class.
        first = next((line.split(':')[0][:60] for line in result.stderr.splitlines() if 'Error:' in line), 'ERP 조회 오류')
        stages = re.findall(r'^YR_STAGE=(list-[0-9]+)$', result.stdout, re.M)
        phase = stages[-1] if stages else script
        if 'user now controls' in result.stderr or 'YR_AUTH_REQUIRED' in result.stderr:
            if 'YR_BEFORE_SAVE' in result.stdout.splitlines():
                raise BeforeSave('ERP 인증 또는 사용자 제어 확인 필요')
            raise NeedsReview('ERP 인증 또는 사용자 제어 확인 필요')
        if 'YR_REPORT_TAB_LIMIT' in result.stderr:
            raise NeedsReview('ERP 자동 조회 탭 한도 확인 필요')
        if 'timed out' in result.stderr:
            first = 'timeout'
        else:
            first = first if re.fullmatch(r'[a-zA-Z]+Error|Error',first) else 'browser'
        if 'YR_BEFORE_SAVE' in result.stdout.splitlines() and (script=='append_order.js' or env.get('products')):
            raise BeforeSave('ERP 입력 화면 재연결' if 'YR_BUSINESS' not in result.stderr else '전표 담당자·거래처·품목 대조 필요')
        if 'YR_BUSINESS' in result.stderr:
            raise NeedsReview('ERP 전표 담당자·거래처·품목 대조 필요')
        raise RetryLater(f'{phase} {first}')
    return (result.stdout + '\n' + result.stderr).splitlines()


def order_page():
    marker = 'YR_PAGE='
    payload, = [line[len(marker):] for line in run('erp_screen.js', dict(YR_MODE='verify')) if line.startswith(marker)]
    return json.loads(payload)


def edit_order(slip, customer, lines):
    page = write_screen('verify')
    run('append_order.js', dict(space=page['space'], page=page['page'], slip=slip,
                                customer=customer, lines=lines))


if __name__ == '__main__':
    mode, target, arg = sys.argv[1:]
    if mode == 'report':
        start, end = (date.fromisoformat(s) for s in arg.split('/'))
        run('erp_screen.js',dict(YR_MODE=mode,YR_OUTPUT=target,YR_START=str(start),YR_END=str(end)))
    else:
        result = order_page()
        run('set_ai_status.js',dict(ECOUNT_SPACE=str(result['space']), ECOUNT_PAGE=result['page'],
                                    ECOUNT_NEW_VOUCHER=target,ECOUNT_CUSTOMER=arg))


def screen(mode, recover=False):
    result = run('erp_screen.js', dict(YR_MODE=mode, YR_RECOVER=recover))
    return json.loads(next(s[8:] for s in result if s.startswith('YR_PAGE=')))


def lookup(codes):
    found = {}
    for i in range(0, len(codes), 30):
        page = screen('items')
        result = run('browser_items.js', dict(**page, codes=codes[i:i+30]))
        found.update(json.loads(next(s[9:] for s in result if s.startswith('YR_ITEMS='))))
    return found


def write_screen(mode):
    try:
        return screen(mode)
    except (RetryLater, subprocess.TimeoutExpired, NeedsReview) as exc:
        if isinstance(exc,NeedsReview):
            raise BeforeSave('ERP 인증 또는 사용자 제어 확인 필요') from exc
        raise BeforeSave('ERP 입력 화면 재연결') from exc


def create_items(products):
    run('browser_items.js', dict(**write_screen('items'), products=products))


def create_order(customer, lines):
    run('append_order.js', dict(**write_screen('new'), slip='', customer=customer, lines=lines))
