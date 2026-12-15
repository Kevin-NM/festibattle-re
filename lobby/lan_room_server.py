"""Serve Main and Guest RE from one lobby with their existing TLS endpoints."""

import argparse
from contextlib import ExitStack
from hmac import compare_digest
from http.client import HTTPException, HTTPSConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import IPv4Address
import json
import re
from pathlib import Path
import shutil
import socket
import socketserver
import ssl
from threading import Thread

import msgpack

from local_room_lobby import BATTLE_SETTINGS, CREATE, INFO, LOOKUP, NPCS, RECONNECT, Lobby, RoomSession

JSON_ROOM_ROUTES = (NPCS, BATTLE_SETTINGS)
import bootstrap_server as bootstrap
import custom_battle
import device_registry
import gacha_lib
import game_language
import local_settings
import network_config as net
import profile_lib
import prizm_server as prizm
import savedata_lib as sd


HEALTH_PATH = "/__local_room_health"
HEALTH_MARKER = "festibattlere-shared-lobby"


def tls_context(cert, key):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    return context


class BoundListener:
    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.allow_reuse_address = False
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            super().server_bind()
        except OSError as exc:
            host, port = self.server_address
            raise OSError(f"{self.room_label} {host}:{port}: {exc}") from exc


DEVICE_PREFACE = re.compile(rb"FESTI-DEVICE ([0-9a-f]{64})\r\n")
DEVICE_PREFACE_SIZE = len(b"FESTI-DEVICE ") + 64 + 2


def read_device_preface(request):
    """The device key the Guest launcher's relay sends before TLS, or None
    when the client starts TLS directly.  Raises OSError for a bad preface."""
    first = request.recv(1, socket.MSG_PEEK)
    if first != b"F":
        return None
    preface = b""
    while len(preface) < DEVICE_PREFACE_SIZE:
        chunk = request.recv(DEVICE_PREFACE_SIZE - len(preface))
        if not chunk:
            raise OSError("connection closed in the device preface")
        preface += chunk
    match = DEVICE_PREFACE.fullmatch(preface)
    if match is None:
        raise OSError("bad device preface")
    return match.group(1).decode("ascii")


class TLSListener(BoundListener):
    device_relay = False

    def process_request_thread(self, request, address):
        try:
            request.settimeout(10)
            device = read_device_preface(request) if self.device_relay else None
            tls = self.tls_context.wrap_socket(request, server_side=True)
            tls.settimeout(30)
            tls.festi_device = device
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
        if path not in (CREATE, LOOKUP, INFO, RECONNECT, *JSON_ROOM_ROUTES):
            return super()._handle_request(method, advertised_host)

        status, data = self._room_response(method, path, advertised_host)
        if path in JSON_ROOM_ROUTES:
            payload = json.dumps(data).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(payload)
        else:
            self._write_msgpack(method, status, data)
        print(f"  route=lan-room:{path.rsplit('/', 1)[-1]} -> {status}", flush=True)

    def _write_msgpack(self, method, status, data, headers=()):
        payload = msgpack.packb(data, use_bin_type=True)
        self.send_response(status)
        self.send_header("Content-Type", "application/msgpack")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        for key, value in headers:
            self.send_header(key, value)
        self.end_headers()
        if method != "HEAD":
            self.wfile.write(payload)

    def _room_response(self, method, path, advertised_host):
        allowed = ("GET", "POST") if path in JSON_ROOM_ROUTES else ("GET",) if path in (INFO, RECONNECT) else ("POST",)
        if method not in allowed:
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
            raw = self.rfile.read(length)
            if path in JSON_ROOM_ROUTES:
                request = json.loads(raw) if method == "POST" else {}
                if method == "POST" and not request:
                    return 400, {}
            else:
                request = msgpack.unpackb(raw, raw=False) if length else {}
            if not isinstance(request, dict):
                return 400, {}
        except (ValueError, msgpack.UnpackException):
            return 400, {}

        lobby = self.server.room_lobby
        slot = sd.REQUEST_SLOT.get()
        guest = slot is not None
        if path in JSON_ROOM_ROUTES:
            profile = {"user": {"userId": bootstrap.friend_lib.public_id(slot)}} if guest else {}
            account = lobby.account(profile, guest, prizm.PLAYER_ID)
            return lobby.request(path, account, request, *self.server.room_endpoints)

        template, _ = bootstrap.response_for(INFO, advertised_host)
        info = msgpack.unpackb(template, raw=False)
        profile, = info["customMatch"]["players"]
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
        # Loopback only (verify_request): the Main emulator, or another save
        # logged in on it, picked by its bearer token.
        self._dispatch(method, True, self.server.advertised_host)


