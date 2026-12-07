"""Bind addresses, advertised endpoints and LAN device routing for DGS."""

from ipaddress import IPv4Address
import os


LAN_HOST = str(IPv4Address(os.environ["DGS_LAN_HOST"])) if os.environ.get("DGS_LAN_HOST") else None
BIND_HOST = str(IPv4Address(os.environ.get("DGS_BIND_HOST", "0.0.0.0" if LAN_HOST else "127.0.0.1")))
MUMU_HOST = str(IPv4Address(os.environ.get("DGS_MUMU_HOST", "10.0.2.2")))
DASHBOARD_BIND_HOST = str(IPv4Address(os.environ.get("DGS_DASHBOARD_BIND_HOST", "127.0.0.1")))
PRIZM_TCP_PORT = 7888
PRIZM_UDP_PORT = 7943
BATTLE_PORT = int(os.environ.get("DGS_BATTLE_PORT", "17909"))
if not 1 <= BATTLE_PORT <= 65535:
    raise ValueError("DGS_BATTLE_PORT must be in 1..65535")


def _lan_peers(value):
    peers = {}
    for item in filter(None, (item.strip() for item in value.split(","))):
        address, sep, serial = item.partition("=")
        if not sep or not serial.strip():
            raise ValueError("DGS_LAN_PEERS must use IPv4=Dashboard device serial")
        address = str(IPv4Address(address.strip()))
        if address in peers:
            raise ValueError("DGS_LAN_PEERS contains a duplicate IPv4 address")
        peers[address] = serial.strip()
    if peers and not LAN_HOST:
        raise ValueError("DGS_LAN_PEERS requires DGS_LAN_HOST")
    return peers


LAN_PEERS = _lan_peers(os.environ.get("DGS_LAN_PEERS", ""))
