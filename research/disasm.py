#!/usr/bin/env python3
"""Disassemble a region of libil2cpp.so.

NOTE: the RVAs in dump/cs (Il2CppDumper output for this build) are already
file offsets into extract/libil2cpp.so (verified: SslVerifier.Validation
RVA 0x90F6C94 is exactly where the patched prologue lives), so seek directly.
"""
import argparse
import struct
from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM

import os

SO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "extract", "libil2cpp.so")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('start', type=lambda value: int(value, 0))
    parser.add_argument('length', type=lambda value: int(value, 0))
    parser.add_argument('--lib', default=SO, help='Library to inspect, including patched builds')
    parser.add_argument('--virtual', action='store_true',
                        help='Display ELF virtual addresses and correct PC-relative targets')
    args = parser.parse_args()
    start, length = args.start, args.length
    address = start
    with open(args.lib, "rb") as f:
        if args.virtual:
            header = f.read(64)
            if header[:6] != b'\x7fELF\x02\x01':
                raise ValueError('expected a little-endian ELF64 library')
            phoff = struct.unpack_from('<Q', header, 32)[0]
            phsize, phcount = struct.unpack_from('<HH', header, 54)
            for index in range(phcount):
                f.seek(phoff + index * phsize)
                kind, _flags, offset, va, _pa, size, _memsize, _align = struct.unpack('<II6Q', f.read(56))
                if kind == 1 and offset <= start and start + length <= offset + size:
                    address = va + start - offset
                    break
            else:
                raise ValueError('requested region is not contained in one ELF load segment')
        f.seek(start)
        code = f.read(length)
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    md.detail = False
    for ins in md.disasm(code, address):
        print(f"{ins.address:08x}: {ins.mnemonic}\t{ins.op_str}")


if __name__ == "__main__":
    main()
