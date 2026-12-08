#!/usr/bin/env python3
"""Issue the Prizm (room service) certificate that Guest RE pins.

Guest RE checks the room service's leaf certificate by its SHA-256 fingerprint
(client/guest_re/build.py --prizm-cert) and the address the server hands out
must be in the certificate.  One certificate can list every address a server
of yours answers on (the LAN address, a Tailscale address ...), so one Guest
build works with all of them.  The leaf is signed by the local API CA
(certs/apica.crt and .key) and uses the room service key (certs/prizm.key);
it lasts until the CA does.  A new certificate means a new Guest build.

    python server/make_prizm_cert.py server/certs/prizm_guest.crt 192.168.1.114 100.64.1.2
"""

import argparse
import datetime
import ipaddress
from pathlib import Path

CERTS = Path(__file__).resolve().parent / "certs"


def issue(addresses, ca_cert, ca_key, key, now=None):
    """PEM chain (leaf, then CA) for the room service at these IP addresses."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.x509.oid import NameOID

    if not addresses:
        raise ValueError("give at least one address")
    ips = [ipaddress.IPv4Address(address) for address in addresses]
    if len(set(ips)) != len(ips):
        raise ValueError("an address is listed twice")
    ca = x509.load_pem_x509_certificate(ca_cert)
    signer = serialization.load_pem_private_key(ca_key, None)
    private = serialization.load_pem_private_key(key, None)
    now = now or datetime.datetime.now(datetime.timezone.utc)
    leaf = (x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, str(ips[0]))]))
            .issuer_name(ca.subject)
            .public_key(private.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(minutes=5))
            .not_valid_after(ca.not_valid_after_utc)
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ip) for ip in ips]), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .sign(signer, hashes.SHA256()))
    return leaf.public_bytes(serialization.Encoding.PEM) + ca.public_bytes(serialization.Encoding.PEM)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("output", type=Path, help="certificate chain to write (public, no key)")
    parser.add_argument("addresses", nargs="+", help="IPv4 addresses the room service answers on")
    args = parser.parse_args()
    chain = issue(args.addresses, (CERTS / "apica.crt").read_bytes(), (CERTS / "apica.key").read_bytes(),
                  (CERTS / "prizm.key").read_bytes())
    args.output.write_bytes(chain)
    print(f"wrote {args.output} for {', '.join(args.addresses)}")


if __name__ == "__main__":
    main()
