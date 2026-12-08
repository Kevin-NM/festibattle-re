"""Build a separate, locally signed Guest RE prototype from a supplied APK set."""

import argparse
import hashlib
import os
from pathlib import Path
import re
import ssl
import struct
import subprocess
import sys
import tempfile
from zipfile import ZipFile

from elftools.elf.elffile import ELFFile

from asset_splits import SPLIT_INDEX, build_asset_splits

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import patch_zh_font  # noqa: E402


SOURCE = Path(__file__).resolve().parent
UNITY_DATA_SPLIT = "split_UnityDataAssetPack.apk"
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
# Name of the launcher icon (the setup activity's label).
LAUNCHER_LABEL = "祭典對決+"
ANDROID_NS = "http://schemas.android.com/apk/res/android"
NONE = 0xFFFFFFFF
NETWORK_CONFIG_ATTRIBUTE = 0x01010527
WEB_TRUST_XML = "res/xml/guest_web_trust.xml"
WEB_TRUST_CA = "res/raw/guest_ca.crt"
WEB_TRUST_XML_ID = 0x7F15000A
WEB_TRUST_CA_ID = 0x7F110004
DTLS_METADATA = "assets/bin/Data/Managed/Metadata/global-metadata.dat"
DTLS_TRUST_OFFSET = 0x443E6
DTLS_TRUST_SLOT_SIZE = 1284
PRIZM_PIN_INIT_CALLS = (0x80FC814, 0x80FC848)
INITIALIZE_ARRAY = 0xE71C204
# Verified ARM64 entry instructions for the installed RE room scene.
ROOM_SCENE_EVENTS = {
    0x86AA750: (0xD101C3FF, True),   # OnCreateSceneImpl
    0x86AA990: (0xF81E0FFE, True),   # OnStartResumeSceneImpl
    0x86AAA48: (0xF81E0FFE, False),  # OnStartPauseSceneImpl
    0x86AA7E0: (0xF81E0FFE, False),  # OnCompleteDestroySceneImpl
}
ROOM_PLAYER_COUNT = 0xE113620
ROOM_PLAYER_COUNT_ADD = 0x0B090100
ROOM_MASK_CLIP = 0xFEE9BFC  # UnityEngine.UI.RectMask2D.PerformClipping
ROOM_MASK_CLIP_ENTRY = 0xD10303FF
ROOM_POINTER_EVENTS = {0x8099C38: 1, 0x8099CA0: 0}  # SingleTouchButton down, click
ROOM_POINTER_ENTRY = 0xF81F0FFE
GAME_SET_SELF_TEAM_CALL = 0x8B13EF8  # GameSetEventSystem.OnUpdate
GET_SELF_TEAM = 0x9591848  # EntityQuery.GetSingleton<SelfTeam>
QUERY_ENTITY_COUNT = 0xF6786A8  # EntityQuery.CalculateEntityCount
TEAM_NONE_BYTE = 0xFF
# TitleAccountLinkScene: LAN accounts have no SNS login, so every SNS button
# opens the transfer-code dialog instead (ClickSiwa, ClickGoogle, ClickLine,
# ClickSteam all share the same async-void entry and only take `this`).
SNS_LINK_BUTTONS = (0x88C3E08, 0x88C3E94, 0x88C3F20, 0x88C3FAC)
SNS_LINK_ENTRY = 0xD10203FF  # sub sp, sp, #0x80
CLICK_TRANSFER_CODE = 0x88C4140
CLICK_TRANSFER_CODE_ENTRY = 0xD10303FF  # sub sp, sp, #0xc0
# AdjustManager._OnAccountLinkSucceeded reads the logged-in user's analytics
# data, which does not exist yet on the title screen, and its NullReference
# aborted ClickCode before the success dialog. It only reports to Adjust.
ADJUST_ACCOUNT_LINK = 0x84292E4
ADJUST_ACCOUNT_LINK_ENTRY = 0xA9BF4FFE  # stp x30, x19, [sp, #-0x10]!
RET = 0xD65F03C0
# NativeBillingAndroid reaches Java through "jp.colopl.libs" + "." + this literal.
# Guest points it at OfflineHelper (same length), which answers locally.
BILLING_HELPER_LITERAL = b"billing.BillingHelper"
OFFLINE_BILLING_LITERAL = b"billing.OfflineHelper"
# Guest RE has no Google Play Billing. Two async MoveNext methods show
# "ストアへ接続できませんでした" and then finish exactly like the no-error path, so each
# conditional branch to that path becomes unconditional: (check, original word, target).
BILLING_FAILURE_DIALOGS = (
    # TitleScene._InitializeBilling: IBilling.Initialize returned false (title "確認").
    (0x88E7178, 0x37001780, 0x88E7468),  # tbnz w0, #0, #0x88e7468
    # HomeScene.CheckIncompletePurchase: BillingResult has a message (title "接続失敗").
    (0x8740760, 0x34002268, 0x8740BAC),  # cbz w8, #0x8740bac
)
SPECTATOR_ROOM_LOADING_BRANCH = 0x874D72C  # HomeScene.OnMatchingSequenceStartedCustomMatch
SPECTATOR_ROOM_LOADING_CHECK = 0x36000D00  # tbz w0, #0, #0x874d8cc
CONTINUE_MATCH_WITHOUT_ROOM_LOADING = 0x874D8CC
# Unity 2022.3 methods in the original library verified by NATIVE_PATCHES.
ROOM_LAYOUT_METHODS = {
    "unity_string_impl": 0x7E67004,
    "unity_strings_equal": 0xE666C0C,
    "unity_type": 0xE80EE4C,
    "unity_component": 0xFCD512C,
    "unity_transform": 0xFCD503C,
    "unity_find": 0xFCE31C4,
    "unity_game_object": 0xFCD5078,
    "unity_object_transform": 0xFCD77F4,
    "unity_clone": 0xFCDBBF0,
    "unity_object_name": 0xFCDB404,
    "unity_set_name": 0xFCDB4B4,
    "unity_is_active": 0xFCD78F4,
    "unity_set_active": 0xFCD78B0,
    "unity_set_enabled": 0xFCD45BC,
    "unity_set_interactable": 0xFEF0764,
    "unity_anchored_position": 0xFCE0CA0,
    "unity_set_anchored_position": 0xFCE0D30,
    "unity_size": 0xFCE0DBC,
    "unity_set_size": 0xFCE0E4C,
    "unity_label": 0xFC192C0,
    "unity_set_label": 0xFC193A8,
    "unity_pointer_position": 0xFEFE784,
    "unity_press_camera": 0xFEFEB48,
    "unity_screen_to_local": 0xFED34EC,
}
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
        if name in {"getenv", "setenv", "getaddrinfo", "gethostbyname", "connect", "atoi", "write"}:
            slot = 32 + index * 16
            functions[name] = (plt["sh_addr"] + slot, plt["sh_offset"] + slot, rel["r_offset"])
    if not {"getenv", "getaddrinfo", "connect"}.issubset(functions):
        raise ValueError("expected Android resolver imports were not found")
    return functions


