"""Serve Main and Guest RE from one lobby with their existing TLS endpoints."""

import argparse
from contextlib import ExitStack
from hmac import compare_digest
from http.client import HTTPException, HTTPSConnection
from http.server import ThreadingHTTPServer
from ipaddress import IPv4Address
from pathlib import Path
import shutil
import socket
import socketserver
import ssl
from threading import Thread

import msgpack

from local_room_lobby import CREATE, INFO, LOOKUP, Lobby, RoomSession
import bootstrap_server as bootstrap
import custom_battle
import device_registry
import gacha_lib
import network_config as net
import prizm_server as prizm
import savedata_lib as sd


HEALTH_PATH = "/__local_room_health"
HEALTH_MARKER = "festibattlere-shared-lobby"


def tls_context(cert, key):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    return context


class TLSListener:
    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.allow_reuse_address = False
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            super().server_bind()
        except OSError as exc:
            host, port = self.server_address
            raise OSError(f"{self.room_label} {host}:{port}: {exc}") from exc

    def process_request_thread(self, request, address):
        try:
            request.settimeout(10)
            tls = self.tls_context.wrap_socket(request, server_side=True)
            tls.settimeout(30)
        except OSError as exc:
            prizm.log(f"{self.room_label} TLS failed: {type(exc).__name__}")
            request.close()
            return
        super().process_request_thread(tls, address)


class RoomHTTPS(TLSListener, ThreadingHTTPServer):
    allow_reuse_address = True

    def __init__(self, address, handler, context, lobby, endpoints, label):
        self.tls_context = context
        self.room_lobby = lobby
        self.room_endpoints = endpoints
        self.room_label = label
        super().__init__(address, handler)


class RoomTCP(TLSListener, socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, address, context, lobby, label):
        self.tls_context = context
        self.room_lobby = lobby
        self.room_label = label
        super().__init__(address, RoomRequest)


class RoomRequest(socketserver.BaseRequestHandler):
    def handle(self):
        RoomSession(self.request, self.client_address, self.server.room_lobby).run()


class RoomAPI(bootstrap.H):
    def _handle_request(self, method, advertised_host):
        path = self.path.split("?", 1)[0].rstrip("/")
        if path not in (CREATE, LOOKUP, INFO):
            return super()._handle_request(method, advertised_host)

        status, data = self._room_response(method, path, advertised_host)
        payload = msgpack.packb(data, use_bin_type=True)
        self.send_response(status)
        self.send_header("Content-Type", "application/msgpack")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if method != "HEAD":
            self.wfile.write(payload)
        print(f"  route=lan-room:{path.rsplit('/', 1)[-1]} -> {status}", flush=True)

    def _room_response(self, method, path, advertised_host):
        if method != ("GET" if path == INFO else "POST"):
            self.close_connection = True
            return 405, {}
        _, headers = bootstrap.response_for("/api/user/login", advertised_host)
        expected = headers["Authorization"]
        auth = self.headers.get("Authorization", "")
        scheme, _, token = auth.partition(" ")
        if (scheme.lower() != "bearer" or not token.isascii()
                or not compare_digest(expected, f"Bearer {token}")):
            self.close_connection = True
            return 401, {}
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 <= length <= 1024:
                self.close_connection = True
                return 400, {}
            request = msgpack.unpackb(self.rfile.read(length), raw=False) if length else {}
            if not isinstance(request, dict):
                return 400, {}
        except (ValueError, msgpack.UnpackException):
            return 400, {}

        template, _ = bootstrap.response_for(INFO, advertised_host)
        info = msgpack.unpackb(template, raw=False)
        profile, = info["customMatch"]["players"]
        lobby = self.server.room_lobby
        guest = sd.REQUEST_SLOT.get() is not None
        account = lobby.account(profile, guest, prizm.PLAYER_ID)
        status, data = lobby.request(path, account, request, *self.server.room_endpoints)
        if path == INFO and status == 200:
            info["customMatch"] = data.get("customMatch")
            data = info
        return status, data


class MainAPI(RoomAPI):
    def _handle(self, method):
        if method == "GET" and self.path == HEALTH_PATH:
            self.send_response(204)
            self.send_header("X-Local-Room-Service", HEALTH_MARKER)
            self.end_headers()
            return
        self._handle_request(method, self.server.advertised_host)


def shared_room_running(port):
    # The loopback probe identifies this process, without making a game API request.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    connection = HTTPSConnection("127.0.0.1", port, timeout=1, context=context)
    try:
        connection.request("GET", HEALTH_PATH)
        response = connection.getresponse()
        return (response.status == 204
                and response.getheader("X-Local-Room-Service") == HEALTH_MARKER)
    except (OSError, HTTPException):
        return False
    finally:
        connection.close()


