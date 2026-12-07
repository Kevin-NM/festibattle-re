import struct, subprocess, sys

ADB = r'C:/Program Files/Netease/MuMuPlayer/nx_main/adb.exe'
SERIAL = 'emulator-5556'
PID = sys.argv[1] if len(sys.argv) > 1 else '21203'
SELF = int(sys.argv[2], 16) if len(sys.argv) > 2 else 0x79afc58c1d80

def read(addr, n):
    cmd = ["shell", f"su 0 dd if=/proc/{PID}/mem bs=1 skip={addr} count={n} 2>/dev/null"]
    return subprocess.run([ADB, '-s', SERIAL] + cmd, capture_output=True).stdout

blob = read(SELF, 0x2A0)
print('len', len(blob))
if len(blob) < 0x2A0:
    sys.exit(1)
klass = struct.unpack_from('<Q', blob, 0)[0]
print('klass', hex(klass))
def q(off): return struct.unpack_from('<Q', blob, off)[0]
def u32(off): return struct.unpack_from('<I', blob, off)[0]
for name, off in [('+0x98 playerUI', 0x98), ('+0xA0 teamMatesUI', 0xA0),
                  ('+0xB0 selfCharInfo', 0xB0), ('+0xB8 selfCharUnique', 0xB8),
                  ('+0x1A8 provider', 0x1A8), ('+0x1B0 clamp', 0x1B0)]:
    print(f'{name} = {q(off):#x}')
print('+0x1C0 u32 =', u32(0x1C0), 'field byte =', blob[0x1C0])
print('+0x208 byte =', blob[0x208], '+0x210/211/212 =', blob[0x210], blob[0x211], blob[0x212])
# if playerUI non-null, read its first 0x200 bytes
pw = q(0x98)
if pw:
    pb = read(pw, 0x1C0)
    print('playerUI len', len(pb), 'klass', hex(struct.unpack_from('<Q', pb, 0)[0]) if len(pb) >= 8 else 'n/a')
    if len(pb) >= 0x1C0:
        for off in range(0x10, 0x1C0, 8):
            v = struct.unpack_from('<Q', pb, off)[0]
            if v:
                print(f'  playerUI+{off:#04x} = {v:#x}')
