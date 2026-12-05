"""Build a disposable DGS with custom-room roster support."""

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
SPECTATOR_PACKAGE = "re.fest.dgs11"
NATIVE = "lib/arm64-v8a/libil2cpp.so"
NATIVE_SHA256 = "39313c5e31917f097f6da850979ac2579661aa84ba0d3db611819ef6c34c9d60"
PLAYER_COUNT_SITE = 0xE113620
PLAYER_COUNT_ADD = bytes.fromhex("0001090b")
ROOM_SIZE_STUB = 0xFF159A0
ROOM_SIZE_STUB_SPACE = 320
SPECTATOR_STUB_SPACE = 512
MATCHING_READY_SITE = 0xEF0F9B4
MATCHING_READY_SELECT = bytes.fromhex("e0d79f1a")
NPC_ADMISSION_SITE = 0xEF18874
NPC_ADMISSION_BRANCH = bytes.fromhex("602c0054")
ADMIT_NPCS = 0xEF18878
NO_PLAYERS = 0xEF18E00
SPECTATOR_WARMUP_SITE = 0xEF18CCC
SPECTATOR_WARMUP_BRANCH = bytes.fromhex("41040054")
WAIT_FOR_WARMUP = 0xEF18D54
CLIENT_READY_SITE = 0xEDBBC48
CLIENT_READY_BRANCH = bytes.fromhex("6b050054")
WAIT_FOR_CLIENT_READY = 0xEDBBCF4
CONNECTED_ROLE_SITE = 0xEE0844C
CONNECTED_ROLE_BRANCH = bytes.fromhex("c8fb0737")
CHECK_NEXT_CONNECTION = 0xEE083C4


def patch_room_size(original, scratch, package=ROOM_SIZE_PACKAGE):
    if sha256(original).hexdigest() != NATIVE_SHA256:
        raise ValueError("The source DGS does not match the verified numeric-loopback build")

    elf = ELFFile(BytesIO(original))
    site_offset, = elf.address_offsets(PLAYER_COUNT_SITE, 4)
    spectators = package == SPECTATOR_PACKAGE
    stub_space = SPECTATOR_STUB_SPACE if spectators else ROOM_SIZE_STUB_SPACE
    stub_offset, = elf.address_offsets(ROOM_SIZE_STUB, stub_space)
    if original[site_offset:site_offset + 4] != PLAYER_COUNT_ADD:
        raise ValueError("Unexpected native player count calculation")
    if any(original[stub_offset:stub_offset + stub_space]):
        raise ValueError("The native room-size code slot is in use")
    if spectators:
        ready_offset, = elf.address_offsets(MATCHING_READY_SITE, 4)
        if original[ready_offset:ready_offset + 4] != MATCHING_READY_SELECT:
            raise ValueError("Unexpected native matching readiness check")
        admission_offset, = elf.address_offsets(NPC_ADMISSION_SITE, 4)
        if original[admission_offset:admission_offset + 4] != NPC_ADMISSION_BRANCH:
            raise ValueError("Unexpected native NPC admission branch")
        warmup_offset, = elf.address_offsets(SPECTATOR_WARMUP_SITE, 4)
        if original[warmup_offset:warmup_offset + 4] != SPECTATOR_WARMUP_BRANCH:
            raise ValueError("Unexpected native warmup branch")
        client_ready_offset, = elf.address_offsets(CLIENT_READY_SITE, 4)
        if original[client_ready_offset:client_ready_offset + 4] != CLIENT_READY_BRANCH:
            raise ValueError("Unexpected native client readiness branch")
        connected_offset, = elf.address_offsets(CONNECTED_ROLE_SITE, 4)
        if original[connected_offset:connected_offset + 4] != CONNECTED_ROLE_BRANCH:
            raise ValueError("Unexpected native shutdown role branch")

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
    .asciz "/data/user/0/{package}/files/room-size"
