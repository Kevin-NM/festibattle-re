from pathlib import Path
import json
import os
import subprocess
import sys
from time import monotonic, sleep

here = Path(__file__).resolve().parent
adb = 'C:/Program Files/Netease/MuMuPlayer/nx_main/adb.exe'


def guest_adb(*args):
    return subprocess.check_output([adb, '-s', '127.0.0.1:16384', *args], text=True, timeout=15).strip()


def ensure_bridge():
    remote = '/data/local/tmp/festidgs-live-bridge'
    displays = guest_adb('shell', 'dumpsys display')
    if 'FestiDgsPlaytest' not in displays:
        jar = here / 'live-re-run/bridge.jar'
        guest_adb('push', str(jar), remote + '.jar')
        guest_adb('shell', f"nohup sh -c 'CLASSPATH={remote}.jar app_process /system/bin DgsLiveBridge' "
                  f">{remote}.log 2>&1 </dev/null &")
        deadline = monotonic() + 10
        while 'FestiDgsPlaytest' not in guest_adb('shell', 'dumpsys display'):
            if monotonic() >= deadline:
                raise SystemExit('Native bridge did not create its Android display')
            sleep(0.5)
    forward = '127.0.0.1:16384 tcp:17912 tcp:17912'
    if forward not in guest_adb('forward', '--list').splitlines():
        guest_adb('forward', '--no-rebind', 'tcp:17912', 'tcp:17912')


ensure_bridge()
room_client = os.environ.get('FESTI_LIVE_CLIENT_PACKAGE')
for device, package in [('127.0.0.1:16416', room_client or 're.fest.tst03'),
                        ('127.0.0.1:16384', room_client or 're.fest.tst01')]:
    subprocess.run([adb, '-s', device, 'shell', 'am', 'force-stop', package], check=True, timeout=15)
remote = json.loads((here / 'live-re-run/session.json').read_text())['remote']
subprocess.run([adb, '-s', '127.0.0.1:16384', 'shell', 'touch', remote + '/content/allocation-hold'], check=True)
subprocess.run([sys.executable, str(here / 'restart-live-re-dgs.py')], check=True, timeout=60)
