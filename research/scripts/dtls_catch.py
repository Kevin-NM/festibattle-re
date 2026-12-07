"""Route A prep: capture the client's full DTLS ClientHello and dissect it.

Binds a UDP port, saves the first full datagram raw, and parses the DTLS 1.2
record + ClientHello (cipher suites, compression, extensions) to tell whether
the game's battle transport uses PSK or certificate-based DTLS — which decides
how a host-mode DGS must terminate it. Does NOT reply (we only want the Hello).

Run from project root:
    python -I research/scripts/dtls_catch.py                 # 0.0.0.0:17909 -> data/capture/raw/dgs_dtls_clienthello.bin
    python -I research/scripts/dtls_catch.py 0.0.0.0 17909 data/capture/raw/dgs_dtls_clienthello.bin
"""
import socket
import struct
import sys

HOST = sys.argv[1] if len(sys.argv) > 1 else "0.0.0.0"
PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 17909
OUT = sys.argv[3] if len(sys.argv) > 3 else "data/capture/raw/dgs_dtls_clienthello.bin"

# minimal maps for the codes we expect from Unity Transport secure DTLS
CIPHERS = {
    0x002F: "TLS_RSA_WITH_AES_128_CBC_SHA", 0x0035: "TLS_RSA_WITH_AES_256_CBC_SHA",
    0x003C: "TLS_RSA_WITH_AES_128_CBC_SHA256", 0x009C: "TLS_RSA_WITH_AES_128_GCM_SHA256",
    0x009D: "TLS_RSA_WITH_AES_256_GCM_SHA384",
    0xC013: "TLS_ECDHE_RSA_WITH_AES_128_CBC_SHA", 0xC014: "TLS_ECDHE_RSA_WITH_AES_256_CBC_SHA",
    0xC027: "TLS_ECDHE_RSA_WITH_AES_128_CBC_SHA256",
    0xC02B: "TLS_ECDHE_ECDSA_WITH_AES_128_GCM_SHA256",
    0xC02F: "TLS_ECDHE_RSA_WITH_AES_128_GCM_SHA256",
    0xC030: "TLS_ECDHE_RSA_WITH_AES_256_GCM_SHA384",
    0xC0AC: "TLS_ECDHE_ECDSA_WITH_AES_128_CCM", 0xC0AE: "TLS_ECDHE_ECDSA_WITH_AES_128_CCM_8",
    # PSK families (presence => PSK-based DTLS)
    0x008C: "TLS_PSK_WITH_AES_128_CBC_SHA", 0x008D: "TLS_PSK_WITH_AES_256_CBC_SHA",
    0x00AE: "TLS_PSK_WITH_AES_128_CBC_SHA256", 0x00A8: "TLS_PSK_WITH_AES_128_GCM_SHA256",
    0x00AB: "TLS_DHE_PSK_WITH_AES_256_GCM_SHA384",
    0xC0A4: "TLS_PSK_WITH_AES_128_CCM", 0xC0A8: "TLS_PSK_WITH_AES_128_CCM_8",
    0xC0AA: "TLS_PSK_WITH_AES_256_CCM_8",
    0xC035: "TLS_ECDHE_PSK_WITH_AES_128_CBC_SHA", 0xC037: "TLS_ECDHE_PSK_WITH_AES_128_CBC_SHA256",
    0x00FF: "TLS_EMPTY_RENEGOTIATION_INFO_SCSV",
}
EXTS = {
    0x0000: "server_name(SNI)", 0x000A: "supported_groups", 0x000B: "ec_point_formats",
    0x000D: "signature_algorithms", 0x0010: "ALPN", 0x0017: "extended_master_secret",
    0x0029: "pre_shared_key", 0x002B: "supported_versions", 0x002D: "psk_key_exchange_modes",
    0x0033: "key_share", 0xFF01: "renegotiation_info",
}


