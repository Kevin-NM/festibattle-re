"""Check that a custom library preserves original code/data at original VAs.

Usage: python research/check_custom_battle_layout.py original.so patched.so
Only the listed instruction replacements, ELF headers and appended RX/BSS
space may differ. This does not establish runtime gameplay correctness.
"""
import hashlib
import json
from pathlib import Path
import struct
import sys


def headers(blob):
    start = struct.unpack_from('<Q', blob, 32)[0]
    size, count = struct.unpack_from('<HH', blob, 54)
    return [struct.unpack_from('<IIQQQQQQ', blob, start + size * i)
            for i in range(count)], start + size * count


def main(source, destination):
    old, new = source.read_bytes(), destination.read_bytes()
    manifest = json.loads(destination.with_suffix('.json').read_text())
    assert hashlib.sha256(old).hexdigest() == manifest['source_sha256']
    assert hashlib.sha256(new).hexdigest() == manifest['output_sha256']
    before, header_end = headers(old)
    after, _ = headers(new)
    assert len(before) == len(after)
    patches = {int(p['offset'], 16): p for p in manifest['patches']}
    fixed = {int(f['offset'], 16): f for f in manifest.get('fixed_blocks', [])}
    checked = 0
    for a, b in zip(before, after):
        assert a[:2] == b[:2]  # segment types/permissions
        assert a[3:5] == b[3:5]  # virtual/physical addresses
        assert a[7] == b[7]  # alignment
        if a[0] != 1:
            continue
        assert b[2] % 4096 == b[3] % 4096
        expected = bytearray(old[a[2]:a[2] + a[5]])
        for offset, block in fixed.items():
            if a[2] <= offset < a[2] + a[5]:
                pos = offset - a[2]
                size = block['size']
                assert expected[pos:pos + size] == b'\0' * size, \
                    f'fixed block at {offset:x} does not replace zero padding'
                expected[pos:pos + size] = new[b[2] + pos:b[2] + pos + size]
        for offset, patch in patches.items():
            if a[2] <= offset < a[2] + a[5]:
                pos = offset - a[2]
                assert expected[pos:pos + 4].hex() == patch['before']
                expected[pos:pos + 4] = bytes.fromhex(patch['after'])
                checked += 1
        # Program headers legitimately describe the added RX/BSS space.
        start = max(0, header_end - a[2]) if a[2] == 0 else 0
        assert new[b[2] + start:b[2] + a[5]] == expected[start:]
        assert b[5] >= a[5] and b[6] >= a[6]
    assert checked == len(patches)
    loads = [h for h in after if h[0] == 1]
    for a, b in zip(loads, loads[1:]):
        assert (a[3] + a[6] + 4095) // 4096 * 4096 <= b[3] // 4096 * 4096
    marker = manifest['custom_marker_va']
    assert any(h[1] & 2 and h[3] <= marker < h[3] + h[6] for h in loads)
    print(f'PASS: {len(loads)} LOAD segments retain original VAs/data; '
          f'{checked} listed instruction patches; no page overlap; RW marker mapped')


if __name__ == '__main__':
    main(Path(sys.argv[1]), Path(sys.argv[2]))
