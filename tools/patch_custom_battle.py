"""Build the custom-room-only local-authority experiment for this APK build.

Input must be a backup of the INSTALLED library, preserving earlier patches.
Never writes to the device. Checked call sites select a separate API and
reuse the existing timed solo initialization, while retaining Battle play mode.
The original practice-ground endpoint and initializer remain unchanged.

Dump addresses in this repository are file offsets, not ELF virtual addresses.
All emitted PC-relative instructions use the ELF load-segment translation.
"""
import argparse
import hashlib
import json
import re
import struct
from pathlib import Path

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM


class Arm64:
    def __init__(self, va):
        self.va = va
        self.code = bytearray()
        self.labels = {}
        self.fixups = []

    @property
    def pc(self):
        return self.va + len(self.code)

    def emit(self, word):
        self.code += struct.pack('<I', word)

    def label(self, name):
        self.labels[name] = self.pc

    def branch(self, target, link=False):
        if isinstance(target, str):
            self.fixups.append((len(self.code), target, 'bl' if link else 'b', 0))
            self.emit(0)
        else:
            delta = target - self.pc
            assert delta % 4 == 0
            if not -(1 << 27) <= delta < (1 << 27):
                self.addr(16, target)
                self.emit(0xd63f0200 if link else 0xd61f0200)  # blr/br x16
                return
            self.emit((0x94000000 if link else 0x14000000) | ((delta // 4) & 0x3ffffff))

    def cb(self, reg, target, nonzero=False, wide=False):
        kind = ('cbnz' if nonzero else 'cbz') + ('_x' if wide else '')
        self.fixups.append((len(self.code), target, kind, reg))
        self.emit(0)

    def ldr(self, dst, base, offset=0, size=8):
        assert offset % size == 0
        self.emit({8: 0xf9400000, 4: 0xb9400000, 1: 0x39400000}[size]
                  | ((offset // size) << 10) | (base << 5) | dst)

    def str(self, src, base, offset=0, size=8):
        assert offset % size == 0
        self.emit({8: 0xf9000000, 4: 0xb9000000, 1: 0x39000000}[size]
                  | ((offset // size) << 10) | (base << 5) | src)

    def mov(self, dst, src):
        self.emit(0xaa0003e0 | (src << 16) | dst)

    def imm(self, dst, value):
        assert 0 <= value <= 65535
        self.emit(0x52800000 | (value << 5) | dst)

    def addr(self, dst, target):
        pages = ((target & ~4095) - (self.pc & ~4095)) // 4096
        assert -(1 << 20) <= pages < (1 << 20)
        self.emit(0x90000000 | ((pages & 3) << 29)
                  | (((pages >> 2) & 0x7ffff) << 5) | dst)
        self.emit(0x91000000 | ((target & 4095) << 10) | (dst << 5) | dst)

    def save(self, regs):
        amount = ((len(regs) * 8 + 15) // 16) * 16
        self.emit(0xd10003ff | (amount << 10))
        for i, reg in enumerate(regs):
            self.str(reg, 31, i * 8)
        return amount

    def restore(self, regs, amount):
        for i, reg in enumerate(regs):
            self.ldr(reg, 31, i * 8)
        self.emit(0x910003ff | (amount << 10))

    def ret(self):
        self.emit(0xd65f03c0)

    # --- integer / load-store helpers for the exception dump stub ----------
    def add_imm(self, dst, src, imm):
        assert 0 <= imm < 4096
        self.emit(0x91000000 | (imm << 10) | (src << 5) | dst)

    def add_w_imm(self, dst, src, imm):
        assert 0 <= imm < 4096
        self.emit(0x11000000 | (imm << 10) | (src << 5) | dst)

    def sub_imm(self, dst, src, imm):
        assert 0 <= imm < 4096
        self.emit(0xd1000000 | (imm << 10) | (src << 5) | dst)

    def cmp_w_imm(self, reg, imm):
        assert 0 <= imm < 4096
        self.emit(0x7100001f | (imm << 10) | (reg << 5))

    def cmp_w_reg(self, n, m):
        self.emit(0x6b00001f | (m << 16) | (n << 5))

    def cmp_x_reg(self, n, m):
        self.emit(0xeb00001f | (m << 16) | (n << 5))

    def ldrb(self, dst, base, off=0):
        self.emit(0x39400000 | (off << 10) | (base << 5) | dst)

    def ldrh(self, dst, base, off=0):
        assert off % 2 == 0
        self.emit(0x79400000 | ((off // 2) << 10) | (base << 5) | dst)

    def strb(self, src, base, off=0):
        self.emit(0x39000000 | (off << 10) | (base << 5) | src)

    def lsr_w(self, dst, src, shift):
        assert 0 < shift < 32
        self.emit(0x53000000 | (31 << 10) | (shift << 16) | (src << 5) | dst)

    def lsr_x(self, dst, src, shift):
        assert 0 < shift < 64
        self.emit(0xd340fc00 | (shift << 16) | (src << 5) | dst)

    def and_w_63(self, dst, src):
        self.emit(0x12001400 | (src << 5) | dst)

    def bcond(self, cond, target):
        self.fixups.append((len(self.code), target, 'b.' + cond, 0))
        self.emit(0)

    def adr(self, dst, target):
        self.fixups.append((len(self.code), target, 'adr', dst))
        self.emit(0)

    def bytes(self, blob):
        self.code += blob

    def finish(self):
        for off, target, kind, reg in self.fixups:
            delta = self.labels[target] - (self.va + off)
            if kind == 'adr':
                assert -(1 << 20) <= delta < (1 << 20)
                word = 0x10000000 | ((delta & 0x1fffff) << 5) | reg
            elif kind in ('b', 'bl'):
                assert delta % 4 == 0
                word = (0x94000000 if kind == 'bl' else 0x14000000) | ((delta // 4) & 0x3ffffff)
            elif kind.startswith('b.'):
                assert delta % 4 == 0
                assert -(1 << 20) <= delta < (1 << 20)
                cond = {'eq': 0, 'ne': 1, 'hs': 2, 'lo': 3, 'mi': 4, 'pl': 5,
                        'vs': 6, 'vc': 7, 'hi': 8, 'ls': 9, 'ge': 10, 'lt': 11,
                        'gt': 12, 'le': 13}[kind[2:]]
                word = 0x54000000 | (((delta // 4) & 0x7ffff) << 5) | cond
            else:
                assert delta % 4 == 0
                assert -(1 << 20) <= delta < (1 << 20)
                opcode = 0x35000000 if kind.startswith('cbnz') else 0x34000000
                if kind.endswith('_x'):
                    opcode |= 0x80000000
                word = opcode | (((delta // 4) & 0x7ffff) << 5) | reg
            struct.pack_into('<I', self.code, off, word)
        return bytes(self.code)


def align(n, a=0x4000):
    return (n + a - 1) & -a


def build(source, destination, diagnostics=False, exc_log=False, exc_entry=False,
          ready_flow=False, waiting_trace=False, hud_open=False):
    original = source.read_bytes()
    data = bytearray(original)
    assert data[:6] == b'\x7fELF\x02\x01', 'requires little-endian ELF64'
    assert struct.unpack_from('<H', data, 18)[0] == 183, 'requires AArch64'
    phoff = struct.unpack_from('<Q', data, 32)[0]
    phsize, phcount = struct.unpack_from('<HH', data, 54)
    headers = [(phoff + i * phsize, struct.unpack_from('<IIQQQQQQ', data, phoff + i * phsize))
               for i in range(phcount)]
    loads = [h for _, h in headers if h[0] == 1]

    def va(offset):
        for h in loads:
            if h[2] <= offset < h[2] + h[5]:
                return h[3] + offset - h[2]
        raise ValueError(f'offset not mapped: {offset:x}')

    # Extend the existing RX mapping into its virtual gap. Adding a separate
    # LOAD was rejected by this target's native bridge. Insert a full 16K of
    # file space so every subsequent segment retains its alignment/congruence;
    # all original runtime virtual addresses remain unchanged.
    executable = next(h for h in loads if h[1] == 5)
    newoff = executable[2] + executable[5]
    newva = executable[3] + executable[6]
    nextva = min(h[3] & ~4095 for h in loads if h[3] > newva)
    last_load = max(loads, key=lambda h: h[3] + h[6])
    debug_va = align(last_load[3] + last_load[6], 16)
    custom_marker_va = debug_va + 80
    # Native waiting-area completion latch: set by the client's own
    # MatchingSequence warmup listener (the 5/12 screen -> MATCHING_COMPLETE
    # transition), cleared when a new custom matching sequence is set up.
    custom_complete_va = custom_marker_va + 1
    ready_trace_va = debug_va + 0x100
    waiting_trace_va = debug_va + 0x200
    # Custom warm-up HUD: the in-game UI controller is initialized at scene
    # setup but only shown when the battle phase starts. Remember the
    # controller instance/class at initialization and open its native HUD
    # when the client dive (waiting-area landing) ends.
    hud_ctrl_va = debug_va + 0x180
    hud_klass_va = debug_va + 0x188
    hud_state_va = debug_va + 0x190
    code = bytearray()
    blocks = []
    entry_hooks = []

    def append(name, make):
        while len(code) % 16:
            code.extend(struct.pack('<I', 0xd503201f))
        emitter = Arm64(newva + len(code))
        make(emitter)
        blob = emitter.finish()
        blocks.append({'name': name, 'va': emitter.va, 'size': len(blob)})
        code.extend(blob)
        return emitter.va

    def check_custom(a, param, other):
        a.ldr(9, param, 0x2d, 1)  # InGamePlayMode.Battle = 0
        a.cb(9, other, nonzero=True)
        a.ldr(9, param, 0x2b, 1)  # copied from MatchingParameter.IsCustomMatch
        a.cb(9, other)

    def timeout(a):
        # Per-scene scalar identity for server helpers without a scene Param.
        # Reset for every scene, including normal training/non-custom Battle.
        a.addr(16, custom_marker_va)
        a.str(31, 16, 0, 1)
        if ready_flow:
            a.strb(31, 16, 1)  # a new scene is not matching-complete
        check_custom(a, 0, 'original')
        a.imm(1, 1)
        a.str(1, 16, 0, 1)
        a.str(1, 0, 0x19, 1)  # scene uses client + server worlds
        a.label('original')
        a.branch(va(0x8784d2c))
    timeout_va = append('custom_timeout', timeout)

    def dispatch(a):
        a.ldr(8, 0, 0x2d, 1)
        check_custom(a, 0, 'original')
        a.imm(8, 2)  # select existing response-fetch/parser branch only
        a.label('original')
        a.ret()
    dispatch_va = append('custom_response_branch', dispatch)

    # Literal location is fixed separately to avoid encoding a managed String
    # without its runtime class pointer. il2cpp_string_new creates a real one.
    path_va = newva + 0x1000

    def api(a):
        regs = [30, 20]
        amount = a.save(regs)
        a.mov(20, 0)
        a.branch(va(0xe882df8), link=True)  # original TrainingStartApi constructor
        a.ldr(0, 19, 0x28)  # async request state's scene
        a.branch(va(0x8784304), link=True)  # InGameMainScene.get_Param
        check_custom(a, 0, 'original')
        a.addr(0, path_va)
        a.branch(va(0x7e63004), link=True)  # exported il2cpp_string_new
        a.str(0, 20, 0x18)  # Api.Path; request and response schema unchanged
        a.label('original')
        a.restore(regs, amount)
        a.ret()
    api_va = append('custom_api_path', api)

    def initialize(a):
        regs = [30, 20, 21, 22]
        amount = a.save(regs)
        a.mov(20, 0)  # scene
        a.mov(21, 1)  # MatchFixedDataList
        a.mov(22, 2)  # GameServerPlayer[]
        a.branch(va(0x8784304), link=True)
        check_custom(a, 0, 'training')
        # OnCreate's borrowed fetch branch leaves its ruleType at None. Use
        # the custom room's actual rule when starting InGameProcess.
        a.ldr(8, 0, 0x10)
        a.ldr(9, 8, 0x18, 1)
        a.str(9, 19, 0x28, 1)
        # The class metadata slot must be materialized because the original
        # Training initializer (which used to do so) is intentionally skipped.
        a.addr(8, 0x10f5cc78)  # true ELF VA of the SequenceKeySet[] slot
        a.ldr(0, 8)
        a.branch(va(0x7e501bc), link=True)
        a.addr(8, 0x10f5cc78)
        a.ldr(8, 8)
        a.ldr(0, 8)
        a.imm(1, 0)
        a.branch(va(0x7e5025c), link=True)  # empty SequenceKeySet[]
        a.mov(3, 0)
        a.imm(4, 1)  # timed competitive battle
        a.mov(5, 31)
        a.mov(0, 20)
        a.mov(1, 21)
        a.mov(2, 22)
        a.restore(regs, amount)
        a.branch(va(0x8784bd4))
        a.label('training')
        a.mov(0, 20)
        a.mov(1, 21)
        a.mov(2, 22)
        a.restore(regs, amount)
        a.branch(va(0x87849d0))
    init_va = append('custom_timed_authority', initialize)

    # These two callers consult InGamePlayModeUtil.IsSoloMode, independently
    # of the scene's clientServer flag. Battle must remain enum 0 for rules,
    # but custom local authority needs the local setup/connection lifecycle.
    # Keep the global utility and its result/AFK callers unchanged.
    def solo_gate(a, scene_offset):
        regs = [30, 20]
        amount = a.save(regs)
        a.mov(20, 0)
        a.ldr(0, 19, scene_offset)
        a.branch(va(0x8784304), link=True)
        check_custom(a, 0, 'original')
        a.imm(0, 1)
        a.restore(regs, amount)
        a.ret()
        a.label('original')
        a.mov(0, 20)
        a.restore(regs, amount)
        a.branch(va(0xe1160b8))

    start_gate_va = append('custom_solo_lifecycle', lambda a: solo_gate(a, 0x28))
    connect_gate_va = append('custom_solo_connection', lambda a: solo_gate(a, 0x18))

    def matching_gate(a):
        if diagnostics or waiting_trace:
            a.ldr(16, 19, 0x18)  # MatchingSequence instance
            a.addr(17, debug_va + 32)
            a.str(16, 17)
        a.ldr(8, 19, 0x20)  # MatchingSequenceParam
        a.ldr(9, 8, 0x22, 1)
        a.cb(9, 'original', nonzero=True)
        a.ldr(8, 8, 0x18)  # MatchRuleSummary
        # Summary may be null for noncompetitive solo callers.
        a.cb(8, 'original', wide=True)
        a.ldr(9, 8, 0x14, 4)
        a.emit(0x51000d29)  # sub w9,w9,#3 (MatchModeType.Custom)
        a.cb(9, 'original', nonzero=True)
        # Keep the local server connection but let the native matching
        # presentation run its non-solo team/VS/READY lifecycle. A new
        # matching sequence starts before its warmup, so clear the latch.
        # The gate must not wait for that latch before enabling solo mode:
        # the native warmup completion is itself produced by the local server
        # lifecycle that solo mode unlocks, so gating on it deadlocks.
        if ready_flow:
            a.addr(16, custom_complete_va)
            a.strb(31, 16, 0)
        # Keep the native matching presentation (waiting area, join count,
        # NoEntryWall, Team Formed/VS/READY) for custom rooms. The battle
        # setup still takes the local solo lifecycle at the two combat/spawn
        # call sites, and the readiness registry holds Burst preparation
        # until the full roster exists. Reporting solo here would skip the
        # whole warmup presentation.
        a.imm(0, 0 if ready_flow else 1)
        a.ret()
        a.label('original')
        a.branch(va(0xe1160b8))
    matching_gate_va = append('custom_local_matching_sequence', matching_gate)

    def local_matching_mode(a, provider_reg):
        amount = a.save([30])
        a.emit(0xd63f0100)  # original interface BLR x8 (PlayMode getter)
        a.cb(0, 'done', nonzero=True)
        a.addr(8, custom_marker_va)
        a.ldr(9, 8, 0, 1)
        a.cb(9, 'done')
        # Local SoloMode has no remote matching-complete event/tag, so it is
        # enabled as soon as the custom marker is set. The readiness registry
        # already holds the Burst preparation until every spawn is registered,
        # which is the safety gate; waiting for the native completion here
        # deadlocks because that completion needs this same solo lifecycle.
        # The provider is in a callee-saved register at both checked sites.
        # Change only these branches, preserving Data.PlayMode=Battle and
        # each site's real initialized/spawned-player-count check.
        a.mov(0, provider_reg)
        a.mov(1, 31)
        a.branch(va(0xe10f590), link=True)  # provider.get_SoloMode
        a.label('done')
        a.restore([30], amount)
        a.ret()
    combat_matching_va = append('custom_local_combat_matching',
                                lambda a: local_matching_mode(a, 21))
    spawn_matching_va = append('custom_local_spawn_matching',
                               lambda a: local_matching_mode(a, 20))

    def finish_api_gate(a):
        # Player builds stub the editor check as return-false, so battle
        # settlement never constructs InternalDgsBattleFinishApi. Custom rooms
        # need that POST; training and every other caller keep the branch.
        a.addr(8, custom_marker_va)
        a.ldr(9, 8, 0, 1)
        a.cb(9, 'api', nonzero=True)
        a.cb(0, 'api')  # original predicate is 0 or 1
        a.branch(va(0xea9bae0))
        a.label('api')
        a.ret()
    finish_api_va = append('custom_battle_finish_api', finish_api_gate)

    def finish_skip_await(a):
        # The result RPC is sent only after the internal POST resumes. Custom
        # rooms already have the client waiting on the tally screen, and that
        # resume is not required for an empty response. x19/x20/x24 are still
        # the state machine, the system, and the helper class.
        a.addr(8, custom_marker_va)
        a.ldr(9, 8, 0, 1)
        a.cb(9, 'rpc', nonzero=True)
        a.str(31, 19, 0, 4)  # original str wzr, [x19]
        a.branch(va(0xea9c02c))
        a.label('rpc')
        a.branch(va(0xea9bae0))
    finish_await_va = append('custom_battle_finish_rpc', finish_skip_await)

    def notify_client_result(a):
        # GameResultEventSystem boxes one cause byte and Dispatches it.
        # OnReceiveResult completes the tally screen's UniTask from that.
        # The metadata cells must be initialized first: an unresolved token
        # has its low bit set, and Dispatch faults at [token+0x38].
        a.emit(0xd10003ff | (0x40 << 10))  # sub sp, sp, #0x40
        for reg, offset in ((30, 0), (20, 8), (21, 0x10)):
            a.str(reg, 31, offset)
        a.addr(8, 0x10f78df0)  # GameResultEventRpc class cell
        a.ldr(0, 8)
        a.cb(0, 'done', wide=True)
        a.branch(va(0x7e501bc), link=True)
        a.cb(0, 'done', wide=True)
        a.mov(20, 0)
        a.imm(9, 4)  # BattleFinishCause.TimeUp
        a.str(9, 31, 0x30, 1)
        a.mov(0, 20)
        a.emit(0x9100c3e1)  # add x1, sp, #0x30
        a.branch(va(0x7e502f4), link=True)  # il2cpp_value_box
        a.cb(0, 'done', wide=True)
        a.mov(21, 0)
        a.addr(8, 0x10f85db0)  # Dispatch<ResultReceiveEvent> method cell
        a.ldr(0, 8)
        a.cb(0, 'done', wide=True)
        a.branch(va(0x7e501bc), link=True)
        a.cb(0, 'done', wide=True)
        a.mov(3, 0)
        a.mov(1, 21)
        a.imm(2, 1)
        a.mov(0, 31)
        a.branch(va(0x96e4698), link=True)
        a.label('done')
        for reg, offset in ((30, 0), (20, 8), (21, 0x10)):
            a.ldr(reg, 31, offset)
        a.emit(0x910003ff | (0x40 << 10))
        a.ret()
    notify_va = append('custom_notify_client_result', notify_client_result)

    def local_result_rpc(a):
        # Do not borrow the client World as the server World. SendRpc throws
        # when that static is null, and a swapped World made the throw land
        # in this frame. Call the original, then notify the client directly.
        a.emit(0xd10003ff | (0x20 << 10))
        a.str(30, 31, 0)
        a.str(19, 31, 8)
        a.mov(19, 0)
        a.addr(8, custom_marker_va)
        a.ldr(9, 8, 0, 1)
        a.str(9, 31, 0x10, 4)
        a.mov(0, 19)
        a.branch(va(0x9aebd38), link=True)
        a.ldr(9, 31, 0x10, 4)
        a.cb(9, 'done')
        a.branch(notify_va, link=True)
        a.label('done')
        a.ldr(30, 31, 0)
        a.ldr(19, 31, 8)
        a.emit(0x910003ff | (0x20 << 10))
        a.ret()
    local_rpc_va = append('custom_battle_local_result_rpc', local_result_rpc)

    def result_timeout_retry(a):
        # InGameStateResult.Update returns forever once m_timeout is set.
        # That flag is stored before the null World throw, so a caught throw
        # never retries. Keep notifying on later frames for a custom battle.
        a.cb(8, 'hot', nonzero=True)
        a.ret()
        a.label('hot')
        a.addr(8, custom_marker_va)
        a.ldr(9, 8, 0, 1)
        a.cb(9, 'leave')
        a.branch(notify_va, link=True)
        a.label('leave')
        a.branch(va(0xeb1c068))

    def result_null_world(a):
        # The timeout path throws when NetCodeHelper's server World is null.
        # This local battle never stores one. Notify the waiting client and
        # return normally instead of throwing.
        a.cb(0, 'missing', wide=True)
        a.ret()
        a.label('missing')
        a.addr(8, custom_marker_va)
        a.ldr(9, 8, 0, 1)
        a.cb(9, 'throw')
        a.branch(notify_va, link=True)
        a.branch(va(0xeb1c068))
        a.label('throw')
        a.branch(va(0xeb1c07c))
    timeout_retry_va = append('custom_result_timeout_retry', result_timeout_retry)
    null_world_va = append('custom_result_null_world', result_null_world)

    def skip_dgs_wait(a):
        # Warmup waits on GameResultEventRpc when the play mode is 0 or 3.
        # A custom battle is mode 0 and has no server world, so that wait is
        # the tally that stays up after the timeout dialog. Mode values other
        # than 0 and 3 already continue at the local finish path.
        a.addr(8, custom_marker_va)
        a.ldr(9, 8, 0, 1)
        a.cb(9, 'local', nonzero=True)
        a.branch(va(0x8934c6c), link=True)
        a.ret()
        a.label('local')
        # 0x8937bdc stores a null ClientBattleResult and ends the task. The
        # tally then stays up and the battle models are already gone. Enter
        # the local finish path instead; the rule check below sends a custom
        # battle to the client battle-finish request.
        a.branch(va(0x8937c74))
    skip_wait_va = append('custom_skip_dgs_wait', skip_dgs_wait)

    def force_finish_api(a):
        # cbz w8, #0x89386ac. A custom rule is not 0, so the original check
        # skips the request and then has no ClientBattleResult to publish.
        # w8 is the rule byte and must survive the marker test.
        a.addr(9, custom_marker_va)
        a.ldr(10, 9, 0, 1)
        a.cb(10, 'api', nonzero=True)
        a.cb(8, 'api')
        a.ret()
        a.label('api')
        a.branch(va(0x89386ac))
    force_finish_va = append('custom_force_finish_api', force_finish_api)

    def skip_disconnect_alert(a):
        # Rule 5 already finishes this handler without the confirmation.
        # Every other rule shows it after the DGS connection drops.
        a.addr(8, custom_marker_va)
        a.ldr(9, 8, 0, 1)
        a.cb(9, 'local', nonzero=True)
        a.branch(va(0x8d20c2c), link=True)
        a.ret()
        a.label('local')
        a.branch(va(0x8d2e2cc))
    skip_disconnect_va = append('custom_skip_disconnect_alert', skip_disconnect_alert)

    def skip_team_alert(a):
        # TeamResultEvent shows the same confirmation once the result state
        # has passed the team screen. The following instruction is the
        # original ldrb; returning resumes it. The local branch is the
        # existing path that awaits the team UI without the dialog.
        a.addr(8, custom_marker_va)
        a.ldr(9, 8, 0, 1)
        a.cb(9, 'local', nonzero=True)
        a.ldr(8, 19, 0x28, 1)
        a.ret()
        a.label('local')
        a.branch(va(0x8d35f30))
    skip_team_va = append('custom_skip_team_result_alert', skip_team_alert)

    def result_sync_local(a):
        # MatchResult's sync check returns true for a normal online rule, and
        # every result step then waits for teammates. This room has none.
        # Returning false is the existing path that continues without them.
        a.addr(8, custom_marker_va)
        a.ldr(9, 8, 0, 1)
        a.cb(9, 'local', nonzero=True)
        a.branch(va(0x8d20ff8))
        a.label('local')
        a.imm(0, 0)
        a.ret()
    result_sync_va = append('custom_result_sync_local', result_sync_local)

    def icon_load_soft(a):
        # Future.GetResult throws when the profile-icon download failed.
        # The call has to be a tail branch. bl+ret from this stub has no
        # unwind info, so a faulted future aborts the process at boot.
        # A custom room completes that load with no texture. Future<string>
        # m_Flags is +0x40; bit 0 is success. x0/x1 stay the awaiter and method.
        a.addr(10, custom_marker_va)
        a.ldr(9, 10, 0, 1)
        a.cb(9, 'check', nonzero=True)
        a.branch(va(0xb797938))
        a.label('check')
        a.ldr(8, 0)
        a.cb(8, 'failed', wide=True)
        a.ldr(9, 8, 0x40, 1)
        a.emit(0x12000129)  # and w9, w9, #1
        a.cb(9, 'ok', nonzero=True)
        a.label('failed')
        a.mov(20, 31)
        a.mov(21, 31)
        a.imm(24, 9)
        a.branch(va(0xe55ae18))
        a.label('ok')
        a.branch(va(0xb797938))
    icon_soft_va = append('custom_icon_load_soft', icon_load_soft)

    def icon_null_result(a):
        # SetResult(null) at the normal _LoadImpl completion. x19 still holds
        # the state machine; x20 is the texture.
        a.mov(20, 31)
        a.mov(21, 31)
        a.imm(24, 9)
        a.branch(va(0xe55ae18))
    icon_null_va = append('custom_icon_null_result', icon_null_result)

    def icon_fault_null(a):
        # __cxa_begin_catch already ran. Home clears the custom marker before
        # its own icon load, so this rethrow cannot be limited to custom rooms.
        # End the catch, then complete with a null texture instead of throwing
        # into AppGameScene.
        a.branch(va(0x104a7040), link=True)  # __cxa_end_catch
        a.branch(icon_null_va)
    icon_fault_va = append('custom_icon_fault_null', icon_fault_null)

    def load_null_holder(a):
        # Load throws NullReferenceException when _LoadImpl returns no texture.
        # That throw is what still opens the restart dialog after the marker
        # has been cleared. A missing texture finishes with a null holder.
        # A real texture returns to TextureHolderRoot.Duplicate.
        a.cb(0, 'use', nonzero=True, wide=True)
        a.branch(va(0xe55a7fc))
        a.label('use')
        a.ret()
    load_null_va = append('custom_load_null_holder', load_null_holder)

    ready_install_va = ready_reset_va = None
    if ready_flow:
        def ready_update(a):
            regs = [30, 0, 1, 2, 19, 20, 21, 22]
            amount = a.save(regs)
            a.addr(22, ready_trace_va)
            a.addr(16, custom_marker_va)
            a.ldrb(16, 16)
            a.cb(16, 'original')
            a.ldr(16, 22, 12, 4)
            a.add_w_imm(16, 16, 1)
            a.str(16, 22, 12, 4)
            a.str(0, 22, 40)
            a.str(1, 22, 48)
            a.ldrb(16, 0)
            a.str(16, 22, 36, 1)
            a.cb(16, 'original', nonzero=True)
            a.ldr(19, 1, 0xb0)  # this system's WorldUnmanagedImpl
            a.cb(19, 'blocked', wide=True)
            a.addr(16, 0x10fb40b8)
            a.ldr(16, 16)
            a.cb(16, 'blocked', wide=True)
            a.ldr(16, 16)
            a.cb(16, 'blocked', wide=True)
            a.ldr(16, 16, 0xb8)
            a.cb(16, 'blocked', wide=True)
            a.ldr(20, 16)
            a.cb(20, 'blocked', wide=True)
            a.mov(0, 20)
            a.mov(1, 31)
            a.branch(va(0xe10f77c), link=True)  # IsMaxPlayerCountFixed
            a.cb(0, 'blocked')
            a.mov(0, 20)
            a.mov(1, 31)
            a.branch(va(0xe10f5ec), link=True)  # MaxPlayerCount, not list capacity
            a.mov(21, 0)
            a.str(21, 22, 24, 4)
            a.cmp_w_imm(21, 0)
            a.bcond('le', 'blocked')
            a.mov(0, 19)
            a.imm(1, 503)  # fixed-build CombatCharacterSetInitialTransformSystem
            a.mov(2, 31)
            a.branch(va(0xf6b9fe8), link=True)
            a.mov(2, 1)
            a.mov(1, 0)
            a.mov(0, 19)
            a.mov(3, 31)
            a.branch(va(0xf6ba994), link=True)
            a.cb(0, 'blocked', wide=True)
            a.ldr(20, 0)
            a.cb(20, 'blocked', wide=True)
            a.str(20, 22, 56)
            a.ldr(16, 20, 0x128)  # actual unmanaged roster query, not +148 TeamCount
            a.cb(16, 'blocked', wide=True)
            a.add_imm(0, 20, 0x128)
            a.mov(1, 31)
            a.branch(va(0xf6746a8), link=True)
            a.str(0, 22, 28, 4)
            a.cmp_w_reg(0, 21)
            a.bcond('ne', 'blocked')
            a.ldr(16, 20, 0x118)
            a.cb(16, 'blocked', wide=True)
            a.add_imm(0, 20, 0x118)
            a.mov(1, 31)
            a.branch(va(0xf6746a8), link=True)
            a.str(0, 22, 32, 4)
            a.cmp_w_imm(0, 0)
            a.bcond('le', 'blocked')
            a.ldr(16, 22, 20, 4)
            a.add_w_imm(16, 16, 1)
            a.str(16, 22, 20, 4)
            a.label('original')
            a.restore(regs, amount)
            a.addr(16, ready_trace_va)
            a.ldr(16, 16)  # selected original Burst update, preserved at registration
            a.emit(0xd61f0200)  # br x16
            a.label('blocked')
            a.ldr(16, 22, 16, 4)
            a.add_w_imm(16, 16, 1)
            a.str(16, 22, 16, 4)
            a.restore(regs, amount)
            a.ret()

        ready_update_va = append('custom_ready_burst_update', ready_update)

        def ready_install(a):
            # SelectBurstFn receives the managed delegate identifying this slot.
            # Match its MethodInfo before calling the original selector; do not
            # guess registration order, type hash, or the Burst module's base.
            regs = [30, 19, 20]
            amount = a.save(regs)
            a.mov(19, 0)
            a.imm(20, 0)
            a.cb(3, 'select', wide=True)
            a.ldr(16, 3, 0x28)
            a.cb(16, 'select', wide=True)
            a.ldr(16, 16)
            a.addr(17, va(0xeb229fc))
            a.cmp_x_reg(16, 17)
            a.bcond('ne', 'select')
            a.imm(20, 1)
            a.label('select')
            a.branch(va(0xf6967c8), link=True)
            a.cb(20, 'done')
            a.ldr(17, 19)
            a.cb(17, 'done', wide=True)
            a.addr(15, ready_update_va)
            a.cmp_x_reg(17, 15)
            a.bcond('eq', 'done')
            a.addr(16, ready_trace_va)
            a.str(17, 16)
            a.str(15, 19)
            a.ldr(17, 16, 8, 4)
            a.add_w_imm(17, 17, 1)
            a.str(17, 16, 8, 4)
            a.label('done')
            a.restore(regs, amount)
            a.ret()

        ready_install_va = append('custom_ready_burst_registration', ready_install)

        def ready_reset(a):
            amount = a.save([16, 17])
            a.addr(16, custom_marker_va)
            a.ldrb(16, 16)
            a.cb(16, 'original')
            a.addr(16, ready_trace_va)
            a.ldr(17, 16, 64, 4)
            a.add_w_imm(17, 17, 1)
            a.str(17, 16, 64, 4)
            a.emit(0x92400102)  # original and x2,x8,#1 (captures !SoloMode)
            a.str(2, 16, 68, 4)
            a.imm(2, 1)
            a.branch('done')
            a.label('original')
            a.emit(0x92400102)
            a.label('done')
            a.restore([16, 17], amount)
            a.ret()

        ready_reset_va = append('custom_ready_formal_spawn', ready_reset)

        # Genuine matching-completion latch. MatchingSequence._OnInGameWarmup
        # is the client listener that satisfies WaitMatchingWarmup (+0xFE) and
        # advances the native sequence to MATCHING_COMPLETE; it is independent
        # of the presentation mode we force for custom rooms. Entry hook only:
        # replay the prologue and continue, never touching arguments.
        first_complete = original[0x84fe410:0x84fe414]
        ins = next(Cs(CS_ARCH_ARM64, CS_MODE_ARM).disasm(first_complete, va(0x84fe410)))
        assert ins.mnemonic == 'stp' and 'sp' in ins.op_str

        def matching_complete(a):
            a.addr(16, custom_marker_va)
            a.ldrb(17, 16)
            a.cb(17, 'original')
            a.imm(17, 1)
            a.strb(17, 16, 1)
            a.label('original')
            a.emit(struct.unpack('<I', first_complete)[0])
            a.branch(va(0x84fe414))

        complete_va = append('custom_matching_complete', matching_complete)
        entry_hooks.append((0x84fe410, first_complete, complete_va))

        # The local connection sets IsSoloMode on InGameProcess. Keep that
        # lifecycle, but register the stock warmup listeners on both worlds.
        # They open the matching cockpit and create or clear OperableTag at
        # the native phase boundaries. Use the same gate for unsubscription.
        operation_listeners = (
            ('client_add', 0x87927a8, 0x87927b8, 0x87927ac, '88000034'),
            ('client_remove', 0x87928c4, 0x87928d4, 0x87928c8, '88000034'),
            ('server_add', 0xea27860, 0xea27864, 0xea2790c, '60050036'),
            ('server_remove', 0xea271e0, 0xea271e4, 0xea2728c, '60050036'),
        )
        for name, offset, listen, skip, expected in operation_listeners:
            first = bytes.fromhex(expected)
            assert original[offset:offset + 4] == first, f'build mismatch at {offset:x}'

            def operation_gate(a, listen=listen, skip=skip, client=name.startswith('client')):
                a.addr(16, custom_marker_va)
                a.ldrb(17, 16)
                a.cb(17, 'listen', nonzero=True)
                if client:
                    a.cb(8, 'listen')  # client InGameProcess IsSoloMode
                else:
                    a.emit(0x12000011)  # and w17, w0, #1 (stock server predicate)
                    a.cb(17, 'listen', nonzero=True)
                a.branch(va(skip))
                a.label('listen')
                a.branch(va(listen))

            target = append('custom_warmup_operation_' + name, operation_gate)
            entry_hooks.append((offset, first, target))

        # SandbagCharaDummyInfo.BuildSetupInfo is the dedicated practice robot
        # setup path. Its master data assigns Team A, so a Team A player is
        # filtered out by the normal friendly-fire rules. Use the existing
        # Team.None value in custom warmup so every assigned team can hit it.
        practice_team_offset = 0xe10bc44
        practice_team_store = bytes.fromhex('80420039')  # strb w0, [x20, #0x10]
        assert original[practice_team_offset:practice_team_offset + 4] == practice_team_store, (
            f'build mismatch at {practice_team_offset:x}')

        def practice_team(a):
            a.addr(16, custom_marker_va)
            a.ldrb(17, 16)
            a.cb(17, 'store')
            a.ldrb(17, 16, 1)
            a.cb(17, 'store', nonzero=True)
            a.imm(0, 0xff)  # Team.None (signed byte -1)
            a.label('store')
            a.bytes(practice_team_store)
            a.branch(va(practice_team_offset + 4))

        practice_team_va = append('custom_warmup_practice_team', practice_team)
        entry_hooks.append((practice_team_offset, practice_team_store, practice_team_va))

    def exception_dump(a):
        # Entry of the exception logger 0x9a46dbc, tail-called from
        # AppGameScene.<RunAsync>b__96_0 - the only path that opens the
        # "エラーが発生しました。再起動します。" dialog. The dump stub is
        # farther than ±128MB from b__96_0 itself, but this entry is close
        # enough, and b__96_0 leaves the managed exception in x2. Release
        # builds never print it, so dump class/message/ToString/stack and
        # then replay the original prologue. x1 is the static object
        # 0x10f53338 loaded immediately before that tail branch; it rejects
        # every other caller of this logger. Field reads are bounds-checked
        # and the ToString invoke keeps its pending-exception slot.
        amount = a.save([30, 0, 1, 2, 3, 4, 5, 6, 7, 19, 20, 21, 22])
        a.sub_imm(31, 31, 0x900)
        a.mov(19, 2)              # Exception* (logger argument x2)
        # Entry probe so a silent run is distinguishable from a missed hook.
        # The first 13 saves sit above the 0x900 frame: x1 at sp+0x910,
        # x2 at sp+0x918.
        a.imm(0, 4)               # ANDROID_LOG_INFO
        a.adr(1, 'tag')
        a.adr(2, 'fmt_hit')
        a.ldr(3, 31, 0x910)
        a.ldr(4, 31, 0x918)
        a.branch(va(0x104abc00), link=True)  # __android_log_print plt
        # b__96_0 loads x8 = [0x10f53338] and then x1 = [x8]; compare the
        # same second-level object so only that tail call is dumped.
        a.addr(16, 0x10f53338)
        a.ldr(16, 16, 0)
        a.cb(16, 'done', wide=True)
        a.ldr(16, 16, 0)
        a.cmp_x_reg(1, 16)
        a.bcond('ne', 'done')
        a.cb(19, 'done', wide=True)
        a.lsr_x(16, 19, 32)       # reject small non-pointers
        a.cb(16, 'done', wide=True)
        a.ldr(22, 19, 0)          # Il2CppClass*
        a.cb(22, 'done', wide=True)
        a.lsr_x(16, 22, 32)
        a.cb(16, 'done', wide=True)
        a.ldr(16, 22, 0x10)       # type name
        a.cb(16, 'done', wide=True)
        a.lsr_x(17, 16, 32)
        a.cb(17, 'done', wide=True)
        a.ldr(17, 16, 0x10, 4)    # Il2CppString length
        a.cmp_w_imm(17, 4)
        a.bcond('lo', 'done')
        a.cmp_w_imm(17, 0x60)
        a.bcond('hs', 'done')
        a.add_imm(20, 31, 0x40)   # UTF-8 buffer cursor
        a.add_imm(21, 31, 0x8f0)  # buffer end
        a.ldr(1, 22, 0x18)        # namespace
        a.cb(1, 'no_ns', wide=True)
        a.mov(0, 20)
        a.mov(2, 21)
        a.branch('app_cstr', link=True)
        a.mov(20, 0)
        a.mov(0, 20)
        a.imm(1, 0x2e)
        a.mov(2, 21)
        a.branch('app_ch', link=True)
        a.mov(20, 0)
        a.label('no_ns')
        a.ldr(1, 22, 0x10)        # type name
        a.cb(1, 'no_class', wide=True)
        a.mov(0, 20)
        a.mov(2, 21)
        a.branch('app_cstr', link=True)
        a.mov(20, 0)
        a.label('no_class')
        a.adr(1, 'lit_msg')
        a.mov(0, 20)
        a.mov(2, 21)
        a.branch('app_cstr', link=True)
        a.mov(20, 0)
        a.ldr(1, 19, 0x18)        # Exception._message
        a.cb(1, 'no_msg', wide=True)
        a.mov(0, 20)
        a.mov(2, 21)
        a.branch('app_str', link=True)
        a.mov(20, 0)
        a.label('no_msg')
        a.adr(1, 'lit_inner')
        a.mov(0, 20)
        a.mov(2, 21)
        a.branch('app_cstr', link=True)
        a.mov(20, 0)
        a.ldr(1, 19, 0x28)        # Exception._innerException
        a.cb(1, 'no_inner', wide=True)
        a.ldr(22, 1, 0)
        a.cb(22, 'no_inner', wide=True)
        a.ldr(1, 22, 0x10)
        a.cb(1, 'no_inner_name', wide=True)
        a.mov(0, 20)
        a.mov(2, 21)
        a.branch('app_cstr', link=True)
        a.mov(20, 0)
        a.label('no_inner_name')
        a.adr(1, 'lit_colon')
        a.mov(0, 20)
        a.mov(2, 21)
        a.branch('app_cstr', link=True)
        a.mov(20, 0)
        a.ldr(1, 19, 0x28)
        a.ldr(1, 1, 0x18)
        a.cb(1, 'no_inner', wide=True)
        a.mov(0, 20)
        a.mov(2, 21)
        a.branch('app_str', link=True)
        a.mov(20, 0)
        a.label('no_inner')
        a.cmp_x_reg(20, 21)
        a.bcond('hs', 'log_msg')
        a.strb(31, 20, 0)
        a.label('log_msg')
        emit_log(a)

        # Exception.ToString() adds the managed stack. Its out-exception slot
        # is honoured, so a failure here leaves the native handler untouched.
        a.ldr(0, 19, 0)
        a.adr(1, 'lit_tostring')
        a.imm(2, 0)
        a.branch(va(0x7e626f4), link=True)   # il2cpp_class_get_method_from_name
        a.cb(0, 'after_ts', wide=True)
        a.mov(22, 0)
        a.mov(0, 19)
        a.mov(1, 22)
        a.branch(va(0x7e62f9c), link=True)   # il2cpp_object_get_virtual_method
        a.cb(0, 'after_ts', wide=True)
        a.mov(22, 0)
        a.str(31, 31, 0x38)
        a.mov(0, 22)
        a.mov(1, 19)
        a.mov(2, 31)
        a.add_imm(3, 31, 0x38)
        a.branch(va(0x7e62fe8), link=True)   # il2cpp_runtime_invoke
        a.mov(22, 0)
        a.ldr(9, 31, 0x38)
        a.cb(9, 'after_ts', wide=True)
        a.cb(22, 'after_ts', wide=True)
        a.add_imm(20, 31, 0x40)
        a.adr(1, 'lit_ts')
        a.mov(0, 20)
        a.mov(2, 21)
        a.branch('app_cstr', link=True)
        a.mov(20, 0)
        a.mov(0, 20)
        a.mov(1, 22)
        a.mov(2, 21)
        a.branch('app_str', link=True)
        a.mov(20, 0)
        a.cmp_x_reg(20, 21)
        a.bcond('hs', 'log_ts')
        a.strb(31, 20, 0)
        a.label('log_ts')
        emit_log(a)
        a.label('after_ts')

        a.ldr(1, 19, 0x40)        # Exception._stackTraceString
        a.cb(1, 'no_stack', wide=True)
        a.add_imm(20, 31, 0x40)
        a.adr(1, 'lit_stack')
        a.mov(0, 20)
        a.mov(2, 21)
        a.branch('app_cstr', link=True)
        a.mov(20, 0)
        a.mov(0, 20)
        a.ldr(1, 19, 0x40)
        a.mov(2, 21)
        a.branch('app_str', link=True)
        a.mov(20, 0)
        a.cmp_x_reg(20, 21)
        a.bcond('hs', 'log_stack')
        a.strb(31, 20, 0)
        a.label('log_stack')
        emit_log(a)
        a.label('no_stack')

        a.label('done')
        a.add_imm(31, 31, 0x900)
        a.restore([30, 0, 1, 2, 3, 4, 5, 6, 7, 19, 20, 21, 22], amount)
        a.emit(0xd10183ff)        # original sub sp, sp, #0x60
        a.branch(va(0x9a42dc0))   # first instruction after the original

        # --- helpers ------------------------------------------------------
        a.label('app_cstr')
        a.cb(1, 'app_cstr_ret', wide=True)
        a.label('app_cstr_loop')
        a.cmp_x_reg(0, 2)
        a.bcond('hs', 'app_cstr_ret')
        a.ldrb(3, 1, 0)
        a.cb(3, 'app_cstr_ret')
        a.strb(3, 0, 0)
        a.add_imm(1, 1, 1)
        a.add_imm(0, 0, 1)
        a.branch('app_cstr_loop')
        a.label('app_cstr_ret')
        a.ret()

        a.label('app_ch')
        a.cmp_x_reg(0, 2)
        a.bcond('hs', 'app_ch_ret')
        a.strb(1, 0, 0)
        a.add_imm(0, 0, 1)
        a.label('app_ch_ret')
        a.ret()

        a.label('app_str')
        a.cb(1, 'app_str_ret', wide=True)
        a.ldr(3, 1, 0x10, 4)      # Il2CppString length
        a.add_imm(4, 1, 0x14)     # UTF-16 characters
        a.imm(5, 0)
        a.label('app_str_loop')
        a.cmp_w_reg(5, 3)
        a.bcond('hs', 'app_str_ret')
        a.cmp_x_reg(0, 2)
        a.bcond('hs', 'app_str_ret')
        a.ldrh(6, 4, 0)
        a.add_imm(4, 4, 2)
        a.add_w_imm(5, 5, 1)
        a.cmp_w_imm(6, 0x80)
        a.bcond('lo', 'app_one')
        a.cmp_w_imm(6, 0x800)
        a.bcond('lo', 'app_two')
        a.add_imm(7, 0, 3)
        a.cmp_x_reg(7, 2)
        a.bcond('hs', 'app_str_ret')
        a.lsr_w(7, 6, 12)
        a.add_w_imm(7, 7, 0xe0)
        a.strb(7, 0, 0)
        a.lsr_w(7, 6, 6)
        a.and_w_63(7, 7)
        a.add_w_imm(7, 7, 0x80)
        a.strb(7, 0, 1)
        a.and_w_63(7, 6)
        a.add_w_imm(7, 7, 0x80)
        a.strb(7, 0, 2)
        a.add_imm(0, 0, 3)
        a.branch('app_str_loop')
        a.label('app_two')
        a.add_imm(7, 0, 2)
        a.cmp_x_reg(7, 2)
        a.bcond('hs', 'app_str_ret')
        a.lsr_w(7, 6, 6)
        a.add_w_imm(7, 7, 0xc0)
        a.strb(7, 0, 0)
        a.and_w_63(7, 6)
        a.add_w_imm(7, 7, 0x80)
        a.strb(7, 0, 1)
        a.add_imm(0, 0, 2)
        a.branch('app_str_loop')
        a.label('app_one')
        a.strb(6, 0, 0)
        a.add_imm(0, 0, 1)
        a.branch('app_str_loop')
        a.label('app_str_ret')
        a.ret()

        a.label('tag')
        a.bytes(b'FESTIB_EXC\0')
        a.label('fmt')
        a.bytes(b'%s\0')
        a.label('fmt_hit')
        a.bytes(b'hit x1=%lx x2=%lx\0')
        a.label('lit_msg')
        a.bytes(b' msg=\0')
        a.label('lit_inner')
        a.bytes(b' inner=\0')
        a.label('lit_colon')
        a.bytes(b': \0')
        a.label('lit_tostring')
        a.bytes(b'ToString\0')
        a.label('lit_ts')
        a.bytes(b'tostring=\0')
        a.label('lit_stack')
        a.bytes(b'stack=\0')

    def emit_log(a):
        a.imm(0, 4)               # ANDROID_LOG_INFO
        a.adr(1, 'tag')
        a.adr(2, 'fmt')
        a.add_imm(3, 31, 0x40)
        a.branch(va(0x104abc00), link=True)  # __android_log_print plt

    def exception_entry_dump(a):
        # Live dump at AppGameScene.<RunAsync>b__96_0 entry (file 0x82909F8,
        # x1 = Exception). This stub is placed in the all-zero padding tail of
        # the il2cpp section (file 0xFF112A0, va 0xFF152A0) so it stays inside
        # the +-128MB branch range of b__96_0; the appended RX block is 136MB
        # away and cannot be branched to directly. The stub logs class,
        # _message, inner class/message, _stackTraceString and
        # _remoteStackTraceString, then replays b__96_0's first instruction
        # and jumps back to its second instruction.
        amount = a.save([30, 0, 1, 2, 3, 4, 5, 6, 7, 19, 20, 21, 22])
        a.sub_imm(31, 31, 0x900)
        a.ldr(19, 31, 0x910)      # x1 = Exception (save slot of x1)
        # Memory probe: independent of logcat. debug_va+0x00 stores the
        # exception pointer, +0x08 a magic word and +0x10 a hit counter.
        a.addr(16, debug_va)
        a.str(19, 16, 0)
        a.imm(17, 0x4239)
        a.str(17, 16, 8, 4)
        a.ldr(17, 16, 16, 4)
        a.add_imm(17, 17, 1)
        a.str(17, 16, 16, 4)
        # Entry probe: proves the hook ran even if the dump below bails.
        a.imm(0, 4)
        a.adr(1, 'tag')
        a.adr(2, 'fmt_hit')
        a.mov(3, 19)
        a.branch(va(0x104abc00), link=True)  # __android_log_print plt
        a.cb(19, 'done', wide=True)
        a.ldr(22, 19, 0)          # Il2CppClass*
        a.cb(22, 'no_classp', wide=True)
        a.add_imm(20, 31, 0x40)   # buffer cursor
        a.add_imm(21, 31, 0x8f0)  # buffer end
        a.ldr(1, 22, 0x18)        # namespace
        a.cb(1, 'no_ns', wide=True)
        a.mov(0, 20)
        a.mov(2, 21)
        a.branch('app_cstr', link=True)
        a.mov(20, 0)
        a.mov(0, 20)
        a.imm(1, 0x2e)
        a.mov(2, 21)
        a.branch('app_ch', link=True)
        a.mov(20, 0)
        a.label('no_ns')
        a.ldr(1, 22, 0x10)        # type name
        a.cb(1, 'no_classp', wide=True)
        a.mov(0, 20)
        a.mov(2, 21)
        a.branch('app_cstr', link=True)
        a.mov(20, 0)
        a.label('no_classp')
        a.adr(1, 'lit_colon')
        a.mov(0, 20)
        a.mov(2, 21)
        a.branch('app_cstr', link=True)
        a.mov(20, 0)
        a.ldr(1, 19, 0x18)        # Exception._message
        a.cb(1, 'no_msg', wide=True)
        a.mov(0, 20)
        a.mov(2, 21)
        a.branch('app_str', link=True)
        a.mov(20, 0)
        a.label('no_msg')
        a.ldr(1, 19, 0x28)        # _innerException
        a.cb(1, 'no_inner', wide=True)
        a.ldr(22, 1, 0)
        a.cb(22, 'no_inner', wide=True)
        a.adr(1, 'lit_inner')
        a.mov(0, 20)
        a.mov(2, 21)
        a.branch('app_cstr', link=True)
        a.mov(20, 0)
        a.ldr(1, 22, 0x10)
        a.cb(1, 'inner_named', wide=True)
        a.mov(0, 20)
        a.mov(2, 21)
        a.branch('app_cstr', link=True)
        a.mov(20, 0)
        a.label('inner_named')
        a.adr(1, 'lit_colon')
        a.mov(0, 20)
        a.mov(2, 21)
        a.branch('app_cstr', link=True)
        a.mov(20, 0)
        a.ldr(1, 19, 0x28)
        a.ldr(1, 1, 0x18)
        a.cb(1, 'no_inner', wide=True)
        a.mov(0, 20)
        a.mov(2, 21)
        a.branch('app_str', link=True)
        a.mov(20, 0)
        a.label('no_inner')
        a.adr(1, 'lit_stack')
        a.mov(0, 20)
        a.mov(2, 21)
        a.branch('app_cstr', link=True)
        a.mov(20, 0)
        a.ldr(1, 19, 0x40)        # _stackTraceString
        a.cb(1, 'stack_remote', wide=True)
        a.mov(0, 20)
        a.mov(2, 21)
        a.branch('app_str', link=True)
        a.mov(20, 0)
        a.branch('stack_done')
        a.label('stack_remote')
        a.ldr(1, 19, 0x48)        # _remoteStackTraceString
        a.cb(1, 'stack_done', wide=True)
        a.mov(0, 20)
        a.mov(2, 21)
        a.branch('app_str', link=True)
        a.mov(20, 0)
        a.label('stack_done')
        a.cmp_x_reg(20, 21)
        a.bcond('hs', 'log')
        a.strb(31, 20, 0)
        a.label('log')
        a.imm(0, 4)
        a.adr(1, 'tag')
        a.adr(2, 'fmt')
        a.add_imm(3, 31, 0x40)
        a.branch(va(0x104abc00), link=True)  # __android_log_print plt
        a.label('done')
        a.add_imm(31, 31, 0x900)
        a.restore([30, 0, 1, 2, 3, 4, 5, 6, 7, 19, 20, 21, 22], amount)
        a.bytes(struct.pack('<I', 0xa9be57fe))  # stp x30, x21, [sp, #-0x20]!
        a.branch(va(0x82909FC))

        a.label('app_cstr')
        a.cb(1, 'app_cstr_ret', wide=True)
        a.label('app_cstr_loop')
        a.cmp_x_reg(0, 2)
        a.bcond('hs', 'app_cstr_ret')
        a.ldrb(3, 1, 0)
        a.cb(3, 'app_cstr_ret')
        a.strb(3, 0, 0)
        a.add_imm(1, 1, 1)
        a.add_imm(0, 0, 1)
        a.branch('app_cstr_loop')
        a.label('app_cstr_ret')
        a.ret()

        a.label('app_ch')
        a.cmp_x_reg(0, 2)
        a.bcond('hs', 'app_ch_ret')
        a.strb(1, 0, 0)
        a.add_imm(0, 0, 1)
        a.label('app_ch_ret')
        a.ret()

        a.label('app_str')
        a.cb(1, 'app_str_ret', wide=True)
        a.ldr(3, 1, 0x10, 4)
        a.add_imm(4, 1, 0x14)
        a.imm(5, 0)
        a.label('app_str_loop')
        a.cmp_w_reg(5, 3)
        a.bcond('hs', 'app_str_ret')
        a.cmp_x_reg(0, 2)
        a.bcond('hs', 'app_str_ret')
        a.ldrh(6, 4, 0)
        a.add_imm(4, 4, 2)
        a.add_w_imm(5, 5, 1)
        a.cmp_w_imm(6, 0x80)
        a.bcond('lo', 'app_one')
        a.cmp_w_imm(6, 0x800)
        a.bcond('lo', 'app_two')
        a.add_imm(7, 0, 3)
        a.cmp_x_reg(7, 2)
        a.bcond('hs', 'app_str_ret')
        a.lsr_w(7, 6, 12)
        a.add_w_imm(7, 7, 0xe0)
        a.strb(7, 0, 0)
        a.lsr_w(7, 6, 6)
        a.and_w_63(7, 7)
        a.add_w_imm(7, 7, 0x80)
        a.strb(7, 0, 1)
        a.and_w_63(7, 6)
        a.add_w_imm(7, 7, 0x80)
        a.strb(7, 0, 2)
        a.add_imm(0, 0, 3)
        a.branch('app_str_loop')
        a.label('app_two')
        a.add_imm(7, 0, 2)
        a.cmp_x_reg(7, 2)
        a.bcond('hs', 'app_str_ret')
        a.lsr_w(7, 6, 6)
        a.add_w_imm(7, 7, 0xc0)
        a.strb(7, 0, 0)
        a.and_w_63(7, 6)
        a.add_w_imm(7, 7, 0x80)
        a.strb(7, 0, 1)
        a.add_imm(0, 0, 2)
        a.branch('app_str_loop')
        a.label('app_one')
        a.strb(6, 0, 0)
        a.add_imm(0, 0, 1)
        a.branch('app_str_loop')
        a.label('app_str_ret')
        a.ret()

        a.label('tag')
        a.bytes(b'FESTIB_EXC\0')
        a.label('fmt')
        a.bytes(b'%s\0')
        a.label('fmt_hit')
        a.bytes(b'b96 hit x1=%lx\0')
        a.label('lit_inner')
        a.bytes(b' inner=\0')
        a.label('lit_colon')
        a.bytes(b': \0')
        a.label('lit_stack')
        a.bytes(b'stack=\0')

    def process_exception_probe(a):
        # Entry of ProcessException (file 0x8290334), the shared path that
        # raises the "エラーが発生しました。再起動します。" alert. Record the
        # caller return address and scene instance in RW memory so the real
        # call site can be identified without logcat, then replay the
        # original prologue (sub sp, sp, #0x50) and continue normally.
        amount = a.save([30, 0, 1, 2, 3, 4, 5, 6, 7, 19, 20, 21, 22])
        a.addr(16, debug_va + 0xA0)
        a.str(30, 16, 0)
        a.str(0, 16, 8)
        a.imm(17, 0x5045)
        a.str(17, 16, 0x10, 4)
        a.ldr(17, 16, 0x14, 4)
        a.add_imm(17, 17, 1)
        a.str(17, 16, 0x14, 4)
        a.imm(0, 4)
        a.adr(1, 'tag')
        a.adr(2, 'fmt_pe')
        a.ldr(3, 31, 0)           # saved caller LR
        a.branch(va(0x104abc00), link=True)
        a.restore([30, 0, 1, 2, 3, 4, 5, 6, 7, 19, 20, 21, 22], amount)
        a.emit(0xd10143ff)        # sub sp, sp, #0x50
        a.branch(va(0x8290338))
        a.label('fmt_pe')
        a.bytes(b'pe hit lr=%lx\0')
        a.label('tag')
        a.bytes(b'FESTIB_EXC\0')

    exc_dump_va = append('exception_dump', exception_dump) if exc_log else None

    debug_entries = []
    waiting_records = []
    if waiting_trace:
        for index, (name, offset, guarded, argreg) in enumerate((
                ('client_loop_init', 0x8930258, True, 1),
                ('server_loop_init', 0xeb1b8a4, True, 1),
                ('client_setup_start', 0x8946b58, True, 1),
                ('client_dive_end', 0x8946d3c, True, 1),
                ('matching_cockpit_open', 0x89cb130, True, 1),
                ('matching_cockpit_close', 0x89cb23c, True, 1),
                ('input_action_mask', 0x8a1a23c, True, 1),
                # HUD-path diagnosis: these run before the custom marker is
                # latched during scene setup, so they must record unguarded.
                ('show', 0x89d1230, False, 1),
                ('open_cockpit', 0x89ca8bc, False, 1),
                ('open_player_ui', 0x89cac48, False, 1),
                ('open_common_ui', 0x89ca8f8, False, 1),
                ('init_player_ui', 0x89cd448, False, 1),
                ('init_common_ui', 0x89cd4f0, False, 1),
                # Slot-mapping proof without entering the concrete UI class:
                # the resolved method pointer is compared against
                # base+0x82990f8 (Open) / base+0x829a77c (SetViewable).
                ('open_dispatch_recv', 0x89cacd0, False, 20),
                ('open_dispatch_ptr', 0x89cacd4, False, 8),
                ('setview_dispatch_ptr', 0x89cad34, False, 8),
                ('hide_player_ui', 0x89cb548, False, 30),
                ('hide_info_layers', 0x89cb60c, False, 30))):
            first = original[offset:offset + 4]
            ins = next(Cs(CS_ARCH_ARM64, CS_MODE_ARM).disasm(first, va(offset)))
            assert ins.mnemonic in ('sub', 'stp', 'str', 'strb', 'ldp', 'mov')
            slot = waiting_trace_va + index * 24

            def record_waiting(a, offset=offset, first=first, slot=slot,
                               guarded=guarded, argreg=argreg):
                if guarded:
                    a.addr(16, custom_marker_va)
                    a.ldr(17, 16, 0, 4)
                    a.cb(17, 'original')
                a.addr(16, waiting_trace_va + 0x400)
                a.ldr(17, 16, 0, 4)
                a.emit(0x11000631)  # add w17, w17, #1
                a.str(17, 16, 0, 4)
                a.addr(16, slot)
                a.str(0, 16)
                a.str(17, 16, 12, 4)
                a.ldr(17, 16, 8, 4)
                a.emit(0x11000631)  # add w17, w17, #1
                a.str(17, 16, 8, 4)
                a.str(argreg, 16, 16)
                a.label('original')
                a.emit(struct.unpack('<I', first)[0])
                a.branch(va(offset + 4))

            target = append('waiting_trace_' + name, record_waiting)
            debug_entries.append((offset, first, target))
            waiting_records.append({'name': name, 'va': slot})
    if diagnostics:
        for index, (name, offset) in enumerate((('client_loop', 0x8930258),
                                                ('server_loop', 0xeb1b8a4))):
            first = original[offset:offset + 4]
            ins = next(Cs(CS_ARCH_ARM64, CS_MODE_ARM).disasm(first, va(offset)))
            assert ins.mnemonic in ('sub', 'stp', 'str') and 'sp' in ins.op_str

            def record(a, offset=offset, first=first, index=index):
                a.addr(16, debug_va + index * 16)
                a.str(0, 16)
                a.str(1, 16, 8)
                a.emit(struct.unpack('<I', first)[0])
                a.branch(va(offset + 4))
            target = append('diagnostic_' + name, record)
            debug_entries.append((offset, first, target))
        # Record the scalar at the original state writes. The common client
        # epilogue can hold a task-promise (or null) in x19, so reading [x19]
        # there is unsafe. Preserve IP1 because this is inside a function,
        # not an ABI call boundary; the original source register is untouched.
        for index, (name, start, length) in enumerate((
                ('client_prepare', 0x8792db4, 0x1bec),
                ('server_prepare', 0xea28404, 0x1b84))):
            md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
            count = 0
            for ins in md.disasm(original[start:start + length], start):
                match = re.fullmatch(r'w(\d+|zr), \[x19\]', ins.op_str)
                if ins.mnemonic != 'str' or not match:
                    continue
                offset = ins.address
                source_reg = 31 if match[1] == 'zr' else int(match[1])
                assert source_reg not in (16, 17)
                first = original[offset:offset + 4]

                def record_yield(a, offset=offset, first=first,
                                 source_reg=source_reg, index=index):
                    amount = a.save([17])
                    a.addr(17, debug_va + 48 + index * 4)
                    a.str(source_reg, 17, 0, 4)
                    a.addr(17, debug_va + 64 + index * 8)
                    a.str(19, 17)  # value-type state, valid at its own STR
                    a.restore([17], amount)
                    a.emit(struct.unpack('<I', first)[0])
                    a.branch(va(offset + 4))
                target = append(f'diagnostic_{name}_{count}', record_yield)
                debug_entries.append((offset, first, target))
                count += 1
            assert count > 5, f'no expected async state writes in {name}'

    if hud_open:
        # Custom warm-up HUD. The controller stores its InGamePlayerUI at
        # +0x98 and InGameCommonUI at +0x38; both open methods are null
        # guarded. Native battle start opens them through OpenCockpit, but the
        # custom local flow lands in the waiting field without ever calling
        # OpenCockpitForMatching or Show. Capture the controller instance when
        # its player UI is initialized, then show the native cockpit right
        # after the client dive ends (the moment the waiting field is live).
        first_init = original[0x89cd448:0x89cd44c]
        ins = next(Cs(CS_ARCH_ARM64, CS_MODE_ARM).disasm(first_init, va(0x89cd448)))
        assert ins.mnemonic == 'sub' and 'sp' in ins.op_str

        def hud_capture(a):
            a.addr(16, hud_ctrl_va)
            a.str(0, 16)
            a.ldr(17, 0)
            a.str(17, 16, 8)
            a.emit(struct.unpack('<I', first_init)[0])
            a.branch(va(0x89cd44c))

        capture_va = append('custom_hud_capture', hud_capture)
        entry_hooks.append((0x89cd448, first_init, capture_va))

        first_dive = original[0x8946d3c:0x8946d40]
        ins = next(Cs(CS_ARCH_ARM64, CS_MODE_ARM).disasm(first_dive, va(0x8946d3c)))
        assert ins.mnemonic == 'str' and 'sp' in ins.op_str

        def hud_show(a):
            # Replay the untouched prologue after restoring every argument;
            # Show() preserves the callee-saved registers itself.
            regs = [0, 1, 2, 3, 4, 5, 6, 7, 19, 20, 30]
            amount = a.save(regs)
            a.addr(16, custom_marker_va)
            a.ldrb(16, 16)
            a.cb(16, 'original')
            a.addr(19, hud_ctrl_va)
            a.ldr(20, 19)
            a.cb(20, 'original', wide=True)
            a.ldr(16, 19, 8)        # class recorded at initialization
            a.ldr(17, 20)           # live class of the stored instance
            a.cmp_x_reg(16, 17)
            a.bcond('ne', 'original')
            a.ldrb(16, 20, 0x1c0)   # cockpit already open
            a.cb(16, 'original', nonzero=True)
            a.mov(0, 20)
            a.branch(va(0x89d1230), link=True)  # InGameUIController.Show()
            a.addr(16, hud_state_va)
            a.ldr(17, 16, 0, 4)
            a.add_w_imm(17, 17, 1)
            a.str(17, 16, 0, 4)
            a.str(20, 16, 8)
            a.label('original')
            a.restore(regs, amount)
            a.emit(struct.unpack('<I', first_dive)[0])
            a.branch(va(0x8946d40))

        show_va = append('custom_hud_show', hud_show)
        entry_hooks.append((0x8946d3c, first_dive, show_va))
        # The trace hooks at these two entries cannot coexist with the
        # entry_hooks above; keep the behavior hook (it also proves itself
        # through hud_state_va).
        hooked = {offset for offset, _, _ in entry_hooks}
        debug_entries[:] = [entry for entry in debug_entries if entry[0] not in hooked]

    sites = [(0x8789814, va(0x8784d2c), timeout_va),
             (0x8789e70, None, dispatch_va),
             (0x8792130, va(0xe882df8), api_va),
             (0x87895b0, va(0x87849d0), init_va),
             (0x8798394, va(0xe1160b8), start_gate_va),
             (0x87c89e4, va(0xe1160b8), connect_gate_va),
             (0x85077b4, va(0xe1160b8), matching_gate_va),
             (0xeefc5e4, 'blr_x8', combat_matching_va),
             (0xeb8aba4, 'blr_x8', spawn_matching_va),
             (0xea9b86c, 'finish_tbnz', finish_api_va),
             (0xea9c028, 'finish_str', finish_await_va),
             (0xea9bafc, va(0x9aebd38), local_rpc_va),
             (0xeb1bf94, 'result_cbnz', timeout_retry_va),
             (0xeb1c018, 'result_cbz', null_world_va),
             (0x89376bc, va(0x8934c6c), skip_wait_va),
             (0x8938618, 'finish_rule_cbz', force_finish_va),
             (0x893be30, va(0x8d20ff8), result_sync_va),
             (0x8d28eb0, va(0x8d20ff8), result_sync_va),
             (0x8d6a514, va(0x8d20ff8), result_sync_va),
             (0x8d6af5c, va(0x8d20ff8), result_sync_va),
             (0x8d6f6fc, va(0x8d20ff8), result_sync_va),
             (0x8d2df90, va(0x8d20c2c), skip_disconnect_va),
             (0x8d35fec, 'ldrb_w8_x19_28', skip_team_va),
             (0xe55acb4, va(0xb797938), icon_soft_va),
             (0xe55b11c, 'b_fault_complete', icon_null_va),
             (0xe55b120, 'movz_w0_8', icon_fault_va),
             (0xe55a7f4, 'load_null_cbz', load_null_va)]
    if exc_dump_va is not None:
        # Diagnostic build only. b__96_0 itself is out of ±128MB range of the
        # appended code; its tail-called logger entry is not, and the
        # exception arrives there in x2. A plain b is required: the logger
        # still has to ret to the address b__96_0 received in x30.
        sites.append((0x9a42dbc, bytes.fromhex('ff8301d1'), exc_dump_va))
    if ready_flow:
        sites.extend(((0xf696aa0, va(0xf6967c8), ready_install_va),
                      (0xeb1c5d4, bytes.fromhex('02014092'), ready_reset_va)))
    plain_branch_sites = {0x9a42dbc}
    patches = []
    for offset, old_target, target in sites:
        old = bytes(data[offset:offset + 4])
        if old_target is None:
            assert old == struct.pack('<I', 0x3940b408), f'build mismatch at {offset:x}'
        elif old_target == 'blr_x8':
            assert old == bytes.fromhex('00013fd6'), f'build mismatch at {offset:x}'
        elif old_target == 'finish_tbnz':
            assert old == struct.pack('<I', 0x370013a0), f'build mismatch at {offset:x}'
        elif old_target == 'finish_str':
            assert old == struct.pack('<I', 0xb900027f), f'build mismatch at {offset:x}'
        elif old_target == 'result_cbnz':
            assert old == bytes.fromhex('a8060035'), f'build mismatch at {offset:x}'
        elif old_target == 'result_cbz':
            assert old == bytes.fromhex('200300b4'), f'build mismatch at {offset:x}'
        elif old_target == 'ldrb_w8_x19_28':
            assert old == struct.pack('<I', 0x3940a268), f'build mismatch at {offset:x}'
        elif old_target == 'finish_rule_cbz':
            assert old == struct.pack('<I', 0x340004a8), f'build mismatch at {offset:x}'
        elif old_target == 'movz_w0_8':
            assert old == bytes.fromhex('00018052'), f'build mismatch at {offset:x}'
        elif old_target == 'b_fault_complete':
            assert old == bytes.fromhex('63ffff17'), f'build mismatch at {offset:x}'
        elif old_target == 'load_null_cbz':
            assert old == bytes.fromhex('c00900b4'), f'build mismatch at {offset:x}'
        elif isinstance(old_target, bytes):
            assert old == old_target, f'build mismatch at {offset:x}'
        else:
            expected = Arm64(va(offset))
            expected.branch(old_target, link=True)
            assert old == expected.finish(), f'build mismatch at {offset:x}'
        ins = Arm64(va(offset))
        ins.branch(target, link=offset not in plain_branch_sites)
        new = ins.finish()
        assert len(new) == 4, f'patch at {offset:#x} does not fit in one instruction'
        data[offset:offset + 4] = new
        patches.append({'offset': hex(offset), 'before': old.hex(), 'after': new.hex()})
    for offset, old, target in debug_entries:
        ins = Arm64(va(offset))
        ins.branch(target)
        new = ins.finish()
        assert len(new) == 4
        data[offset:offset + 4] = new
        patches.append({'offset': hex(offset), 'before': old.hex(), 'after': new.hex(),
                        'diagnostic': True})
    for offset, old, target in entry_hooks:
        # Plain B: these entries replay their own prologue and must return to
        # their original caller through the untouched x30.
        ins = Arm64(va(offset))
        ins.branch(target)
        new = ins.finish()
        assert len(new) == 4
        data[offset:offset + 4] = new
        patches.append({'offset': hex(offset), 'before': old.hex(), 'after': new.hex(),
                        'entry': True})

    fixed_blocks = []
    if exc_entry:
        # b__96_0 is 136MB from the appended RX block, out of branch range.
        # Use the zero padding tail of the il2cpp executable section
        # (file 0xFF112A0..0xFF11BB0, inside VFXRenderer's dumped span but
        # never referenced: no relocations, zero-filled in the shipped file)
        # as the stub home so both branches stay PC-relative.
        stub_off = 0xff112a0
        stub_va = va(stub_off)
        emitter = Arm64(stub_va)
        exception_entry_dump(emitter)
        blob = emitter.finish()
        assert len(blob) <= 2320, f'exception entry stub too large: {len(blob)}'
        assert data[stub_off:stub_off + len(blob)] == b'\0' * len(blob), \
            'exception entry stub home is not zero-filled'
        data[stub_off:stub_off + len(blob)] = blob
        fixed_blocks.append({'name': 'exception_entry_dump', 'offset': hex(stub_off),
                             'va': stub_va, 'size': len(blob)})
        poke_off = (stub_off + len(blob) + 15) & ~15
        poke_va = va(poke_off)
        emitter = Arm64(poke_va)
        process_exception_probe(emitter)
        poke_blob = emitter.finish()
        assert poke_off + len(poke_blob) <= 0xff11bb0, 'ProcessException probe overruns padding'
        assert data[poke_off:poke_off + len(poke_blob)] == b'\0' * len(poke_blob), \
            'ProcessException probe home is not zero-filled'
        data[poke_off:poke_off + len(poke_blob)] = poke_blob
        fixed_blocks.append({'name': 'process_exception_probe', 'offset': hex(poke_off),
                             'va': poke_va, 'size': len(poke_blob)})
        old = bytes(data[0x8290334:0x8290338])
        assert old == struct.pack('<I', 0xd10143ff), 'build mismatch at 8290334'
        ins = Arm64(va(0x8290334))
        ins.branch(poke_va)
        new = ins.finish()
        data[0x8290334:0x8290338] = new
        patches.append({'offset': hex(0x8290334), 'before': old.hex(),
                        'after': new.hex(), 'entry': True})
        old = bytes(data[0x82909f8:0x82909fc])
        assert old == struct.pack('<I', 0xa9be57fe), 'build mismatch at 82909f8'
        ins = Arm64(va(0x82909f8))
        ins.branch(stub_va)
        new = ins.finish()
        data[0x82909f8:0x82909fc] = new
        patches.append({'offset': hex(0x82909f8), 'before': old.hex(),
                        'after': new.hex(), 'entry': True})

    assert len(code) < 0x1000
    code.extend(b'\0' * (0x1000 - len(code)))
    code.extend(b'/api/custom-match/local-start\0')
    assert align(newva + len(code), 4096) <= nextva, 'no available 4K load gap'
    insertion_size = 0x4000
    assert len(code) < insertion_size
    for position, header in headers:
        is_last_load = header == last_load
        header = list(header)
        if tuple(header) == executable:
            header[5] += len(code)
            header[6] += len(code)
        elif header[2] >= newoff:
            header[2] += insertion_size
        if is_last_load:
            header[6] += 0x1000
        struct.pack_into('<IIQQQQQQ', data, position, *header)
    shoff = struct.unpack_from('<Q', data, 40)[0]
    shsize, shcount = struct.unpack_from('<HH', data, 58)
    for i in range(shcount):
        section = shoff + i * shsize
        position = section + 24  # Elf64_Shdr.sh_offset
        offset = struct.unpack_from('<Q', data, position)[0]
        if offset >= newoff:
            struct.pack_into('<Q', data, position, offset + insertion_size)
        stype = struct.unpack_from('<I', data, section + 4)[0]
        address = struct.unpack_from('<Q', data, section + 16)[0]
        length = struct.unpack_from('<Q', data, section + 32)[0]
        if stype == 8 and address + length == last_load[3] + last_load[6]:
            struct.pack_into('<Q', data, section + 32, length + 0x1000)
    assert shoff >= newoff
    struct.pack_into('<Q', data, 40, shoff + insertion_size)
    data[newoff:newoff] = code + b'\0' * (insertion_size - len(code))
    destination.write_bytes(data)
    manifest = {'source_sha256': hashlib.sha256(original).hexdigest(),
                'output_sha256': hashlib.sha256(data).hexdigest(),
                'code_offset': newoff, 'code_va': newva,
                'layout': 'extend original RX; shift later file offsets by 16K',
                'required_page_size': 4096,
                'diagnostic_va': debug_va if diagnostics else None,
                'waiting_sequence_va': debug_va + 32 if waiting_trace else None,
                'waiting_trace_va': waiting_trace_va if waiting_trace else None,
                'waiting_records': waiting_records,
                'custom_marker_va': custom_marker_va,
                'custom_complete_va': custom_complete_va if ready_flow else None,
                'ready_trace_va': ready_trace_va if ready_flow else None,
                'hud_open': hud_open,
                'hud_ctrl_va': hud_ctrl_va if hud_open else None,
                'hud_state_va': hud_state_va if hud_open else None,
                'patches': patches, 'blocks': blocks, 'fixed_blocks': fixed_blocks,
                'status': 'experimental; requires device verification'}
    destination.with_suffix('.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    listing = []
    for block in blocks:
        start = block['va'] - newva
        listing.append('\n' + block['name'])
        end = start + block['size']
        cursor = start
        while cursor < end:
            decoded = next(md.disasm(code[cursor:cursor + 4], newva + cursor), None)
            if decoded is None:
                break
            listing.append(f'{decoded.address:08x}: {decoded.mnemonic} {decoded.op_str}')
            cursor += decoded.size
        if cursor < end:
            listing.append(f'{" " * 8}  .byte ' +
                           ', '.join(f'{b:02x}' for b in code[cursor:end]))
    destination.with_suffix('.asm').write_text('\n'.join(listing), encoding='utf-8')
    print(json.dumps(manifest, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('destination', type=Path)
    parser.add_argument('--diagnostics', action='store_true')
    parser.add_argument('--exc-log', action='store_true',
                        help='dump AppGameScene exceptions to logcat tag FESTIB_EXC')
    parser.add_argument('--exc-entry', action='store_true',
                        help='dump the exception at AppGameScene b__96_0 entry')
    parser.add_argument('--ready-flow', action='store_true',
                        help='experimental custom-only guard of registered Burst preparation')
    parser.add_argument('--waiting-trace', action='store_true',
                        help='record custom waiting lifecycle without changing its behavior')
    parser.add_argument('--hud-open', action='store_true',
                        help='show the native in-game cockpit in the custom waiting area')
    args = parser.parse_args()
    if args.source.resolve() == args.destination.resolve():
        parser.error('input backup and output must be different files')
    build(args.source, args.destination, args.diagnostics, args.exc_log, args.exc_entry,
          args.ready_flow, args.waiting_trace, args.hud_open)
