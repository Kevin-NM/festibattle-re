"""Read fixed-build server spawn/character data; never call or write game code."""
import argparse
import json
from pathlib import Path
import struct
import time

import probe_battle_runtime as runtime


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--serial', required=True)
    parser.add_argument('--manifest', required=True, type=Path)
    parser.add_argument('--output', type=Path,
                        help='save derived entity/HP/position evidence, not raw memory')
    args = parser.parse_args()
    started = time.time()
    runtime.PREFIX[2] = args.serial
    pid = int(runtime.shell('pidof jp.colopl.gvg').strip())
    maps = runtime.shell(f'su 0 cat /proc/{pid}/maps').splitlines()
    base = next(int(line.split('-')[0], 16) for line in maps
                if line.endswith('/libil2cpp.so') and line.split()[2] == '00000000'
                and 110_000_000 < int(line.split('-')[1].split()[0], 16)
                - int(line.split('-')[0], 16) < 125_000_000)
    burst = next(int(line.split('-')[0], 16) for line in maps
                 if line.endswith('/lib_burst_generated.so')
                 and line.split()[2] == '00000000')
    trace_va = json.loads(args.manifest.read_text())['ready_trace_va']
    trace = runtime.read(pid, base + trace_va, 80)
    state, system = struct.unpack_from('<QQ', trace, 48)
    if not state or not system:
        raise ValueError('ready trace has no live transform system')
    pages = {}

    def prefetch(addresses):
        # One ADB round-trip per batch, rather than one per empty archetype.
        pending = sorted({address & ~4095 for address in addresses} - pages.keys())
        for start in range(0, len(pending), 48):
            batch = pending[start:start + 48]
            commands = '; '.join(f'dd if=/proc/{pid}/mem bs=4096 skip={page // 4096} '
                                 'count=1 2>/dev/null' for page in batch)
            result = runtime.subprocess.run(runtime.PREFIX +
                                            ['exec-out', 'su', '0', 'sh', '-c',
                                             commands],
                                            capture_output=True, timeout=30)
            if result.returncode or len(result.stdout) != 4096 * len(batch):
                raise ValueError(f'batch rejected: status={result.returncode}, '
                                 f'bytes={len(result.stdout)}/{4096 * len(batch)}, '
                                 f'stderr={result.stderr.decode(errors="replace")[:300]!r}')
            for index, page in enumerate(batch):
                pages[page] = result.stdout[index * 4096:(index + 1) * 4096]

    def read(address, count):
        if address <= 0 or count < 0 or count > 1_000_000:
            raise ValueError('invalid read span')
        result = bytearray()
        while count:
            page, offset = address & ~4095, address & 4095
            if page not in pages:
                pages[page] = runtime.read(pid, page, 4096)
            size = min(count, 4096 - offset)
            result.extend(pages[page][offset:offset + size])
            address += size
            count -= size
        return bytes(result)

    u64 = lambda address: struct.unpack('<Q', read(address, 8))[0]
    i32 = lambda address: struct.unpack('<i', read(address, 4))[0]
    u32 = lambda address: struct.unpack('<I', read(address, 4))[0]
    type_cells = {'hp': 0x61a4e30, 'team': 0x61a5d60,
                  'transform': 0x61a83f0, 'spawn': 0x61a61a0,
                  'combat': 0x61a4460,
                  'entity': 0x61a7b30}
    types = {name: u32(u64(burst + cell)) for name, cell in type_cells.items()}
    per_chunk = u64(u64(burst + 0x61a3170))
    chunk_store = u64(burst + 0x61a3150)
    owner = u64(state + 0x28)
    impl = u64(state + 0xb0)
    net_statics = u64(u64(u64(base + 0x10f53aa0)) + 0xb8)
    server_world = u64(net_statics + 8)
    if not server_world or not owner or not impl or u64(server_world + 0x28) != impl:
        raise ValueError('trace no longer belongs to the active server World')
    print('pid', pid, 'world_impl', hex(impl), 'types', types, flush=True)
    report = {'pid': pid, 'world_impl': hex(impl), 'started_unix': started,
              'atomic': False, 'queries': {}}
    identities = []
    manager = u64(u64(u64(base + 0x10fa7080)) + 0xb8)
    names, name_count, name_capacity = struct.unpack('<Qii', read(manager + 0x60, 16))
    if not names or not 0 <= name_count <= name_capacity <= 100_000:
        raise ValueError('invalid component name table')
    name_headers = read(names, name_count * 24)
    component_names = {}

    for label, field in (('spawn', 0x118), ('character', 0x128)):
        rows = []
        query = u64(system + field)
        data = u64(query + 8)
        if any(u32(query + off) for off in (0x14, 0x28, 0x34)) or read(data + 0x98, 1) != b'\0':
            raise ValueError('filtered/enableable query unsupported by raw reader')
        header = u64(data + 0x60)
        matching, length, capacity = struct.unpack('<Qii', read(header, 16))
        if not 0 <= length <= capacity <= 100_000:
            raise ValueError('invalid matching archetype list')
        total = 0
        matches = [item[0] for item in struct.iter_unpack('<Q', read(matching, length * 8))]
        prefetch(matches)
        archetypes = [u64(match) for match in matches]
        prefetch(address for arch in archetypes for address in (arch, arch + 0x13f))
        for archetype in archetypes:
            if i32(archetype + 0xa0) == 0:
                continue
            if u64(archetype + 0x138) != owner:
                raise ValueError('archetype belongs to a different World')
            count = i32(archetype + 0xa8)
            if not 0 < count < 4096:
                raise ValueError('invalid archetype type count')
            type_ids = struct.unpack('<' + 'I' * count, read(u64(archetype + 0x70), count * 4))
            unknown = {type_id & 8191 for type_id in type_ids} - component_names.keys()
            if any(type_id >= name_count for type_id in unknown):
                raise ValueError('component index outside name table')
            headers = {type_id: struct.unpack_from('<Qi', name_headers, type_id * 24)
                       for type_id in unknown}
            if any(not ptr or not 0 < length <= 1024 for ptr, length in headers.values()):
                raise ValueError('invalid component name')
            prefetch(address for ptr, length in headers.values()
                     for address in (ptr, ptr + length - 1))
            for type_id, (ptr, length) in headers.items():
                component_names[type_id] = read(ptr, length).split(b'\0', 1)[0].decode('utf-8')
            offsets = struct.unpack('<' + 'i' * count, read(u64(archetype + 0xe0), count * 4))
            sizes = struct.unpack('<' + 'H' * count, read(u64(archetype + 0xe8), count * 2))
            chunks, chunk_capacity, chunk_count = struct.unpack('<Qii', read(archetype, 16))
            if not 0 <= chunk_count <= chunk_capacity < 100_000:
                raise ValueError('invalid chunk list')
            for chunk_row, (chunk,) in enumerate(struct.iter_unpack('<I', read(chunks, chunk_count * 4))):
                if not 0 < chunk < 0x100000:
                    raise ValueError('invalid chunk index')
                arch, entity_count, index = struct.unpack('<Qii', read(per_chunk + 16 * chunk, 16))
                if arch != archetype or index != chunk_row or not 0 <= entity_count <= i32(archetype + 0xa4):
                    raise ValueError('unstable chunk identity/count')
                identities.append((per_chunk + 16 * chunk, struct.pack('<Qii', arch, entity_count, index)))
                mega = u64(chunk_store + 8 * (chunk >> 6))
                if not mega:
                    raise ValueError('unallocated chunk block')
                chunk_address = mega + 0x4000 * (chunk & 63)
                chunk_data = read(chunk_address, 0x4000)
                for row in range(entity_count):
                    values = {}
                    if label == 'character':
                        # Presence is not enablement; never infer enabled tag state here.
                        values['ai_component_presence'] = [component_names[type_id & 8191]
                            for type_id in type_ids if any(token in component_names[type_id & 8191]
                                for token in ('BehaviourTree', 'Sandbag', 'OperationComponent',
                                              'PlayerControlledState', 'BehaviourPlayerCommand'))]
                    for name, type_id in types.items():
                        if type_id not in type_ids:
                            continue
                        slot = type_ids.index(type_id)
                        offset, size = offsets[slot], sizes[slot]
                        start = 0x40 + offset + size * row
                        if not 0 <= start <= start + size <= len(chunk_data):
                            raise ValueError('component outside chunk')
                        raw = chunk_data[start:start + size]
                        if name == 'hp' and size == 8:
                            values[name] = struct.unpack('<fi', raw)
                        elif name == 'team' and size in (1, 4):
                            values[name] = int.from_bytes(raw, 'little')
                        elif name == 'entity' and size == 8:
                            values[name] = struct.unpack('<ii', raw)
                            identities.append((chunk_address + start, raw))
                        elif name == 'transform' and size == 32:
                            values['position'] = struct.unpack_from('<3f', raw)
                        elif name == 'spawn' and size == 32:
                            values['spawn_team'] = struct.unpack_from('<i', raw)[0]
                            values['spawn_position'] = struct.unpack_from('<3f', raw, 4)
                        elif name == 'combat' and size >= 0x25:
                            values['player_entity'] = struct.unpack_from('<ii', raw)
                            values['setup_id'] = struct.unpack_from('<i', raw, 0x10)[0]
                            values['is_ai'] = bool(raw[0x18])
                            values['user_hash'] = struct.unpack_from('<i', raw, 0x14)[0]
                            if raw[0x18] not in (0, 1) or values['player_entity'][1] <= 0:
                                raise ValueError('unstable combat identity')
                            identities.append((chunk_address + start, raw))
                    print(label, values, flush=True)
                    rows.append(values)
                    total += 1
        print(label, 'total', total, flush=True)
        report['queries'][label] = rows
    pages.clear()
    prefetch(address for ptr, raw in identities for address in (ptr, ptr + len(raw) - 1))
    if any(read(ptr, len(raw)) != raw for ptr, raw in identities):
        raise ValueError('entity/chunk identity changed during non-atomic snapshot; discard')
    fresh = runtime.read(pid, state + 0xb0, 8)
    if struct.unpack('<Q', fresh)[0] != impl:
        raise ValueError('World changed during non-atomic snapshot')
    if struct.unpack('<Q', runtime.read(pid, net_statics + 8, 8))[0] != server_world:
        raise ValueError('active server World changed during snapshot')
    report['finished_unix'] = time.time()
    if args.output:
        args.output.write_text(json.dumps(report, indent=2, allow_nan=False), encoding='utf-8')
        print('derived_evidence', args.output, flush=True)


if __name__ == '__main__':
    main()
