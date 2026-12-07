"""Print raw qwords at an ELF vaddr, resolving R_AARCH64_RELATIVE relocations.

Usage: python -I peek_reg.py <libil2cpp.so> <hex vaddr> [count]
"""
import struct
import sys
from pathlib import Path


def load(path):
    data = Path(path).read_bytes()
    phoff, = struct.unpack_from("<Q", data, 0x20)
    phnum, = struct.unpack_from("<H", data, 0x38)
    segs = []
    for i in range(phnum):
        p_type, _, off, vaddr, _, filesz, memsz, _ = struct.unpack_from("<IIQQQQQQ", data, phoff + i * 56)
        if p_type == 1:
            segs.append((vaddr, off, filesz, memsz))
    shoff, = struct.unpack_from("<Q", data, 0x28)
    shnum, = struct.unpack_from("<H", data, 0x3C)
    relocs = {}
    for i in range(shnum):
        sh = struct.unpack_from("<IIQQQQIIQQ", data, shoff + i * 64)
        if sh[1] == 4:  # SHT_RELA
            off, size = sh[4], sh[5]
            for j in range(size // 24):
                r_off, r_info, r_add = struct.unpack_from("<QQq", data, off + j * 24)
                if (r_info & 0xFFFFFFFF) == 1027:  # R_AARCH64_RELATIVE
                    relocs[r_off] = r_add
    return data, segs, relocs


def v2o(segs, va):
    for vaddr, off, filesz, _ in segs:
        if vaddr <= va < vaddr + filesz:
            return va - vaddr + off
    return None


def main():
    data, segs, relocs = load(sys.argv[1])
    va = int(sys.argv[2], 16)
    n = int(sys.argv[3]) if len(sys.argv) > 3 else 20
    for i in range(n):
        a = va + i * 8
        o = v2o(segs, a)
        raw, = struct.unpack_from("<Q", data, o)
        rel = relocs.get(a)
        print(f"{a:#x}: raw={raw:#018x}" + (f" reloc->{rel:#x}" if rel is not None else ""))


if __name__ == "__main__":
    main()
