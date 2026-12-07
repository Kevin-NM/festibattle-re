"""Read-only managed battle-state probe for the local rooted MuMu instance.

No game memory is written. Only type names, addresses and battle state fields
are printed; raw process memory is not saved. --systems works on exc4 without
instrumentation. Loop-pointer diagnostics require --diagnostics in the build.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess
import time

ADB = r'C:\Program Files\Netease\MuMuPlayer\nx_main\adb.exe'
PREFIX = [ADB, '-s', '127.0.0.1:16416']


def shell(command):
    return subprocess.check_output(PREFIX + ['shell', command], text=True)


def read(pid, addr, count):
    if not addr:
        raise ValueError('null pointer')
    start = addr & ~4095
    pages = (addr - start + count + 4095) // 4096
    result = subprocess.run(PREFIX + ['exec-out', 'su', '0', 'dd',
                            f'if=/proc/{pid}/mem', 'bs=4096',
                            f'skip={start // 4096}', f'count={pages}'],
                            capture_output=True, timeout=20)
    blob = result.stdout[addr - start:addr - start + count]
    if len(blob) != count or blob.startswith(b'dd:'):
        raise ValueError(f'unreadable memory at {addr:x}')
    return blob


def verify_library(pid, base, path):
    manifest = json.loads(path.with_suffix('.json').read_text(encoding='utf-8'))
    image = path.read_bytes()
    if hashlib.sha256(image).hexdigest() != manifest['output_sha256']:
        raise ValueError('reference library does not match its manifest')
    header = struct.unpack_from('<16sHHIQQQIHHHHHH', image)
    segments = [struct.unpack_from('<IIQQQQQQ', image, header[5] + n * header[9])
                for n in range(header[10])]

    def compare(offset, count, label):
        segment = next(s for s in segments if s[0] == 1 and
                       s[2] <= offset and offset + count <= s[2] + s[5])
        address = segment[3] + offset - segment[2]
        actual = read(pid, base + address, count)
        if actual != image[offset:offset + count]:
            raise ValueError(f'loaded code mismatch: {label}, file {offset:#x}, VA {address:#x}')

    for patch in manifest['patches']:
        compare(int(patch['offset'], 16), len(bytes.fromhex(patch['after'])), 'patch')
    for block in manifest['blocks']:
        segment = next(s for s in segments if s[0] == 1 and
                       s[3] <= block['va'] < s[3] + s[5])
        compare(segment[2] + block['va'] - segment[3], block['size'], block['name'])
    for block in manifest.get('fixed_blocks', []):
        compare(int(block['offset'], 16), block['size'], block['name'])
    print('loaded_code_verified', path.name, 'sha256', manifest['output_sha256'],
          'patches', len(manifest['patches']), 'blocks', len(manifest['blocks']), flush=True)


def probe_systems(pid, base, pattern, query_details=False, dispatch=False, address_maps=()):
    # Build-specific layouts verified against the dump and baseline native code.
    # Never invoke managed methods or materialize unresolved metadata tokens.
    pages = {}

    def snapshot(addr, count):
        result = bytearray()
        while count:
            page, offset = addr & ~4095, addr & 4095
            if page not in pages:
                pages[page] = read(pid, page, 4096)
            size = min(count, 4096 - offset)
            result.extend(pages[page][offset:offset + size])
            addr += size
            count -= size
        return bytes(result)

    def u64(addr):
        return struct.unpack('<Q', snapshot(addr, 8))[0]

    def list_header(addr):
        ptr, length, capacity = struct.unpack('<Qii', snapshot(addr, 16))
        if not 0 <= length <= capacity <= 100_000 or (length and not ptr):
            raise ValueError(f'invalid native list at {addr:#x}')
        return ptr, length

    def statics(cell, expected):
        indirect = u64(base + cell)
        if not indirect or indirect & 1:
            raise ValueError(f'{expected} metadata cell is unresolved: {indirect:#x}')
        klass = u64(indirect)
        name = snapshot(u64(klass + 0x10), 100).split(b'\0', 1)[0].decode()
        if name != expected:
            raise ValueError(f'metadata identity mismatch: {name!r} != {expected!r}')
        return u64(klass + 0xb8)

    registry = None
    if dispatch:
        def location(pointer):
            for lo, hi, perm, file_offset, name in address_maps:
                if lo <= pointer < hi:
                    return {'map': name, 'permission': perm,
                            'file_offset': hex(pointer - lo + file_offset)}
            return {'map': '<unmapped>'}

        try:
            compiler = statics(0x10f62590, 'BurstCompiler')
            helper = statics(0x11033250, 'BurstCompilerHelper')
            enabled = snapshot(compiler, 1)[0]
            generated = snapshot(helper + 8, 1)[0]
            print('burst_compiler_enabled', enabled, 'burst_generated', generated,
                  'managed_get_IsEnabled', bool(enabled and generated), flush=True)
        except ValueError as exc:
            print('burst_enabled_state_unavailable', str(exc), flush=True)
        try:
            storage = statics(0x10f68a38, 'SystemBaseRegistry')
            registry = u64(storage)
            table, registry_count = list_header(registry + 0x10)
            print('system_registry', hex(registry), 'delegate_table', hex(table),
                  'entries', registry_count, flush=True)
        except ValueError as exc:
            print('system_registry_unavailable', str(exc), flush=True)
            registry = None
        for cell, name in ((0x10ff6a40, '__codegen__OnUpdate_000004A4$BurstDirectCall'),
                           (0x10ff8ec8, '__codegen__OnUpdate_0000329C$BurstDirectCall')):
            try:
                pointer = u64(statics(cell, name))
                print('burst_direct_call', name, hex(pointer), location(pointer), flush=True)
            except ValueError as exc:
                print('burst_direct_call_unavailable', name, str(exc), flush=True)

    net = statics(0x10f53aa0, 'NetCodeHelper')
    worlds = [('server', u64(net + 8)), ('client', u64(net + 0x10))]
    world_statics = statics(0x10f8e040, 'World')
    all_worlds = u64(world_statics)
    array = u64(all_worlds + 0x10) if all_worlds else 0
    count = struct.unpack('<i', snapshot(all_worlds + 0x18, 4))[0] if all_worlds else 0
    if not 0 <= count <= 128:
        raise ValueError('invalid World.All count')
    for n in range(count):
        world = u64(array + 0x20 + n * 8)
        if world and world not in {ptr for _, ptr in worlds}:
            worlds.append((f'all[{n}]', world))
    print('pid', pid, 'image_base', hex(base), 'worlds',
          {label: hex(world) for label, world in worlds}, flush=True)
    database = u64(statics(0x10fb40b8, 'InGameDatabase'))
    data = u64(database + 0x10) if database else 0
    if data:
        print('game_data', hex(data), 'solo', snapshot(data + 0x108, 1)[0],
              'play_mode', snapshot(data + 0x140, 1)[0], 'random_seed',
              struct.unpack('<I', snapshot(data + 0x16c, 4))[0],
              'custom_marker', snapshot(base + 0x11bfed60, 1)[0], flush=True)
    if not any(world for _, world in worlds):
        if dispatch:
            return
        raise ValueError('no battle world exists; enter a battle before probing systems')
    manager = statics(0x10fa7080, 'TypeManager')
    component_names, component_count = list_header(manager + 0x60)

    def component_name(index):
        index &= 8191
        if index >= component_count:
            raise ValueError(f'component index {index} exceeds {component_count}')
        ptr, length = struct.unpack('<Qi', snapshot(component_names + index * 24, 12))
        if not ptr or not 0 < length <= 1024:
            return f'<component {index}>'
        return snapshot(ptr, length).split(b'\0', 1)[0].decode('utf-8', 'replace')

    def describe_query(query):
        data = u64(query + 8)
        required, count = struct.unpack('<Qi', snapshot(data, 12))
        if not 0 <= count <= 1024:
            raise ValueError('invalid query component count')
        types = []
        for type_index, access in struct.iter_unpack('<II', snapshot(required, count * 8)):
            types.append((component_name(type_index), access, hex(type_index)))
        matching, count = list_header(u64(data + 0x60))
        total = 0
        for (match,) in struct.iter_unpack('<Q', snapshot(matching, count * 8)):
            archetype = u64(match)
            entities = struct.unpack('<i', snapshot(archetype + 0xa0, 4))[0]
            if not 0 <= entities <= 10_000_000:
                raise ValueError(f'invalid archetype entity count {entities}; discard live snapshot')
            total += entities
        print('  required_query', hex(query), 'types', types,
              'matching_archetypes', count, 'unfiltered_entities', total,
              '(not enabled/filter-adjusted)', flush=True)

    names_ptr, names_count = list_header(manager + 0x160)
    names_blob = snapshot(names_ptr, names_count * 24)
    matcher = re.compile(pattern)
    names = {}
    for index in range(names_count):
        ptr, length = struct.unpack_from('<Qi', names_blob, index * 24)
        if not ptr or not 0 < length <= 1024:
            continue
        name = snapshot(ptr, length).split(b'\0', 1)[0].decode('utf-8', 'replace')
        names[index] = name
    targets = ('PrepareCharacterToReadySystem', 'TeamDataUpdateSystem',
               'CombatCharacterPrepareForBattleSystem', 'CombatCharacterPrepareTransformSystem',
               'CombatCharacterSetInitialTransformSystem')
    for label, world in worlds:
        if not world:
            continue
        impl = u64(world + 0x28)
        if not impl:
            print(label, 'disposed_during_snapshot', hex(world), flush=True)
            continue
        world_name = u64(world + 0x30)
        length = struct.unpack('<i', snapshot(world_name + 0x10, 4))[0]
        if not 0 <= length <= 1024:
            raise ValueError('invalid world name length')
        print(label, 'name', snapshot(world_name + 0x14, length * 2).decode('utf-16-le'),
              'impl', hex(impl), 'sequence', u64(impl + 0x58), flush=True)
        leaves = u64(impl + 0x28)
        leaf_blob = snapshot(leaves, 64 * 0x290)
        found, allocated = set(), 0
        for leaf in range(64):
            free, states = struct.unpack_from('<QQ', leaf_blob, leaf * 0x290)
            if free == 0xffffffffffffffff:
                continue
            state_blob = snapshot(states, 64 * 0xe8)
            for slot in range(64):
                if free & (1 << slot):
                    continue
                allocated += 1
                offset = slot * 0xe8
                index = struct.unpack_from('<I', state_blob, offset + 0x40)[0] & 0x7ffffff
                if index not in names:
                    continue
                name = names[index]
                found.add(name)
                if not matcher.search(name):
                    continue
                system = struct.unpack_from('<Q', state_blob, offset)[0]
                flags = struct.unpack_from('<I', state_blob, offset + 0x18)[0]
                version = struct.unpack_from('<I', state_blob, offset + 0x30)[0]
                required = struct.unpack_from('<i', state_blob, offset + 0xa0)[0]
                print(label, name, 'index', index, 'state', hex(states + offset),
                      'system', hex(system), 'flags', hex(flags),
                      'last_version', version, 'required_queries', required, flush=True)
                if dispatch and registry:
                    meta = struct.unpack_from('<i', state_blob, offset + 0xc8)[0]
                    if not 0 <= meta < registry_count:
                        raise ValueError(f'invalid system delegate index {meta}')
                    entry = snapshot(table + meta * 0x98, 0x98)
                    burst, managed, defeat = (struct.unpack_from('<Q', entry, field)[0]
                                               for field in (8, 0x38, 0x68))
                    present, burst_bits = struct.unpack_from('<HH', entry, 0x90)
                    print('  dispatch meta', meta, 'present_bits', hex(present),
                          'burst_bits', hex(burst_bits), 'update_burst', hex(burst),
                          location(burst), 'update_managed_handle', hex(managed),
                          'gc_defeat', hex(defeat), flush=True)
                if name == 'App.Server.PrepareCharacterToReadySystem' and system:
                    data = snapshot(system, 12)
                    print('  coordinator step', data[0], 'timer/wait',
                          struct.unpack_from('<2f', data, 4), flush=True)
                if query_details and required:
                    if not 0 <= required <= 1024:
                        raise ValueError('invalid required query count')
                    queries = struct.unpack_from('<Q', state_blob, offset + 0x98)[0]
                    for n in range(required):
                        describe_query(u64(queries + n * 16))
                if query_details and name == 'App.Server.CombatCharacterSetInitialTransformSystem':
                    for field in (0x118, 0x128, 0x138, 0x148):
                        print('  transform_query_field', hex(field), flush=True)
                        describe_query(u64(system + field))
        print(label, 'allocated_systems', allocated, 'preparation_presence',
              {target: 'App.Server.' + target in found for target in targets}, flush=True)
    current_worlds = struct.unpack('<QQ', read(pid, net + 8, 16))
    if current_worlds != tuple(world for _, world in worlds[:2]):
        raise ValueError('helper worlds changed during read; discard live snapshot')
    for cell in (0x10ff6668, 0x10ff6a48, 0x10f79170, 0x10f79178):
        indirect = u64(base + cell)
        value = u64(indirect) if indirect and not indirect & 1 else indirect
        print('metadata_cell', hex(cell), 'indirect', hex(indirect), 'value', hex(value),
              'unresolved' if value & 1 else 'resolved_or_null', flush=True)


def probe_ai_runner(pid, base):
    """Inspect the fixed-build server runner without invoking managed methods."""
    pages = {}

    def snapshot(address, count):
        result = bytearray()
        while count:
            page, offset = address & ~4095, address & 4095
            if page not in pages:
                pages[page] = read(pid, page, 4096)
            size = min(count, 4096 - offset)
            result.extend(pages[page][offset:offset + size])
            address += size
            count -= size
        return bytes(result)

    u64 = lambda address: struct.unpack('<Q', snapshot(address, 8))[0]
    cell = u64(base + 0x10ff6620)
    if not cell or cell & 1:
        raise ValueError('AI runner metadata cell is unresolved')
    klass = u64(cell)
    if not klass or klass & 1:
        raise ValueError('AI runner class is unresolved')
    name = snapshot(u64(klass + 0x10), 80).split(b'\0', 1)[0]
    namespace = snapshot(u64(klass + 0x18), 80).split(b'\0', 1)[0]
    if (namespace, name) != (b'App.Server', b'BehaviourTreeRunner'):
        raise ValueError('AI runner metadata identity mismatch')
    statics = u64(klass + 0xb8)
    runner = u64(statics) if statics else 0
    report = {'pid': pid, 'captured_unix': time.time(), 'atomic': False,
              'runner': hex(runner), 'entries': []}
    if runner:
        entries = u64(runner + 0x20)
        creating = struct.unpack('<i', snapshot(runner + 0x28, 4))[0]
        if not entries or not 0 <= creating <= 1024:
            raise ValueError('invalid AI runner state')
        array = u64(entries + 0x10)
        count, version = struct.unpack('<ii', snapshot(entries + 0x18, 8))
        if not array or not 0 <= count <= 1024 or u64(array + 0x18) < count:
            raise ValueError('invalid AI runner entry list')
        report.update(creating=creating, count=count)
        for world, index, entity_version, evaluator in struct.iter_unpack(
                '<QiiQ', snapshot(array + 0x20, count * 0x18)):
            if not world or not evaluator:
                raise ValueError('invalid AI runner entry')
            report['entries'].append({
                'world': hex(world), 'entity': [index, entity_version],
                'evaluator': hex(evaluator), 'tree': hex(u64(evaluator + 0x20)),
                'tick_count': struct.unpack('<i', snapshot(evaluator + 0x60, 4))[0],
                'context': hex(u64(evaluator + 0x68))})
        if read(pid, entries + 0x18, 8) != struct.pack('<ii', count, version):
            raise ValueError('AI runner list changed during non-atomic snapshot')
    if statics and struct.unpack('<Q', read(pid, statics, 8))[0] != runner:
        raise ValueError('AI runner changed during non-atomic snapshot')
    print('ai_runner', json.dumps(report), flush=True)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--serial', default=PREFIX[2],
                        help='ADB device serial (check adb devices after an emulator restart)')
    parser.add_argument('--pid', type=int)
    parser.add_argument('--prepare-details', action='store_true',
                        help='Read recorded prepare structs and their awaited sources')
    parser.add_argument('--systems', action='store_true',
                        help='Read existing world/system inventory, including uninstrumented exc4')
    parser.add_argument('--system-filter', default=r'Prepare|InitialTransform|TeamDataUpdate|InGame',
                        help='Regex for system type names printed by --systems')
    parser.add_argument('--query-details', action='store_true',
                        help='With --systems, show required component queries and unfiltered counts')
    parser.add_argument('--verify-lib', type=Path,
                        help='Compare loaded patch sites and code blocks to this library/manifest')
    parser.add_argument('--dispatch', action='store_true',
                        help='With --systems, inspect native registry and Burst update pointers')
    parser.add_argument('--ready-trace', action='store_true',
                        help='Read custom ready-flow counters using --manifest')
    parser.add_argument('--ai-runner', action='store_true',
                        help='Read server behaviour-tree entries and evaluator tick counters')
    parser.add_argument('--ai-output', type=Path,
                        help='With --ai-runner, save derived AI evidence, never raw memory')
    parser.add_argument('--waiting-trace', action='store_true',
                        help='Read custom matching lifecycle records using --manifest')
    parser.add_argument('--waiting-output', type=Path,
                        help='With --waiting-trace, save derived matching evidence')
    parser.add_argument('--manifest', type=Path,
                        default=Path('work/custom_battle/libil2cpp.debug.json'))
    args = parser.parse_args()
    if args.ai_output and not args.ai_runner:
        parser.error('--ai-output requires --ai-runner')
    if args.waiting_output and not args.waiting_trace:
        parser.error('--waiting-output requires --waiting-trace')
    PREFIX[2] = args.serial
    pid = args.pid or int(shell('pidof jp.colopl.gvg').strip())
    maps = shell(f'su 0 cat /proc/{pid}/maps').splitlines()
    entries = []
    for line in maps:
        fields = line.split()
        low, high = (int(x, 16) for x in fields[0].split('-'))
        entries.append((low, high, fields[1], int(fields[2], 16), ' '.join(fields[5:])))
    # Actual RO image mapping, excluding the native bridge's whole-file mirror.
    base = next(lo for lo, hi, perm, off, name in entries
                if name.endswith('/libil2cpp.so') and off == 0
                and 110_000_000 < hi - lo < 125_000_000)
    if args.verify_lib:
        verify_library(pid, base, args.verify_lib)
        if not (args.systems or args.ready_trace or args.ai_runner or args.waiting_trace):
            return
    if args.ai_runner:
        report = probe_ai_runner(pid, base)
        if args.ai_output:
            args.ai_output.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
        if not (args.systems or args.ready_trace or args.waiting_trace):
            return
    if args.waiting_trace:
        manifest = json.loads(args.manifest.read_text(encoding='utf-8'))
        if not manifest.get('waiting_trace_va'):
            raise ValueError('manifest has no waiting trace')
        u64 = lambda address: struct.unpack('<Q', read(pid, address, 8))[0]

        def text(address):
            return read(pid, address, 100).split(b'\0', 1)[0].decode('utf-8', 'replace')

        def class_name(obj):
            if not obj:
                return None
            klass = u64(obj)
            return text(u64(klass + 0x18)) + '.' + text(u64(klass + 0x10))

        report = {'pid': pid, 'captured_unix': time.time(), 'atomic': False, 'records': {}}
        for item in manifest['waiting_records']:
            obj, count, ordinal, arg = struct.unpack('<QIIQ', read(pid, base + item['va'], 24))
            row = {'self': hex(obj), 'count': count, 'last_ordinal': ordinal,
                   'last_arg1': hex(arg), 'class': class_name(obj)}
            if obj and item['name'].endswith('loop_init'):
                manager = u64(obj + 0x10)
                active = u64(manager + 0x30) if manager else 0
                row['active'] = class_name(active)
                if item['name'] == 'client_loop_init':
                    param = u64(obj + 0x18)
                    row['param_flags18_to58'] = read(pid, param + 0x18, 0x41).hex() if param else None
            if obj and item['name'] == 'client_setup_start':
                row['flags58_to60'] = read(pid, obj + 0x58, 9).hex()
            if obj and item['name'] == 'input_action_mask':
                row['current_mask'] = struct.unpack('<i', read(pid, obj + 0x10, 4))[0]
            report['records'][item['name']] = row
        sequence = u64(base + manifest['waiting_sequence_va'])
        report['sequence'] = hex(sequence)
        if sequence:
            report['sequence_class'] = class_name(sequence)
            report['sequence_flagsFC_to101'] = read(pid, sequence + 0xfc, 6).hex()
            manager = u64(sequence + 0x98)
            report['sequence_active'] = class_name(u64(manager + 0x30)) if manager else None
        print('waiting_trace', json.dumps(report), flush=True)
        if args.waiting_output:
            args.waiting_output.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
        if not (args.systems or args.ready_trace):
            return
    if args.ready_trace:
        manifest = json.loads(args.manifest.read_text())
        trace_va = manifest.get('ready_trace_va')
        if not isinstance(trace_va, int) or trace_va <= 0:
            raise ValueError('manifest has no ready-flow trace')
        trace = read(pid, base + trace_va, 80)
        fields = {name: struct.unpack_from('<I', trace, offset)[0]
                  for name, offset in (('registrations', 8), ('custom_calls', 12),
                                       ('blocked', 16), ('passed', 20),
                                       ('expected', 24), ('roster', 28), ('spawns', 32),
                                       ('issuer_calls', 64), ('issuer_original_reset', 68))}
        fields['step'] = trace[36]
        for name, offset in (('original_update', 0), ('coordinator', 40),
                             ('state', 48), ('transform_system', 56)):
            fields[name] = hex(struct.unpack_from('<Q', trace, offset)[0])
        marker_va = manifest.get('custom_marker_va')
        if isinstance(marker_va, int) and marker_va > 0:
            fields['custom_marker'] = read(pid, base + marker_va, 1)[0]
        complete_va = manifest.get('custom_complete_va')
        if isinstance(complete_va, int) and complete_va > 0:
            fields['custom_matching_complete'] = read(pid, base + complete_va, 1)[0]
        print('ready_flow_trace', fields, flush=True)
        if not args.systems:
            return
    if args.systems:
        probe_systems(pid, base, args.system_filter, args.query_details, args.dispatch, entries)
        return
    u64 = lambda ptr: struct.unpack('<Q', read(pid, ptr, 8))[0]
    text = lambda ptr: read(pid, ptr, 100).split(b'\0', 1)[0].decode('utf-8', 'replace')
    manifest = json.loads(args.manifest.read_text(encoding='utf-8'))
    debug_va = manifest.get('diagnostic_va')
    if not debug_va:
        raise ValueError('manifest has no diagnostic pointer area')
    client, param, server, from_matching, sequence = struct.unpack('<5Q', read(pid, base + debug_va, 40))
    object_name = lambda obj: text(u64(u64(obj) + 0x18)) + '.' + text(u64(u64(obj) + 0x10)) if obj else 'null'
    print('pid', pid, 'client', hex(client), 'server', hex(server), flush=True)
    if param:
        flags = read(pid, param + 0x18, 24)
        print('clientServer', flags[1], 'custom', flags[0x13], 'playMode', flags[0x15], flush=True)
    print('server fromMatchingSequence', from_matching, flush=True)
    print('prepare pending states (client, server)',
          struct.unpack('<2i', read(pid, base + debug_va + 48, 8)), flush=True)
    if sequence:
        flags = read(pid, sequence + 0xfc, 6)
        manager = u64(sequence + 0x98)
        print('matching_sequence', hex(sequence), 'flagsFC_to101', flags.hex(), flush=True)
        if manager:
            active = u64(manager + 0x30)
            print('matching active', hex(active), object_name(active), flush=True)
    for label, loop in (('client', client), ('server', server)):
        if not loop:
            continue
        manager = u64(loop + 0x10)
        print(label, 'loop', object_name(loop), 'manager', hex(manager), flush=True)
        if manager:
            for field, offset in (('root', 0x10), ('last', 0x18), ('active', 0x30)):
                state = u64(manager + offset)
                print(label, field, hex(state), object_name(state), flush=True)
    if args.prepare_details:
        state_ptrs = struct.unpack('<2Q', read(pid, base + debug_va + 64, 16))
        for label, ptr, await_offset in zip(('client', 'server'), state_ptrs, (0x40, 0x58)):
            if not ptr:
                continue
            pending = struct.unpack('<i', read(pid, ptr, 4))[0]
            print(label, 'prepare struct', hex(ptr), 'state', pending, flush=True)
            # A first synchronous call may record its temporary stack struct.
            # Only follow the recorded heap struct when its state still agrees.
            expected = struct.unpack('<i', read(pid, base + debug_va + 48 + (label == 'server') * 4, 4))[0]
            if pending < 0 or pending != expected:
                continue
            source = u64(ptr + await_offset)
            print(label, 'await source', hex(source), object_name(source), flush=True)
        # Return read-only helpers for interactive, narrowly scoped follow-up.
        return {'pid': pid, 'base': base, 'states': state_ptrs,
                'u64': u64, 'object_name': object_name}


if __name__ == '__main__':
    main()
