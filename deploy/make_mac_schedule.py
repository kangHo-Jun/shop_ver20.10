"""Print the LaunchAgent plist for the current Mac checkout and interpreter."""
import plistlib
from pathlib import Path
import sys

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
from orders.mac_schedule import calendar

state = Path.home() / 'Library/Application Support/DaesanYoungrimOrders'
agent = dict(Label='com.daesan.youngrim-orders', ProgramArguments=[
    sys.executable, '-B', str(root/'mac_orders.py')], WorkingDirectory=str(root),
    StartCalendarInterval=calendar(), StandardOutPath=str(state/'worker.log'),
    StandardErrorPath=str(state/'error.log'), EnvironmentVariables={'TZ':'Asia/Seoul','ERP_API_ENV':'real'},
    Umask=0o077)
sys.stdout.buffer.write(plistlib.dumps(agent))
