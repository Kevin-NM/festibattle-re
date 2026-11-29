"""Build a separate, locally signed Guest RE prototype from a supplied APK set."""

import argparse
import hashlib
from pathlib import Path
import struct
import subprocess
import tempfile
from zipfile import ZipFile

from elftools.elf.elffile import ELFFile


SOURCE = Path(__file__).resolve().parent
NATIVE_PATCHES = {
    "lib/arm64-v8a/libil2cpp.so": (
        "86afc9a549890f99a14187783f75b5ec069760af15eac16837a8821be777db17", 0xFF152A0, 2320
    ),
    "lib/arm64-v8a/libasset2.so": (
        "16006fecbf6318f6efc6489c24694bc31d07f4d45802811049a468299a28b9a9", 0xB5050, 4084
    ),
}
MAIN = "jp.colopl.gvg"
GUEST = "re.fest.guest"
SETUP_ACTIVITY = "re.fest.guest.setup.GuestSettingsActivity"
ANDROID_NS = "http://schemas.android.com/apk/res/android"
NONE = 0xFFFFFFFF
TELEMETRY_SETTINGS = {
    "firebase_analytics_collection_deactivated": True,
    "firebase_crashlytics_collection_enabled": False,
    "firebase_messaging_auto_init_enabled": False,
    "firebase_performance_collection_deactivated": True,
}


def run(*args):
    subprocess.run([str(arg) for arg in args], check=True)


def plt_locations(elf):
    plt = elf.get_section_by_name(".plt")
    symbols = elf.get_section_by_name(".dynsym")
    relocations = elf.get_section_by_name(".rela.plt")
    functions = {}
    for index, rel in enumerate(relocations.iter_relocations()):
        name = symbols.get_symbol(rel["r_info_sym"]).name
        if name in {"getenv", "getaddrinfo", "gethostbyname", "connect"}:
            slot = 32 + index * 16
            functions[name] = (plt["sh_addr"] + slot, plt["sh_offset"] + slot, rel["r_offset"])
    if not {"getenv", "getaddrinfo", "connect"}.issubset(functions):
        raise ValueError("expected Android resolver imports were not found")
    return functions