def branch_instruction(address, target, link=False):
    distance = target - address
    if distance % 4 or not -(1 << 27) <= distance < (1 << 27):
        raise ValueError("native branch exceeds the supported range")
    opcode = 0x94000000 if link else 0x14000000
    return struct.pack("<I", opcode | ((distance // 4) & 0x3FFFFFF))


def executable_tail(elf):
    index, load = next((i, seg) for i, seg in enumerate(elf.iter_segments())
                      if seg["p_type"] == "PT_LOAD" and seg["p_flags"] & 1)
    address = load["p_vaddr"] + load["p_filesz"]
    alignment = load["p_align"]
    next_page = min(seg["p_vaddr"] & -alignment for seg in elf.iter_segments()
                    if seg["p_type"] == "PT_LOAD" and seg["p_vaddr"] >= address)
    if load["p_filesz"] != load["p_memsz"] or next_page <= address:
        raise ValueError("no executable tail before the next Android load page")
    return index, load, next_page - address


def append_executable_tail(binary, code):
    # Insert one file page while retaining every original virtual address and load alignment.
    with binary.open("r+b") as stream:
        elf = ELFFile(stream)
        index, load, capacity = executable_tail(elf)
        alignment = load["p_align"]
        if len(code) > min(capacity, alignment):
            raise ValueError("room UI exceeds the executable tail")
        tail = load["p_offset"] + load["p_filesz"]
        header = elf.header
        table = header["e_shoff"] + alignment
        later_segments = [(i, seg["p_offset"]) for i, seg in enumerate(elf.iter_segments())
                          if seg["p_offset"] >= tail]
        later_sections = [(i, sec["sh_offset"]) for i, sec in enumerate(elf.iter_sections())
                          if sec["sh_offset"] >= tail]
        end = stream.seek(0, 2)
        stream.truncate(end + alignment)
        while end > tail:
            start = max(tail, end - 8 * 1024 * 1024)
            stream.seek(start)
            data = stream.read(end - start)
            stream.seek(start + alignment)
            stream.write(data)
            end = start
        stream.seek(tail)
        stream.write(code.ljust(alignment, b"\0"))
        stream.seek(0x28)  # Elf64_Ehdr.e_shoff
        stream.write(struct.pack("<Q", table))
        stream.seek(header["e_phoff"] + index * header["e_phentsize"] + 0x20)
        size = load["p_filesz"] + len(code)
        stream.write(struct.pack("<QQ", size, size))  # Elf64_Phdr.p_filesz and p_memsz
        for i, offset in later_segments:
            stream.seek(header["e_phoff"] + i * header["e_phentsize"] + 8)
            stream.write(struct.pack("<Q", offset + alignment))
        for i, offset in later_sections:
            stream.seek(table + i * header["e_shentsize"] + 0x18)
            stream.write(struct.pack("<Q", offset + alignment))


def redirect_sns_links(binary):
    """Point the title screen's SNS link buttons at the transfer-code dialog."""
    with binary.open("r+b") as stream:
        elf = ELFFile(stream)
        offsets = {}
        for address, expected in ((CLICK_TRANSFER_CODE, CLICK_TRANSFER_CODE_ENTRY),
                                  *((button, SNS_LINK_ENTRY) for button in SNS_LINK_BUTTONS)):
            offset, = elf.address_offsets(address, 4)
            stream.seek(offset)
            if stream.read(4) != struct.pack("<I", expected):
                raise ValueError(f"unsupported account-link entry at {address:#x}")
            offsets[address] = offset
        for button in SNS_LINK_BUTTONS:
            stream.seek(offsets[button])
            stream.write(branch_instruction(button, CLICK_TRANSFER_CODE))


def skip_account_link_tracking(binary):
    """Return from the Adjust account-link handler before it touches user data."""
    with binary.open("r+b") as stream:
        offset, = ELFFile(stream).address_offsets(ADJUST_ACCOUNT_LINK, 4)
        stream.seek(offset)
        if stream.read(4) != struct.pack("<I", ADJUST_ACCOUNT_LINK_ENTRY):
            raise ValueError(f"unsupported Adjust account-link entry at {ADJUST_ACCOUNT_LINK:#x}")
        stream.seek(offset)
        stream.write(struct.pack("<I", RET))


def redirect_billing_helper(metadata):
    """Point the game's Java billing class literal at the Guest OfflineHelper."""
    if len(OFFLINE_BILLING_LITERAL) != len(BILLING_HELPER_LITERAL):
        raise ValueError("Billing class literals must keep the same length")
    _sanity, _version, table, table_size, data, data_size = struct.unpack_from("<6I", metadata)
    if _sanity != 0xFAB11BAF or table + table_size > len(metadata) or data + data_size > len(metadata):
        raise ValueError("Unsupported il2cpp metadata header")
    found = []
    for index in range(table_size // 8):
        length, start = struct.unpack_from("<II", metadata, table + index * 8)
        if metadata[data + start:data + start + length] == BILLING_HELPER_LITERAL:
            found.append(data + start)
    if len(found) != 1:
        raise ValueError("Expected exactly one billing.BillingHelper string literal")
    offset = found[0]
    return metadata[:offset] + OFFLINE_BILLING_LITERAL + metadata[offset + len(OFFLINE_BILLING_LITERAL):]


def skip_billing_failure_dialogs(binary):
    """Finish the title and home billing checks quietly when the store is unavailable."""
    with binary.open("r+b") as stream:
        elf = ELFFile(stream)
        offsets = []
        for check, expected, _done in BILLING_FAILURE_DIALOGS:
            offset, = elf.address_offsets(check, 4)
            stream.seek(offset)
            if stream.read(4) != struct.pack("<I", expected):
                raise ValueError(f"unsupported billing result check at {check:#x}")
            offsets.append(offset)
        for offset, (check, _expected, done) in zip(offsets, BILLING_FAILURE_DIALOGS):
            stream.seek(offset)
            stream.write(branch_instruction(check, done))


def patch_native(original, scratch, recipe, prizm_pin=None, npc_button=False):
    expected_hash, patch_start, patch_size = recipe
    pin_calls = {}
    room_entries = {}
    room_count_offset = None
    room_clip_offset = None
    room_pointer_offsets = {}
    room_code_address = None
    game_set_self_team_offset = None
    custom_match_loading_offset = None
    if prizm_pin is not None and len(prizm_pin) != 32:
        raise ValueError("Prizm requires a SHA-256 certificate fingerprint")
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
        if prizm_pin is not None:
            for address in PRIZM_PIN_INIT_CALLS:
                offset, = elf.address_offsets(address, 4)
                stream.seek(offset)
                if stream.read(4) != branch_instruction(address, INITIALIZE_ARRAY, link=True):
                    raise ValueError("unsupported Prizm certificate pin initializer")
                pin_calls[address] = offset
        if npc_button:
            _, segment, _ = executable_tail(elf)
            room_code_address = segment["p_vaddr"] + segment["p_filesz"]
            for address, (instruction, _) in ROOM_SCENE_EVENTS.items():
                offset, = elf.address_offsets(address, 4)
                stream.seek(offset)
                if stream.read(4) != struct.pack("<I", instruction):
                    raise ValueError("unsupported private-room scene entry")
                room_entries[address] = offset
            room_count_offset, = elf.address_offsets(ROOM_PLAYER_COUNT, 4)
            stream.seek(room_count_offset)
            if stream.read(4) != struct.pack("<I", ROOM_PLAYER_COUNT_ADD):
                raise ValueError("unsupported private-room player count")
            room_clip_offset, = elf.address_offsets(ROOM_MASK_CLIP, 4)
            stream.seek(room_clip_offset)
            if stream.read(4) != struct.pack("<I", ROOM_MASK_CLIP_ENTRY):
                raise ValueError("unsupported room viewport clipping entry")
            for address in ROOM_POINTER_EVENTS:
                offset, = elf.address_offsets(address, 4)
                stream.seek(offset)
                if stream.read(4) != struct.pack("<I", ROOM_POINTER_ENTRY):
                    raise ValueError("unsupported room button pointer entry")
                room_pointer_offsets[address] = offset
            game_set_self_team_offset, = elf.address_offsets(GAME_SET_SELF_TEAM_CALL, 4)
            stream.seek(game_set_self_team_offset)
            if stream.read(4) != branch_instruction(GAME_SET_SELF_TEAM_CALL, GET_SELF_TEAM, link=True):
                raise ValueError("unsupported game-set team query")
            custom_match_loading_offset, = elf.address_offsets(SPECTATOR_ROOM_LOADING_BRANCH, 4)
            stream.seek(custom_match_loading_offset)
            if stream.read(4) != struct.pack("<I", SPECTATOR_ROOM_LOADING_CHECK):
                raise ValueError("unsupported custom-match spectator loading branch")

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
    if npc_button:
        trampolines.append(("write_setting", "setenv"))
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
    if prizm_pin is not None:
        # Initialize the two pin arrays before the original Prizm verifier reads them.
        addresses.append(f"--defsym=initialize_array=0x{INITIALIZE_ARRAY:x}")
        lines.extend([
            ".global guest_prizm_pin",
            "guest_prizm_pin:",
            "cbz x0, original_prizm_initializer",
            "ldr w8, [x0, #24]",
            "cmp w8, #32",
            "b.ne original_prizm_initializer",
            "adr x8, local_prizm_pin",
            "ldp x9, x10, [x8]",
            "ldp x11, x12, [x8, #16]",
            "stp x9, x10, [x0, #32]",
            "stp x11, x12, [x0, #48]",
            "ret",
            "original_prizm_initializer:",
            "b initialize_array",
            ".p2align 3",
            "local_prizm_pin:",
            ".byte " + ", ".join(f"0x{byte:02x}" for byte in prizm_pin),
        ])
    if npc_button:
        for address, (instruction, active) in ROOM_SCENE_EVENTS.items():
            name = f"npc_room_{address:x}"
            addresses.append(f"--defsym={name}_continue=0x{address + 4:x}")
            lines.extend([
                f".global {name}", f"{name}:",
                "stp x0, x1, [sp, #-32]!",
                "stp x8, x30, [sp, #16]",
                "adr x0, npc_room_key",
                f"adr x1, npc_room_{int(active)}",
                "mov w2, #1",
                "bl write_setting",
                "ldp x8, x30, [sp, #16]",
                "ldp x0, x1, [sp], #32",
                f".inst 0x{instruction:x}",
                f"b {name}_continue",
            ])
        lines.extend([
            'npc_room_key: .asciz "FESTI_NPC_ROOM"',
            'npc_room_0: .asciz "0"',
            'npc_room_1: .asciz "1"',
            ".p2align 2",
            ".global npc_room_player_count",
            "npc_room_player_count:",
            "mov x11, x0",
            f".inst {ROOM_PLAYER_COUNT_ADD:#x}",
            "ldr x11, [x11, #0x10]",  # InGameDatabase data
            "cbz x11, npc_room_count_done",
            "ldr x11, [x11, #0x10]",  # GameServer
            "cbz x11, npc_room_count_done",
            "ldr x11, [x11, #0x10]",  # GameServer.Name
            "cbz x11, npc_room_count_done",
            "ldr w9, [x11, #0x10]",
            "cmp w9, #10",
            "b.ne npc_room_count_done",
            "add x11, x11, #0x14",
            "adr x12, npc_room_name",
            "mov w13, #9",
            "npc_room_count_name_loop:",
            "ldrh w9, [x11], #2",
            "ldrb w10, [x12], #1",
            "cmp w9, w10",
            "b.ne npc_room_count_done",
            "subs w13, w13, #1",
            "b.ne npc_room_count_name_loop",
            "ldrh w9, [x11]",
            "sub w9, w9, #64",
            "cmp w9, #3",
            "b.lo npc_room_count_done",
            "cmp w9, #11",
            "b.hi npc_room_count_done",
            "tbz w9, #0, npc_room_count_done",
            "add w10, w9, #1",
            "cmp w0, w10",
            "csel w0, w9, w0, eq",
            "npc_room_count_done:",
            "b npc_room_count_continue",
            'npc_room_name: .ascii "festi-re-"',
            ".p2align 2",
        ])
        addresses.append(f"--defsym=npc_room_count_continue={ROOM_PLAYER_COUNT + 4:#x}")
        addresses.append(f"--defsym=npc_room_clip_continue={ROOM_MASK_CLIP + 4:#x}")
        addresses.extend((f"--defsym=get_self_team={GET_SELF_TEAM:#x}",
                          f"--defsym=query_entity_count={QUERY_ENTITY_COUNT:#x}"))
        addresses.extend(f"--defsym={name}={address:#x}" for name, address in ROOM_LAYOUT_METHODS.items())
        for name, symbol in (("room_pipe_number", "atoi"), ("room_pipe_write", "write")):
            addresses.append(f"--defsym={name}={functions[symbol][0]:#x}")
        for address, down in ROOM_POINTER_EVENTS.items():
            name = f"npc_pointer_{address:x}"
            addresses.append(f"--defsym={name}_continue={address + 4:#x}")
            lines.extend([
                f".global {name}", f"{name}:",
                "stp x0, x1, [sp, #-32]!",
                "stp x2, x30, [sp, #16]",
                f"mov w2, #{down}",
                "bl guest_room_pointer",
                "mov w8, w0",
                "ldp x2, x30, [sp, #16]",
                "ldp x0, x1, [sp], #32",
                "cbnz w8, npc_pointer_handled",
                f".inst {ROOM_POINTER_ENTRY:#x}",
                f"b {name}_continue",
            ])
        lines.extend([
            "npc_pointer_handled: ret",
            ".p2align 2",
            ".global npc_room_clip",
            "npc_room_clip:",
            "stp x0, x1, [sp, #-32]!",
            "stp x8, x30, [sp, #16]",
            "bl guest_room_layout",
            "ldp x8, x30, [sp, #16]",
            "ldp x0, x1, [sp], #32",
            f".inst {ROOM_MASK_CLIP_ENTRY:#x}",
            "b npc_room_clip_continue",
            ".global unity_string",
            ".hidden unity_string",
            "unity_string:",
            # The string factory is beyond the range of an ARM64 direct branch.
            "adrp x16, unity_string_impl",
            "add x16, x16, :lo12:unity_string_impl",
            "br x16",
            # A spectator has no SelfTeam entity. Keep the native query for players.
            ".global game_set_self_team",
            "game_set_self_team:",
            "stp x0, x1, [sp, #-32]!",
            "str x30, [sp, #16]",
            "mov x1, xzr",
            "bl query_entity_count",
            "mov w8, w0",
            "ldr x30, [sp, #16]",
            "ldp x0, x1, [sp], #32",
            "cbz w8, spectator_team_none",
            "b get_self_team",
            "spectator_team_none:",
            f"mov w0, #{TEAM_NONE_BYTE}",
            "ret",
        ])
    asm.write_text("\n".join(lines) + "\n", encoding="ascii")
    layout = scratch / "layout.ld"
    sections = f".guest {patch_start:#x} : {{ *(.text*) *(.rodata*) }}"
    if room_code_address is not None:
        sections = (f".guest {patch_start:#x} : {{ *network.o(.text*) *original.o(.text*) "
                    "*network.o(.rodata*) *original.o(.rodata*) } "
                    f".guest_room {room_code_address:#x} : {{ *room-layout.o(.text* .rodata*) }}")
    layout.write_text(f"SECTIONS {{ {sections} }}\n", encoding="ascii")
    c_obj = scratch / "network.o"
    asm_obj = scratch / "original.o"
    code = scratch / "network.elf"
    c_flags = ("--target=aarch64-linux-android", "-Oz", "-fPIC", "-ffreestanding",
               "-fno-stack-protector", "-fno-unwind-tables", "-fno-asynchronous-unwind-tables")
    run("clang", *c_flags, *defines, "-c", SOURCE / "guest_network.c", "-o", c_obj)
    objects = [c_obj, asm_obj]
    if npc_button:
        room_obj = scratch / "room-layout.o"
        run("clang", *c_flags, "-c", SOURCE / "guest_room_ui.c", "-o", room_obj)
        objects.append(room_obj)
    run("clang", "--target=aarch64-linux-android", "-c", asm, "-o", asm_obj)
    run("ld.lld.exe", "--no-relax", "-m", "aarch64elf", "-T", layout, *addresses,
        "-e", "guest_resolve", *objects, "-o", code)
    with code.open("rb") as stream:
        elf = ELFFile(stream)
        new_code = elf.get_section_by_name(".guest").data()
        room_code = elf.get_section_by_name(".guest_room").data() if npc_button else None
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
            stream.seek(offset)
            stream.write(branch_instruction(address, entries[replacement]))
        for address, offset in pin_calls.items():
            stream.seek(offset)
            stream.write(branch_instruction(address, entries["guest_prizm_pin"], link=True))
        for address, offset in room_entries.items():
            stream.seek(offset)
            stream.write(branch_instruction(address, entries[f"npc_room_{address:x}"]))
        if room_count_offset is not None:
            stream.seek(room_count_offset)
            stream.write(branch_instruction(ROOM_PLAYER_COUNT, entries["npc_room_player_count"]))
        if room_clip_offset is not None:
            stream.seek(room_clip_offset)
            stream.write(branch_instruction(ROOM_MASK_CLIP, entries["npc_room_clip"]))
        for address, offset in room_pointer_offsets.items():
            stream.seek(offset)
            stream.write(branch_instruction(address, entries[f"npc_pointer_{address:x}"]))
        if game_set_self_team_offset is not None:
            stream.seek(game_set_self_team_offset)
            stream.write(branch_instruction(GAME_SET_SELF_TEAM_CALL, entries["game_set_self_team"], link=True))
        if custom_match_loading_offset is not None:
            # The native spectator sequence owns the transition after room handoff.
            stream.seek(custom_match_loading_offset)
            stream.write(branch_instruction(SPECTATOR_ROOM_LOADING_BRANCH, CONTINUE_MATCH_WITHOUT_ROOM_LOADING))
    if room_code is not None:
        append_executable_tail(original, room_code)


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
    if header != 28 or styles or style_start:
        raise ValueError("unsupported Android string pool")
    data = bytearray(pool[start:])
    offsets = bytearray(pool[header:start])
    for value in additions:
        offsets += struct.pack("<I", len(data))
        if flags & 0x100:
            encoded = value.encode("ascii")
            if len(encoded) >= 128:
                raise ValueError("expected a short Android resource name")
            data += bytes((len(encoded), len(encoded))) + encoded + b"\0"
        else:
            data += struct.pack("<H", len(value)) + value.encode("utf-16le") + b"\0\0"
    data += bytes((-len(data)) % 4)
    start = header + len(offsets)
    return struct.pack("<HH6I", kind, header, start + len(data), count + len(additions),
                       styles, flags & ~1, start, 0) + offsets + data


def add_resource_entry(part, kind, entry_index, name_index, path_index):
    header, = struct.unpack_from("<H", part, 2)
    count, = struct.unpack_from("<I", part, 12)
    if count != entry_index or part[9] != 0:
        raise ValueError("unexpected Android resource type layout")
    updated = bytearray(part)
    struct.pack_into("<I", updated, 12, count + 1)
    if kind == 0x0202:
        updated += bytes(4)
    else:
        start, = struct.unpack_from("<I", part, 16)
        if start != header + count * 4:
            raise ValueError("expected contiguous Android resource offsets")
        struct.pack_into("<I", updated, 16, start + 4)
        updated[start:start] = struct.pack("<I", len(part) - start)
        updated += struct.pack("<HHIHBBI", 8, 0, name_index, 8, 0, 3, path_index)
    struct.pack_into("<I", updated, 4, len(updated))
    return updated


def web_resource_package(part, path_index):
    header, = struct.unpack_from("<H", part, 2)
    key_offset, = struct.unpack_from("<I", part, 276)
    resource_parts = list(chunks(part, header))
    if len(resource_parts) < 2 or header + len(resource_parts[0][1]) != key_offset:
        raise ValueError("Android resource names could not be located")
    kind, keys = resource_parts[1]
    if kind != 1 or struct.unpack_from("<I", part, 8)[0] != 0x7F:
        raise ValueError("unexpected Android resource package")
    name_index, = struct.unpack_from("<I", keys, 8)
    resource_parts[1] = kind, add_string_pool(keys, ["guest_web_trust", "guest_ca"])
    layout = {0x15: (WEB_TRUST_XML_ID & 0xFFFF, name_index, path_index),
              0x11: (WEB_TRUST_CA_ID & 0xFFFF, name_index + 1, path_index + 1)}
    added = set()
    result = bytearray(part[:header])
    for kind, chunk in resource_parts:
        if kind in (0x0201, 0x0202) and chunk[8] in layout:
            key = kind, chunk[8]
            if key in added:
                raise ValueError("multiple configurations for the Guest trust resources")
            added.add(key)
            chunk = add_resource_entry(chunk, kind, *layout[chunk[8]])
        result += chunk
    if len(added) != 4:
        raise ValueError("Android resource types for Guest WebView trust are missing")
    struct.pack_into("<I", result, 4, len(result))
    return result


def rename_resources(blob, web_trust=False):
    kind, header, length = struct.unpack_from("<HHI", blob)
    if kind != 2 or length != len(blob):
        raise ValueError("invalid Android resource table")
    payload = bytearray(blob[:header])
    old = MAIN.encode("utf-16le") + b"\0\0"
    new = GUEST.encode("utf-16le") + b"\0\0"
    path_index = None
    for kind, part in chunks(blob, header):
        if web_trust and kind == 1:
            path_index, = struct.unpack_from("<I", part, 8)
            part = add_string_pool(part, [WEB_TRUST_XML, WEB_TRUST_CA])
        if kind == 0x0200 and part[12:12 + len(old)] == old:
            part = part[:12] + new + part[12 + len(old):]
            if web_trust:
                if path_index is None:
                    raise ValueError("Android resource paths could not be located")
                part = web_resource_package(part, path_index)
        payload += part
    struct.pack_into("<I", payload, 4, len(payload))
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


def web_trust_config():
    names = ["network-security-config", "domain-config", "domain", "includeSubdomains",
             "gvg.colopl.jp", "trust-anchors", "certificates", "src"]
    pool = struct.pack("<HH6I", 1, 28, 28, 0, 0, 0, 28, 0)
    config = add_string_pool(pool, names)
    config += element(0) + element(1)
    config += element(2, attribute(NONE, 3, 18, NONE))
    config += node(0x0104, struct.pack("<IHBBI", 4, 8, 0, 3, 4)) + end_element(2)
    config += element(5) + element(6, attribute(NONE, 7, 1, WEB_TRUST_CA_ID))
    config += end_element(6) + end_element(5) + end_element(1) + end_element(0)
    return struct.pack("<HHI", 3, 8, 8 + len(config)) + config


def add_attribute(part, resource_map, attr, resource_id):
    first, size, count = struct.unpack_from("<3H", part, 24)
    if size != 20 or len(part) != 16 + first + count * size:
        raise ValueError("unsupported Android application element")
    offset = len(part)
    for index in range(count):
        current = 16 + first + index * size
        name, = struct.unpack_from("<I", part, current + 4)
        if name < len(resource_map) and resource_map[name] > resource_id:
            offset = current
            break
    updated = bytearray(part[:offset] + attr + part[offset:])
    struct.pack_into("<I", updated, 4, len(updated))
    struct.pack_into("<H", updated, 28, count + 1)
    return updated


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
    trust_attribute = "networkSecurityConfig"
    if trust_attribute in strings:
        raise ValueError("review existing Android network security configuration")
    additions = [trust_attribute, SETUP_ACTIVITY, LAUNCHER_LABEL, hidden_category, *TELEMETRY_SETTINGS]
    parts[0] = 1, add_string_pool(pool, additions)
    strings.update((value, count + index) for index, value in enumerate(additions))

    ns = strings[ANDROID_NS]
    trust_index = strings[trust_attribute]
    name = strings["name"]
    activity = strings["activity"]
    category = strings["category"]
    intent = strings["intent-filter"]
    action = strings["action"]
    launcher = strings["android.intent.category.LAUNCHER"]
    launch_main = strings["android.intent.action.MAIN"]
    hidden = strings[hidden_category]
    setup = (
        element(activity, attribute(ns, strings["label"], 3, strings[LAUNCHER_LABEL]),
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
    resource_map = None
    for kind, part in parts:
        if kind == 0x0180:
            resource_map = [v for (v,) in struct.iter_unpack("<I", part[8:])]
            resource_map += [0] * (trust_index - len(resource_map)) + [NETWORK_CONFIG_ATTRIBUTE]
            part = struct.pack("<HHI", kind, 8, 8 + 4 * len(resource_map))
            part += struct.pack(f"<{len(resource_map)}I", *resource_map)
        if kind == 0x0102:
            tag, = struct.unpack_from("<I", part, 20)
            if tag == strings["application"]:
                if resource_map is None:
                    raise ValueError("Android manifest resource map is missing")
                trust = attribute(ns, trust_index, 1, WEB_TRUST_XML_ID)
                part = add_attribute(part, resource_map, trust, NETWORK_CONFIG_ATTRIBUTE)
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


def compile_launcher(scratch, build_tools, android_jar, webkit_aar):
    classes = scratch / "classes"
    classes.mkdir()
    webkit_classes = scratch / "webkit.jar"
    with ZipFile(webkit_aar) as archive:
        webkit_classes.write_bytes(archive.read("classes.jar"))
    stubs = scratch / "stubs"
    stubs.mkdir()
    run("javac", "--release", "8", "-encoding", "UTF-8", "-classpath", android_jar,
        "-d", stubs, *sorted((SOURCE / "stubs").glob("*.java")))
    classpath = os.pathsep.join(map(str, (android_jar, webkit_classes, stubs)))
    run("javac", "--release", "8", "-encoding", "UTF-8", "-classpath", classpath,
        "-d", classes, *sorted(SOURCE.glob("*.java")))
    run("java", "-cp", build_tools / "lib" / "d8.jar", "com.android.tools.r8.D8", "--lib", android_jar,
        "--min-api", "31", "--output", scratch, webkit_classes, *classes.rglob("*.class"))
    return (scratch / "classes.dex").read_bytes()


def prizm_certificate_pin(pem):
    match = re.search(rb"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----", pem, re.DOTALL)
    if match is None or b"PRIVATE KEY-----" in pem:
        raise ValueError("Prizm requires a public PEM leaf certificate")
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(match[0].decode("ascii"))).digest()


def replace_dtls_anchor(metadata, public_ca):
    """Replace both known Unity DTLS CA slots without shifting metadata offsets."""
    from cryptography import x509

    if b"PRIVATE KEY-----" in public_ca:
        raise ValueError("DTLS trust requires a public CA certificate")
    ca = x509.load_pem_x509_certificate(public_ca)
    if not ca.extensions.get_extension_for_class(x509.BasicConstraints).value.ca:
        raise ValueError("DTLS trust requires a CA certificate, not a server leaf")
    public_ca = public_ca.replace(b"\r\n", b"\n").strip().replace(b"\n", b"\r\n")
    if len(public_ca) != DTLS_TRUST_SLOT_SIZE:
        raise ValueError("DTLS CA must fit the 1284-byte Unity metadata slot exactly")
    middle = DTLS_TRUST_OFFSET + DTLS_TRUST_SLOT_SIZE
    end = middle + DTLS_TRUST_SLOT_SIZE
    # The shipped client holds two different COLOPL roots (valid one day
    # apart); both slots must be whole PEM certificates of the slot size.
    for slot in (metadata[DTLS_TRUST_OFFSET:middle], metadata[middle:end]):
        if len(slot) != DTLS_TRUST_SLOT_SIZE or not slot.startswith(b"-----BEGIN CERTIFICATE-----"):
            raise ValueError("Unsupported Unity DTLS trust-anchor layout")
        try:
            x509.load_pem_x509_certificate(slot)
        except ValueError as error:
            raise ValueError("Unsupported Unity DTLS trust-anchor layout") from error
    return metadata[:DTLS_TRUST_OFFSET] + public_ca * 2 + metadata[end:]


def zh_font_replacements(split, donor):
    """Entries of the Unity data split that add Traditional Chinese glyphs."""
    with ZipFile(split) as archive:
        return patch_zh_font.font_replacements(archive, donor)


def repack(apk, unsigned, dex, scratch, web_ca, asset_index, prizm_pin=None, dtls_ca=None,
           npc_button=False, replacements=None):
    is_base = apk.name == "base.apk"
    replacements = replacements or {}
    with ZipFile(apk) as source, ZipFile(unsigned, "w") as target:
        for entry in source.infolist():
            if entry.filename in {"META-INF/MANIFEST.MF"} or (
                entry.filename.startswith("META-INF/") and entry.filename.endswith((".RSA", ".DSA", ".EC", ".SF"))
            ):
                continue
            if entry.filename == "AndroidManifest.xml":
                target.writestr(entry, manifest(source.read(entry), is_base))
            elif entry.filename == "resources.arsc":
                target.writestr(entry, rename_resources(source.read(entry), web_trust=is_base))
            elif entry.filename in NATIVE_PATCHES:
                original = scratch / Path(entry.filename).name
                original.write_bytes(source.read(entry))
                il2cpp = original.name == "libil2cpp.so"
                pin = prizm_pin if il2cpp else None
                patch_native(original, scratch, NATIVE_PATCHES[entry.filename], pin, npc_button and il2cpp)
                if il2cpp:
                    redirect_sns_links(original)
                    skip_account_link_tracking(original)
                    skip_billing_failure_dialogs(original)
                target.writestr(entry, original.read_bytes())
            elif entry.filename in replacements:
                target.writestr(entry, replacements[entry.filename])
            elif entry.filename == DTLS_METADATA:
                metadata = redirect_billing_helper(source.read(entry))
                if dtls_ca is not None:
                    metadata = replace_dtls_anchor(metadata, dtls_ca)
                target.writestr(entry, metadata)
            else:
                target.writestr(entry, source.read(entry))
        if is_base:
            names = set(source.namelist())
            index = 2
            while f"classes{index}.dex" in names:
                index += 1
            target.writestr(f"classes{index}.dex", dex)
            target.writestr(WEB_TRUST_XML, web_trust_config())
            target.writestr(WEB_TRUST_CA, web_ca)
            target.writestr(SPLIT_INDEX, asset_index)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input_apks", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--build-tools", type=Path, required=True)
    parser.add_argument("--android-jar", type=Path, required=True)
    parser.add_argument("--webkit-aar", type=Path, required=True)
    parser.add_argument("--web-ca", type=Path, required=True, help="public PEM certificate for Guest WebView")
    parser.add_argument("--dtls-ca", type=Path, help="public CA fitting the existing Unity DTLS metadata slots")
    parser.add_argument("--npc-room-button", action="store_true",
                        help="show the NPC and battle settings controls on the private-room screen")
    parser.add_argument("--prizm-cert", type=Path, help="public PEM leaf certificate for the local Prizm service")
    parser.add_argument("--keystore", type=Path, required=True)
    parser.add_argument("--zh-font-donor", type=Path, default=patch_zh_font.DONOR,
                        help="Traditional Chinese font whose CJK glyphs are added to the game font")
    parser.add_argument("--no-zh-font", action="store_true",
                        help="keep the original Japanese game font (Chinese text may show boxes)")
    parser.add_argument("--assets", type=Path, default=SOURCE.parents[1] / "data" / "assets")
    args = parser.parse_args()
    apks = sorted(args.input_apks.glob("*.apk"))
    required = {"base.apk", "split_config.arm64_v8a.apk", UNITY_DATA_SPLIT}
    if not required.issubset(apk.name for apk in apks):
        parser.error("input must include base, arm64, and Unity data APKs")
    if args.output.exists():
        parser.error("output already exists")
    web_ca = args.web_ca.read_bytes()
    if b"-----BEGIN CERTIFICATE-----" not in web_ca or b"PRIVATE KEY-----" in web_ca:
        parser.error("--web-ca must contain a public PEM certificate")
    prizm_pin = prizm_certificate_pin(args.prizm_cert.read_bytes()) if args.prizm_cert else None
    dtls_ca = args.dtls_ca.read_bytes() if args.dtls_ca else None
    if not args.no_zh_font and not args.zh_font_donor.is_file():
        parser.error("--zh-font-donor not found; pass --no-zh-font to keep the original font")
    font = {} if args.no_zh_font else zh_font_replacements(args.input_apks / UNITY_DATA_SPLIT,
                                                            args.zh_font_donor)
    with tempfile.TemporaryDirectory(dir=args.output.parent) as temp:
        scratch = Path(temp)
        staged = scratch / "apks"
        staged.mkdir()
        dex = compile_launcher(scratch, args.build_tools, args.android_jar, args.webkit_aar)
        aligned = scratch / "aligned.apk"
        signer = args.build_tools / "lib" / "apksigner.jar"

        def sign_apk(unsigned, signed):
            run(args.build_tools / "zipalign.exe", "-P", "16", "-f", "4", unsigned, aligned)
            run("java", "-jar", signer, "sign", "--ks", args.keystore, "--ks-pass", "env:GUEST_RE_KS_PASS",
                "--ks-key-alias", "guest-re", "--v4-signing-enabled", "false", "--out", signed, aligned)
            run("java", "-jar", signer, "verify", signed)

        with ZipFile(args.input_apks / UNITY_DATA_SPLIT) as source:
            split_manifest = manifest(source.read("AndroidManifest.xml"), False)
        asset_index = build_asset_splits(args.assets, split_manifest, scratch, staged, sign_apk)
        for apk in apks:
            print(f"Building {apk.name}", flush=True)
            unsigned = scratch / "unsigned.apk"
            repack(apk, unsigned, dex, scratch, web_ca, asset_index, prizm_pin, dtls_ca,
                   args.npc_room_button, font if apk.name == UNITY_DATA_SPLIT else None)
            sign_apk(unsigned, staged / apk.name)
        staged.rename(args.output)
    print(f"Built Guest RE split APKs in {args.output}")


if __name__ == "__main__":
    main()