class GuestAPI(RoomAPI):
    def _handle_request(self, method, advertised_host):
        origin = self.server.artwork_origin
        path = self.path.split("?", 1)[0].rstrip("/")
        if origin and method in ("GET", "HEAD") and path == "/api/game/provision":
            wire, headers = bootstrap.response_for(self.path, advertised_host)
            data = msgpack.unpackb(wire, raw=False, strict_map_key=False)
            for key, field in (("constValue", "imageCdnBaseUrl"), ("ConstValue", "ImageCdnBaseUrl")):
                const = data.get(key) if isinstance(data, dict) else None
                if isinstance(const, dict):
                    const[field] = origin
                    self._write_msgpack(method, 200, data, headers.items())
                    return
        super()._handle_request(method, advertised_host)


class ArtworkRequest(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        self._write_artwork()

    def do_HEAD(self):
        self._write_artwork()

    def _write_artwork(self):
        path = self.path.split("?", 1)[0]
        if not path.startswith("/prd/ugc/"):
            self.send_error(404)
            return
        try:
            content = profile_lib.artwork_bytes(path.removeprefix("/prd/"))
        except (OSError, KeyError, ValueError):
            content = None
        if not content:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "private, max-age=3600")
        self.end_headers()
        if self.command == "GET":
            self.wfile.write(content)
            print(f"Guest artwork served ({len(content)} bytes)", flush=True)


class ArtworkHTTP(BoundListener, ThreadingHTTPServer):
    room_label = "Guest artwork HTTP"

    def __init__(self, address, peer):
        self.peer = peer
        super().__init__(address, ArtworkRequest)

    def verify_request(self, request, client_address):
        # No peer: a standalone server, reachable only through a private
        # network (Tailscale), serves every client that logged in.
        return self.peer is None or client_address[0] == self.peer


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
    guest_peer = args.guest_peer or args.guest_host
    net.LAN_PEERS = {guest_peer: args.guest_serial}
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
        (args.guest_host, args.guest_https), GuestAPI, https, lobby,
        (guest_tcp, f"{args.guest_host}:{net.PRIZM_UDP_PORT}"), "Guest HTTPS"))
    guest.artwork_origin = None
    # Every Guest on this PC (both MuMu instances, phones behind the same NAT)
    # can share one address, so the launcher's relay key tells them apart for
    # the background login of the NPC button.
    guest.device_relay = True
    services = (main, guest, main_prizm, guest_prizm)
    if args.guest_artwork_port is not None:
        artwork = stack.enter_context(ArtworkHTTP((args.guest_host, args.guest_artwork_port), guest_peer))
        host, port = artwork.server_address
        guest.artwork_origin = f"http://{host}:{port}/prd"
        services += (artwork,)
    return services


def language_ports(base):
    """{game language: HTTPS port} of a standalone server: Japanese on base, then +1 each
    (0: let the system pick each port)."""
    return {language: base + number if base else 0
            for number, language in enumerate(game_language.LANGUAGES)}


