"""Prepare and run the DGS loopback fixture inside the Guest emulator."""

import argparse
from base64 import b64encode
from collections import Counter
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from uuid import uuid4

import msgpack


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
ADB = r"C:\Program Files\Netease\MuMuPlayer\nx_main\adb.exe"
DEVICE = os.environ.get("FESTI_DGS_PROBE_DEVICE", "127.0.0.1:16384")
PACKAGE = "re.fest.dgss5"
WIFI_ON = "Wifi is enabled"


def adb(*args, timeout=10):
    result = subprocess.run(
        [ADB, "-s", DEVICE, *args], text=True, capture_output=True, encoding="utf-8",
        errors="replace", timeout=timeout,
    )
    if result.returncode:
        raise RuntimeError(f"Guest ADB operation failed: {args[0]}")
    return result.stdout.strip()


def shell(command, timeout=10):
    return adb("shell", command, timeout=timeout)


def provision_device_certificate(package, identity):
    from datetime import datetime, timedelta, timezone
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    activity = f"{package}/re.fest.dgs.DgsCredentialLauncher"
    shell(f"am start -W -a re.fest.dgs.TEST_GENERATE_KEY -n {activity}", timeout=15)
    deadline = monotonic() + 12
    while True:
        public = shell(f"run-as {package} sh -c 'if [ -s files/server.pub ]; then cat files/server.pub; fi'")
        if public.endswith("-----END PUBLIC KEY-----"):
            break
        if monotonic() >= deadline:
            raise RuntimeError("DGS did not generate a public key in its sandbox")
        sleep(0.4)
    key = serialization.load_pem_public_key(public.encode("ascii"))
    if not isinstance(key, rsa.RSAPublicKey) or key.key_size != 2048:
        raise ValueError("The DGS sandbox returned an unexpected public key type")
    ca = x509.load_pem_x509_certificate((identity / "ca.crt").read_bytes())
    ca_key = serialization.load_pem_private_key((identity / "private" / "ca.key").read_bytes(), password=None)
    now = datetime.now(timezone.utc)
    host = "gvg.colopl.jp"
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, host)])
    leaf = (x509.CertificateBuilder().subject_name(subject).issuer_name(ca.subject).public_key(key)
            .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=5))
            .not_valid_after(now + timedelta(days=3))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(host)]), critical=False)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .sign(ca_key, hashes.SHA256()))
    leaf.verify_directly_issued_by(ca)
    certificate = leaf.public_bytes(serialization.Encoding.PEM)
    command = f"run-as {package} sh -c 'umask 077; cat > files/server.crt'"
    result = subprocess.run([ADB, "-s", DEVICE, "shell", "-T", command], input=certificate,
                            capture_output=True, timeout=10)
    if result.returncode or int(shell(f"run-as {package} wc -c files/server.crt").split()[0]) != len(certificate):
        raise RuntimeError("Could not install the public DGS certificate in the app sandbox")
    shell(f"am force-stop {package}")
    return certificate


def prepare_allocation(content):
    from datetime import datetime, timezone
    sys.path.insert(0, str(ROOT / "server"))
    import custom_battle

    rule = custom_battle.available_room_rules()[0]
    match_id = str(uuid4())
    room_code = "654329"
    ticket_id = str(uuid4())
    backfill_id = str(uuid4())
    fixed = custom_battle._data_for_rule(rule, custom_battle.load_config())
    rule_data = fixed["matchData"]["rule"]

    def extension(data):
        value = json.dumps(data, separators=(",", ":")).encode()
        return {"ExtensionJson": {"@type": "type.googleapis.com/google.protobuf.BytesValue",
                                  "value": b64encode(value).decode("ascii")}}

    ticket = {
        "id": ticket_id,
        "create_time": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "assignment": {"connection": "127.0.0.1:7979", "extensions": extension({"BackfillId": backfill_id})},
        "extensions": extension({
            "RuleId": rule, "MatchRuleType": rule_data["matchRuleType"], "MaxTeamCount": rule_data["teamCount"],
            "MaxTeamPlayerCount": rule_data["teamPlayerCount"], "RoomCode": room_code,
            "Players": [{"UserId": str(uuid4()), "CharaId": chara} for chara in (1, 2)],
        }),
    }
    open_match = content / "open-match"
    open_match.mkdir()
    (open_match / f"{ticket_id}.json").write_text(json.dumps(ticket), encoding="ascii")
    (open_match / "backfill.txt").write_text(backfill_id, encoding="ascii")
    (open_match / "ack.json").write_text(json.dumps({"backfill": {"id": backfill_id}, "tickets": []}), encoding="ascii")
    (open_match / "empty.json").write_text("{}", encoding="ascii")
    annotations = {
        "roomId": match_id, "ticketIds": json.dumps([ticket_id]), "ruleId": str(rule), "roomCode": room_code,
        "matchModeType": "3", "botMatchPlayerCount": "0", "matchingTimeOut": "90",
        "spectatorCount": "0", "botGracePeriodSec": "0",
    }
    (content / "alloc-annotations.json").write_text(json.dumps(annotations), encoding="ascii")
    (content / "no-dummy-players.msgpack").write_bytes(msgpack.packb({"players": []}))
    (content / "match-provision.msgpack").write_bytes(msgpack.packb({"matchFixedData": fixed,
                                                                      "ruleSwitchSec": None}))
    for name, key, value in (
        ("alloc-room", "roomCode", room_code),
        ("alloc-rule", "matchRuleId", rule),
        ("alloc-match", "battleMatchId", match_id),
    ):
        (content / f"{name}.msgpack").write_bytes(msgpack.packb(key) + msgpack.packb(value))