def dissect(d: bytes):
    print(f"\n=== DTLS dissect ({len(d)} bytes) ===")
    if len(d) < 25 or d[0] != 0x16:
        print("not a DTLS handshake record"); return
    print(f"record: type={d[0]:#04x}(Handshake) ver={d[1]:02x}{d[2]:02x}(DTLS1.2) "
          f"epoch={d[3]:02x}{d[4]:02x} rec_len={struct.unpack('>H', d[11:13])[0]}")
    hs_type = d[13]
    print(f"handshake: type={hs_type}({'ClientHello' if hs_type==1 else hs_type}) "
          f"len={int.from_bytes(d[14:17],'big')} msg_seq={struct.unpack('>H', d[19:21])[0]}")
    p = 25  # start of ClientHello body (after frag headers): client_version
    cv = d[p:p+2]; p += 2
    rnd = d[p:p+32]; p += 32
    print(f"client_version={cv.hex()}  random={rnd[:8].hex()}…")
    sid_len = d[p]; p += 1; sid = d[p:p+sid_len]; p += sid_len
    print(f"session_id({sid_len})={sid.hex() or '-'}")
    ck_len = d[p]; p += 1; cookie = d[p:p+ck_len]; p += ck_len
    print(f"cookie({ck_len})={cookie.hex() or '-'}")
    cs_len = struct.unpack('>H', d[p:p+2])[0]; p += 2
    suites = [struct.unpack('>H', d[p+i:p+i+2])[0] for i in range(0, cs_len, 2)]; p += cs_len
    print(f"cipher_suites({len(suites)}):")
    any_psk = False
    for s in suites:
        nm = CIPHERS.get(s, "?")
        if "PSK" in nm:
            any_psk = True
        print(f"  {s:#06x}  {nm}")
    cm_len = d[p]; p += 1; cm = d[p:p+cm_len]; p += cm_len
    print(f"compression({cm_len})={cm.hex()}")
    exts = []
    if p + 2 <= len(d):
        ext_total = struct.unpack('>H', d[p:p+2])[0]; p += 2
        end = p + ext_total
        while p + 4 <= end and p + 4 <= len(d):
            et = struct.unpack('>H', d[p:p+2])[0]; el = struct.unpack('>H', d[p+2:p+4])[0]
            body = d[p+4:p+4+el]; p += 4 + el
            exts.append((et, el, body))
            lbl = EXTS.get(et, f"{et:#06x}")
            extra = ""
            if et == 0x0000 and el > 5:  # SNI
                try:
                    nl = struct.unpack('>H', body[3:5])[0]; extra = " host=" + body[5:5+nl].decode('ascii','replace')
                except Exception:
                    pass
            if et == 0x002D:  # psk_key_exchange_modes
                extra = " modes=" + body[1:].hex()
            if et == 0x0010 and el > 2:  # ALPN
                extra = " " + body[3:].decode('ascii', 'replace')
            print(f"  ext {lbl}{extra}  (len {el})")
    print("\n>>> VERDICT:",
          "PSK-based DTLS (cipher suite family is PSK)" if any_psk
          else "certificate-based DTLS (no PSK suites) — server needs a cert the client accepts")
    has_psk_ext = any(e[0] in (0x0029, 0x002D) for e in exts)
    if has_psk_ext:
        print("    note: pre_shared_key / psk_key_exchange_modes extension present")


def main():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind((HOST, PORT))
    print(f"[dtls_catch] listening UDP {HOST}:{PORT} — tap a normal match now… (Ctrl+C to stop)")
    data, addr = s.recvfrom(65535)
    print(f"[dtls_catch] got {len(data)} bytes from {addr[0]}:{addr[1]}")
    with open(OUT, "wb") as f:
        f.write(data)
    print(f"[dtls_catch] saved {OUT}")
    print("full hex:")
    print(data.hex(" "))
    dissect(data)
    s.close()


if __name__ == "__main__":
    main()