""" + (SPECTATOR_ADMISSION if spectators else ""), encoding="ascii")
    layout = scratch / "room-size.ld"
    layout.write_text(f"SECTIONS {{ . = {ROOM_SIZE_STUB:#x}; .text : {{ *(.text) }} }}", encoding="ascii")
    obj, code = scratch / "room-size.o", scratch / "room-size.elf"
    subprocess.run(["clang", "--target=aarch64-linux-android", "-c", source, "-o", obj], check=True)
    subprocess.run([
        "ld.lld.exe", "-m", "aarch64elf", "--no-relax", "-T", layout,
        *(f"--defsym=local_{name}={address:#x}" for name, address in functions.items()),
        f"--defsym=admit_npcs={ADMIT_NPCS:#x}", f"--defsym=no_players={NO_PLAYERS:#x}",
        f"--defsym=ready_continue={MATCHING_READY_SITE + 4:#x}",
        f"--defsym=warmup_continue={SPECTATOR_WARMUP_SITE + 4:#x}",
        f"--defsym=wait_warmup={WAIT_FOR_WARMUP:#x}",
        f"--defsym=client_ready_continue={CLIENT_READY_SITE + 4:#x}",
        f"--defsym=wait_client_ready={WAIT_FOR_CLIENT_READY:#x}",
        f"--defsym=keep_connection={CONNECTED_ROLE_SITE + 4:#x}",
        f"--defsym=check_next_connection={CHECK_NEXT_CONNECTION:#x}",
        f"--defsym=native_continue={PLAYER_COUNT_SITE + 4:#x}", "-e", "room_size", obj, "-o", code,
    ], check=True)
    with code.open("rb") as stream:
        executable = ELFFile(stream)
        stub = executable.get_section_by_name(".text").data()
        if spectators:
            symbols = executable.get_section_by_name(".symtab")
            gate, = symbols.get_symbol_by_name("spectator_admission")
            readiness, = symbols.get_symbol_by_name("spectator_ready")
            warmup, = symbols.get_symbol_by_name("spectator_warmup")
            client_ready, = symbols.get_symbol_by_name("spectator_client_ready")
            connected, = symbols.get_symbol_by_name("spectator_connected")
    if len(stub) > stub_space:
        raise ValueError("The room-size stub exceeds the checked code slot")
    result = bytearray(original)
    result[stub_offset:stub_offset + len(stub)] = stub
    write_branch(result, site_offset, PLAYER_COUNT_SITE, ROOM_SIZE_STUB)
    if spectators:
        write_branch(result, ready_offset, MATCHING_READY_SITE, readiness["st_value"])
        write_branch(result, admission_offset, NPC_ADMISSION_SITE, gate["st_value"])
        write_branch(result, warmup_offset, SPECTATOR_WARMUP_SITE, warmup["st_value"])
        write_branch(result, client_ready_offset, CLIENT_READY_SITE, client_ready["st_value"])
        write_branch(result, connected_offset, CONNECTED_ROLE_SITE, connected["st_value"])
    return result


def write_branch(binary, offset, site, target):
    delta = target - site
    if delta % 4 or not -(1 << 27) <= delta < (1 << 27):
        raise ValueError("Native branch target is outside ARM64 range")
    struct.pack_into("<I", binary, offset, 0x14000000 | ((delta // 4) & 0x3FFFFFF))


# Retain native readiness and admission for ordinary rooms. A spectator-only
# allocation can enter custom matching before the first fighter is spawned,
# then use the same JoinDummyPlayers call with zero human fighters. After the
# spectator matching phase, let the actual NPC roster satisfy fighter warmup.
# With no fighter setup requests, publish the setup event so spectators can
# finish loading. Start the battle after both spectators send their ready RPCs.
SPECTATOR_ADMISSION = """
.p2align 2
spectator_admission:
    b.ne continue_admission
    bl spectator_flag
    cbz w0, reject_admission
continue_admission:
    b admit_npcs
reject_admission:
    b no_players
spectator_ready:
    b.gt continue_ready
    bl spectator_flag
    b ready_continue
continue_ready:
    mov w0, #1
    b ready_continue
spectator_warmup:
    b.eq continue_warmup
    bl spectator_flag
    cbnz w0, continue_warmup
    b wait_warmup
continue_warmup:
    b warmup_continue
