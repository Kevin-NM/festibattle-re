"""Restart only this session's disposable native server and HTTP fixture."""

from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent
spec = spec_from_file_location("fixture", HERE / "test-dgs-guest-loopback.py")
fixture = module_from_spec(spec)
spec.loader.exec_module(fixture)
fixture.DEVICE = "127.0.0.1:16384"
session = json.loads((HERE / "live-re-run/session.json").read_text())
remote = session["remote"]
package = session.get("server_package", "re.fest.dgss8")
if package not in {"re.fest.dgss8", "re.fest.dgs10", "re.fest.dgs11", "re.fest.dgs12"}:
    raise SystemExit("Unexpected native playtest package")
display_log = fixture.shell("cat /data/local/tmp/festidgs-live-bridge.log")
display = re.search(r"DISPLAY=(\d+)", display_log)
if not display or f'"FestiDgsPlaytest", displayId {display[1]}"' not in fixture.shell("dumpsys display"):
    raise SystemExit("The test display is stale. Run prepare-live-round.py to restore the bridge.")
display = display[1]
assert re.fullmatch(r"/data/local/tmp/festidgs\.[A-Za-z0-9]{6}", remote)
fixture.shell(f"am force-stop {package}")
if package in {"re.fest.dgs10", "re.fest.dgs11", "re.fest.dgs12"}:
    fixture.shell(f"run-as {package} rm -f files/room-size")
for line in fixture.shell("ps -A -o PID,ARGS").splitlines():
    if "app_process /system/bin DgsLoopbackProbe " + remote + "/content" in line:
        pid = line.split()[0]
        assert pid.isdecimal()
        fixture.shell("kill " + pid)
fixture.adb("push", str(HERE / "live-re-run/dgs/probe.jar"), remote + "/probe.jar")
fixture.shell(f"rm -f {remote}/content/match-ready.txt; "
              f"nohup sh -c 'CLASSPATH={remote}/probe.jar app_process /system/bin DgsLoopbackProbe {remote}/content agones' "
              f">{remote}/http.log 2>&1 </dev/null & echo $!")
fixture.shell(f"am start -W --display {display} -n {package}/re.fest.dgs.DgsCredentialLauncher", timeout=20)
for block in fixture.shell("am stack list").split("RootTask id=")[1:]:
    if f"topActivity=ComponentInfo{{{package}/" in block:
        task = block.split()[0]
        assert task.isdecimal()
        fixture.shell(f"am task resizeable {task} 2; am display move-stack {task} {display}")
print("Restarted the isolated native server and fixture")
