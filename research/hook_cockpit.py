import sys
import time
import frida

SERIAL = sys.argv[1] if len(sys.argv) > 1 else 'emulator-5556'
PROC = sys.argv[2] if len(sys.argv) > 2 else 'jp.colopl.gvg'
DUR = int(sys.argv[3]) if len(sys.argv) > 3 else 120

dev = frida.get_device(SERIAL, timeout=10)
print('device:', dev)
target = int(PROC) if PROC.isdigit() else PROC
session = dev.attach(target)
print('attached to', PROC)
with open('research/hook_cockpit.js', 'r', encoding='utf-8') as f:
    src = f.read()


def on_message(msg, data):
    if msg.get('type') == 'send':
        print('MSG', msg.get('payload'))
    elif msg.get('type') == 'error':
        print('ERR', msg.get('stack') or msg.get('description'))


script = session.create_script(src)
script.on('message', on_message)
script.load()
print('script loaded; logging for', DUR, 's')
time.sleep(DUR)
session.detach()
print('detached')