spectator_client_ready:
    str x0, [sp, #-16]!
    bl spectator_flag
    mov w8, w0
    ldr x0, [sp], #16
    cbz w8, compare_client_ready
    lsr x9, x21, #32
    cbnz x9, require_spectator_ready
    mov w0, wzr
    b compare_client_ready
require_spectator_ready:
    mov w0, #2
compare_client_ready:
    cmp w27, w0, uxtb
    b.ge continue_client_ready
    b wait_client_ready
continue_client_ready:
    b client_ready_continue
spectator_connected:
    tbz w8, #0, keep_spectator_connection
    bl spectator_flag
    cbnz w0, keep_spectator_connection
    b check_next_connection
keep_spectator_connection:
    b keep_connection
spectator_flag:
    stp x19, x30, [sp, #-32]!
    adr x0, room_size_path
    mov w1, wzr
    mov w2, wzr
    bl local_open
    tbnz w0, #31, reject_spectator_flag
    mov w19, w0
    strb wzr, [sp, #16]
    add x1, sp, #16
    mov w2, #1
    bl local_read
    cmp x0, #1
    cset w8, eq
    strb w8, [sp, #17]
    mov w0, w19
    bl local_close
    ldrb w8, [sp, #17]
    cbz w8, reject_spectator_flag
    ldrb w8, [sp, #16]
    cmp w8, #83
    cset w0, eq
    b return_flag
reject_spectator_flag:
    mov w0, wzr
return_flag:
    ldp x19, x30, [sp], #32
    ret
"""


def repack(apk, output, scratch, package=ROOM_SIZE_PACKAGE):
    with ZipFile(apk) as original, ZipFile(output, "w") as updated:
        for entry in original.infolist():
            filename = entry.filename
            if filename.startswith("META-INF/") and filename.endswith((".MF", ".SF", ".RSA", ".EC", ".DSA")):
                continue
            if filename in {"AndroidManifest.xml", "resources.arsc"}:
                data = original.read(entry)
                for encoding in ("ascii", "utf-16le"):
                    data = data.replace(BASE_PACKAGE.encode(encoding), package.encode(encoding))
                updated.writestr(copy(entry), data)
            elif filename == NATIVE:
                updated.writestr(copy(entry), patch_room_size(original.read(entry), scratch, package))
            else:
                with original.open(entry) as source, updated.open(copy(entry), "w") as target:
                    shutil.copyfileobj(source, target, length=1024 * 1024)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--build-tools", type=Path, required=True)
    parser.add_argument("--npc-spectators", action="store_true", help="enable NPC-only rounds in a separate package")
    args = parser.parse_args()
    target_package = SPECTATOR_PACKAGE if args.npc_spectators else ROOM_SIZE_PACKAGE
    packages = sorted(args.source.glob("*.apk"))
    if len(packages) != 5 or args.output.exists():
        parser.error("Provide the five numeric-loopback DGS splits and a new output directory")
    with ZipFile(args.source / "base.apk") as base:
        if b"http://127.0.0.1:12289" not in base.read("assets/bin/Data/level0"):
            parser.error("The DGS startup scene must use numeric loopback for the fixture")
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
            repack(apk, unsigned, scratch, target_package)
            signed = staged / apk.name
            subprocess.run([tools / "zipalign.exe", "-P", "16", "-f", "4", unsigned, aligned], check=True)
            subprocess.run([
                "java", "-jar", signer, "sign", "--ks", key, "--ks-pass", "env:FESTI_ROOM_SIZE_SIGN_PASS",
                "--ks-key-alias", "room-size", "--v4-signing-enabled", "false", "--out", signed, aligned,
            ], check=True, env=environment)
            subprocess.run(["java", "-jar", signer, "verify", signed], check=True)
            package = subprocess.check_output([tools / "aapt2.exe", "dump", "packagename", signed], text=True).strip()
            if package != target_package:
                raise ValueError(f"Unexpected package for {apk.name}")
        staged.rename(args.output)
    print("Verified all DGS room-size APK splits")


if __name__ == "__main__":
    main()
