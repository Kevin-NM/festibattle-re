"""Serve two side-by-side RE apps on separate LAN listeners and an isolated save copy."""

from contextlib import ExitStack
from contextvars import ContextVar
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import re
import socket
import sys
from threading import Thread

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "lobby"), str(ROOT / "server")]

import lan_room_server as app
from local_room_lobby import Lobby, RoomSession


import local_settings  # noqa: E402

HOST = local_settings.GUEST_HOST
GUEST_SERIAL = "127.0.0.1:16384"
DEFAULT_ROOM_RULE = None
NPC_RULES = {}
NPC_CHARACTERS = ()
NPCS_LOCKED = None
SETTINGS_CATALOG = {}
DEFAULT_SECONDS = 300
MAIN_TEST_REQUEST = ContextVar("main_test_request", default=False)
existing_active_slot = app.sd.get_active_slot


def select_test_slot(saves=None):
    if not MAIN_TEST_REQUEST.get():
        return existing_active_slot(saves)
    if saves is None:
        saves = app.sd.load_state()
    selected = app.sd.REQUEST_SLOT.get()
    wanted = selected["id"] if selected else saves.get("active")
    return next((slot for slot in saves["slots"] if slot.get("id") == wanted), saves["slots"][0])


def main_test_slot(headers, saves=None):
    """The save of this login token, or Main's active save before login."""
    binding = app.bootstrap.account_lib.binding_for_token(app.bootstrap.bearer_token(headers))
    if isinstance(binding, dict):
        return binding
    return existing_active_slot(saves if saves is not None else app.sd.load_state())


class TestMainAPI(app.GuestAPI):
    def _handle_request(self, method, advertised_host):
        if method in ("GET", "HEAD") and self.path.split("?", 1)[0] == "/api/game/provision":
            body, headers = app.bootstrap.response_for(self.path, advertised_host)
            provision = app.msgpack.unpackb(body, raw=False, strict_map_key=False)
            const = provision["constValue"]
            const["assetCdnBaseUrl"] = self.server.asset_origin
            const["imageCdnBaseUrl"] = self.server.artwork_origin
            self._write_msgpack(method, 200, provision, headers.items())
            print("[Test Main] Provision supplied local asset origin", flush=True)
            return
        return super()._handle_request(method, advertised_host)

    def _handle(self, method):
        if method == "GET" and self.path == app.HEALTH_PATH:
            self.send_response(204)
            self.send_header("X-Local-Room-Service", app.HEALTH_MARKER)
            self.end_headers()
            return
        path = self.path.split("?", 1)[0].rstrip("/")
        if (self.client_address[0] != HOST or path == "/web/contact"
                or path.startswith(("/web/savedata/", "/internal/"))
                or path in ("/api/custom-match/local-start", "/api/match/battle-finish", "/api/training/start")):
            self.send_error(403, "LAN route unavailable")
            return
        # The Guest RE launcher registers its language and asks for asset
        # downloads before it starts the game.
        if self._serve_asset_url(method) or self._serve_game_language(method, False):
            return
        # The clean side-by-side installation needs the local onboarding routes.
        # Its save still comes from Main's active slot in this test snapshot.
        binding = app.bootstrap.account_lib.binding_for_token(app.bootstrap.bearer_token(self.headers))
        if isinstance(binding, dict):
            # The NPC button's background login names no account; the relay key does.
            app.bootstrap.remember_device_save(self._device(), binding)
        context = app.sd.REQUEST_SLOT.set(main_test_slot(self.headers))
        main_request = MAIN_TEST_REQUEST.set(True)
        language = app.bootstrap.game_language.language_for(False, self.client_address[0])
        language_token = app.bootstrap.game_language.REQUEST_LANGUAGE.set(language)
        real = self.wfile
        if language != app.bootstrap.game_language.ORIGINAL:
            self.wfile = app.bootstrap.io.BytesIO()
        try:
            self._handle_request(method, HOST)
        finally:
            app.bootstrap.game_language.REQUEST_LANGUAGE.reset(language_token)
            MAIN_TEST_REQUEST.reset(main_request)
            app.sd.REQUEST_SLOT.reset(context)
            if self.wfile is not real:
                raw = self.wfile.getvalue()
                self.wfile = real
                real.write(app.bootstrap.localize_raw_response(raw, language, self.path))


