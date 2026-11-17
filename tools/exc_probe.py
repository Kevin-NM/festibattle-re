#!/usr/bin/env python3
"""Attach to jp.colopl.gvg and dump the AppGameScene exception object.

Hooks AppGameScene.<RunAsync>b__96_0 (file offset 0x82909F8, runtime VA
= offset + 0x4000 in libil2cpp.so) and the logger tail call at
0x9A42DBC. Reads Il2CppClass name/namespace and Exception fields
(_message 0x18, _innerException 0x28, _stackTraceString 0x40).
Does not modify game state.
"""
import sys
import time

import frida

JS = r"""
const BASE = null;
function modBase() {
  const m = Process.findModuleByName('libil2cpp.so');
  if (!m) throw new Error('libil2cpp.so not loaded');
  return m.base;
}
const base = modBase();
send({kind: 'info', base: base.toString(), size: (Process.findModuleByName('libil2cpp.so').size).toString()});

function rva(off) { return base.add(off).add(0x4000); }

const B96 = rva(0x82909F8);
const LOGGER = rva(0x9A42DBC);

function readCStr(p) {
  if (p.isNull()) return null;
  try { return p.readCString(); } catch (e) { return '<bad:' + e + '>'; }
}
function readCsStr(p) {
  if (p.isNull()) return null;
  try {
    const len = p.add(0x10).readS32();
    if (len < 0 || len > 100000) return '<len:' + len + '>';
    const bytes = p.add(0x14).readByteArray(len * 2);
    const u16 = new Uint16Array(bytes);
    let s = '';
    for (let i = 0; i < u16.length; i++) s += String.fromCharCode(u16[i]);
    return s;
  } catch (e) { return '<badstr:' + e + '>'; }
}
function klassOf(o) {
  try { return o.readPointer(); } catch (e) { return ptr(0); }
}
function clsName(klass) {
  if (klass.isNull()) return null;
  const name = readCStr(klass.add(0x10).readPointer());
  const ns = readCStr(klass.add(0x18).readPointer());
  return (ns ? ns + '.' : '') + (name || '?');
}
function dumpExc(o, depth) {
  if (o.isNull() || depth > 3) return null;
  const klass = klassOf(o);
  const out = { klass: clsName(klass) };
  try { out.message = readCsStr(o.add(0x18).readPointer()); } catch (e) { out.message = '<err>'; }
  try { out.stack = readCsStr(o.add(0x40).readPointer()); } catch (e) { out.stack = '<err>'; }
  try {
    out.inner = dumpExc(o.add(0x28).readPointer(), depth + 1);
  } catch (e) { out.inner = '<err>'; }
  return out;
}

send({kind: 'site', b96: B96.toString(), logger: LOGGER.toString(),
      b96code: B96.readByteArray(8) ? Array.from(new Uint8Array(B96.readByteArray(8))).map(b => b.toString(16).padStart(2, '0')).join('') : null});

let hits = 0;
Interceptor.attach(B96, {
  onEnter(args) {
    hits++;
    const exc = this.context.x1;
    const rec = {kind: 'b96', n: hits, ts: Date.now(), exc: exc.toString(),
                 thisPtr: this.context.x0.toString()};
    if (!exc.isNull()) rec.data = dumpExc(exc, 0);
    send(rec);
  }
});

Interceptor.attach(LOGGER, {
  onEnter(args) {
    send({kind: 'logger', x0: this.context.x0.toString(),
          x1: this.context.x1.toString(), x2: this.context.x2.toString(),
          x3: this.context.x3.toString()});
  }
});
send({kind: 'ready'});
"""


def main():
    device = frida.get_device_manager().add_remote_device('127.0.0.1:27042')
    pid = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    session = device.attach(pid if pid else 'jp.colopl.gvg')
    script = session.create_script(JS)

    def on_message(msg, data):
        print(msg, flush=True)

    script.on('message', on_message)
    script.load()
    print('attached', flush=True)
    while True:
        time.sleep(1)


if __name__ == '__main__':
    main()
