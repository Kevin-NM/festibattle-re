"""Build a disposable DGS split set that supports an empty seat in odd rosters."""

import argparse
from copy import copy
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
from secrets import token_hex
import shutil
import struct
import subprocess
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from elftools.elf.elffile import ELFFile

BASE_PACKAGE = "re.fest.dgss8"
ROOM_SIZE_PACKAGE = "re.fest.dgs10"
NATIVE = "lib/arm64-v8a/libil2cpp.so"
NATIVE_SHA256 = "39313c5e31917f097f6da850979ac2579661aa84ba0d3db611819ef6c34c9d60"
PLAYER_COUNT_SITE = 0xE113620
PLAYER_COUNT_ADD = bytes.fromhex("0001090b")
ROOM_SIZE_STUB = 0xFF159A0
ROOM_SIZE_STUB_SPACE = 320


def patch_room_size(original, scratch):
    if sha256(original).hexdigest() != NATIVE_SHA256:
        raise ValueError("The source DGS does not match the verified numeric-loopback build")

    elf = ELFFile(BytesIO(original))
    site_offset, = elf.address_offsets(PLAYER_COUNT_SITE, 4)
    stub_offset, = elf.address_offsets(ROOM_SIZE_STUB, ROOM_SIZE_STUB_SPACE)
    if original[site_offset:site_offset + 4] != PLAYER_COUNT_ADD:
        raise ValueError("Unexpected native player count calculation")
    if any(original[stub_offset:stub_offset + ROOM_SIZE_STUB_SPACE]):
        raise ValueError("The native room-size code slot is in use")

    plt = elf.get_section_by_name(".plt")
    symbols = elf.get_section_by_name(".dynsym")
    functions = {}
    for index, relocation in enumerate(elf.get_section_by_name(".rela.plt").iter_relocations()):
        name = symbols.get_symbol(relocation["r_info_sym"]).name
        if name in {"open", "read", "close"}:
            functions[name] = plt["sh_addr"] + 32 + index * 16
    if len(functions) != 3:
        raise ValueError("The native DGS is missing the expected file operations")

    # Report the scheduled player count to native DGS matching and spawns. The
    # rule retains both teams and their capacity. Only one empty seat is allowed.
    source = scratch / "room-size.S"
    source.write_text(f"""
.text
.global room_size
room_size:
    add w0, w8, w9
    stp x19, x30, [sp, #-32]!
    str w0, [sp, #16]
    adr x0, room_size_path
    mov w1, wzr
    mov w2, wzr
    bl local_open
    tbnz w0, #31, original_count
    str w0, [sp, #20]
    add x1, sp, #24
    mov w2, #1
    bl local_read
    cmp x0, #1
    cset w19, eq
    ldr w0, [sp, #20]
    bl local_close
    cbz w19, original_count
    ldrb w8, [sp, #24]
    sub w8, w8, #64
    cmp w8, #3
    b.lo original_count
    cmp w8, #11
    b.hi original_count
    tbz w8, #0, original_count
    ldr w0, [sp, #16]
    add w9, w8, #1
    cmp w0, w9
    b.ne original_count
    str w8, [sp, #16]
original_count:
    ldr w0, [sp, #16]
    ldp x19, x30, [sp], #32
    b native_continue
room_size_path:
    .asciz "/data/user/0/{ROOM_SIZE_PACKAGE}/files/room-size"
""", encoding="ascii")
    layout = scratch / "room-size.ld"
    layout.write_text(f"SECTIONS {{ . = {ROOM_SIZE_STUB:#x}; .text : {{ *(.text) }} }}", encoding="ascii")
    obj, code = scratch / "room-size.o", scratch / "room-size.elf"
    subprocess.run(["clang", "--target=aarch64-linux-android", "-c", source, "-o", obj], check=True)
    subprocess.run([
        "ld.lld.exe", "-m", "aarch64elf", "--no-relax", "-T", layout,
        *(f"--defsym=local_{name}={address:#x}" for name, address in functions.items()),
        f"--defsym=native_continue={PLAYER_COUNT_SITE + 4:#x}", "-e", "room_size", obj, "-o", code,
    ], check=True)
    with code.open("rb") as stream:
        stub = ELFFile(stream).get_section_by_name(".text").data()
    if len(stub) > ROOM_SIZE_STUB_SPACE:
        raise ValueError("The room-size stub exceeds the checked code slot")
    result = bytearray(original)
    result[stub_offset:stub_offset + len(stub)] = stub
    delta = ROOM_SIZE_STUB - PLAYER_COUNT_SITE
    struct.pack_into("<I", result, site_offset, 0x14000000 | ((delta // 4) & 0x3FFFFFF))
    return result


def repack(apk, output, scratch):
    with ZipFile(apk) as original, ZipFile(output, "w") as updated:
        for entry in original.infolist():
            filename = entry.filename
            if filename.startswith("META-INF/") and filename.endswith((".MF", ".SF", ".RSA", ".EC", ".DSA")):
                continue
            if filename in {"AndroidManifest.xml", "resources.arsc"}:
                data = original.read(entry)
                for encoding in ("ascii", "utf-16le"):
                    data = data.replace(BASE_PACKAGE.encode(encoding), ROOM_SIZE_PACKAGE.encode(encoding))
                updated.writestr(copy(entry), data)
            elif filename == NATIVE:
                updated.writestr(copy(entry), patch_room_size(original.read(entry), scratch))
            else:
                with original.open(entry) as source, updated.open(copy(entry), "w") as target:
                    shutil.copyfileobj(source, target, length=1024 * 1024)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--build-tools", type=Path, required=True)
    args = parser.parse_args()
    packages = sorted(args.source.glob("*.apk"))
    if len(packages) != 5 or args.output.exists():
        parser.error("Provide the five numeric-loopback DGS splits and a new output directory")
    tools = args.build_tools.resolve()
    signer = tools / "lib/apksigner.jar"
    environment = dict(os.environ, FESTI_ROOM_SIZE_SIGN_PASS=token_hex(24))
    with TemporaryDirectory(dir=args.output.parent) as temporary:
        scratch = Path(temporary)
        key = scratch / "room-size.p12"
        subprocess.run([
            "keytool", "-genkeypair", "-storetype", "PKCS12", "-keystore", key,
            "-storepass:env", "FESTI_ROOM_SIZE_SIGN_PASS", "-keyalg", "RSA",
            "-keysize", "2048", "-validity", "30", "-alias", "room-size", "-dname", "CN=Festi RE Room Size",
        ], check=True, env=environment)
        staged = scratch / "signed"
        staged.mkdir()
        unsigned, aligned = scratch / "unsigned.apk", scratch / "aligned.apk"
        for apk in packages:
            print(f"Building {apk.name}", flush=True)
            repack(apk, unsigned, scratch)
            signed = staged / apk.name
            subprocess.run([tools / "zipalign.exe", "-P", "16", "-f", "4", unsigned, aligned], check=True)
            subprocess.run([
                "java", "-jar", signer, "sign", "--ks", key, "--ks-pass", "env:FESTI_ROOM_SIZE_SIGN_PASS",
                "--ks-key-alias", "room-size", "--v4-signing-enabled", "false", "--out", signed, aligned,
            ], check=True, env=environment)
            subprocess.run(["java", "-jar", signer, "verify", signed], check=True)
            package = subprocess.check_output([tools / "aapt2.exe", "dump", "packagename", signed], text=True).strip()
            if package != ROOM_SIZE_PACKAGE:
                raise ValueError(f"Unexpected package for {apk.name}")
        staged.rename(args.output)
    print("Verified all DGS room-size APK splits")


if __name__ == "__main__":
    main()