def standalone_listeners(stack, args):
    """Guest RE only, without the Main emulator: for a host such as a seedbox.

    Every client is a device that logs in (no PC loopback, no ADB binding), so
    the game text language cannot follow the client's address: each language
    has its own HTTPS port, and the launcher switches to the port that
    /re/game-language names.  --guest-host is the address the phones use (the
    Tailscale address); --bind-host the address to listen on.
    """
    bootstrap.MAIN_DEVICE = False
    net.LAN_HOST = args.guest_host
    net.LAN_PEERS = {}
    bind = args.bind_host or args.guest_host
    rule, *_ = custom_battle.available_room_rules()
    lobby = Lobby(rule)
    https = tls_context(bootstrap.CERT, bootstrap.KEY)
    prizm_tls = tls_context(args.guest_prizm_cert, args.guest_prizm_key)
    room_tcp = stack.enter_context(RoomTCP((bind, args.guest_prizm), prizm_tls, lobby, "Prizm"))
    endpoints = (f"{args.guest_host}:{room_tcp.server_address[1]}", f"{args.guest_host}:{net.PRIZM_UDP_PORT}")
    ports = language_ports(args.guest_https)
    origin = None
    services = []
    if args.guest_artwork_port is not None:
        artwork = stack.enter_context(ArtworkHTTP((bind, args.guest_artwork_port), None))
        origin = f"http://{args.guest_host}:{artwork.server_address[1]}/prd"
        services.append(artwork)
    apis = []
    for language, port in ports.items():
        api = stack.enter_context(RoomHTTPS((bind, port), GuestAPI, https, lobby, endpoints,
                                            f"HTTPS ({language})"))
        api.game_language = language
        api.artwork_origin = origin
        api.device_relay = True
        apis.append(api)
    bound = {api.game_language: api.server_address[1] for api in apis}
    for api in apis:
        api.language_ports = bound
    return (*apis, room_tcp, *services)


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
    parser.add_argument("--guest-serial", default=local_settings.GUEST_SERIAL)
    parser.add_argument("--guest-prizm-cert", type=Path)
    parser.add_argument("--guest-prizm-key", type=Path, default=prizm.KEY)
    parser.add_argument("--main-https", type=int, default=443)
    parser.add_argument("--main-prizm", type=int, default=net.PRIZM_TCP_PORT)
    parser.add_argument("--guest-https", type=int, default=4445)
    parser.add_argument("--guest-prizm", type=int, default=17888)
    parser.add_argument("--guest-artwork-port", type=int, help="Serve native Guest artwork on this local HTTP port")
    parser.add_argument("--state", type=Path, help="Use a local copy of Dashboard saves and device bindings")
    parser.add_argument("--standalone", action="store_true",
                        help="Guest RE only, no Main emulator; one HTTPS port per game language "
                             "from --guest-https")
    parser.add_argument("--bind-host", type=lambda value: str(IPv4Address(value)),
                        help="With --standalone: listen on this address (default --guest-host)")
    args = parser.parse_args()
    if args.check_running:
        return 0 if shared_room_running(args.main_https) else 1
    if args.guest_host is None or args.guest_prizm_cert is None:
        parser.error("--guest-host and --guest-prizm-cert are required to start the lobby")
    if args.bind_host and not args.standalone:
        parser.error("--bind-host needs --standalone")
    if args.state:
        use_state_snapshot(args.state.resolve())
    if not args.standalone:
        saves = sd.load_state()
        guest = device_registry.bound_slot(args.guest_serial, saves["slots"])
        if guest is None or guest["id"] == sd.get_active_slot(saves)["id"]:
            parser.error("Guest must be bound to a separate Dashboard save")
    with ExitStack() as stack:
        try:
            main_api, *others = (standalone_listeners if args.standalone else listeners)(stack, args)
        except OSError as exc:
            parser.exit(1, f"Cannot start the shared lobby: {exc}\n")
        for listener in (main_api, *others):
            host, port = listener.server_address
            print(f"{listener.room_label} listening on {host}:{port}", flush=True)
        for listener in others:
            Thread(target=listener.serve_forever, daemon=True).start()
            stack.callback(listener.shutdown)
        bootstrap.prepare_languages_in_background()
        main_api.serve_forever()


if __name__ == "__main__":
    raise SystemExit(main())
