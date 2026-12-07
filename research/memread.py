"""Read game process memory through adb root (read-only).

Usage: python -I research/memread.py <pid> <hexaddr> <count> [--str]
Decodes: bytes hex, and if --str prints UTF-16LE strings (Il2CppString layout).
"""
import subprocess, sys

ADB = r"C:/Program Files/Netease/MuMuPlayer/nx_main/adb.exe"
DEV = "127.0.0.1:16416"


def read(pid, addr, count):
    cmd = (
        f'echo "dd if=/proc/{pid}/mem bs=1 skip={addr} count={count} 2>/dev/null" '
        f'> /data/local/tmp/rd.sh; su -c "sh /data/local/tmp/rd.sh" | od -An -tx1'
    )
    out = subprocess.run([ADB, "-s", DEV, "shell", cmd], capture_output=True, text=True).stdout
    data = bytes(int(b, 16) for b in out.split())
    return data


def main():
    pid = int(sys.argv[1])
    addr = int(sys.argv[2], 0)
    count = int(sys.argv[3])
    data = read(pid, addr, count)
    print(f"addr=0x{addr:x} n={len(data)}")
    print("hex:", data.hex())
    # interpret as 64-bit pointers
    for i in range(0, len(data) - 7, 8):
        v = int.from_bytes(data[i:i + 8], "little")
        print(f"  +0x{i:02x}: 0x{v:016x}")
    if "--str" in sys.argv and len(data) >= 20:
        ln = int.from_bytes(data[16:20], "little")
        s = data[20:20 + 2 * ln].decode("utf-16-le", "replace")
        print(f"  Il2CppString len={ln} value={s!r}")


if __name__ == "__main__":
    main()