def prepare(directory, bundles, asset_zips, identity=None, allocate=False):
    spec = spec_from_file_location("dgs_fixed_probe", HERE / "probe-dgs-fixed-data.py")
    probe = module_from_spec(spec)
    spec.loader.exec_module(probe)
    android = HERE / "android-platform/android-35-ext15/android.jar"
    d8 = HERE / "android-build-tools/android-15/lib/d8.jar"
    java = ["DgsLoopbackProbe"]
    if identity is not None:
        java.append("DgsDtlsProbe")
    subprocess.run(["javac", "--release", "8", "-classpath", android, "-d", directory,
                    *(HERE / f"{name}.java" for name in java)], check=True)
    subprocess.run([
        "java", "-cp", d8, "com.android.tools.r8.D8", "--min-api", "28", "--lib", android,
        "--output", directory / "probe.jar", *(directory / f"{name}.class" for name in java),
    ], check=True)
    catalog, tables = probe.read_catalog()
    content = directory / "content"
    table_path = content / "tables"
    table_path.mkdir(parents=True)
    manifests = content / "a/__manifests"
    manifests.mkdir(parents=True)
    manifest, = (ROOT / "data/assets/a/__manifests").glob("manifest_*.abbm")
    shutil.copyfile(manifest, manifests / manifest.name)
    shutil.copytree(ROOT / "data/assets/a/__settings", content / "a/__settings")
    shutil.copytree(ROOT / "data/assets/contents/a", content / "contents/a")
    source_assets = (ROOT / "data/assets/a").resolve()
    for name in bundles:
        source = (source_assets / name).resolve()
        if source.suffix != ".ab" or not source.is_relative_to(source_assets):
            raise ValueError("Expected a local archived bundle path relative to assets/a")
        destination = content / "a" / source.relative_to(source_assets)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
    for data_type, data in tables.items():
        (table_path / f"{data_type}.msgpack").write_bytes(data)
    origin = "http://localhost:12289/"
    provision = {
        "constValue": {"assetCdnBaseUrl": origin, "fixedDataCdnBaseUrl": origin},
        "assetHash": manifest.stem.removeprefix("manifest_"),
        "dataVersion": catalog["dataVersion"],
    }
    (content / "asset-hash.txt").write_text(provision["assetHash"], encoding="ascii")
    (content / "asset-zips.txt").write_text("\n".join(asset_zips), encoding="ascii")
    (content / "version.txt").write_text(str(catalog["dataVersion"]), encoding="ascii")
    (content / "provision.msgpack").write_bytes(msgpack.packb(provision))
    (content / "check.msgpack").write_bytes(msgpack.packb(catalog))
    (content / "empty.msgpack").write_bytes(msgpack.packb({}))
    if allocate:
        prepare_allocation(content)
    if identity is not None:
        from OpenSSL import SSL
        context = SSL.Context(SSL.DTLS_CLIENT_METHOD)
        hello = SSL.Connection(context, None)
        hello.set_connect_state()
        hello.set_tlsext_host_name(b"gvg.colopl.jp")
        try:
            hello.do_handshake()
        except SSL.WantReadError:
            (content / "dtls-client-hello.bin").write_bytes(hello.bio_read(4096))
        else:
            raise RuntimeError("Expected a standalone DTLS ClientHello")
        shutil.copyfile(identity / "ca.crt", content / "ca.crt")


def wait_for_restore(remote, state, seconds):
    deadline = monotonic() + seconds + 40
    while monotonic() < deadline:
        try:
            result = shell(f"if [ -f {remote}/result.txt ]; then cat {remote}/result.txt; fi", timeout=3)
            if result == "restored":
                radio = shell("cmd connectivity airplane-mode; cmd wifi status | head -n 1; settings get global mobile_data")
                if radio != state:
                    raise RuntimeError("Guest radio state differs from the baseline")
                return
        except subprocess.TimeoutExpired:
            pass
        except RuntimeError as error:
            if str(error) != "Guest ADB operation failed: shell":
                raise
        sleep(1)
    raise RuntimeError("Guest radio restoration could not be confirmed by ADB")


