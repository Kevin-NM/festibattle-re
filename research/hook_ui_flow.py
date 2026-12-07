"""Attach the UI-flow Frida hook and process commands from a file.

Commands (one per line, appended to CMD):
  state
  open_cockpit
  open_matching
  open_player
"""
import sys, time, os, frida

SERIAL = sys.argv[1] if len(sys.argv) > 1 else 'emulator-5556'
PROC = sys.argv[2] if len(sys.argv) > 2 else 'jp.colopl.gvg'
CMD = sys.argv[3] if len(sys.argv) > 3 else 'work/custom_battle/evidence/ui_cmd.txt'
DUR = int(sys.argv[4]) if len(sys.argv) > 4 else 900

dev = frida.get_device(SERIAL, timeout=10)
target = int(PROC) if str(PROC).isdigit() else PROC
print('attach', PROC, flush=True)
session = dev.attach(target)
print('attached', flush=True)

def on_message(msg, data):
    if msg.get('type') == 'send':
        print('MSG', msg.get('payload'), flush=True)
    elif msg.get('type') == 'error':
        print('ERR', msg.get('stack') or msg.get('description'), flush=True)

src = open('research/hook_ui_flow.js', encoding='utf-8').read()
script = session.create_script(src)
script.on('message', on_message)
script.load()
print('script loaded', flush=True)

pos = 0
try:
    if os.path.exists(CMD):
        pos = os.path.getsize(CMD)
    start = time.time()
    while time.time() - start < DUR:
        time.sleep(0.3)
        if not os.path.exists(CMD):
            continue
        size = os.path.getsize(CMD)
        if size < pos:
            pos = 0
        if size == pos:
            continue
        with open(CMD, encoding='utf-8') as f:
            f.seek(pos)
            data = f.read()
        pos = size
        for line in data.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                if line == 'state':
                    print('STATE', script.exports_sync.state(), flush=True)
                elif line == 'open_cockpit':
                    print('OPEN cockpit ->', script.exports_sync.open_cockpit(), flush=True)
                elif line == 'open_matching':
                    print('OPEN matching ->', script.exports_sync.open_matching(), flush=True)
                elif line == 'open_player':
                    print('OPEN player ->', script.exports_sync.open_player(), flush=True)
                else:
                    print('unknown cmd', line, flush=True)
            except Exception as exc:
                print('CMD ERR', line, exc, flush=True)
except KeyboardInterrupt:
    pass
finally:
    print('detaching', flush=True)
    session.detach()
