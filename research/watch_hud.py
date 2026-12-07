"""Sample InGamePlayerUI IsOpen (+0x110) and the waiting trace in a tight loop.

Usage: python research/watch_hud.py PID MANIFEST [seconds]
Reads only; no memory writes.
"""
import json
import struct
import subprocess
import sys
import time

ADB = r'C:/Program Files/Netease/MuMuPlayer/nx_main/adb.exe'
SERIAL = 'emulator-5556'
BASE = 0x79afce400000

PID = sys.argv[1]
MANIFEST = sys.argv[2]
SECONDS = float(sys.argv[3]) if len(sys.argv) > 3 else 20.0

m = json.load(open(MANIFEST))
controller_slots = {r['name']: r['va'] for r in m['waiting_records']}
trace_va = m['waiting_trace_va']


def read(addr, n):
    start = addr & ~4095
    pages = (addr - start + n + 4095) // 4096
    out = subprocess.run([ADB, '-s', SERIAL, 'exec-out', 'su', '0', 'dd',
                          f'if=/proc/{PID}/mem', 'bs=4096',
                          f'skip={start // 4096}', f'count={pages}'],
                         capture_output=True, timeout=20).stdout
    return out[addr - start:addr - start + n]


def u64(addr):
    return struct.unpack('<Q', read(addr, 8))[0]


def rec(name):
    s = controller_slots[name]
    self_ptr, count, ordinal, arg = struct.unpack('<QIIQ', read(BASE + s, 24))
    return self_ptr, count, ordinal, arg


start = time.time()
seen = {}
last = None
while time.time() - start < SECONDS:
    ctrl = None
    try:
        ctrl = rec('open_player_ui')[0]
    except Exception:
        pass
    if not ctrl:
        # open_player_ui has not fired yet; use open_cockpit self if present
        try:
            ctrl = rec('open_cockpit')[0]
        except Exception:
            ctrl = 0
    status = {'t': round(time.time() - start, 1)}
    if ctrl:
        try:
            player = u64(BASE + ctrl + 0x98)
            status['ctrl'] = hex(ctrl)
            status['player'] = hex(player)
            if player:
                status['cached'] = hex(u64(BASE + player + 0x10))
                status['is_open'] = read(BASE + player + 0x110, 1)[0]
                status['f100'] = read(BASE + player + 0x100, 1)[0]
                status['vm'] = hex(u64(BASE + player + 0x88))
                status['ui'] = hex(u64(BASE + player + 0x90))
        except Exception as exc:
            status['err'] = str(exc)
    try:
        status['ord'] = rec('open_player_ui')[2]
        status['n_open'] = rec('open_player_ui')[1]
    except Exception:
        pass
    line = ' '.join(f'{k}={v}' for k, v in status.items())
    key = ' '.join(f'{k}={v}' for k, v in status.items() if k != 't')
    if key != last:
        print(line, flush=True)
        last = key
    time.sleep(0.4)
