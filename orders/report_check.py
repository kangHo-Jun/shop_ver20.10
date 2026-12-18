"""Operate the dedicated Ecount browser with the existing Mac login."""
import json
import os
from pathlib import Path
import subprocess
import re
import sys
from datetime import date,timedelta

BASE = Path(__file__).resolve().parent
EGO = Path.home()/'.local/bin/ego-browser'


def run(script, env):
    source = 'const job = Object.freeze(' + json.dumps(env) + ');\n' + (BASE/script).read_text().replace('process.env', 'job')
    result = subprocess.run([str(EGO),'nodejs','-e',source],
                            env=os.environ.copy(), text=True, capture_output=True, timeout=180)
    if result.returncode:
        # Browser diagnostics may contain session URLs. Only report the error class.
        first = next((line.split(':')[0][:60] for line in result.stderr.splitlines() if 'Error:' in line), 'ERP 조회 오류')
        stages = re.findall(r'^YR_STAGE=(list-[0-9]+)$', result.stdout, re.M)
        phase = stages[-1] if stages else script
        if 'timed out' in result.stderr:
            first = 'timeout'
        elif 'user now controls' in result.stderr:
            first = 'user-control'
        else:
            first = first if re.fullmatch(r'[a-zA-Z]+Error|Error',first) else 'browser'
        raise RuntimeError(f'{phase} {first}')
    return (result.stdout + '\n' + result.stderr).splitlines()


def order_page():
    marker = 'YR_PAGE='
    payload, = [line[len(marker):] for line in run('erp_screen.js', dict(YR_MODE='verify')) if line.startswith(marker)]
    return json.loads(payload)


def edit_order(slip, customer, lines):
    page = order_page()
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
