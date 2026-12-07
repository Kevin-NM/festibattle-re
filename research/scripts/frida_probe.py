"""A2 toolchain probe: can Frida instrument the game's arm64 libil2cpp.so under
MuMu's Houdini x86_64 translation?

Spawns jp.colopl.gvg, waits for libil2cpp.so to map, prints base/size, resolves a
few il2cpp_* exports, hooks il2cpp_string_new, and reports whether the hook FIRES.
A firing hook = native Frida hooking works through Houdini. Boot-only; does not
need to reach single-player.

Run: python research/scripts/frida_probe.py
"""
import sys
import time
import frida

PKG = "jp.colopl.gvg"

JS = r"""
const log = (m) => send('[P] ' + m);
let hooked = false, fired = 0, tries = 0;

function findIl2cpp() {
  const mods = Process.enumerateModules();
  return mods.find(m => m.name.toLowerCase().indexOf('il2cpp') >= 0) || null;
}

const timer = setInterval(() => {
  tries++;
  const il = findIl2cpp();
  if (il) {
    if (!hooked) {
      log('il2cpp MAPPED base=' + il.base + ' size=' + il.size + ' path=' + il.path);
      try { log('first16=' + Memory.readByteArray(il.base, 16)); } catch (e) { log('read-err ' + e); }
      const names = ['il2cpp_init','il2cpp_string_new','il2cpp_runtime_invoke','il2cpp_domain_get','il2cpp_thread_current'];
      names.forEach(n => { const a = Module.findExportByName(il.name, n); log('export ' + n + ' = ' + a); });
      const a = Module.findExportByName(il.name, 'il2cpp_string_new');
      if (a) {
        try {
          Interceptor.attach(a, { onEnter(args) { fired++; if (fired <= 3) send('[HOOK] il2cpp_string_new FIRED #' + fired); } });
          hooked = true;
          log('Interceptor.attach(il2cpp_string_new) OK @ ' + a + ' -- waiting to see it fire...');
        } catch (e) { log('ATTACH-FAIL ' + e); hooked = true; }
      } else {
        log('il2cpp_string_new export not found; cannot test hook'); hooked = true;
      }
    }
  } else if (tries % 6 === 0) {
    log('waiting for libil2cpp.so to map... (' + tries + ')');
  }
  if (tries > 60) { clearInterval(timer); send('[DONE] hooked=' + hooked + ' hook_fired_count=' + fired); }
}, 500);
"""


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "spawn"
    dev = frida.get_usb_device(timeout=8)
    print("device:", dev)
    pid = None
    if mode == "attach":
        target = int(sys.argv[2]) if len(sys.argv) > 2 else PKG
        print("attaching to running", target, "...")
        session = dev.attach(target)
    else:
        print("spawning", PKG, "...")
        pid = dev.spawn([PKG])
        session = dev.attach(pid)
    script = session.create_script(JS)
    msgs = []

    def on_message(message, data):
        if message.get("type") == "send":
            p = message["payload"]
            print(p)
            msgs.append(p)
        else:
            print("[frida]", message)

    script.on("message", on_message)
    script.load()
    if pid is not None:
        dev.resume(pid)
    # let it boot and exercise string allocations
    deadline = time.time() + 35
    while time.time() < deadline and not any(m.startswith("[DONE]") for m in msgs):
        time.sleep(0.5)
    time.sleep(1)
    fired = [m for m in msgs if m.startswith("[HOOK]")]
    print("\n==== VERDICT ====")
    print("il2cpp mapped:", any("il2cpp MAPPED" in m for m in msgs))
    print("hook fired count:", len(fired))
    print("TOOLCHAIN WORKS (native hook fires under Houdini):", len(fired) > 0)
    try:
        session.detach()
    except Exception:
        pass


if __name__ == "__main__":
    main()