class TestContentHTTP(app.ArtworkRequest):
    CDN_HOSTS = ()
    ASSET_PATH = re.compile(r"/(?:prd/)?(?:assets/)?((?:contents/)?a/[A-Za-z0-9_./-]{1,190})")
    VERSIONED = re.compile(r"(.+)\.(ab|abbm)\.([0-9a-f]{32})\Z")

    def _write_artwork(self):
        path = self.path.split("?", 1)[0]
        match = self.ASSET_PATH.fullmatch(path)
        if match is None or any(part in ("", ".", "..") for part in match[1].split("/")):
            return super()._write_artwork()
        relative = match[1]
        archive = self.VERSIONED.fullmatch(relative)
        if archive is not None:
            relative = f"{archive[1]}_{archive[3]}.{archive[2]}"
        self.path = "/assets/" + relative
        kind = "catalog" if relative.endswith("/catalogs.bin") else "asset"
        print(f"[Test CDN] {self.command} {kind}", flush=True)
        app.bootstrap.H._serve_static(self)


def listeners(stack, args):
    app.net.LAN_HOST = HOST
    app.net.LAN_PEERS = {HOST: GUEST_SERIAL}
    lobby = Lobby(DEFAULT_ROOM_RULE if DEFAULT_ROOM_RULE is not None
                  else app.custom_battle.available_room_rules()[0])
    if NPC_RULES:
        lobby.npc_rules = NPC_RULES
        lobby.npc_characters = NPC_CHARACTERS
        lobby.npcs_locked = NPCS_LOCKED
    lobby.settings_catalog = SETTINGS_CATALOG
    lobby.default_seconds = DEFAULT_SECONDS
    https = app.tls_context(app.bootstrap.CERT, app.bootstrap.KEY)
    prizm = app.tls_context(args.guest_prizm_cert, args.guest_prizm_key)
    artwork = stack.enter_context(app.ArtworkHTTP((HOST, args.guest_artwork_port), HOST))
    artwork.RequestHandlerClass = TestContentHTTP
    main_tcp = stack.enter_context(app.RoomTCP((HOST, args.main_prizm), prizm, lobby, "Test Main Prizm"))
    guest_tcp = stack.enter_context(app.RoomTCP((HOST, args.guest_prizm), prizm, lobby, "Test Guest Prizm"))
    udp = f"{HOST}:{app.net.PRIZM_UDP_PORT}"
    main = stack.enter_context(app.RoomHTTPS(
        (HOST, args.main_https), TestMainAPI, https, lobby, (f"{HOST}:{args.main_prizm}", udp),
        "Test Main HTTPS"))
    main.artwork_origin = f"http://{HOST}:{args.guest_artwork_port}/prd"
    main.asset_origin = f"http://{HOST}:{args.guest_artwork_port}/"
    guest = stack.enter_context(app.RoomHTTPS(
        (HOST, args.guest_https), app.GuestAPI, https, lobby, (f"{HOST}:{args.guest_prizm}", udp),
        "Test Guest HTTPS"))
    guest.artwork_origin = f"http://{HOST}:{args.guest_artwork_port}/prd"
    # Both emulators share one source address: the launcher relay tells them apart.
    main.device_relay = guest.device_relay = True
    return main, guest, main_tcp, guest_tcp, artwork


def bootstrap_log(*values, **options):
    if values and isinstance(values[0], str) and values[0].startswith(("    ", "  body")):
        return
    if values and isinstance(values[0], str) and values[0].startswith("  -> "):
        values = (values[0].split(": ", 1)[0], *values[1:])
    print(*values, **options)


def observe_allocation(stack):
    spec = spec_from_file_location("isolated_allocation", HERE / "probe-battle-allocation.py")
    probe = module_from_spec(spec)
    spec.loader.exec_module(probe)
    probe.battle_host = HOST
    udp = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
    udp.bind((HOST, probe.DGS_PORT))
    Thread(target=probe.observe_udp, args=(udp,), daemon=True).start()
    RoomSession.on_custom_match_rpc = probe.on_rpc
    app.RoomAPI._handle_request = probe.on_http
    print(f"Test allocation UDP observer listening on {HOST}:{probe.DGS_PORT}", flush=True)


def main():
    args = sys.argv[1:]
    if args not in ([], ["--observe-allocation"]):
        raise SystemExit("Use the fixed isolated lobby configuration")
    sys.argv[1:] = []
    app.listeners = listeners
    app.bootstrap.print = bootstrap_log
    app.sd.get_active_slot = select_test_slot
    sys.argv.extend(["--guest-host", HOST, "--guest-serial", GUEST_SERIAL,
                     "--guest-prizm-cert", str(ROOT / "server" / "certs" / "prizm_guest.crt"),
                     "--main-https", "4446", "--guest-https", "4447", "--main-prizm", "17889",
                     "--guest-prizm", "17890", "--guest-artwork-port", "4481",
                     "--state", str(HERE / "lan-battle-client-state")])
    with ExitStack() as stack:
        if args:
            observe_allocation(stack)
        return app.main()


if __name__ == "__main__":
    raise SystemExit(main())
