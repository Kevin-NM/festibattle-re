"""Attach research/showcase_probe.js to the running game and tee events to a log.

Usage:
    work/scratch_frida/venv16/Scripts/python.exe research/showcase_probe.py [--duration SEC]

The probe is diagnostic only: it hooks GachaTopShowcaseController's il2cpp
methods (recommend switching, video load, character creation) and writes one
timestamped line per event to server/showcase_probe.log.  Attach happens while the
game is already running, so the MuMu JNI_OnLoad attach race does not apply.
"""
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
JS_PATH = os.path.join(HERE, "showcase_probe.js")
LOG_PATH = os.path.join(ROOT, "server", "showcase_probe.log")
PACKAGE = "jp.colopl.gvg"
ADB = os.environ.get("FESTIB_ADB", r"C:\Program Files\Netease\MuMuPlayer\nx_main\adb.exe")
SERIAL = os.environ.get("FESTIB_SERIAL", "127.0.0.1:16416")


def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def game_pid():
    r = subprocess.run([ADB, "-s", SERIAL, "shell", "pidof", PACKAGE],
                       capture_output=True, text=True, timeout=10,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    out = (r.stdout or "").strip()
    return int(out.split()[0]) if out else 0


def main():
    duration = 0.0
    if "--duration" in sys.argv:
        duration = float(sys.argv[sys.argv.index("--duration") + 1])

    import frida

    pid = game_pid()
    if not pid:
        log("game is not running")
        return 1
    log(f"attaching to pid {pid}")
    dev = frida.get_usb_device(timeout=5)
    session = dev.attach(pid)
    script = session.create_script(open(JS_PATH, encoding="utf-8").read())

    def on_message(msg, data):
        payload = msg.get("payload", {})
        if msg.get("type") == "send" and payload.get("kind") == "log":
            log(payload.get("msg", ""))
        else:
            log("frida " + str(msg))

    script.on("message", on_message)
    script.load()
    log("probe loaded")

    t0 = time.time()
    try:
        while True:
            time.sleep(2)
            if duration and time.time() - t0 >= duration:
                break
            snap = script.exports.snap()
            log(f"snap {snap}")
    except KeyboardInterrupt:
        pass
    finally:
        try:
            session.detach()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
