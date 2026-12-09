import json, os, struct, subprocess, sys

ADB = r'C:/Program Files/Netease/MuMuPlayer/nx_main/adb.exe'
SERIAL = 'emulator-5556'
BASE = 0x79afce400000
PID = sys.argv[1] if len(sys.argv) > 1 else subprocess.check_output([ADB, '-s', SERIAL, 'shell', 'su', '0', 'pidof', 'jp.colopl.gvg'], text=True).strip().split()[0]
MANIFEST = sys.argv[2] if len(sys.argv) > 2 else os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'work', 'custom_battle', 'libil2cpp.hud_probe1.json')

m = json.load(open(MANIFEST))
trace_va = m['waiting_trace_va']
marker_va = m['custom_marker_va']
complete_va = m['custom_complete_va']

def read(va, n):
    addr = BASE + va
    start = addr & ~4095
    pages = (addr - start + n + 4095) // 4096
    cmd = ["exec-out", "su", "0", "dd", f"if=/proc/{PID}/mem", "bs=4096",
           f"skip={start // 4096}", f"count={pages}"]
    out = subprocess.run([ADB, '-s', SERIAL] + cmd, capture_output=True,
                         timeout=20).stdout
    return out[addr - start:addr - start + n]

marker = read(marker_va, 4)
print('marker', marker.hex())
comp = read(complete_va, 4)
print('complete', comp.hex())

counter = read(trace_va + 0x400, 8)
print('counter', counter.hex(), struct.unpack('<II', counter) if len(counter) == 8 else '')

blob = read(trace_va, 24 * max(16, len(m.get('waiting_records', []))))
print('blob len', len(blob))
for i, rec in enumerate(m.get('waiting_records', [])):
    off = i * 24
    if off + 24 > len(blob):
        break
    self_ptr, count, ordinal, arg = struct.unpack('<QIIQ', blob[off:off+24])
    print(f"{rec['name']:24s} self={self_ptr:#x} n={count} last_ord={ordinal} arg={arg:#x}")