def patch_native(original, scratch, recipe):
    expected_hash, patch_start, patch_size = recipe
    with original.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected_hash:
            raise ValueError(f"unsupported Guest RE native library {original.name}")
        stream.seek(0)
        elf = ELFFile(stream)
        functions = plt_locations(elf)
        locations = list(elf.address_offsets(patch_start, patch_size))
        if len(locations) != 1:
            raise ValueError("native code space was not found")
        file_offset, = locations

    asm = scratch / "original.S"
    lines = [".text"]
    addresses = []
    trampolines = [
        ("read_setting", "getenv"),
        ("system_resolve", "getaddrinfo"),
        ("system_connect", "connect"),
    ]
    replacements = [("getaddrinfo", "guest_resolve"), ("connect", "guest_connect")]
    defines = []
    if "gethostbyname" in functions:
        trampolines.append(("system_resolve_v4", "gethostbyname"))
        replacements.append(("gethostbyname", "guest_resolve_v4"))
        defines.append("-DHAS_GETHOSTBYNAME")
    for wrapper, function in trampolines:
        got = functions[function][2]
        addresses.append(f"--defsym={wrapper}_got=0x{got:x}")
        lines.extend([
            f".global {wrapper}",
            f".hidden {wrapper}",
            f"{wrapper}:",
            f"adrp x16, {wrapper}_got",
            f"add x16, x16, :lo12:{wrapper}_got",
            "ldr x17, [x16]",
            "br x17",
        ])
    asm.write_text("\n".join(lines) + "\n", encoding="ascii")
    layout = scratch / "layout.ld"
    layout.write_text(
        f"SECTIONS {{ .guest 0x{patch_start:x} : {{ *(.text*) *(.rodata*) }} }}\n",
        encoding="ascii",
    )
    c_obj = scratch / "network.o"
    asm_obj = scratch / "original.o"
    code = scratch / "network.elf"
    run("clang", "--target=aarch64-linux-android", "-Oz", "-fPIC", "-ffreestanding",
        "-fno-stack-protector", "-fno-unwind-tables", "-fno-asynchronous-unwind-tables",
        *defines, "-c", SOURCE / "guest_network.c", "-o", c_obj)
    run("clang", "--target=aarch64-linux-android", "-c", asm, "-o", asm_obj)
    run("ld.lld.exe", "--no-relax", "-m", "aarch64elf", "-T", layout, *addresses,
        "-e", "guest_resolve", c_obj, asm_obj, "-o", code)
    with code.open("rb") as stream:
        elf = ELFFile(stream)
        new_code = elf.get_section_by_name(".guest").data()
        symbols = elf.get_section_by_name(".symtab")
        entries = {s.name: s["st_value"] for s in symbols.iter_symbols()}
    if len(new_code) > patch_size:
        raise ValueError(f"native payload grew to {len(new_code)} bytes")
    with original.open("r+b") as stream:
        stream.seek(file_offset)
        if any(stream.read(patch_size)):
            raise ValueError("native code space was previously used")
        stream.seek(file_offset)
        stream.write(new_code)
        for symbol, replacement in replacements:
            address, offset, _ = functions[symbol]
            distance = entries[replacement] - address
            if distance % 4 or not -(1 << 27) <= distance < (1 << 27):
                raise ValueError("native branch exceeds the supported range")
            stream.seek(offset)
            stream.write(struct.pack("<I", 0x14000000 | ((distance // 4) & 0x3FFFFFF)))


def chunks(data, start=8):
    cursor = start
    while cursor < len(data):
        kind, head, size = struct.unpack_from("<HHI", data, cursor)
        if head < 8 or size < head or size > len(data) - cursor:
            raise ValueError("invalid binary manifest chunk")
        yield kind, data[cursor:cursor + size]
        cursor += size


def existing_string(pool, index):
    _, _, _, count, _, flags, start, _ = struct.unpack_from("<HH6I", pool)
    if index >= count or flags & 0x100:
        raise ValueError("expected a UTF-16 manifest string")
    offset, = struct.unpack_from("<I", pool, 28 + index * 4)
    size, = struct.unpack_from("<H", pool, start + offset)
    if size & 0x8000:
        raise ValueError("unsupported long manifest string")
    return pool[start + offset + 2:start + offset + 2 + size * 2].decode("utf-16le")


def add_string_pool(pool, additions):
    kind, header, _, count, styles, flags, start, style_start = struct.unpack_from("<HH6I", pool)
    if header != 28 or styles or style_start or flags & 0x100:
        raise ValueError("unsupported manifest string pool")
    data = bytearray(pool[start:])
    offsets = bytearray(pool[header:start])
    for value in additions:
        offsets += struct.pack("<I", len(data))
        data += struct.pack("<H", len(value)) + value.encode("utf-16le") + b"\0\0"
    data += bytes((-len(data)) % 4)
    start = header + len(offsets)
    return struct.pack("<HH6I", kind, header, start + len(data), count + len(additions),
                       styles, flags & ~1, start, 0) + offsets + data


def rename_resources(blob):
    kind, header, length = struct.unpack_from("<HHI", blob)
    if kind != 2 or length != len(blob):
        raise ValueError("invalid Android resource table")
    payload = bytearray(blob[:header])
    old = MAIN.encode("utf-16le") + b"\0\0"
    new = GUEST.encode("utf-16le") + b"\0\0"
    for kind, part in chunks(blob, header):
        if kind == 0x0200 and part[12:12 + len(old)] == old:
            part = part[:12] + new + part[12 + len(old):]
        payload += part
    return payload


def node(kind, payload):
    return struct.pack("<HHIII", kind, 16, 16 + len(payload), 0, NONE) + payload


def attribute(namespace, name, kind, value):
    return struct.pack("<IIIHBBI", namespace, name, value if kind == 3 else NONE, 8, 0, kind, value)


def element(tag, *attributes):
    return node(0x0102, struct.pack("<II6H", NONE, tag, 20, 20, len(attributes), 0, 0, 0)
                + b"".join(attributes))


def end_element(tag):
    return node(0x0103, struct.pack("<II", NONE, tag))


def manifest(blob, add_launcher):
    # The package names intentionally have the same UTF-16 length.
    blob = blob.replace(MAIN.encode("utf-16le"), GUEST.encode("utf-16le"))
    if not add_launcher:
        return blob
    parts = list(chunks(blob))
    if parts[0][0] != 1:
        raise ValueError("manifest string pool missing")
    pool = parts[0][1]
    count, = struct.unpack_from("<I", pool, 8)
    strings = {existing_string(pool, i): i for i in range(count)}
    hidden_category = "re.fest.guest.HIDDEN_LAUNCHER"
    if any(name in strings for name in TELEMETRY_SETTINGS):
        raise ValueError("review existing Firebase settings before building this APK")
    additions = [SETUP_ACTIVITY, "Guest RE", hidden_category, *TELEMETRY_SETTINGS]
    parts[0] = 1, add_string_pool(pool, additions)
    strings.update((value, count + index) for index, value in enumerate(additions))

    ns = strings[ANDROID_NS]
    name = strings["name"]
    activity = strings["activity"]
    category = strings["category"]
    intent = strings["intent-filter"]
    action = strings["action"]
    launcher = strings["android.intent.category.LAUNCHER"]
    launch_main = strings["android.intent.action.MAIN"]
    hidden = strings[hidden_category]
    setup = (
        element(activity, attribute(ns, strings["label"], 3, strings["Guest RE"]),
                attribute(ns, name, 3, strings[SETUP_ACTIVITY]), attribute(ns, strings["exported"], 18, NONE))
        + element(intent)
        + element(action, attribute(ns, name, 3, launch_main)) + end_element(action)
        + element(category, attribute(ns, name, 3, launcher)) + end_element(category)
        + end_element(intent) + end_element(activity)
    )
    metadata = strings["meta-data"]
    value = strings["value"]
    for key, enabled in TELEMETRY_SETTINGS.items():
        setup += (
            element(metadata, attribute(ns, name, 3, strings[key]),
                    attribute(ns, value, 18, NONE if enabled else 0))
            + end_element(metadata)
        )

    body = bytearray()
    original_launcher = 0
    parents = []
    for kind, part in parts:
        if kind == 0x0102:
            tag, = struct.unpack_from("<I", part, 20)
            if (tag == category and parents[-2:] == [activity, intent]
                    and struct.unpack_from("<I", part, 44)[0] == launcher):
                part = bytearray(part)
                struct.pack_into("<I", part, 44, hidden)
                struct.pack_into("<I", part, 52, hidden)
                original_launcher += 1
            parents.append(tag)
        if kind == 0x0103:
            if parents.pop() == strings["application"]:
                body += setup
        body += part
    if original_launcher != 1:
        raise ValueError("expected exactly one original launcher")
    return blob[:4] + struct.pack("<I", 8 + len(body)) + body


def compile_launcher(scratch, build_tools, android_jar):
    classes = scratch / "classes"
    classes.mkdir()
    run("javac", "--release", "8", "-encoding", "UTF-8", "-classpath", android_jar,
        "-d", classes, SOURCE / "GuestSettingsActivity.java", SOURCE / "BuildConfig.java")
    run("java", "-cp", build_tools / "lib" / "d8.jar", "com.android.tools.r8.D8", "--lib", android_jar,
        "--min-api", "31", "--output", scratch, *classes.rglob("*.class"))
    return (scratch / "classes.dex").read_bytes()


def repack(apk, unsigned, dex, scratch):
    is_base = apk.name == "base.apk"
    with ZipFile(apk) as source, ZipFile(unsigned, "w") as target:
        for entry in source.infolist():
            if entry.filename in {"META-INF/MANIFEST.MF"} or (
                entry.filename.startswith("META-INF/") and entry.filename.endswith((".RSA", ".DSA", ".EC", ".SF"))
            ):
                continue
            if entry.filename == "AndroidManifest.xml":
                target.writestr(entry, manifest(source.read(entry), is_base))
            elif entry.filename == "resources.arsc":
                target.writestr(entry, rename_resources(source.read(entry)))
            elif entry.filename in NATIVE_PATCHES:
                original = scratch / Path(entry.filename).name
                original.write_bytes(source.read(entry))
                patch_native(original, scratch, NATIVE_PATCHES[entry.filename])
                target.writestr(entry, original.read_bytes())
            else:
                target.writestr(entry, source.read(entry))
        if is_base:
            names = set(source.namelist())
            index = 2
            while f"classes{index}.dex" in names:
                index += 1
            target.writestr(f"classes{index}.dex", dex)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input_apks", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--build-tools", type=Path, required=True)
    parser.add_argument("--android-jar", type=Path, required=True)
    parser.add_argument("--keystore", type=Path, required=True)
    args = parser.parse_args()
    apks = sorted(args.input_apks.glob("*.apk"))
    required = {"base.apk", "split_config.arm64_v8a.apk", "split_UnityDataAssetPack.apk"}
    if not required.issubset(apk.name for apk in apks):
        parser.error("input must include base, arm64, and Unity data APKs")
    if args.output.exists():
        parser.error("output already exists")
    with tempfile.TemporaryDirectory(dir=args.output.parent) as temp:
        scratch = Path(temp)
        staged = scratch / "apks"
        staged.mkdir()
        dex = compile_launcher(scratch, args.build_tools, args.android_jar)
        for apk in apks:
            print(f"Building {apk.name}", flush=True)
            unsigned = scratch / "unsigned.apk"
            aligned = scratch / "aligned.apk"
            repack(apk, unsigned, dex, scratch)
            run(args.build_tools / "zipalign.exe", "-P", "16", "-f", "4", unsigned, aligned)
            signer = args.build_tools / "lib" / "apksigner.jar"
            signed = staged / apk.name
            run("java", "-jar", signer, "sign", "--ks", args.keystore, "--ks-pass", "env:GUEST_RE_KS_PASS",
                "--ks-key-alias", "guest-re", "--v4-signing-enabled", "false", "--out", signed, aligned)
            run("java", "-jar", signer, "verify", signed)
        staged.rename(args.output)
    print(f"Built Guest RE split APKs in {args.output}")


if __name__ == "__main__":
    main()