def http_summary(log):
    events = Counter()
    missing = []
    for event in log.splitlines():
        if event.startswith("[DGS emulator] GET asset archive ") and event.endswith(" -> 404 Not Found"):
            if len(missing) < 6:
                missing.append(event)
            events["[DGS emulator] asset archive misses (sample below)"] += 1
        else:
            events[event] += 1
    return "\n".join([*(f"{count} × {event}" for event, count in events.items()), *missing])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", action="append", default=[], help="Include a requested asset from assets/a")
    parser.add_argument("--seconds", type=int, choices=range(20, 121), default=38, metavar="20..120")
    parser.add_argument("--identity", type=Path, help="Use the isolated native server with local DGS credentials")
    parser.add_argument("--agones", action="store_true", help="Observe the local Agones SDK on its default port")
    parser.add_argument("--allocate", action="store_true", help="Allocate a disposable room after native readiness")
    parser.add_argument("--trace-allocation", action="store_true", help="Use the instrumented native server build")
    parser.add_argument("--build-directory", type=Path, help="Use this disposable probe APK directory")
    args = parser.parse_args()
    if args.allocate and not args.agones:
        parser.error("--allocate requires --agones")
    if args.trace_allocation and not (args.identity and args.allocate):
        parser.error("--trace-allocation requires --identity and --allocate")
    package = "re.fest.dgss7" if args.identity else PACKAGE
    build = "server-scene-smoke-device-identity" if args.identity else "server-scene-smoke-loopback"
    if args.trace_allocation:
        package = "re.fest.dgss8"
        build = "server-scene-smoke-trace-parse"
    apks = sorted((args.build_directory or HERE / build).glob("*.apk"))
    if len(apks) != 5 or shell(f"pm list packages {package}"):
        raise RuntimeError("Expected five local APK splits and no installed probe")
    state = shell("cmd connectivity airplane-mode; cmd wifi status | head -n 1; settings get global mobile_data")
    if state.splitlines()[:2] != ["disabled", WIFI_ON]:
        raise RuntimeError("Unexpected Guest radio baseline")
    asset_zips = []
    for row in shell("pm path re.fest.guest").splitlines():
        match = re.fullmatch(r"package:(/data/app/[A-Za-z0-9_./~=-]+/split_GuestCacheAssets[0-9]{2}\.apk)", row)
        if match:
            asset_zips.append(match.group(1))
    if not asset_zips:
        raise RuntimeError("Guest's read-only cached asset splits are unavailable")
    with TemporaryDirectory(dir=HERE, prefix="emulator-dgs-") as temporary:
        directory = Path(temporary)
        prepare(directory, args.bundle, asset_zips, args.identity, args.allocate)
        remote = shell("mktemp -d /data/local/tmp/festidgs.XXXXXX")
        if re.fullmatch(r"/data/local/tmp/festidgs\.[A-Za-z0-9]{6}", remote) is None:
            raise RuntimeError("Unexpected Guest temporary directory")
        installed = launched = restored = False
        logs = {}
        try:
            adb("push", str(directory / "probe.jar"), f"{remote}/probe.jar")
            script = (HERE / "run-dgs-emulator-loopback.sh").read_text(encoding="utf-8")
            script_path = directory / "run.sh"
            script_path.write_text(script, encoding="utf-8", newline="\n")
            adb("push", str(script_path), f"{remote}/run.sh")
            adb("install-multiple", *(str(path) for path in apks), timeout=55)
            installed = True
            if args.identity:
                certificate = provision_device_certificate(package, args.identity)
                (directory / "content" / "server.crt").write_bytes(certificate)
            adb("push", str(directory / "content"), f"{remote}/content", timeout=45)
            # This job must survive loss of the Wi-Fi-dependent ADB transport.
            timeout = args.seconds + 31
            sidecar = " agones" if args.agones else ""
            command = (f"nohup timeout -k 5 {timeout} sh {remote}/run.sh {remote} {args.seconds} {package}{sidecar} "
                       f">{remote}/run.log 2>&1 </dev/null & echo $!")
            if not shell(command).isdecimal():
                raise RuntimeError("Detached radio-isolated test did not start")
            launched = True
            print("Detached Guest test started; waiting for automatic Wi-Fi restoration.", flush=True)
            wait_for_restore(remote, state, args.seconds)
            restored = True
            print("Guest Wi-Fi, airplane mode and mobile data restored.", flush=True)
            for filename in ("run.log", "http.log", "unity.txt", "dtls.log"):
                log = shell(f"if [ -f {remote}/{filename} ]; then cat {remote}/{filename}; fi")
                logs[filename] = log
                if log:
                    if filename == "http.log":
                        log = http_summary(log)
                    print(f"{filename}\n{log}", flush=True)
        finally:
            if launched and not restored:
                wait_for_restore(remote, state, args.seconds)
            if installed:
                adb("uninstall", package)
                print("Disposable server package uninstalled.", flush=True)
            shell(f"rm -r -- {remote}")
    http = logs["http.log"]
    if args.identity and "Native DGS presented the new certificate over DTLS" not in logs["dtls.log"]:
        parser.exit(1, "The expected native DTLS server certificate was not observed.\n")
    if args.agones and "Agones POST /ready -> 200 OK" not in http:
        parser.exit(1, "Native Agones readiness was not observed.\n")
    if args.allocate and "POST /internal/dgs/match-ready -> 200 OK" not in http:
        parser.exit(1, "The native server did not confirm the disposable match.\n")


if __name__ == "__main__":
    main()
