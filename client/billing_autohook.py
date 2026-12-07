"""Keep client/billing_hook.js attached to jp.colopl.gvg for the whole session.

The hook only lives inside a running process, so it must be re-installed after
every game (re)start.  This daemon watches for the game process and attaches
once it has survived the engine-init window, then re-attaches after a restart.
It is started automatically by server/savedata_server.py (and by the dashboard
"ゲーム起動" button); a single instance is enforced with a localhost lock port.

Attaching inside the first seconds of process life races Unity's JNI_OnLoad
mprotect on MuMu's ARM native bridge and SIGSEGVs the game (observed 2/2 cold
boots).  Therefore a newly seen pid is only attached after ATTACH_DELAY_SEC,
and a crash-detach imposes a cooldown so a bad boot cannot become a crash loop.

Usage:
    python billing_autohook.py            # daemon, run forever
    python billing_autohook.py --once     # attach to current pid and wait
"""
import os
import socket
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
JS_PATH = os.path.join(HERE, "billing_hook.js")
LOG_PATH = os.path.join(ROOT, "server", "billing_hook.log")
sys.path.insert(0, os.path.join(ROOT, "server"))
import local_settings  # noqa: E402  (same ADB / Main serial as start.bat and the dashboard)

PACKAGE = local_settings.GAME_PACKAGE
ADB = local_settings.ADB
SERIAL = local_settings.MAIN_SERIAL
FRIDA_SERVER = "/data/local/tmp/frida-server"
LOCK_PORT = 8097
# Attaching during Unity JNI_OnLoad (first ~1-2s of process life) SIGSEGVs the
# game on MuMu's ARM native bridge (mprotect race).  Only attach once a pid has
# been continuously alive this long; a crash-detach also arms a cooldown so a
# bad boot cannot turn into an attach/crash loop.
ATTACH_DELAY_SEC = 25
CRASH_COOLDOWN_SEC = 60


def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def adb(*args, timeout=10):
    return subprocess.run(
        [ADB, "-s", SERIAL] + list(args),
        capture_output=True, text=True, timeout=timeout,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def game_pid():
    try:
        r = adb("shell", "pidof", PACKAGE)
        out = (r.stdout or "").strip()
        return int(out.split()[0]) if out else 0
    except Exception:
        return 0


def frida_port_open():
    """Check 127.0.0.1:27042 inside the guest (frida-server default)."""
    try:
        r = adb("shell", "cat", "/proc/net/tcp")
        return "0100007F:69A2 00000000:0000 0A" in (r.stdout or "")
    except Exception:
        return False


def ensure_frida_server():
    if frida_port_open():
        return True
    log("frida-server not listening, trying to start it")
    for cmd in (
        [FRIDA_SERVER, "-D"],
        ["su", "-c", FRIDA_SERVER + " -D"],
        ["sh", "-c", FRIDA_SERVER + " >/dev/null 2>&1 &"],
    ):
        try:
            adb("shell", *cmd, timeout=8)
        except Exception:
            pass
        for _ in range(10):
            time.sleep(0.5)
            if frida_port_open():
                log("frida-server is up")
                return True
    log("frida-server could not be started")
    return False


def single_instance():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", LOCK_PORT))
        s.listen(1)
    except OSError:
        return None
    return s


def main():
    once = "--once" in sys.argv
    lock = None
    if not once:
        lock = single_instance()
        if lock is None:
            print("another billing_autohook is already running", flush=True)
            return
    import frida

    js = open(JS_PATH, encoding="utf-8").read()
    log("daemon start (pid %d)" % os.getpid())

    dev = None
    session = None
    attached_pid = 0
    first_seen_pid = 0
    first_seen_t = 0.0
    cooldown_until = 0.0

    def on_message(msg, data):
        log("frida " + str(msg))

    def on_detached(reason, crash):
        nonlocal session, attached_pid, cooldown_until
        log(f"detached from {attached_pid}: {reason} {crash or ''}")
        if crash is not None:
            cooldown_until = time.time() + CRASH_COOLDOWN_SEC
            log(f"crash detach: attach cooldown {CRASH_COOLDOWN_SEC}s")
        session = None
        attached_pid = 0

    while True:
        if session is not None and attached_pid and game_pid() != attached_pid:
            log("game process disappeared")
            try:
                session.detach()
            except Exception:
                pass
            session = None
            attached_pid = 0

        if session is None:
            pid = game_pid()
            if pid:
                if pid != first_seen_pid:
                    first_seen_pid = pid
                    first_seen_t = time.time()
                    log(f"game process {pid} seen; waiting {ATTACH_DELAY_SEC}s "
                        "for engine init before attach")
                if time.time() - first_seen_t < ATTACH_DELAY_SEC:
                    time.sleep(1.0)
                    continue
                if time.time() < cooldown_until:
                    time.sleep(1.0)
                    continue
                if dev is None:
                    try:
                        dev = frida.get_usb_device(timeout=5)
                    except Exception as e:
                        log("frida device not ready: %s" % e)
                        ensure_frida_server()
                        dev = None
                        time.sleep(2)
                        continue
                ensure_frida_server()
                try:
                    log(f"attaching to {pid}")
                    session = dev.attach(pid)
                    script = session.create_script(js)
                    script.on("message", on_message)
                    script.load()
                    attached_pid = pid
                    session.on("detached", on_detached)
                    log(f"hook loaded into {pid}")
                except Exception as e:
                    log("attach failed: %s" % e)
                    session = None
                    dev = None
                    time.sleep(2)
                    continue

        if once and session is not None:
            try:
                while True:
                    time.sleep(1)
            except KeyboardInterrupt:
                return

        time.sleep(1.0)


if __name__ == "__main__":
    main()
