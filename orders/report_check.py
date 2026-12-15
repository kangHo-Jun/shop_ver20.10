"""Operate the dedicated Ecount browser with the existing Mac login."""
import json
import os
from pathlib import Path
import subprocess
import sys
from datetime import date,timedelta

BASE = Path(__file__).resolve().parent
EGO = Path.home()/'.local/bin/ego-browser'


def run(script, env):
    source = 'const job = Object.freeze(' + json.dumps(env) + ');\n' + (BASE/script).read_text().replace('process.env', 'job')
    result = subprocess.run([str(EGO),'nodejs','-e',source],
                            env={**os.environ, **env}, text=True, capture_output=True, timeout=180)
    if result.returncode:
        # Browser diagnostics may contain session URLs. Only report the error class.
        first = next((line.split(':')[0][:60] for line in result.stderr.splitlines() if 'Error:' in line), 'ERP 조회 오류')
        raise RuntimeError(first)
    return result.stdout


if __name__ == '__main__':
    mode, target, arg = sys.argv[1:]
    if mode == 'report':
        day = date.fromisoformat(arg)
        run('erp_screen.js',dict(YR_MODE=mode,YR_OUTPUT=target,YR_START=str(day-timedelta(days=6)),YR_END=str(day+timedelta(days=6))))
    else:
        result = json.loads(run('erp_screen.js',dict(YR_MODE='verify')).strip())
        run('set_ai_status.js',dict(ECOUNT_SPACE=str(result['space']), ECOUNT_PAGE=result['page'],
                                    ECOUNT_NEW_VOUCHER=target,ECOUNT_CUSTOMER=arg))
