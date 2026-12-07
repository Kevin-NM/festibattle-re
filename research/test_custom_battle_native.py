"""Offline baseline and read-only code-verification tests, not gameplay QA."""
import contextlib
import hashlib
import io
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

from patch_custom_battle import build
import probe_battle_runtime
from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM


class ProbeDeviceSelectionTests(unittest.TestCase):
    def test_ai_runner_rejects_unresolved_metadata(self):
        with patch.object(probe_battle_runtime, 'read', return_value=struct.pack('<Q', 1) + bytes(4088)):
            with self.assertRaisesRegex(ValueError, 'metadata cell is unresolved'):
                probe_battle_runtime.probe_ai_runner(123, 0)

    def test_ai_runner_reads_entity_identity_and_tick_count(self):
        memory = {}

        def put(address, data):
            for offset, value in enumerate(data):
                memory[address + offset] = value

        def qword(address, value):
            put(address, struct.pack('<Q', value))

        qword(0x10ff6620, 0x1000)
        qword(0x1000, 0x2000)
        qword(0x2010, 0x3000)
        qword(0x2018, 0x3100)
        put(0x3000, b'BehaviourTreeRunner\0')
        put(0x3100, b'App.Server\0')
        qword(0x20b8, 0x4000)
        qword(0x4000, 0x5000)
        qword(0x5020, 0x6000)
        qword(0x6010, 0x7000)
        put(0x6018, struct.pack('<ii', 1, 9))
        qword(0x7018, 1)
        put(0x7020, struct.pack('<QiiQ', 0x8000, 1234, 7, 0x9000))
        qword(0x9020, 0xa000)
        put(0x9060, struct.pack('<i', 42))
        qword(0x9068, 0xb000)

        def reader(pid, address, count):
            self.assertEqual(pid, 123)
            return bytes(memory.get(address + offset, 0) for offset in range(count))

        with patch.object(probe_battle_runtime, 'read', side_effect=reader), \
                contextlib.redirect_stdout(io.StringIO()):
            result = probe_battle_runtime.probe_ai_runner(123, 0)
        self.assertEqual(result['entries'][0]['entity'], [1234, 7])
        self.assertEqual(result['entries'][0]['tick_count'], 42)
        self.assertFalse(result['atomic'])

    def test_serial_override_applies_before_any_device_read(self):
        prefix = [probe_battle_runtime.ADB, '-s', 'old-device']
        commands = []

        def shell(command):
            self.assertEqual(prefix[2], 'emulator-5556')
            commands.append(command)
            if command == 'pidof jp.colopl.gvg':
                return '123\n'
            return '700000000000-700007000000 r--p 00000000 00:00 0 /libil2cpp.so\n'

        with patch.object(probe_battle_runtime, 'PREFIX', prefix), \
                patch.object(sys, 'argv', ['probe', '--serial', 'emulator-5556',
                                          '--verify-lib', 'baseline.so']), \
                patch.object(probe_battle_runtime, 'shell', side_effect=shell), \
                patch.object(probe_battle_runtime, 'verify_library') as verify:
            probe_battle_runtime.main()
        self.assertEqual(commands, ['pidof jp.colopl.gvg', 'su 0 cat /proc/123/maps'])
        verify.assert_called_once_with(123, 0x700000000000, Path('baseline.so'))


class NativeBaselineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = Path(__file__).resolve().parents[1] / 'work/custom_battle/libil2cpp.before_custom.so'
        if not source.is_file():
            raise unittest.SkipTest('requires the fixed-build native backup')
        cls.temp = tempfile.TemporaryDirectory(dir=source.parent)
        cls.addClassCleanup(cls.temp.cleanup)
        cls.baseline = Path(cls.temp.name) / 'baseline.so'
        cls.source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
        cls.source = source
        with contextlib.redirect_stdout(io.StringIO()):
            build(source, cls.baseline, exc_entry=True)
        cls.source_after = hashlib.sha256(source.read_bytes()).hexdigest()
        cls.base_manifest = json.loads(cls.baseline.with_suffix('.json').read_text())
        cls.image = cls.baseline.read_bytes()
        header = struct.unpack_from('<16sHHIQQQIHHHHHH', cls.image)
        cls.segments = [struct.unpack_from('<IIQQQQQQ', cls.image, header[5] + n * header[9])
                        for n in range(header[10])]

    def test_default_build_and_source_remain_unchanged(self):
        self.assertEqual(self.source_hash, self.source_after)
        self.assertEqual(self.base_manifest['output_sha256'],
                         'cf0f71bf476519f555108328de6fa8b2bce7a5fff3a0699330f6c1fef83c8d25')
        self.assertNotIn('prepare_barrier', self.base_manifest)

    def mapped_read(self, pid, address, count):
        self.assertEqual(pid, 123)
        va = address - 0x700000000000
        segment = next(s for s in self.segments if s[0] == 1 and
                       s[3] <= va and va + count <= s[3] + s[5])
        offset = segment[2] + va - segment[3]
        return self.image[offset:offset + count]

    def test_verification_translates_vas_and_checks_every_code_block(self):
        with patch.object(probe_battle_runtime, 'read', side_effect=self.mapped_read) as reader:
            with contextlib.redirect_stdout(io.StringIO()):
                probe_battle_runtime.verify_library(123, 0x700000000000, self.baseline)
        expected = sum(len(self.base_manifest[key]) for key in ('patches', 'blocks', 'fixed_blocks'))
        self.assertEqual(reader.call_count, expected)

    def test_loaded_code_mismatch_is_rejected(self):
        def corrupt(pid, address, count):
            data = self.mapped_read(pid, address, count)
            return bytes([data[0] ^ 1]) + data[1:]
        with patch.object(probe_battle_runtime, 'read', side_effect=corrupt):
            with self.assertRaisesRegex(ValueError, 'loaded code mismatch: patch, file .* VA'):
                probe_battle_runtime.verify_library(123, 0x700000000000, self.baseline)

    def test_untrusted_manifest_hash_is_rejected_before_device_read(self):
        with patch.object(probe_battle_runtime.hashlib, 'sha256') as sha:
            sha.return_value.hexdigest.return_value = 'incorrect'
            with patch.object(probe_battle_runtime, 'read') as reader:
                with self.assertRaisesRegex(ValueError, 'reference library does not match'):
                    probe_battle_runtime.verify_library(123, 0x700000000000, self.baseline)
            reader.assert_not_called()

    def test_ready_flow_wraps_registration_instead_of_ordinary_update(self):
        candidate = Path(self.temp.name) / 'ready.so'
        with contextlib.redirect_stdout(io.StringIO()):
            build(self.source, candidate, exc_entry=True, ready_flow=True)
        manifest = json.loads(candidate.with_suffix('.json').read_text())
        offsets = {int(p['offset'], 16) for p in manifest['patches']}
        baseline_offsets = {int(p['offset'], 16) for p in self.base_manifest['patches']}
        self.assertEqual(offsets - baseline_offsets, {
            0xf696aa0, 0xeb1c5d4, 0x84fe410,
            0x87927a8, 0x87928c4, 0xea27860, 0xea271e0,
            0xe10bc44,
        })
        self.assertNotIn(0xeb22aec, offsets)
        block = next(b for b in manifest['blocks'] if b['name'] == 'custom_ready_burst_update')
        start = manifest['code_offset'] + block['va'] - manifest['code_va']
        code = candidate.read_bytes()[start:start + block['size']]
        instructions = [(i.mnemonic, i.op_str)
                        for i in Cs(CS_ARCH_ARM64, CS_MODE_ARM).disasm(code, block['va'])]
        self.assertIn(('add', 'x0, x20, #0x128'), instructions)
        self.assertIn(('add', 'x0, x20, #0x118'), instructions)
        self.assertNotIn(('add', 'x0, x20, #0x148'), instructions)
        self.assertIn(('br', 'x16'), instructions)
        self.assertEqual(hashlib.sha256(self.source.read_bytes()).hexdigest(), self.source_hash)

    def test_ready_flow_keeps_solo_lifecycle_releasable(self):
        candidate = Path(self.temp.name) / 'complete.so'
        with contextlib.redirect_stdout(io.StringIO()):
            build(self.source, candidate, exc_entry=True, ready_flow=True)
        manifest = json.loads(candidate.with_suffix('.json').read_text())
        self.assertEqual(manifest['custom_complete_va'], manifest['custom_marker_va'] + 1)
        image = candidate.read_bytes()

        def instructions(name):
            block = next(b for b in manifest['blocks'] if b['name'] == name)
            start = manifest['code_offset'] + block['va'] - manifest['code_va']
            return list(Cs(CS_ARCH_ARM64, CS_MODE_ARM).disasm(
                image[start:start + block['size']], block['va']))

        # Enable SoloMode as soon as the custom marker is set. The local
        # server lifecycle produces the completion latch, so waiting for it
        # here would deadlock. The Burst readiness registry guards spawn prep.
        for name in ('custom_local_combat_matching', 'custom_local_spawn_matching'):
            ops = [(i.mnemonic, i.op_str) for i in instructions(name)]
            self.assertNotIn(('ldrb', 'w9, [x8, #1]'), ops)
            self.assertEqual(sum(1 for op in ops if op == ('ldrb', 'w9, [x8]')), 1)
            self.assertIn('cbnz', [m for m, _ in ops])
            self.assertTrue(any(m == 'bl' for m, _ in ops))

        # The latch hook must be a plain B (no BL) that replays the prologue.
        latch = instructions('custom_matching_complete')
        self.assertTrue(any(i.mnemonic == 'cbz' for i in latch))
        self.assertFalse(any(i.mnemonic in ('bl', 'blr') for i in latch))
        self.assertEqual(latch[-1].mnemonic, 'b')
        self.assertEqual(latch[-1].op_str, '#0x8502414')

        practice = instructions('custom_warmup_practice_team')
        self.assertEqual([(i.mnemonic, i.op_str) for i in practice[2:]],
                         [('ldrb', 'w17, [x16]'),
                          ('cbz', f'w17, #{practice[-2].address:#x}'),
                          ('ldrb', 'w17, [x16, #1]'),
                          ('cbnz', f'w17, #{practice[-2].address:#x}'),
                          ('mov', 'w0, #0xff'),
                          ('strb', 'w0, [x20, #0x10]'),
                          ('b', '#0xe10fc48')])

    def test_ready_flow_keeps_native_matching_presentation(self):
        candidate = Path(self.temp.name) / 'presentation.so'
        with contextlib.redirect_stdout(io.StringIO()):
            build(self.source, candidate, exc_entry=True, ready_flow=True)
        manifest = json.loads(candidate.with_suffix('.json').read_text())
        image = candidate.read_bytes()
        block = next(b for b in manifest['blocks']
                     if b['name'] == 'custom_local_matching_sequence')
        start = manifest['code_offset'] + block['va'] - manifest['code_va']
        instructions = [(i.mnemonic, i.op_str)
                        for i in Cs(CS_ARCH_ARM64, CS_MODE_ARM).disasm(
                            image[start:start + block['size']], block['va'])]
        # The matching sequence must report non-solo so the client runs its
        # native warmup/waiting presentation; only the combat/spawn sites use
        # the local solo lifecycle.
        self.assertIn(('mov', 'w0, #0'), instructions)
        self.assertNotIn(('mov', 'w0, #1'), instructions)
        self.assertIn(('ret', ''), instructions)
        self.assertEqual(instructions[-1], ('b', '#0xe11a0b8'))

    def test_ready_trace_rejects_uninstrumented_manifest_without_memory_read(self):
        maps = '700000000000-700007000000 r--p 00000000 00:00 0 /libil2cpp.so\n'
        with patch.object(sys, 'argv', ['probe', '--pid', '123', '--ready-trace',
                                       '--manifest', str(self.baseline.with_suffix('.json'))]), \
                patch.object(probe_battle_runtime, 'shell', return_value=maps), \
                patch.object(probe_battle_runtime, 'read') as reader:
            with self.assertRaisesRegex(ValueError, 'no ready-flow trace'):
                probe_battle_runtime.main()
            reader.assert_not_called()

    def test_waiting_trace_preserves_native_entry_instructions(self):
        candidate = Path(self.temp.name) / 'waiting.so'
        with contextlib.redirect_stdout(io.StringIO()):
            build(self.source, candidate, exc_entry=True, ready_flow=True, waiting_trace=True)
        manifest = json.loads(candidate.with_suffix('.json').read_text())
        image = candidate.read_bytes()
        guarded = {'client_loop_init', 'server_loop_init', 'client_setup_start',
                   'client_dive_end', 'matching_cockpit_open',
                   'matching_cockpit_close', 'input_action_mask'}
        self.assertEqual(len(manifest['waiting_records']), 18)
        self.assertEqual({record['name'] for record in manifest['waiting_records']
                          if record['name'] in guarded}, guarded)
        self.assertTrue(manifest['waiting_sequence_va'])
        for record in manifest['waiting_records']:
            block = next(b for b in manifest['blocks'] if b['name'] == 'waiting_trace_' + record['name'])
            start = manifest['code_offset'] + block['va'] - manifest['code_va']
            instructions = list(Cs(CS_ARCH_ARM64, CS_MODE_ARM).disasm(
                image[start:start + block['size']], block['va']))
            if record['name'] in guarded:
                self.assertTrue(any(i.mnemonic == 'cbz' for i in instructions))
            self.assertEqual(instructions[-1].mnemonic, 'b')
            offset = int(instructions[-1].op_str.removeprefix('#'), 16) - 0x4000 - 4
            patch_record = next(p for p in manifest['patches'] if int(p['offset'], 16) == offset)
            self.assertEqual(bytes(instructions[-2].bytes).hex(), patch_record['before'])
            self.assertFalse(any(i.mnemonic in ('bl', 'blr') for i in instructions))

    def test_hud_open_hooks_initialization_and_dive_end(self):
        candidate = Path(self.temp.name) / 'hud.so'
        with contextlib.redirect_stdout(io.StringIO()):
            build(self.source, candidate, ready_flow=True, waiting_trace=True, hud_open=True)
        manifest = json.loads(candidate.with_suffix('.json').read_text())
        image = candidate.read_bytes()
        self.assertTrue(manifest['hud_open'])
        self.assertTrue(manifest['hud_ctrl_va'])
        self.assertTrue(manifest['hud_state_va'])
        entries = {int(p['offset'], 16) for p in manifest['patches'] if p.get('entry')}
        self.assertIn(0x89cd448, entries)
        self.assertIn(0x8946d3c, entries)
        # The behavior hooks replace the two trace entries at the same entries.
        diagnostics = {int(p['offset'], 16) for p in manifest['patches'] if p.get('diagnostic')}
        self.assertNotIn(0x89cd448, diagnostics)
        self.assertNotIn(0x8946d3c, diagnostics)
        for name, replay in (
                ('custom_hud_capture', 'sub sp, sp, #0x70'),
                ('custom_hud_show', 'str x30, [sp, #-0x30]!')):
            block = next(b for b in manifest['blocks'] if b['name'] == name)
            start = manifest['code_offset'] + block['va'] - manifest['code_va']
            instructions = [(i.mnemonic, i.op_str) for i in Cs(
                CS_ARCH_ARM64, CS_MODE_ARM).disasm(
                    image[start:start + block['size']], block['va'])]
            self.assertIn(replay, [f'{m} {o}' for m, o in instructions])
            self.assertEqual(instructions[-1][0], 'b')


if __name__ == '__main__':
    unittest.main()
