"""Install this checkout's dashboard and journal-enabled worker on the central Mac."""
from pathlib import Path
import os
import plistlib
import subprocess
import sys
import time

root=Path(__file__).resolve().parents[1]
state=Path.home()/'Library/Application Support/DaesanYoungrimOrders'
agents=Path.home()/'Library/LaunchAgents'
domain=f'gui/{os.getuid()}'
worker='com.daesan.youngrim-orders'
dash='com.daesan.youngrim-dashboard'


def command(*args,**kw):
    return subprocess.run(args,text=True,capture_output=True,**kw)


def install(label,props):
    path=agents/(label+'.plist')
    old=path.read_bytes() if path.exists() else None
    tmp=path.with_suffix('.plist.new')
    tmp.write_bytes(plistlib.dumps(props))
    command('/usr/bin/plutil','-lint',str(tmp),check=True)
    report=command('/bin/launchctl','print',domain+'/'+label)
    if report.returncode==0:
        if label==worker and 'state = running' in report.stdout:
            raise RuntimeError('운영 주문 작업 종료 후 설치 필요')
        command('/bin/launchctl','bootout',domain+'/'+label,check=True)
    tmp.replace(path)
    try:
        command('/bin/launchctl','bootstrap',domain,str(path),check=True)
    except Exception:
        if old:
            path.write_bytes(old)
            command('/bin/launchctl','bootstrap',domain,str(path),check=True)
        raise


if __name__=='__main__':
    os.umask(0o077)
    # Keep the existing production environment, schedule and interpreter.
    props=plistlib.loads((agents/(worker+'.plist')).read_bytes())
    install(dash,dict(Label=dash,ProgramArguments=[sys.executable,'-B','-m','dashboard.server'],
                      WorkingDirectory=str(root),RunAtLoad=True,KeepAlive=True,
                      StandardOutPath=str(state/'dashboard.log'),StandardErrorPath=str(state/'dashboard-error.log'),
                      EnvironmentVariables=props['EnvironmentVariables'],Umask=0o077))
    props['WorkingDirectory']=str(root)
    props['ProgramArguments']=[sys.executable,'-B',str(root/'mac_orders.py')]
    install(worker,props)