def listeners(stack, args):
    net.LAN_HOST = args.guest_host
    net.LAN_PEERS = {args.guest_peer or args.guest_host: args.guest_serial}
    rule, *_ = custom_battle.available_room_rules()
    lobby = Lobby(rule)
    https = tls_context(bootstrap.CERT, bootstrap.KEY)
    main_tls = tls_context(prizm.CERT, prizm.KEY)
    guest_tls = tls_context(args.guest_prizm_cert, args.guest_prizm_key)
    main_prizm = stack.enter_context(RoomTCP(("127.0.0.1", args.main_prizm), main_tls, lobby, "Main Prizm"))
    guest_prizm = stack.enter_context(RoomTCP((args.guest_host, args.guest_prizm), guest_tls, lobby, "Guest Prizm"))
    main_tcp = f"{net.MUMU_HOST}:{main_prizm.server_address[1]}"
    guest_tcp = f"{args.guest_host}:{guest_prizm.server_address[1]}"
    main = stack.enter_context(RoomHTTPS(
        ("127.0.0.1", args.main_https), MainAPI, https, lobby,
        (main_tcp, f"{net.MUMU_HOST}:{net.PRIZM_UDP_PORT}"), "Main HTTPS"))
    main.advertised_host = net.MUMU_HOST
    guest = stack.enter_context(RoomHTTPS(
        (args.guest_host, args.guest_https), RoomAPI, https, lobby,
        (guest_tcp, f"{args.guest_host}:{net.PRIZM_UDP_PORT}"), "Guest HTTPS"))
    return (main, guest, main_prizm, guest_prizm)


def use_state_snapshot(directory):
    directory.mkdir(parents=True, exist_ok=True)
    for source in (Path(sd.STATE_PATH), Path(gacha_lib.STATE_PATH), device_registry.REGISTRY_PATH):
        target = directory / source.name
        if source.is_file() and not target.exists():
            shutil.copy2(source, target)
    sd.STATE_PATH = str(directory / Path(sd.STATE_PATH).name)
    gacha_lib.STATE_PATH = str(directory / Path(gacha_lib.STATE_PATH).name)
    device_registry.REGISTRY_PATH = directory / device_registry.REGISTRY_PATH.name
    bootstrap._FINISH_SNAPSHOT_PATH = str(directory / "last-finish.json")
    custom_battle.ROOM_START_PATH = directory / "room-start.json"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-running", action="store_true", help="Check the shared lobby on Main HTTPS")
    parser.add_argument("--guest-host", type=lambda value: str(IPv4Address(value)))
    parser.add_argument("--guest-peer", type=lambda value: str(IPv4Address(value)))
    parser.add_argument("--guest-serial", default="127.0.0.1:16384")
    parser.add_argument("--guest-prizm-cert", type=Path)
    parser.add_argument("--guest-prizm-key", type=Path, default=prizm.KEY)
    parser.add_argument("--main-https", type=int, default=443)
    parser.add_argument("--main-prizm", type=int, default=net.PRIZM_TCP_PORT)
    parser.add_argument("--guest-https", type=int, default=4445)
    parser.add_argument("--guest-prizm", type=int, default=17888)
    parser.add_argument("--state", type=Path, help="Use a local copy of Dashboard saves and device bindings")
    args = parser.parse_args()
    if args.check_running:
        return 0 if shared_room_running(args.main_https) else 1
    if args.guest_host is None or args.guest_prizm_cert is None:
        parser.error("--guest-host and --guest-prizm-cert are required to start the lobby")
    if args.state:
        use_state_snapshot(args.state.resolve())
    saves = sd.load_state()
    guest = device_registry.bound_slot(args.guest_serial, saves["slots"])
    if guest is None or guest["id"] == sd.get_active_slot(saves)["id"]:
        parser.error("Guest must be bound to a separate Dashboard save")
    with ExitStack() as stack:
        try:
            main_api, *others = listeners(stack, args)
        except OSError as exc:
            parser.exit(1, f"Cannot start the shared lobby: {exc}\n")
        for listener in (main_api, *others):
            host, port = listener.server_address
            print(f"{listener.room_label} listening on {host}:{port}", flush=True)
        for listener in others:
            Thread(target=listener.serve_forever, daemon=True).start()
            stack.callback(listener.shutdown)
        main_api.serve_forever()


if __name__ == "__main__":
    raise SystemExit(main())
