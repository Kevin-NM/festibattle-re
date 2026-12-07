"""Attach client/billing_hook.js to the running game and stay attached."""
import os, sys, time
import frida

HERE = os.path.dirname(os.path.abspath(__file__))
JS = open(os.path.join(HERE, "billing_hook.js"), encoding="utf-8").read()


def main():
    pid = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    dev = frida.get_usb_device()
    if not pid:
        procs = [p for p in dev.enumerate_processes() if p.name == "jp.colopl.gvg"]
        if not procs:
            # enumerate_processes can miss names; fall back to the known pid
            pid = 6318
        else:
            pid = procs[0].pid
    print(f"[frida] attaching to {pid}", flush=True)
    s = dev.attach(pid)
    sc = s.create_script(JS)

    def on_msg(m, data):
        print("[frida]", m, flush=True)

    sc.on("message", on_msg)
    sc.load()
    print("[frida] loaded", flush=True)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
