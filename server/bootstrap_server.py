"""Festibattle Revival — DGS bootstrap server (PoC).

HTTPS server impersonating https://api.gvg.colopl.jp for a PRIVATE, offline
revival of the shut-down game jp.colopl.gvg. Logs every request fully (method,
path, headers, body as hex + MessagePack decode) so we can learn the real API
contract, and returns a MessagePack body we iterate on.

Reachable from MuMu at 10.0.2.2:443 (QEMU host alias) after redirecting
api.gvg.colopl.jp -> 10.0.2.2 in the device /system/etc/hosts.

Run:  python -I server/bootstrap_server.py [port]
"""
import sys, ssl, os, datetime, struct, shutil, glob, io, json, re, time, traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from contextvars import ContextVar
from ipaddress import IPv4Address
from sqlite3 import Error as DatabaseError
from threading import Lock, Thread
from urllib.parse import parse_qsl, unquote
from uuid import NAMESPACE_URL, uuid5

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import asset_url  # one-APK Guest pack download addresses
import account_identity  # archived login/token/userId (git-ignored local file)
import account_lib  # loginId / session token -> save
import savedata_lib as sd  # galgame save-slot overrides (shared with savedata_server)
import savedata_server as sdsrv  # save-select page + JSON API (also served in-game)
import assist_lib
import gacha_lib  # local gacha simulator (replaces the static recorded spin)
import gacha_web  # gacha screen WebViews: banner detail + list filter
import battle_lib  # offline practice-ground (single-player) battle seed
import custom_battle  # separate custom-room local-authority seed
import chara_missions  # hero missions rebuilt from the save
import custom_maps
import device_registry
import episode_lib
import friend_lib
import game_language
import local_settings
import ui_text
import state_store
import guest_prizm
import http_util
import match_history
import network_config as net
import profile_lib
import rank_lib
# Multi-SAN cert (api + asset/image/app.gvg.colopl.jp) — required because the
# device DNATs every :443 connection to this server.
_ALL_CERT = os.path.join(HERE, "certs", "all_fullchain.crt")
_ALL_KEY = os.path.join(HERE, "certs", "all_leaf.key")
CERT = _ALL_CERT if os.path.isfile(_ALL_CERT) else os.path.join(HERE, "certs", "api_fullchain.crt")
KEY = _ALL_KEY if os.path.isfile(_ALL_KEY) else os.path.join(HERE, "certs", "api_leaf.key")
ASSETS_DIR = gacha_lib.ASSETS_DIR
MANIFEST_HASH = gacha_lib.MANIFEST_HASH

try:
    import msgpack  # optional, nicer decode
    HAVE_MSGPACK = True
except Exception:
    HAVE_MSGPACK = False


def mp_decode(b):
    if not b:
        return "<empty>"
    if HAVE_MSGPACK:
        try:
            return repr(msgpack.unpackb(b, raw=False, strict_map_key=False))
        except Exception as e:
            return f"<msgpack decode failed: {e}>"
    return "<msgpack lib absent; hex only>"


# --- minimal MessagePack encoder for responses (maps with string keys) ---
def mp_str(s):
    bs = s.encode("utf-8")
    n = len(bs)
    if n < 32:
        return bytes([0xa0 | n]) + bs
    if n < 256:
        return bytes([0xd9, n]) + bs
    return bytes([0xda]) + struct.pack(">H", n) + bs


def mp_int(i):
    if 0 <= i < 128:
        return bytes([i])
    if -32 <= i < 0:
        return bytes([0xe0 | (i & 0x1f)])
    if 0 <= i < 256:
        return bytes([0xcc, i])
    return bytes([0xd2]) + struct.pack(">i", i)


def mp_map(d):
    out = bytearray()
    n = len(d)
    if n < 16:
        out.append(0x80 | n)
    else:
        out += bytes([0xde]) + struct.pack(">H", n)
    for k, v in d.items():
        out += mp_str(k)
        out += v if isinstance(v, (bytes, bytearray)) else mp_encode(v)
    return bytes(out)


def mp_arr(items):
    out = bytearray()
    n = len(items)
    if n < 16:
        out.append(0x90 | n)
    else:
        out += bytes([0xdc]) + struct.pack(">H", n)
    for it in items:
        out += mp_encode(it)
    return bytes(out)


def mp_encode(v):
    if v is None:
        return b"\xc0"
    if isinstance(v, bool):
        return b"\xc3" if v else b"\xc2"
    if isinstance(v, int):
        return mp_int(v)
    if isinstance(v, str):
        return mp_str(v)
    if isinstance(v, dict):
        return mp_map(v)
    if isinstance(v, (list, tuple)):
        return mp_arr(v)
    if isinstance(v, (bytes, bytearray)):
        return bytes(v)
    raise TypeError(type(v))


# ---------------------------------------------------------------------------
# Phase 1.5 — structured responses (server-side only; no game/client changes).
#
# Types (from dump/cs/DiffableCs):
#   GameBootstrapResponse : ResponseBase
#       CommonData (ApiCommonData), ExecuteMissionNotification (bool)
#       BootType (SunsetPhase; 0 = none of PreClose..ServerShutdown)
#       SunsetTexts (SunsetText[])
#   GameProvisionResponse : ResponseBase
#       GamePlayableStatus (Open=1), RecommendedVersion (string),
#       ConstValue (CDN urls / DailyResetTime), ServerTime, AssetHash,
#       AssetWarning, DataVersion, TosVersions (TosVersion[])
#   GamePreDownloadInfoResponse : ResponseBase
#       CharaSkinIds[], CharaAccessoryIds[], BadgeIds[], ListCharaIds[],
#       ForcePathList[]
#
# Key casing is not statically provable; SouthPointe's DefaultNamingStrategy is
# identity (PascalCase field names), so PascalCase is used here.  Set
# DGS_EMPTY=1 to fall back to the previous empty-map behaviour for every path.
# ---------------------------------------------------------------------------
EMPTY_MODE = os.environ.get("DGS_EMPTY", "") not in ("", "0", "false", "False")
# DGS_SUNSET_PROBE=1: answer bootstrap with BootType=2 (Announcing) plus very
# recognizable SunsetTexts.  If the client unpacks our body at all, this should
# change the title screen.  No visible change => the body itself is rejected.
SUNSET_PROBE = os.environ.get("DGS_SUNSET_PROBE", "") not in ("", "0", "false", "False")
GUEST_NOTICE_VERSION = 1


def _common_data():
    # ApiCommonData. UserPersistentData is null before user registration.
    return {
        "UserPersistentData": None,
        "MissionToastNotificationList": [],
        "OpenNewCharaEpisode": False,
        "HomeResume": False,
        "WebStoreMessage": "",
    }


def _base():
    return {
        "CommonData": _common_data(),
        "ExecuteMissionNotification": False,
    }


def bootstrap_body():
    d = _base()
    if SUNSET_PROBE:
        d.update({
            "BootType": 2,      # SunsetPhase.Announcing
            "SunsetTexts": [
                {"Type": 1, "Text": "DGS-PARSE-OK-TITLE"},
                {"Type": 2, "Text": "DGS-PARSE-OK-TEXT"},
                {"Type": 3, "Text": "DGS-PARSE-OK-PAY"},
            ],
        })
    else:
        d.update({
            "BootType": 0,      # not in sunset
            "SunsetTexts": [],
        })
    return mp_map(d)


def _asset_hash():
    """Manifest for the request's language: translated UI text bundles, if any."""
    language = game_language.REQUEST_LANGUAGE.get()
    try:
        return ui_text.asset_hash(language, MANIFEST_HASH)
    except (OSError, ValueError) as error:
        print(f"  [ui-text] {language}: could not build the manifest ({error}); "
              "serving the original", flush=True)
        return MANIFEST_HASH


def _ui_text_files(language):
    """(asset hash, cache files) for a language; the original manifest on errors."""
    try:
        asset_hash, files = ui_text.cache_files(language, MANIFEST_HASH)
    except (OSError, ValueError) as error:
        print(f"  [ui-text] {language}: could not build the manifest ({error}); "
              "serving the original", flush=True)
        asset_hash, files = ui_text.cache_files(game_language.ORIGINAL, MANIFEST_HASH)
    return asset_hash, [{key: entry[key] for key in ("cache", "url", "size", "md5")}
                        for entry in files]


def prepare_languages(languages=game_language.LANGUAGES):
    """Build each language's UI text manifest and fixed-data tables now.

    The first launcher request for a translated language would otherwise
    build them itself (seconds on a slow host) and the launcher gives up.
    Returns the seconds taken per language.
    """
    times = {}
    for language in languages:
        start = time.monotonic()
        _ui_text_files(language)
        for name in sorted(os.listdir(game_language.FIXED_DATA_DIR)):
            if name.endswith(".msgpack"):
                game_language.localized_fixed_data(name[:-len(".msgpack")], language)
        times[language] = time.monotonic() - start
    return times


def prepare_languages_in_background(languages=game_language.LANGUAGES):
    def run():
        try:
            times = prepare_languages(languages)
        except (OSError, ValueError) as error:
            print(f"  [ui-text] preparing languages failed: {error}", flush=True)
            return
        done = ", ".join(f"{language} {seconds:.1f}s" for language, seconds in times.items())
        print(f"  [ui-text] languages ready: {done}", flush=True)

    Thread(target=run, name="prepare-languages", daemon=True).start()


def _localize_provision(body):
    """Point the provision answer at the manifest for the request's language."""
    data = msgpack.unpackb(body, raw=False, strict_map_key=False)
    if not isinstance(data, dict):
        return body
    key = "assetHash" if "assetHash" in data else "AssetHash"
    if data.get(key) != MANIFEST_HASH:
        return body
    asset_hash = _asset_hash()
    if asset_hash == MANIFEST_HASH:
        return body
    data[key] = asset_hash
    return msgpack.packb(data, use_bin_type=True)


def provision_body():
    d = _base()
    # Point every CDN base at our own fake origin so no request leaves the machine.
    # DGS_CDN_ORIGIN can override (e.g. https://10.0.2.2/) to test the client's
    # UnityWebRequest resolver independently from the API layer.
    origin = os.environ.get("DGS_CDN_ORIGIN", "https://api.gvg.colopl.jp/")
    d.update({
        "GamePlayableStatus": 1,   # Open
        "RecommendedVersion": "2.12.2",
        "AssetHash": MANIFEST_HASH,
        "AssetWarning": False,
        "DataVersion": 0,
        "TosVersions": [],         # empty => nothing to agree to
        "ConstValue": {
            "DailyResetTime": "2026-11-08T04:00:00Z",
            "AssetCdnBaseUrl": origin,
            "ImageCdnBaseUrl": origin,
            "FixedDataCdnBaseUrl": origin,
            "LiveWatchCdnBaseUrl": origin,
            "FesLinkBaseUrl": origin,
        },
        "ServerTime": "2026-11-08T20:00:00Z",
    })
    return mp_map(d)


def predownload_info_body():
    d = _base()
    d.update({
        "CharaSkinIds": [],
        "CharaAccessoryIds": [],
        "BadgeIds": [],
        "ListCharaIds": [],
        "ForcePathList": [],
    })
    return mp_map(d)


# Account used by the private revival (the one captured on 2026-11-08).
ACCOUNT_LOGIN_ID = account_identity.LOGIN_ID

# Bearer token from the captured /api/user/login response.
ACCOUNT_TOKEN = account_identity.TOKEN
AUTH_HEADERS = {"Authorization": "Bearer " + ACCOUNT_TOKEN}

# Largest non-upload request body read into memory (artwork uploads have
# their own limit based on profile_lib.MAX_IMAGE_BYTES).
MAX_BODY_BYTES = 16 * 1024 * 1024

def credential_body(path):
    """True for requests whose body carries the account's login identifiers."""
    return (path in ("/api/user/login", "/api/user/register")
            or path.startswith("/api/account-auth/"))


# Title-screen calls that create or pick the account (need the request body).
ACCOUNT_ROUTES = {"/api/user/login", "/api/user/register",
                  "/api/account-auth/auth-migration-number"}
# What a device that has not logged in yet may call from the LAN.
# The game fetches master data (shared, no save) without its login token: a new
# game text language makes it download every table again.
TITLE_ROUTES = ACCOUNT_ROUTES | {"/api/game/bootstrap", "/api/game/provision",
                                 "/api/fixed-data/check-version", "/api/fixed-data/load"}
CHARA_MISSION_ROUTES = ("/api/chara-mission/list", "/api/chara-mission/top")
# Main-emulator features that never answer LAN devices.
LOCAL_ONLY_ROUTES = {"/api/custom-match/local-start", "/api/match/battle-finish",
                     "/api/training/start"}
# True while answering a device other than the Main emulator: it gets the
# Android-startable title (bootType 1) and the local terms with the
# "new account" warning.
LAN_CLIENT = ContextVar("lan_client", default=False)

# Device keys of a standalone server's relayed connections (the Guest
# launcher's relay sends one before TLS; lobby/lan_room_server.py reads it):
# key -> the save that device last used (account_lib.MAIN or a save id).
# Tailscale in userspace mode makes every phone 127.0.0.1, so this is how the
# Guest's own background requests (NPC button) find the player's save.
DEVICE_SAVES = {}
_DEVICE_SAVES_LOCK = Lock()


def remember_device_save(device, binding):
    if device and binding is not None:
        with _DEVICE_SAVES_LOCK:
            DEVICE_SAVES[device] = binding if binding == account_lib.MAIN else binding["id"]


def device_binding(device):
    """The save a relayed device last used, or None."""
    with _DEVICE_SAVES_LOCK:
        saved = DEVICE_SAVES.get(device) if device else None
    if saved is None or saved == account_lib.MAIN:
        return saved
    return next((slot for slot in sd.load_state()["slots"] if slot.get("id") == saved), None)


# False on a server without the Main emulator (lan_room_server.py --standalone,
# e.g. a remote host): no request counts as the PC's own loopback, and no save
# is "open on Main".
MAIN_DEVICE = True


def main_save_id():
    """The save selected for the Main emulator (ignores this request's save)."""
    if not MAIN_DEVICE:
        return None
    token = sd.REQUEST_SLOT.set(None)
    try:
        return sd.get_active_slot()["id"]
    finally:
        sd.REQUEST_SLOT.reset(token)


def bearer_token(headers):
    scheme, _, token = (headers.get("Authorization") or "").strip().partition(" ")
    return token.strip() if scheme.lower() == "bearer" else ""


def title_route(path):
    """Requests allowed before login: title APIs, terms pages and assets."""
    return (path in TITLE_ROUTES or path.startswith("/web/tos")
            or not path.startswith(("/api/", "/web/", "/internal/")))


def _field(request, name):
    """Read a request field sent as camelCase or PascalCase."""
    return request.get(name, request.get(name[:1].upper() + name[1:]))


def _load_register_user():
    """Reuse the captured user object from /api/user/top."""
    try:
        with open(os.path.join(RAW_DIR, "0004_api_user_top.res.bin"), "rb") as f:
            top = msgpack.unpackb(f.read(), raw=False, strict_map_key=False)
        return top["userPersistentData"]["user"]
    except (OSError, KeyError, TypeError, ValueError) as e:
        print(f"[dgs-bootstrap] WARNING: no captured user/top ({e!r}); "
              "new saves register with a placeholder user", flush=True)
        return {"userId": account_identity.USER_ID, "name": "Noah"}




ROUTES = {
    "/api/game/bootstrap": bootstrap_body,
    "/api/game/provision": provision_body,
    "/api/game/pre-download-info": predownload_info_body,
}

# structured routes that must also return the bearer token header (login,
# registration and transfers are answered by H._account_route instead)
AUTH_ROUTES = set()

# Colopl's ApiHandler hands an ApiError back to the calling screen only on
# HTTP 422; any other status takes its exception path, which shows the
# generic 「エラーが発生しました。再起動します。」 and reboots.  BootScene's
# global error handler switches on the type: 0 shows the message in an
# 「エラー」 dialog and then reboots to the title, 1 and 2 show it and hand
# the error back to the screen, and 5 hands it back without a dialog.
API_ERROR_STATUS = 422
API_ERROR_REBOOT = 0
API_ERROR_SILENT = 5
# The transfer dialog shows its own 「ログインに失敗しました」 and stays open.
TRANSFER_FAILED_TEXT = "引継ぎコードまたはパスワードが正しくありません。"
OPEN_ON_MAIN_TEXT = ("このセーブデータは Main エミュレーターで使用中です。"
                     "ダッシュボードで別のセーブデータを選んでください。")
SAVE_UNAVAILABLE_TEXT = "この端末のセーブデータが見つかりません。"
NOT_LOGGED_IN_TEXT = "ログイン情報を確認できません。タイトル画面に戻ります。"
UNKNOWN_ACCOUNT_TEXT = ("この端末のアカウントが見つかりません。"
                        "タイトル画面右下の「≡」→「データ連携」→「引継ぎコードで連携」から"
                        "セーブデータを連携してください。")

# Real captured responses (camelCase, exact server bytes).  DGS_CAPTURED=0
# falls back to the hand-built PascalCase payloads below.
RAW_DIR = os.path.normpath(os.path.join(HERE, "..", "data", "capture", "raw"))
BOOT_FILE = (
    os.environ.get("DGS_BOOTFILE")
    or (
        "0001_api_game_bootstrap_boot0.res.bin"
        if os.environ.get("DGS_BOOT0", "") not in ("", "0", "false", "False")
        else "0001_api_game_bootstrap.res.bin"
    )
)
CAPTURED = {
    "/api/game/bootstrap": BOOT_FILE,
    "/api/game/provision": "0002_api_game_provision.res.bin",
    # 0215 is a 1-byte "no server" payload captured after a cancel; use the
    # real DGS ticket so a dead server fails fast instead of hanging forever.
    "/api/match/dgs-info": "0216_api_match_dgs-info.res.bin",
}
USE_CAPTURED = os.environ.get("DGS_CAPTURED", "1") not in ("0", "false", "False")


def _build_capture_index():
    """path -> {file, headers} from capture/raw/*.json + *.res.bin (first hit)."""
    idx = {}
    for jf in sorted(glob.glob(os.path.join(RAW_DIR, "*.json"))):
        try:
            with open(jf, encoding="utf-8") as f:
                rec = json.load(f)
        except Exception:
            continue
        p = rec.get("path", "")
        rb = jf[:-5] + ".res.bin"
        if not p or not os.path.isfile(rb) or p in idx:
            continue
        idx[p] = {"file": rb, "headers": rec.get("res_headers", {})}
    return idx


CAPTURE_INDEX = _build_capture_index()


def _safe_headers(h):
    """Only replay headers the client actually needs (bodies are decompressed)."""
    out = {}
    if h.get("authorization"):
        out["Authorization"] = h["authorization"]
    return out


def _response_for_base(path):
    """Return (body, extra_headers) from captured data / structured routes."""
    if EMPTY_MODE:
        return b"\x80", {}  # previous behaviour: empty map {}
    p = path.split("?", 1)[0].rstrip("/")
    if USE_CAPTURED:
        if p in CAPTURED:
            full = os.path.join(RAW_DIR, CAPTURED[p])
            if os.path.isfile(full):
                with open(full, "rb") as f:
                    ent = CAPTURE_INDEX.get(p, {})
                    return f.read(), _safe_headers(ent.get("headers", {}))
        ent = CAPTURE_INDEX.get(p)
        if ent:
            with open(ent["file"], "rb") as f:
                return f.read(), _safe_headers(ent["headers"])
    fn = ROUTES.get(p)
    if fn is None:
        return b"\x80", {}
    return fn(), (dict(AUTH_HEADERS) if p in AUTH_ROUTES else {})


def _receipt_product_id(body):
    """Extract the Play SKU from a PaymentsAndroidDepositRequest.

    The client posts MessagePack {receiptData: "<JSON string>"}; the JSON is
    built by BillingService.ReceiptToJson from the synthetic purchase.
    """
    try:
        req = msgpack.unpackb(body, raw=False, strict_map_key=False)
    except Exception:
        return None
    receipt = req.get("receiptData") or req.get("ReceiptData") or req
    if isinstance(receipt, str):
        try:
            receipt = json.loads(receipt)
        except Exception:
            return None
    if not isinstance(receipt, dict):
        return None
    cands = []
    for k in ("productId", "ProductId", "sku", "Sku", "productIds",
              "ProductIds", "Products", "skus", "Skus"):
        v = receipt.get(k)
        if isinstance(v, str):
            cands.append(v)
        elif isinstance(v, list):
            cands.extend([x for x in v if isinstance(x, str)])
    text = json.dumps(receipt, ensure_ascii=False)
    cands.extend(re.findall(r"jp\.colopl\.gvg\.[A-Za-z0-9_]+", text))
    shop = {p.get("productId") for p in sdsrv._load_shop()}
    for c in cands:
        if c in shop:
            return c
    return cands[0] if cands else None


def android_deposit(body):
    """Simulated /api/payments/android-deposit.

    Credits the active save slot and returns PaymentResult.Deposited (101)
    plus commonData.userPersistentData.  ResponseBase.UpdateLocalCache applies
    that commonData, so the in-game jewel counter refreshes immediately —
    no logout/restart needed.
    """
    pid = _receipt_product_id(body)
    prod = next((p for p in sdsrv._load_shop() if p.get("productId") == pid), None)
    print(f"  [deposit] productId={pid} product={prod and prod.get('productName')}",
          flush=True)
    if not prod:
        return {"paymentResult": 202}  # SystemFailure
    paid = int(prod.get("jewelAmount") or 0)
    free = int(prod.get("bonusJewelAmount") or 0)
    purchase = {
        "ts": datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
        "productId": pid,
        "productName": prod.get("productName"),
        "price": 0,
        "listPrice": prod.get("price"),
        "paid": paid,
        "free": free,
        "source": "android-deposit",
    }
    upd = sdsrv._credit(free, paid, purchase)
    if upd is None:
        return {"paymentResult": 202}
    data = msgpack.unpackb(sdsrv._read_raw(sdsrv.TOP_FILE),
                           raw=False, strict_map_key=False)
    # The client applies this commonData as a FULL cache replacement.  If we
    # returned the raw archive here, every gacha-acquired hero/item would be
    # wiped from the live cache after a purchase (hero 解放数 dropped back to
    # the archive's 17).  Merge the active slot's acquisitions first, exactly
    # like /api/user/top does.
    try:
        st = gacha_lib.load_state()
        ss = gacha_lib.slot_state(st, upd["id"])
        pdata = gacha_lib.apply_slot_profile(data, upd, ss)["userPersistentData"]
    except Exception as e:
        print(f"  ! deposit inventory merge failed: {e}", flush=True)
        pdata = sd.apply_user_top(data, upd).get("userPersistentData") or {}
    jewel = (pdata.get("jewel") or {})
    print(f"  [deposit] credited free+{free} paid+{paid} -> "
          f"free={jewel.get('free')} paid={jewel.get('paid')}", flush=True)
    return {"paymentResult": 101, "commonData": {"userPersistentData": pdata}}


def chara_set_player(body):
    """Dynamic /api/chara/set-player (the hero page's "Use" button).

    Replaying the captured response would always reset user.playerCharaId
    to the hero chosen during recording (ネコ), so every selection snapped
    back to it.  Echo the requested userCharaId, return that hero's grade,
    and persist the choice on the active slot; apply_user_top re-applies it
    to /api/user/top so the choice survives a restart.
    """
    req = msgpack.unpackb(body, raw=False, strict_map_key=False) or {}
    ucid = req.get("userCharaId") or req.get("UserCharaId")
    pdata, slot, _state, _inventory = _merged_top()
    entry = next((c for c in (pdata.get("charas") or [])
                  if isinstance(c, dict)
                  and (c.get("userChara") or {}).get("userCharaId") == ucid),
                 None)
    if entry is None:
        print(f"  ! set-player: userCharaId {ucid} not owned; ignoring",
              flush=True)
        return {}
    if slot:
        sd.update_slot(slot.get("id"), overrides={"playerCharaId": ucid})
    user = dict(pdata.get("user") or {})
    user["playerCharaId"] = ucid
    grade = entry.get("userCharaGrade") or {}
    print(f"  [set-player] chara={grade.get('charaId')} userCharaId={ucid}",
          flush=True)
    return {"userCharaGrade": grade,
            "commonData": {"userPersistentData": {"user": user},
                           "homeResume": True}}


def _merged_top(slot=None, st=None):
    """Archive top + slot overrides + gacha acquisitions (live cache shape)."""
    data = msgpack.unpackb(sdsrv._read_raw(sdsrv.TOP_FILE),
                           raw=False, strict_map_key=False)
    active_profile = slot is None
    if active_profile:
        slot = sd.get_active_slot()
    if st is None:
        st = gacha_lib.load_state()
    ss = gacha_lib.slot_state(st, slot.get("id") if slot else "noah")
    pdata = gacha_lib.apply_slot_profile(data, slot, ss).get("userPersistentData") or {}
    if active_profile:
        _apply_local_hero_positions(slot, pdata)
    return pdata, slot, st, ss


def _apply_local_hero_positions(slot, pdata):
    def other_profiles():
        with gacha_lib._LOCK, sd._LOCK:
            st = gacha_lib.load_state()
            for peer in sd.load_state()["slots"]:
                if peer["id"] != slot["id"]:
                    yield _merged_top(peer, st)[0]

    rank_lib.apply_local_legend_positions(pdata, other_profiles())


def _find_chara(pdata, ucid):
    if not ucid:
        return None
    return next((c for c in (pdata.get("charas") or [])
                 if isinstance(c, dict)
                 and (c.get("userChara") or {}).get("userCharaId") == ucid),
                None)


def chara_change_clothes(body):
    """Dynamic /api/chara/change-clothes (wear / accessory selection).

    The captured response always re-equips the outfit worn during recording
    (skin 401 + cat hat), so every new selection snapped back to it ("forced
    equip") and nothing was saved ("no record").  The client posts the FULL
    desired equip state (skin + color + equipped accessories), so apply it to
    the hero's userChara, persist the entry on the active slot, and echo it
    back: client cache, slot and the next /api/user/top then all agree.
    """
    req = msgpack.unpackb(body, raw=False, strict_map_key=False) or {}
    ucid = req.get("userCharaId")
    pdata, slot, st, ss = _merged_top()
    entry = _find_chara(pdata, ucid)
    if entry is None:
        print(f"  ! change-clothes: userCharaId {ucid} not owned; ignoring",
              flush=True)
        return {}
    uc = dict(entry.get("userChara") or {})
    chara_id = uc.get("charaId") or entry.get("charaId")
    skin_id = req.get("charaSkinId")
    color_id = req.get("charaSkinColorId")
    if skin_id:
        uc["equipSkinId"] = int(skin_id)
    if color_id:
        uc["equipSkinColorId"] = int(color_id)
    acc = {k: int(v) for k, v in req.items()
           if k.endswith("AccessoryId") or k.endswith("AccessoryColorId")}
    uc["equipAccessoryInfo"] = gacha_lib.visible_accessory_equipment(acc) or []
    entry = dict(entry, userChara=uc)
    ss.setdefault("charas", {})[str(chara_id)] = entry
    out_pdata = {"charas": [entry]}
    if skin_id:
        sk = next((s for s in (pdata.get("charaSkins") or [])
                   if isinstance(s, dict)
                   and s.get("charaSkinId") == int(skin_id)), None)
        if sk is not None:
            sk = dict(sk)
            if color_id:
                sk["equipSkinColorId"] = int(color_id)
            ss.setdefault("charaSkins", {})[str(int(skin_id))] = sk
            out_pdata["charaSkins"] = [sk]
    gacha_lib.save_state(st)
    print(f"  [change-clothes] chara={chara_id} skin={uc.get('equipSkinId')} "
          f"color={uc.get('equipSkinColorId')} acc={acc}", flush=True)
    return {"commonData": {"userPersistentData": out_pdata,
                           "homeResume": True}}


def chara_unlock_skin_color(body):
    """Dynamic /api/chara/unlock-skin-color (colour unlock).

    The captured response would overwrite the cache with the recorded skin's
    colour state.  Unlock the requested colour on the owned skin, charge the
    master's unlockCost (color cross) from the slot resources and return the
    new balance, mirroring the recorded response shape.
    """
    req = msgpack.unpackb(body, raw=False, strict_map_key=False) or {}
    color_id = int(req.get("charaSkinColorId") or 0)
    if not color_id:
        return {}
    skin_id = color_id // 100
    pdata, slot, st, ss = _merged_top()
    sk = next((s for s in (pdata.get("charaSkins") or [])
               if isinstance(s, dict) and s.get("charaSkinId") == skin_id),
              None)
    if sk is None:
        print(f"  ! unlock-skin-color: skin {skin_id} not owned; ignoring",
              flush=True)
        return {}
    sk = dict(sk)
    colors = [dict(c) for c in (sk.get("unlockedColors") or [])
              if isinstance(c, dict)]
    already = any(c.get("charaSkinColorId") == color_id for c in colors)
    out_res = []
    if not already:
        sm = gacha_lib._index(gacha_lib.skins()).get(str(skin_id)) or {}
        cm = next((c for c in (sm.get("colors") or [])
                   if isinstance(c, dict) and c.get("id") == color_id), {})
        cost = cm.get("unlockCost") or {"referenceType": 4,
                                        "referenceId": 70001,
                                        "referenceAmount": 10}
        ctype = int(cost.get("referenceType", 4))
        cid = int(cost.get("referenceId", 70001))
        amount = int(cost.get("referenceAmount", 0))
        cur = next((r for r in (pdata.get("resources") or [])
                    if isinstance(r, dict)
                    and r.get("referenceType") == ctype
                    and r.get("referenceId") == cid), None)
        balance = int((cur or {}).get("referenceAmount", 0))
        if balance < amount:
            print(f"  ! unlock-skin-color: balance {balance} < cost {amount}",
                  flush=True)
            return {}
        newbal = balance - amount
        colors.append({"charaSkinColorId": color_id, "level": 0})
        ss.setdefault("resources", {})[f"{ctype}:{cid}"] = {
            "referenceAmount": newbal}
        out_res = [{"referenceType": ctype, "referenceId": cid,
                    "referenceAmount": newbal}]
        print(f"  [unlock-skin-color] skin={skin_id} color={color_id} "
              f"cost={amount} balance={balance}->{newbal}", flush=True)
    sk["unlockedColors"] = colors
    ss.setdefault("charaSkins", {})[str(skin_id)] = sk
    gacha_lib.save_state(st)
    out_pdata = {"charaSkins": [sk]}
    if out_res:
        out_pdata["resources"] = out_res
    return {"commonData": {"userPersistentData": out_pdata,
                           "homeResume": True}}


def _save_chara(st, ss, entry, uc):
    entry = dict(entry, userChara=uc)
    ss.setdefault("charas", {})[str(entry["charaId"])] = entry
    gacha_lib.save_state(st)
    return {"commonData": {"userPersistentData": {"charas": [entry]},
                           "homeResume": True}}


def _chara_change_equipment(body, slots_field, slot_count, request_id, item_id):
    req = msgpack.unpackb(body, raw=False, strict_map_key=False) or {}
    pdata, _, st, ss = _merged_top()
    entry = _find_chara(pdata, req.get("userCharaId"))
    if entry is None:
        return {}
    uc = dict(entry["userChara"])
    if slots_field == "subStyleCardSlots" and req.get("charaStyleCardId"):
        uc["equipStyleCardId"] = int(req["charaStyleCardId"])
    slots = {s["slotNo"]: dict(s) for s in (uc.get(slots_field) or [])
             if isinstance(s, dict) and isinstance(s.get("slotNo"), int)}
    for n in range(1, slot_count + 1):
        slot = slots.setdefault(n, {"slotNo": n})
        value = req.get(f"{request_id}{n}")
        if value:
            slot[item_id] = int(value)
        else:
            slot.pop(item_id, None)
    uc[slots_field] = [slots[n] for n in sorted(slots)]
    return _save_chara(st, ss, entry, uc)


def chara_change_style_card(body):
    return _chara_change_equipment(body, "subStyleCardSlots", 5,
                                   "charaSubStyleCardId", "styleCardId")


def chara_equip_badge(body):
    return _chara_change_equipment(body, "badgeSlots", 4, "badgeId", "badgeId")


def chara_equip_extra_skill(body):
    return _chara_change_equipment(body, "extraSkillSlots", 2,
                                   "extraSkillId", "extraSkillId")


def chara_recommend_badge(query):
    pdata, _, _, _ = _merged_top()
    chara_type = int(query.get("playerCharaType", 1))
    masters = {row["id"]: row for row in gacha_lib.badges()
               if row.get("charaType") == chara_type}
    owned = [row for row in (pdata.get("badges") or []) if row["badgeId"] in masters]
    owned.sort(key=lambda row: (-masters[row["badgeId"]]["rarity"],
                                -row.get("level", 1), row["badgeId"]))
    return {f"badgeId{n}": row["badgeId"] for n, row in enumerate(owned[:4], 1)}


# Default slots and shop prices observed in the communication-settings capture.
_DEFAULT_EMOTES = {f"emoteId{n}": n for n in range(1, 5)}
_EMOTE_PRICES = {5: 300, 7: 300, 8: 300, 9: 300, 10: 300, 11: 300, 4003: 1000}
_EMOTE_CURRENCY = (4, 20001)


def _chara_emote_data(pdata, entry, setting):
    chara_id = entry["charaId"]
    owned = {row["charaEmoteId"] for row in (pdata.get("charaEmotes") or [])}
    owned.update(_DEFAULT_EMOTES.values())
    owned.update(setting.values())
    if chara_id == 4:
        owned.update((4001, 4002))
    emotes = []
    for master in gacha_lib._master(105):
        if master.get("charaId") not in (None, chara_id):
            continue
        emote_id = master["id"]
        if emote_id in owned:
            emotes.append({"emoteId": emote_id, "lockStatus": 1})
        elif emote_id in _EMOTE_PRICES:
            ref_type, ref_id = _EMOTE_CURRENCY
            emotes.append({"emoteId": emote_id, "lockStatus": 2,
                           "unlockCost": {"referenceType": ref_type, "referenceId": ref_id,
                                          "referenceAmount": _EMOTE_PRICES[emote_id]}})
    return emotes


def chara_communication_settings(query):
    pdata, _, _, _ = _merged_top()
    entry = _find_chara(pdata, query.get("userCharaId"))
    if entry is None:
        return {"userCharaEmoteSetting": {}, "emotes": []}
    setting = entry["userChara"].get("emotes")
    if not isinstance(setting, dict):
        setting = _DEFAULT_EMOTES
    return {"userCharaEmoteSetting": setting,
            "emotes": _chara_emote_data(pdata, entry, setting)}


def chara_save_communication_settings(body):
    req = msgpack.unpackb(body, raw=False, strict_map_key=False) or {}
    pdata, _, st, ss = _merged_top()
    entry = _find_chara(pdata, req.get("userCharaId"))
    if entry is None:
        return {"userCharaEmoteSetting": {}}
    uc = dict(entry["userChara"])
    current = uc.get("emotes")
    if not isinstance(current, dict):
        current = _DEFAULT_EMOTES
    owned = {row["emoteId"] for row in _chara_emote_data(pdata, entry, current)
             if row["lockStatus"] == 1}
    setting = {key: req[key] for key in _DEFAULT_EMOTES if req.get(key) in owned}
    uc["emotes"] = setting
    return dict(_save_chara(st, ss, entry, uc), userCharaEmoteSetting=setting)


def chara_unlock_emote(body):
    req = msgpack.unpackb(body, raw=False, strict_map_key=False) or {}
    pdata, _, st, ss = _merged_top()
    entry = _find_chara(pdata, req.get("userCharaId"))
    if entry is None:
        return {}
    setting = entry["userChara"].get("emotes")
    if not isinstance(setting, dict):
        setting = _DEFAULT_EMOTES
    emote = next((row for row in _chara_emote_data(pdata, entry, setting)
                  if row["emoteId"] == req.get("emoteId")), None)
    if emote is None:
        return {}
    cost = emote.get("unlockCost")
    if cost is None:
        return {"emote": emote}
    ref_type, ref_id = _EMOTE_CURRENCY
    balance = next((row["referenceAmount"] for row in (pdata.get("resources") or [])
                    if (row.get("referenceType"), row.get("referenceId")) == (ref_type, ref_id)), 0)
    if balance < cost["referenceAmount"]:
        return {"emote": emote}
    resource = dict(cost, referenceAmount=balance - cost["referenceAmount"])
    unlock = {"charaEmoteId": emote["emoteId"]}
    ss.setdefault("charaEmotes", {})[str(emote["emoteId"])] = unlock
    ss.setdefault("resources", {})[f"{ref_type}:{ref_id}"] = resource
    gacha_lib.save_state(st)
    return {"emote": {"emoteId": emote["emoteId"], "lockStatus": 1},
            "commonData": {"userPersistentData": {"charaEmotes": [unlock],
                                                  "resources": [resource]},
                           "homeResume": True}}


_CHARA_WRITE_ROUTES = {
    "/api/chara/change-clothes": chara_change_clothes,
    "/api/chara/unlock-skin-color": chara_unlock_skin_color,
    "/api/chara/change-style-card": chara_change_style_card,
    "/api/chara/equip-badge": chara_equip_badge,
    "/api/chara/equip-extra-skill": chara_equip_extra_skill,
    "/api/chara/save-communication-settings": chara_save_communication_settings,
    "/api/chara/unlock-emote": chara_unlock_emote,
}
_CHARA_READ_ROUTES = {
    "/api/chara/recommend-badge": chara_recommend_badge,
    "/api/chara/communication-settings": chara_communication_settings,
}


def response_for(path, advertised_host=None):
    """Return (body, extra_headers), applying the active save-slot overrides.

    Slot overrides (name / jewels / level) live in server/slots.json and are
    edited through server/savedata_server.py.  The archived account identity is
    kept; only the visible profile fields are rewritten here.
    """
    body, extra = _response_for_base(path)
    p = path.split("?", 1)[0].rstrip("/")
    advertised_host = advertised_host or net.MUMU_HOST
    guest = sd.REQUEST_SLOT.get()
    if (guest or LAN_CLIENT.get()) and not EMPTY_MODE:
        if p == "/api/game/bootstrap" and HAVE_MSGPACK and not SUNSET_PROBE:
            data = msgpack.unpackb(body, raw=False, strict_map_key=False)
            if isinstance(data, dict):
                # The Android title scene has no start action for phase 0.
                # PreClose (1) enables the normal start and registration flow.
                data.pop("BootType", None)
                data.pop("SunsetTexts", None)
                data.update(bootType=1, sunsetTexts=[])
                body = msgpack.packb(data, use_bin_type=True)
        if p == "/api/game/provision" and HAVE_MSGPACK:
            data = msgpack.unpackb(body, raw=False, strict_map_key=False)
            if isinstance(data, dict):
                data.pop("TosVersions", None)
                data["tosVersions"] = [{"type": kind, "version": GUEST_NOTICE_VERSION} for kind in (1, 2)]
                body = msgpack.packb(data, use_bin_type=True)
    if guest and not EMPTY_MODE:
        player_id = friend_lib.public_id(guest)
        if p == "/api/user/login":
            # Registration and transfers are answered in H._account_route.
            token = account_lib.session_token(guest)
            extra = dict(extra, Authorization=f"Bearer {token}")
    if HAVE_MSGPACK and p in CHARA_MISSION_ROUTES:
        # Rebuilt per hero from the save (chara_missions.py); the archive
        # only holds two heroes' lists.
        pdata = _merged_top()[0]
        if p == "/api/chara-mission/top":
            answer = chara_missions.top_body(pdata)
        else:
            try:
                chara_id = int(dict(parse_qsl(path.partition("?")[2])).get("charaId", ""))
            except ValueError:
                chara_id = 0
            answer = chara_missions.list_body(chara_id, pdata)
        body = msgpack.packb(answer, use_bin_type=True)
    if HAVE_MSGPACK and p == "/api/user/top":
        try:
            data = msgpack.unpackb(body, raw=False, strict_map_key=False)
            slot = sd.get_active_slot()
            st = gacha_lib.load_state()
            ss = gacha_lib.slot_state(st, slot.get("id") if slot else "noah")
            data = gacha_lib.apply_slot_profile(data, slot, ss)
            pdata = data.get("userPersistentData") or {}
            _apply_local_hero_positions(slot, pdata)
            user = pdata.get("user") or {}
            if guest:
                user["userId"] = friend_lib.public_id(slot)
            profile_lib.seed_client_artwork((user.get("iconPath"), user.get("imagePath")),
                                            refresh=True)
            body = msgpack.packb(data, use_bin_type=True)
            with sd._LOCK:
                friend_lib.LocalFriends(sd.load_state()).record_login(friend_lib.public_id(slot))
        except Exception as e:
            if guest:
                raise
            print(f"  ! slot override failed: {e}", flush=True)
    if HAVE_MSGPACK and p == "/api/fixed-data/check-version":
        language = game_language.REQUEST_LANGUAGE.get()
        try:
            body = game_language.localize_check_version(body, language)
        except (OSError, ValueError, msgpack.UnpackException) as error:
            print(f"  ! {language} fixed data unavailable, serving Japanese: {error}", flush=True)
    if HAVE_MSGPACK and p == "/api/game/provision":
        body = _localize_provision(body)
    if HAVE_MSGPACK and p in rank_lib.ROUTES:
        data = msgpack.unpackb(body, raw=False, strict_map_key=False)
        if data.get("gradeInfo" if p == rank_lib.HOME_PATH else "userGrade"):
            pdata, slot, _, _ = _merged_top()
            rank_lib.patch_response(p, data, slot, pdata)
            if p == rank_lib.OVERALL_PATH:
                assist_lib.mark_rank_rewards(data, slot, pdata)
            body = msgpack.packb(data, use_bin_type=True)
    if HAVE_MSGPACK and p == "/api/gacha/top":
        try:
            data = msgpack.unpackb(body, raw=False, strict_map_key=False)
            if isinstance(data, dict):
                gacha_lib.patch_gacha_top(data)
                body = msgpack.packb(data, use_bin_type=True)
        except Exception as e:
            print(f"  ! gacha top patch failed: {e}", flush=True)
    if HAVE_MSGPACK and p == "/api/match/dgs-info":
        data = msgpack.unpackb(body, raw=False, strict_map_key=False)
        server = data.get("gameServer") if isinstance(data, dict) else None
        if isinstance(server, dict):
            server.update(host=advertised_host, port=net.BATTLE_PORT)
            body = msgpack.packb(data, use_bin_type=True)
    if HAVE_MSGPACK and p in ("/api/custom-match/create",
                              "/api/custom-match/info"):
        try:
            data = msgpack.unpackb(body, raw=False, strict_map_key=False)
            room = data.get("prizmRoom")
            if isinstance(room, dict):
                room["tcpAddress"] = f"{advertised_host}:{net.PRIZM_TCP_PORT}"
                room["udpAddress"] = f"{advertised_host}:{net.PRIZM_UDP_PORT}"
                if guest and p == "/api/custom-match/create":
                    room_id, ticket = guest_prizm.issue(player_id, ACCOUNT_TOKEN)
                    room.update(roomId=room_id, tcpToken=ticket, udpToken=ticket)
            match = data.get("customMatch")
            if isinstance(match, dict):
                pdata, slot, _, _ = _merged_top()
                player = profile_lib.custom_match_player(pdata, slot)
                user = player["user"]
                if guest:
                    user["userId"] = player_id
                    match["customMatchId"], match["customMatchCode"] = guest_prizm.room_identity(
                        player_id, ACCOUNT_TOKEN)
                _, grade, _ = rank_lib.snapshot(slot, pdata)
                user["gradeId"] = grade["gradeId"]
                match["players"] = [player]
                match["customMatchName"] = f'{user["name"]}のルーム'
                profile_lib.seed_client_artwork((user.get("iconPath"), user.get("imagePath")))
            summaries = data.get("customMatchRuleSummaries")
            if isinstance(summaries, list):
                try:
                    playable = set(custom_battle.available_room_rules())
                except (OSError, ValueError) as e:
                    print(f"  ! custom room catalogue unavailable: {e}", flush=True)
                    playable = set()
                entries = [*summaries, *custom_maps.extra_summaries(summaries)]
                data["customMatchRuleSummaries"] = [
                    dict(entry, endAt="2099-12-31T23:59:59.000+09:00")
                    for entry in entries if entry["matchRuleId"] in playable
                ]
                types = {entry["matchRuleType"] for entry in data["customMatchRuleSummaries"]}
                if isinstance(data.get("matchRuleTypeInfo"), list):
                    entries = data["matchRuleTypeInfo"]
                    if 5 in types and not any(entry["type"] == 5 for entry in entries):
                        entries.append({"type": 5, "name": custom_maps.SOLO_NAME})
                    data["matchRuleTypeInfo"] = [entry for entry in entries
                                                 if entry["type"] in types]
            body = msgpack.packb(data, use_bin_type=True)
        except Exception as e:
            print(f"  ! prizm room patch failed: {e}", flush=True)
    if HAVE_MSGPACK and p == "/api/payments/list":
        # Service has ended, so the captured payload carries an infoText that
        # makes the client hide the jewel products behind a notice.  Blank it
        # to restore the original shop list (local ¥0 purchases are credited
        # through the dashboard; no Google Play billing is involved).
        try:
            data = msgpack.unpackb(body, raw=False, strict_map_key=False)
            if isinstance(data, dict) and data.get("infoText"):
                data["infoText"] = ""
                body = msgpack.packb(data, use_bin_type=True)
                print("  [shop] infoText cleared -> product list restored", flush=True)
        except Exception as e:
            print(f"  ! payments patch failed: {e}", flush=True)
    return body, extra


_LAST_DGS_FINISH = None
_LOCAL_CUSTOM_RULE_TYPE = None
_LOCAL_HISTORY_MATCH = None
_LOCAL_RANK_UPDATE = None
_BATTLE_LOCK = Lock()
_FINISH_SNAPSHOT_PATH = os.path.join(HERE, "last_finish.json")


def remember_local_start(rule_type, history_match=None):
    global _LOCAL_CUSTOM_RULE_TYPE, _LAST_DGS_FINISH, _LOCAL_HISTORY_MATCH, _LOCAL_RANK_UPDATE
    with _BATTLE_LOCK:
        if (history_match and _LOCAL_HISTORY_MATCH
                and history_match.start_key == _LOCAL_HISTORY_MATCH.start_key):
            return
        _LAST_DGS_FINISH = None
        _LOCAL_CUSTOM_RULE_TYPE = rule_type
        _LOCAL_HISTORY_MATCH = history_match
        _LOCAL_RANK_UPDATE = None


def remember_dgs_finish(body):
    """Keep the server world's settlement so the client finish call can use it."""
    global _LAST_DGS_FINISH, _LOCAL_RANK_UPDATE
    settlement = msgpack.unpackb(body, raw=False, strict_map_key=False)
    with _BATTLE_LOCK:
        if settlement != _LAST_DGS_FINISH:
            _LOCAL_RANK_UPDATE = None
        _LAST_DGS_FINISH = settlement
        local = _LOCAL_HISTORY_MATCH
        if local is not None and not EMPTY_MODE:
            summary = match_history.record(local, settlement)
            if summary and not summary["isDisconnected"]:
                with gacha_lib._LOCK, sd._LOCK:
                    saves = sd.load_state()
                    slot = next((row for row in saves["slots"] if row["id"] == local.slot_id), None)
                    if slot is not None:
                        pdata, _, _, _ = _merged_top(slot)
                        update = rank_lib.credit_local_match(slot, pdata, local.chara_id, local.match_id)
                        if update is not None:
                            sd.save_state(saves)
                            _LOCAL_RANK_UPDATE = update
    # Debug snapshot for CPU-behaviour analysis (per-player kills/damage/...).
    try:
        with open(_FINISH_SNAPSHOT_PATH, "w", encoding="utf-8") as f:
            json.dump(settlement, f, ensure_ascii=False, indent=1, default=repr)
    except Exception as e:
        print(f"  ! last_finish dump failed: {e}", flush=True)


def _apply_this_match(data, result, user_id=None):
    """Replace the archived match's players with the room that just finished.

    The result screen looks players up by playerId. Leaving the archived
    ranking in place shows another match's scores on this room's names, so
    rank 1 is whichever CPU inherited the old top playerId.
    """
    battle = data.get("battleResult") if isinstance(data, dict) else None
    if not isinstance(battle, dict) or not isinstance(result, dict):
        return None
    match = result.get("matchResult")
    if isinstance(match, dict):
        battle["matchResult"] = match
    players = [p for p in (result.get("playerResults") or []) if isinstance(p, dict)]
    if not players:
        return None
    uid = user_id if user_id is not None else _load_register_user().get("userId")
    me = next((p for p in players if p.get("userId") == uid), None)
    if isinstance(me, dict):
        battle["playerResult"] = me
    ranked = sorted(players, key=lambda p: (-int(p.get("totalScore") or 0),
                                            int(p.get("playerId") or 0)))
    battle["playerRanking"] = [
        {"playerId": p.get("playerId"), "team": p.get("team"),
         "score": int(p.get("totalScore") or 0), "rank": index}
        for index, p in enumerate(ranked, start=1)]
    summaries = [p["resultSummary"] for p in players
                 if isinstance(p.get("resultSummary"), dict)]
    if summaries:
        battle["playerResultSummaries"] = summaries
    top = ranked[0]
    battle["mvpPlayerInfo"] = {"playerId": top.get("playerId"), "mvpType": 4}
    members = []
    team = []
    saved = next((row for row in data.get("teamMemberSummaries") or []
                  if isinstance(row, dict) and row.get("userId") == uid), {})
    for player in players:
        user = player.get("userId")
        if not isinstance(user, str) or not user:
            continue
        members.append({
            "userId": user,
            "status": {"friend": 0, "follow": 0, "block": 0},
            "topicLiveSubscriptionStatus": {"isSubscribing": False},
        })
        if user == uid:
            team.append({"userId": user,
                         "mainEmblemId": saved.get("mainEmblemId"),
                         "subEmblemIds": saved.get("subEmblemIds") or []})
        else:
            team.append({"userId": user, "mainEmblemId": None, "subEmblemIds": []})
    data["battleMembers"] = members
    data["teamMemberSummaries"] = team
    # The archived payload also carries that match's profile and tells the
    # client to resume home from it. Applying it drops the live profile and
    # the next scene falls back to the title bootstrap.
    common = data.get("commonData")
    if isinstance(common, dict):
        common["homeResume"] = False
        common["userPersistentData"] = None
        common["missionToastNotificationList"] = []
    reward = data.get("battleReward")
    if isinstance(reward, dict):
        reward["userLevelUpdateInfo"] = None
    data.pop("userCharaGradeUpdateInfo", None)
    return top


class TeamSurvivalSettlementError(ValueError):
    pass


class CannonEscortSettlementError(ValueError):
    pass


class LastHeroSettlementError(ValueError):
    pass


def _apply_team_survival_finish(data, result, user_id=None):
    _apply_native_finish(data, result, TeamSurvivalSettlementError, "Team Survival", user_id)


def _apply_native_finish(data, result, error_type, mode, user_id=None):
    # The custom-room envelope is shared with Crystal Hunter. Its archived
    # battle results are replaced with the current DGS match.
    overall = result.get("overallResult")
    players = result.get("playerResults")
    if not isinstance(overall, dict) or not isinstance(players, list) or not players:
        raise error_type(f"Incomplete {mode} DGS settlement")
    battle = data["battleResult"] = {"overallResult": overall, "playerResultSummaries": []}
    _apply_this_match(data, result, user_id)
    if "playerResult" not in battle:
        raise error_type(f"{mode} DGS settlement is missing the local player")
    native_ranks = {p.get("playerId"): p.get("totalScoreRanking") for p in players
                    if isinstance(p, dict) and p.get("totalScoreRanking")}
    for row in battle["playerRanking"]:
        row["rank"] = native_ranks.get(row["playerId"], row["rank"])
    battle["playerRanking"].sort(key=lambda row: (row["rank"], row["playerId"]))
    battle.pop("mvpPlayerInfo", None)
    mvp_id = result.get("matchMvpPlayerId")
    if mvp_id is not None and any(row["playerId"] == mvp_id for row in battle["playerRanking"]):
        # The DGS result does not include the UI tier. Normal is the default tier here.
        battle["mvpPlayerInfo"] = {"playerId": mvp_id, "mvpType": 1}


def client_battle_finish_body(battle_match_id=None, user_id=None):
    """MatchBattleFinishResponse for the custom room.

    The captured body supplies the response shape. When this room has just
    reported a settlement, the ranking, MVP and member list come from it.
    """
    with _BATTLE_LOCK:
        src = _LAST_DGS_FINISH if isinstance(_LAST_DGS_FINISH, dict) else {}
        rule_type = _LOCAL_CUSTOM_RULE_TYPE
        rank_update = _LOCAL_RANK_UPDATE
    result = src.get("result")
    match = result.get("matchResult") if isinstance(result, dict) else None
    cannon_result = match.get("tankEscortResult") if isinstance(match, dict) else None
    cannon = rule_type == 4 or (rule_type is None and cannon_result is not None)
    if cannon:
        if (not isinstance(cannon_result, dict)
                or any(type(cannon_result.get(key)) is not int for key in (
                    "progressCountA", "progressCountB"))
                or type(match.get("finishCause")) is not int
                or type(match.get("winTeam")) is not int):
            raise CannonEscortSettlementError("Missing native Cannon Escort outcome")
        native_match_id = src.get("battleMatchId")
        if battle_match_id and native_match_id and battle_match_id != native_match_id:
            raise CannonEscortSettlementError("Cannon Escort settlement belongs to another match")
    solo_result = match.get("soloBattleRoyaleResult") if isinstance(match, dict) else None
    solo = rule_type == 5 or (rule_type is None and solo_result is not None)
    if solo:
        players = result.get("playerResults") if isinstance(result, dict) else None
        if (not isinstance(solo_result, dict) or not isinstance(solo_result.get("killLogs"), list)
                or type(match.get("finishCause")) is not int
                or type(match.get("winTeam")) is not int
                or match["winTeam"] not in range(-1, 6)
                or not isinstance(players, list) or len(players) != 6
                or {p.get("team") for p in players if isinstance(p, dict)} != set(range(6))):
            raise LastHeroSettlementError("Missing native Last Hero outcome")
        native_match_id = src.get("battleMatchId")
        if battle_match_id and native_match_id and battle_match_id != native_match_id:
            raise LastHeroSettlementError("Last Hero settlement belongs to another match")
    survival = isinstance(match, dict) and match.get("battleRoyaleResult") is not None
    if cannon or solo or survival or (isinstance(match, dict) and match.get("runeHuntResult") is not None):
        path = os.path.join(HERE, "..", "data", "capture", "session1", "raw",
                            "0040_api_match_battle-finish.res.bin")
    else:
        ent = CAPTURE_INDEX.get("/api/match/battle-finish")
        if not ent:
            return msgpack.packb({}, use_bin_type=True)
        path = ent["file"]
    with open(path, "rb") as f:
        data = msgpack.unpackb(f.read(), raw=False, strict_map_key=False)
    if cannon:
        _apply_native_finish(data, result, CannonEscortSettlementError, "Cannon Escort", user_id)
    elif solo:
        _apply_native_finish(data, result, LastHeroSettlementError, "Last Hero", user_id)
    elif survival:
        _apply_team_survival_finish(data, result, user_id)
    elif isinstance(result, dict):
        _apply_this_match(data, result, user_id)
    if rank_update is not None:
        data["userCharaGradeUpdateInfo"] = rank_update
    return msgpack.packb(data, use_bin_type=True)


# --- WebView pages (ToS, help, ...) must be real HTML, not msgpack ---------
GUEST_NOTICES = {
    "/web/tos/terms": (
        "新しいアカウントを作成します",
        "<strong>「同意する」を選ぶと、全く新しいアカウントが作成されます。</strong>"
        "<br><br>すでにアカウントをお持ちの場合は、「同意しない」でタイトル画面に戻り、"
        "右下の「≡」→「データ連携」→「引継ぎコードで連携」から、"
        "ホスト PC のダッシュボードに表示された引き継ぎ番号とパスワードを入力してください。"
        "<br><br>このページは個人保存用のローカルサーバーが表示しています。",
    ),
    "/web/tos/privacy": (
        "ローカル環境のデータ保存",
        "プレイヤー情報とプレイ記録は、ホスト PC の紐づけ済みセーブデータに保存されます。",
    ),
}
WEB_PAGES = {
    "/web/tos/terms": """<!doctype html><html lang="ja"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<style>body{font-family:sans-serif;padding:24px;line-height:1.8;color:#333}
h1{font-size:20px}h2{font-size:16px;margin-top:24px}</style></head><body>
<h1>フェスバ+ 利用規約</h1>
<p>本ページは非公式の保存用サーバーが返すダミー利用規約です。</p>
<h2>第1条（適用）</h2>
<p>本規約は、本サービスの利用に関する条件を定めるものです。</p>
<h2>第2条（利用登録）</h2>
<p>本サービスは私人による保存目的の環境で運用されています。</p>
<h2>第3条（禁止事項）</h2>
<p>商用利用、再配布、公開は行いません。</p>
<p style="margin-top:48px;color:#888;font-size:12px">Festibattle private preservation PoC</p>
</body></html>""",
}


def _gacha_page_slot():
    """The save the gacha filter pages act on, or None before login.

    A LAN device without a save may only see the title screen, so it must
    not get a token for the Main emulator's save.
    """
    if sd.REQUEST_SLOT.get() is None and LAN_CLIENT.get():
        return None
    try:
        return sd.get_active_slot()
    except LookupError:
        return None


def web_page(p):
    notice = GUEST_NOTICES.get(p.removesuffix(f"/{GUEST_NOTICE_VERSION}").rstrip("/"))
    if notice and (sd.REQUEST_SLOT.get() is not None or LAN_CLIENT.get()):
        title, description = notice
        return (f'<!doctype html><html lang="ja"><meta charset="utf-8">'
                f'<meta name="viewport" content="width=device-width,initial-scale=1">'
                f'<style>body{{font-family:sans-serif;padding:20px;line-height:1.8;color:#333}}'
                f'strong{{color:#c62828;font-size:1.1em}}</style>'
                f'<title>{title}</title><body><h1>{title}</h1><p>{description}</p></body></html>')
    # Gacha screen WebViews (server/gacha_web.py): the ガチャ詳細 dialog shows
    # the banner, the 特定商取引法の表示 button hosts the gacha-list filter.
    try:
        m = re.match(r"^/web/gacha/detail/(\d+)$", p)
        if m:
            return gacha_web.detail_page(int(m.group(1)))
        if p == "/web/news/show":
            return gacha_web.news_page()
        if re.match(r"^/web/gacha/commercial(/|$)", p):
            return gacha_web.filter_page(_gacha_page_slot())
        if re.match(r"^/web/tos/fund(/|$)", p):
            return gacha_web.guide_page(_gacha_page_slot())
    except Exception:
        traceback.print_exc()
    for k, v in WEB_PAGES.items():
        if p.startswith(k):
            return v
    return ("<!doctype html><html><head><meta charset='utf-8'></head>"
            "<body style='font-family:sans-serif;padding:24px'>"
            "<p>Festibattle private preservation server.</p></body></html>")


def localize_raw_response(raw, language, path):
    """A buffered HTTP response with its msgpack body run through the
    language's text dictionary (fixed-data is translated on its own)."""
    head, separator, body = raw.partition(b"\r\n\r\n")
    if not separator or not body or "/fixed-data/" in path:
        return raw
    lines = head.split(b"\r\n")
    headers = {line.split(b":", 1)[0].strip().lower(): index
               for index, line in enumerate(lines[1:], 1) if b":" in line}
    content_type = lines[headers[b"content-type"]] if b"content-type" in headers else b""
    if (b"application/msgpack" not in content_type.lower() or b"content-encoding" in headers
            or b"content-length" not in headers):
        return raw
    length = int(lines[headers[b"content-length"]].split(b":", 1)[1])
    if length != len(body):
        return raw
    translated = game_language.localize_response(body, language)
    if translated is body:
        return raw
    lines[headers[b"content-length"]] = b"Content-Length: " + str(len(translated)).encode()
    return b"\r\n".join(lines) + separator + translated


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass  # we do our own logging

    CDN_HOSTS = ("asset.gvg.colopl.jp", "image.gvg.colopl.jp", "app.gvg.colopl.jp")

    def _serve_fixed_data(self):
        """Serve downloaded fixed-data master tables (real CDN payloads).

        The client asks https://app.gvg.colopl.jp/api/fixed-data/load
        ?dataVersion=<ver>&dataType=<type>.  Each type is cached locally as
        assets/api/fixed-data/load/<type>.msgpack (sha256 verified against the
        check-version summaries).  We answer with the raw MessagePack table,
        exactly like the original CDN did after gzip decoding.
        """
        p = self.path.split("?", 1)[0].rstrip("/")
        if p != "/api/fixed-data/load":
            return False
        q = {}
        query = self.path.partition("?")[2]
        for part in query.split("&"):
            k, _, v = part.partition("=")
            if k:
                q[k] = v
        data_type = q.get("dataType", "")
        if not data_type.isdigit():
            self.send_response(400)
            self.send_header("Content-Length", "0")
            self.end_headers()
            print("  -> 400 fixed-data load without numeric dataType", flush=True)
            return True
        full = os.path.join(ASSETS_DIR, "api", "fixed-data", "load", data_type + ".msgpack")
        if not os.path.isfile(full):
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            print(f"  -> 404 fixed-data type {data_type} not cached: {full}", flush=True)
            return True
        language = game_language.REQUEST_LANGUAGE.get()
        try:
            data = game_language.localized_fixed_data(data_type, language)
        except (OSError, ValueError, msgpack.UnpackException) as error:
            print(f"  ! {language} fixed data {data_type} unavailable, serving Japanese: {error}",
                  flush=True)
            data = None
        if data is None:
            language = game_language.ORIGINAL
            with open(full, "rb") as f:
                data = f.read()
        print(f"  route=fixed-data:{data_type} (ver={q.get('dataVersion')}, {language})", flush=True)
        self.send_response(200)
        self.send_header("Content-Type", "application/msgpack")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)
        print(f"  -> 200 application/msgpack fixed-data {data_type} ({len(data)}B)", flush=True)
        return True

    def _serve_static(self):
        """Serve the locally captured asset tree (read-only).

        The device iptables rule DNATs *all* :443 to this server, so the asset
        CDNs also land here.  https://asset.gvg.colopl.jp/prd/a/... maps to
        assets/a/...
        """
        host = (self.headers.get("Host", "").split(":")[0]).lower()
        p = self.path.split("?", 1)[0]
        if host in self.CDN_HOSTS:
            rel = p
            for pre in ("/prd/", "/prd"):
                if rel.startswith(pre):
                    rel = rel[len(pre):]
                    break
            rel = rel.lstrip("/")
            tag = f"cdn:{host}"
        elif p.startswith("/assets/"):
            rel = p[len("/assets/"):]
            tag = "local"
        else:
            return False
        # Percent-decoded: a few bundle names have spaces (ui_text quotes its URLs).
        rel = unquote(rel).replace("\\", "/")
        # Gacha showcase demo videos (a/video/gacha/skin|extraskill/*) are the
        # cabinets' black-area stage animation and must be served normally.
        # A previous 404 backstop here was a misdiagnosis of the "third
        # recommend" bug (the real failure is the character model not being
        # created) and it silently removed the animation, so do not reinstate
        # any interception for these paths.  Missing files fall through to the
        # generic 404 below.
        full = os.path.normpath(os.path.join(ASSETS_DIR, rel))
        if not full.startswith(ASSETS_DIR + os.sep):
            return False
        if not os.path.isfile(full):
            full = ui_text.built_file(rel) or full
        if not os.path.isfile(full):
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            print(f"  -> 404 missing local file: {full}", flush=True)
            return True
        size = os.path.getsize(full)
        start, end = 0, size - 1
        status = 200
        span = http_util.parse_range(self.headers.get("Range"), size)
        if span == http_util.UNSATISFIABLE:
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{size}")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return True
        if span is not None:
            start, end = span
            status = 206
        length = end - start + 1
        self.send_response(status)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Accept-Ranges", "bytes")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Content-Length", str(length))
        self.end_headers()
        if self.command != "HEAD":
            with open(full, "rb") as f:
                f.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = f.read(min(262144, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        print(f"  -> {status} {tag} file {full} ({length}B of {size}B)", flush=True)
        return True

    def _serve_profile_artwork(self, method, path):
        path = path.removeprefix("/prd").lstrip("/")
        if not path.startswith("ugc/"):
            return False
        try:
            content = profile_lib.artwork_bytes(path)
        except (FileNotFoundError, KeyError, ValueError):
            return False
        if content is None:
            return False
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        if method == "GET":
            self.wfile.write(content)
        return True

    def _serve_assist(self, method, path, body):
        read = method == "GET" and path == assist_lib.TOP
        write = method == "POST" and path in assist_lib.WRITE_ROUTES
        if not (read or write) or not HAVE_MSGPACK or EMPTY_MODE:
            return False
        try:
            request = msgpack.unpackb(body, raw=False, strict_map_key=False) if body else {}
            if not isinstance(request, dict):
                raise ValueError("expected an Assist request map")
            with gacha_lib._LOCK, sd._LOCK:
                saves = sd.load_state()
                slot = sd.get_active_slot(saves)
                pdata, _, _, _ = _merged_top(slot)
                if write:
                    result = assist_lib.edit(path, request, slot, pdata)
                    sd.save_state(saves)
                else:
                    result = assist_lib.top(slot, pdata)
        except (TypeError, ValueError, msgpack.UnpackException):
            self.send_error(400, "Invalid Assist request")
            return True
        except (OSError, KeyError):
            self.send_error(503, "Local Assist data unavailable")
            return True
        payload = msgpack.packb(result, use_bin_type=True)
        self.send_response(200)
        self.send_header("Content-Type", "application/msgpack")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)
        return True

    def _serve_profile(self, method, path, body):
        routes = profile_lib.READ_ROUTES if method == "GET" else profile_lib.WRITE_ROUTES
        handler = routes.get(path) if method in ("GET", "POST") else None
        history = method == "GET" and path == match_history.ROUTE
        social = ((method == "GET" and path in friend_lib.LIST_ROUTES)
                  or (method == "POST" and path in friend_lib.WRITE_ROUTES)
                  or (method in ("GET", "POST") and path == friend_lib.SEARCH_ROUTE))
        ranking = method == "GET" and path in rank_lib.RANKING_ROUTES
        if (handler is None and not (social or history or ranking)) or not HAVE_MSGPACK or EMPTY_MODE:
            return False
        status = 200
        try:
            request = (dict(parse_qsl(self.path.partition("?")[2])) if method == "GET"
                       else msgpack.unpackb(body, raw=False, strict_map_key=False) if body else {})
            if not isinstance(request, dict):
                raise ValueError("expected a request map")
            if history:
                raw_mode = request.get("matchModeType")
                mode = int(raw_mode) if raw_mode else None
                if mode not in (None, 1, 2, 3):
                    raise ValueError("invalid match mode")
                archive = CAPTURE_INDEX.get(path, {}).get("file")
                response = match_history.read(sd.get_active_slot(), mode, archive)
            elif ranking or social or handler in (profile_lib.my_page, profile_lib.public_profile):
                with gacha_lib._LOCK, sd._LOCK:
                    saves = sd.load_state()
                    friends = friend_lib.LocalFriends(saves)
                    st = gacha_lib.load_state()

                    def load_peer(peer):
                        return _merged_top(peer, st)[0]

                    if ranking:
                        accounts = ((peer, slot, load_peer(slot)) for peer, slot in friends.slots.items())
                        response = rank_lib.local_ranking(path, request, accounts, friends.active, friends)
                    elif social:
                        response = profile_lib.friend_response(path, request, friends, load_peer)
                    else:
                        slot = sd.get_active_slot(saves)
                        response = handler(load_peer(slot), slot, request, friends=friends,
                                           load_peer=load_peer)
            else:
                with gacha_lib._LOCK, sd._LOCK:
                    pdata, slot, _, _ = _merged_top()
                    response = handler(pdata, slot, request)
            profile_lib.seed_client_artwork(profile_lib.response_artwork_paths(response))
        except (TypeError, ValueError, KeyError) as exc:
            status = 400
            print(f"  ! profile request failed: {type(exc).__name__}", flush=True)
            response = {}
        except LookupError:
            status, response = 404, {}
        except (OSError, DatabaseError) as exc:
            status, response = 503, {}
            print(f"  ! local profile data unavailable: {exc}", flush=True)
        payload = msgpack.packb(response, use_bin_type=True)
        group = "ranking" if ranking else "friends" if social else "profile"
        print(f"  route={group}:{path.rsplit('/', 1)[-1]} -> {status}",
              flush=True)
        self.send_response(status)
        self.send_header("Content-Type", "application/msgpack")
        self.send_header("Content-Length", str(len(payload)))
        if history or ranking:
            self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)
        return True

    def _serve_episode(self, method, path, body):
        if method != "POST" or path not in episode_lib.ROUTES or not HAVE_MSGPACK or EMPTY_MODE:
            return False
        slot = sd.get_active_slot()
        if not sd.episodes_unlocked(slot):
            return False
        try:
            request = msgpack.unpackb(body, raw=False, strict_map_key=False) if body else {}
            if not isinstance(request, dict):
                raise ValueError("expected an episode request map")
            for key in ("episodeChapterId", "episodeChapterScenarioId"):
                if key in request and type(request[key]) is not int:
                    raise ValueError("expected a numeric episode ID")
        except ValueError:
            status, result = 400, {}
        else:
            try:
                result = episode_lib.handle(path, request, slot["id"], RAW_DIR,
                                            ASSETS_DIR, MANIFEST_HASH)
                status = 200
            except KeyError as exc:
                status, result = (400 if isinstance(exc.args[0], str) else 404), {}
            except OSError as exc:
                print(f"  ! episode catalogue or state unavailable: {exc}", flush=True)
                status, result = 503, {}

        payload = msgpack.packb(result, use_bin_type=True)
        self.send_response(status)
        self.send_header("Content-Type", "application/msgpack")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)
        print(f"  route=episode:{path.rsplit('/', 1)[-1]} -> {status}", flush=True)
        return True

    def _serve_savedata(self, method, body):
        """In-game save select: the title menu's お問い合わせ WebView.

        GET  /web/contact        -> galgame-style save-slot page
        POST /web/savedata/api/* -> same JSON API as savedata_server.py
        """
        p = self.path.split("?", 1)[0].rstrip("/")
        if p == "/web/contact" and method in ("GET", "HEAD"):
            html = sdsrv.PAGE.encode("utf-8")
            print("  route=web:savedata(contact)", flush=True)
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if method != "HEAD":
                self.wfile.write(html)
            print(f"  -> 200 text/html savedata page ({len(html)}B)", flush=True)
            return True
        if p.startswith("/web/savedata/"):
            api = p[len("/web/savedata"):].rstrip("/") or "/"
            # The WebView can only send GET, so refuse requests a browser marks
            # as coming from another site (e.g. an <img> pointing here).
            if sdsrv.cross_site(self.headers, ("http", "https")):
                print(f"  ! cross-site savedata request refused: {api}", flush=True)
                self.send_error(403, "Cross-site request")
                return True
            data = {}
            qs = self.path.split("?", 1)[1] if "?" in self.path else ""
            if qs:
                data.update(dict(parse_qsl(qs, keep_blank_values=True)))
            if body:
                try:
                    posted = json.loads(body.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as e:
                    posted = e
                if not isinstance(posted, dict):
                    print(f"  ! savedata request body is not a JSON object: {api}", flush=True)
                    self.send_error(400, "Request body must be a JSON object")
                    return True
                data.update(posted)
            status, obj = sdsrv.api_dispatch(api, data)
            payload = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            print(f"  route=web:savedata-api:{api} -> {status}", flush=True)
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if method != "HEAD":
                self.wfile.write(payload)
            print(f"  -> {status} application/json ({len(payload)}B)", flush=True)
            return True
        return False

    def _serve_gacha_filter_apply(self, method):
        """GET /web/gacha/filter/apply: the in-game filter page saves here."""
        if self.path.split("?", 1)[0].rstrip("/") != gacha_web.APPLY_PATH:
            return False
        if method != "GET":  # it changes the filter, so not even HEAD
            status, obj = 405, {"ok": False, "error": "unknown"}
        elif sdsrv.cross_site(self.headers, ("http", "https")):
            print("  ! cross-site gacha filter request refused", flush=True)
            status, obj = 403, {"ok": False, "error": "cross_site"}
        else:
            query = self.path.split("?", 1)[1] if "?" in self.path else ""
            try:
                status, obj = gacha_web.apply(dict(parse_qsl(query, keep_blank_values=True)))
            except (OSError, state_store.StateCorruptError) as error:
                self._route_failed("gacha filter", error)
                return True
        payload = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        print(f"  route=web:gacha-filter-apply -> {status}", flush=True)
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        if status == 405:
            self.send_header("Allow", "GET")
        self.end_headers()
        if method != "HEAD":
            self.wfile.write(payload)
        return True

    def _handle(self, method):
        destination = self.connection.getsockname()[0]
        local = (MAIN_DEVICE and destination != net.LAN_HOST
                 and IPv4Address(destination).is_loopback)
        self._dispatch(method, local, net.MUMU_HOST if local else net.LAN_HOST)

    def _dispatch(self, method, local, advertised_host):
        """Answer one request in the game text language of its client.

        A listener with a fixed game_language (one HTTPS port per language,
        lan_room_server.py --standalone) decides it; otherwise the language
        registered for the client's address does.
        """
        try:
            language = (getattr(self.server, "game_language", None)
                        or game_language.language_for(local, self.client_address[0]))
        except (OSError, state_store.StateCorruptError) as error:
            print(f"  ! game language unreadable, using Japanese: {error}", flush=True)
            language = game_language.ORIGINAL
        token = game_language.REQUEST_LANGUAGE.set(language)
        # Another language buffers the response so its texts can be translated.
        real = self.wfile
        if language != game_language.ORIGINAL:
            self.wfile = io.BytesIO()
        try:
            if not (self._serve_asset_url(method)
                    or self._serve_game_language(method, local)):
                self._dispatch_request(method, local, advertised_host)
        finally:
            game_language.REQUEST_LANGUAGE.reset(token)
            if self.wfile is not real:
                raw = self.wfile.getvalue()
                self.wfile = real
                try:
                    raw = localize_raw_response(raw, language, self.path)
                except Exception as error:  # never lose the answer over a translation
                    print(f"  ! response translation failed: {error!r}", flush=True)
                real.write(raw)

    def _serve_asset_url(self, method):
        """GET /re/asset-url?pack=GuestCacheAssets01: download address of one
        asset pack of the one-APK Guest build (asset_url.py); 404 when no
        download is configured.  Presigned addresses expire, so the Guest
        asks again before every pack."""
        path, _, query = self.path.partition("?")
        if path.rstrip("/") != "/re/asset-url":
            return False
        pack = dict(parse_qsl(query)).get("pack", "")
        if method != "GET":
            status, answer = 405, {"ok": False, "error": "use GET"}
        else:
            try:
                url = asset_url.pack_url(pack)
            except ValueError:
                status, answer = 400, {"ok": False, "error": "unknown pack"}
            else:
                if url is None:
                    status, answer = 404, {"ok": False, "error": "no asset download configured"}
                else:
                    status, answer = 200, {"ok": True, "url": url}
        print(f"[asset-url] {method} {pack[:32]!r} -> {status}", flush=True)
        payload = json.dumps(answer).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if method != "HEAD":
            self.wfile.write(payload)
        return True

    def _serve_game_language(self, method, local):
        """GET /re/game-language?lang=<code>: the Guest RE launcher picks the
        game text language for this device before it starts the game.

        A LAN device sets the language for its own address; this PC's
        loopback sets the Main emulator's.  Applies from the next game start.
        """
        path, _, query = self.path.partition("?")
        if path.rstrip("/") != "/re/game-language":
            return False
        language = dict(parse_qsl(query)).get("lang", "")
        status, answer = 200, {"ok": True, "lang": language}
        if method != "GET":
            status, answer = 405, {"ok": False, "error": "use GET"}
        elif language not in game_language.LANGUAGES:
            status, answer = 400, {"ok": False, "error": "unknown language",
                                   "languages": list(game_language.LANGUAGES)}
        else:
            ports = getattr(self.server, "language_ports", None)
            try:
                if ports:
                    # One port per language: the launcher switches to it.
                    answer["port"] = ports[language]
                if getattr(self.server, "device_relay", False):
                    # Connections arrive without the phone's address: the
                    # launcher relays them with a device key (DEVICE_SAVES).
                    answer["deviceRelay"] = True
                if ports:
                    pass  # The port itself names the language.
                elif local:
                    game_language.set_main_language(language)
                else:
                    game_language.set_peer_language(self.client_address[0], language)
            except (OSError, state_store.StateCorruptError) as error:
                self._route_failed("game language", error)
                return True
            # The game reads assets only from its own cache, so the launcher
            # copies the manifest and translated UI bundles in itself.
            answer["assetHash"], answer["files"] = _ui_text_files(language)
        who = "main" if local else self.client_address[0]
        print(f"\n[game-language] {method} {who} -> {status} {language!r}", flush=True)
        payload = json.dumps(answer).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if method != "HEAD":
            self.wfile.write(payload)
        return True

    def _dispatch_request(self, method, local, advertised_host):
        """Pick the save for this request, then answer it.

        The bearer token from /api/user/login decides the save.  Without a
        known token, a request on this PC's loopback is the Main emulator (as
        before); one from the LAN may only run the title screen (bootstrap,
        terms, login, registration, transfer) and download assets.  The old
        LAN rule (source IP -> ADB serial -> Dashboard binding) is still
        honoured so devices keep working until they log in again.
        """
        self._local = local
        path = self.path.split("?", 1)[0].rstrip("/")
        if not local and (path == "/web/contact"
                          or path.startswith(("/web/savedata/", "/internal/"))
                          or path in LOCAL_ONLY_ROUTES):
            self.send_error(403, "LAN route unavailable")
            return
        try:
            binding = account_lib.binding_for_token(bearer_token(self.headers))
            remember_device_save(self._device(), binding)
            if binding is None and not local:
                serial = net.LAN_PEERS.get(self.client_address[0])
                if serial and serial != sdsrv.SERIAL:
                    binding = device_registry.bound_slot(serial, sd.load_state()["slots"])
        except (OSError, state_store.StateCorruptError) as error:
            self._route_failed("account lookup", error)
            return
        # The in-game gacha filter page cannot send the login token with its
        # own fetch(); its request carries a signed page token instead.
        if (binding is None and not local and not title_route(path)
                and path != gacha_web.APPLY_PATH):
            self._refuse(method, path, 401, "Log in from the title screen first",
                         NOT_LOGGED_IN_TEXT)
            return
        if (binding not in (None, account_lib.MAIN) and title_route(path)
                and self._open_on_main(binding)):
            # The title screen needs no save.  Refusing it too would show the
            # reason again after every reboot; the login (by loginId) refuses
            # once, when the player taps to start.
            binding = None
        if binding is None or binding == account_lib.MAIN:
            lan = context = None
            if binding is None and not local:
                lan = LAN_CLIENT.set(True)
        else:
            try:
                if binding["id"] == main_save_id():
                    self._refuse(method, path, 409, "This save is open on the Main emulator; "
                                 "pick another save in the local Dashboard", OPEN_ON_MAIN_TEXT)
                    return
            except LookupError:
                self._refuse(method, path, 409, "This device's save is unavailable",
                             SAVE_UNAVAILABLE_TEXT)
                return
            context = sd.REQUEST_SLOT.set(binding)
            lan = LAN_CLIENT.set(True)
        try:
            self._handle_request(method, advertised_host)
        except LookupError:
            self._refuse(method, path, 409, "This device's save is unavailable",
                         SAVE_UNAVAILABLE_TEXT)
        finally:
            if context is not None:
                sd.REQUEST_SLOT.reset(context)
            if lan is not None:
                LAN_CLIENT.reset(lan)

    def _device(self):
        """Device key the Guest relay sent before TLS, or None."""
        return getattr(self.connection, "festi_device", None)

    def _send_msgpack(self, method, body, headers=None):
        self.send_response(200)
        self.send_header("Content-Type", "application/msgpack")
        self.send_header("Content-Length", str(len(body)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if method != "HEAD":
            self.wfile.write(body)

    def _account_route(self, method, path, body, advertised_host):
        """Title-screen login, registration and transfer (引き継ぎ)."""
        try:
            request = msgpack.unpackb(body, raw=False, strict_map_key=False) if body else {}
        except (ValueError, msgpack.UnpackException) as error:
            self._route_failed(path, error, 400, trace=False)
            return
        if not isinstance(request, dict):
            self._route_failed(path, TypeError("body is not a map"), 400, trace=False)
            return
        device = self.headers.get("App-User-Agent", "")
        try:
            if path == "/api/account-auth/auth-migration-number":
                try:
                    login_id = account_lib.redeem_code(_field(request, "number"),
                                                       _field(request, "password"))
                except account_lib.AccountError as error:
                    # The transfer dialog shows its own failure message and
                    # stays open for another try.
                    self._api_error(method, path, error, TRANSFER_FAILED_TEXT,
                                    API_ERROR_SILENT)
                    return
                print("  route=account:transfer -> new loginId issued", flush=True)
                self._send_msgpack(method, mp_map({"loginId": login_id}))
                return
            if path == "/api/user/register":
                slot, login_id = account_lib.register(device)
                print(f"  route=account:register -> new save {slot['id']}", flush=True)
                user = _load_register_user()
                user["userId"] = friend_lib.public_id(slot)
                user["name"] = slot.get("overrides", {}).get("name", user.get("name"))
                token = account_lib.session_token(slot)
                self._send_msgpack(method, mp_map({"loginId": login_id, "user": user}),
                                   {"Authorization": f"Bearer {token}"})
                return
            # The Guest's background login (NPC button) sends no loginId; on
            # a standalone server its relay names the device instead.
            remembered = device_binding(self._device()) if "loginId" not in request else None
            try:
                binding = (remembered if remembered is not None
                           else account_lib.binding_for_login(_field(request, "loginId"), device))
            except account_lib.AccountError:
                # The Main emulator logs in with the archived loginId, which a
                # clone without account.local.json does not know; keep this
                # PC's loopback answering as Main like before.
                if not getattr(self, "_local", False):
                    raise
                binding = account_lib.MAIN
        except account_lib.AccountError as error:
            if error.status == 404:
                # The loginId stored on the device names no save; show why
                # before the reboot so the player can use a transfer code.
                self._api_error(method, path, error, UNKNOWN_ACCOUNT_TEXT, API_ERROR_REBOOT)
            else:
                self._route_failed(path, error, error.status, trace=False)
            return
        if binding == account_lib.MAIN:
            context = sd.REQUEST_SLOT.set(None)
        else:
            if binding["id"] == main_save_id():
                self._api_error(method, path, "save is open on Main", OPEN_ON_MAIN_TEXT,
                                API_ERROR_REBOOT)
                return
            context = sd.REQUEST_SLOT.set(binding)
        lan = LAN_CLIENT.set(binding != account_lib.MAIN or LAN_CLIENT.get())
        try:
            resp, extra = response_for(self.path, advertised_host)
        finally:
            LAN_CLIENT.reset(lan)
            sd.REQUEST_SLOT.reset(context)
        remember_device_save(self._device(), binding)
        who = "main" if binding == account_lib.MAIN else binding["id"]
        print(f"  route=account:login -> {who}{' (device)' if remembered is not None else ''}",
              flush=True)
        self._send_msgpack(method, resp, extra)

    @staticmethod
    def _open_on_main(binding):
        try:
            return binding["id"] == main_save_id()
        except LookupError:
            return False

    def _refuse(self, method, path, status, reason, message):
        """Refuse a request: game APIs get an ApiError the client can show
        before rebooting to the title, anything else a plain HTTP error."""
        if path.startswith("/api/"):
            self._api_error(method, path, f"{reason} ({status})", message, API_ERROR_REBOOT)
        else:
            self.send_error(status, reason)

    def _api_error(self, method, name, error, message, error_type):
        """Answer with a msgpack ApiError; see API_ERROR_STATUS for the types."""
        print(f"  ! {name} refused: {error} -> {API_ERROR_STATUS} type {error_type}", flush=True)
        body = mp_map({"message": message, "code": API_ERROR_STATUS, "type": error_type})
        self.send_response(API_ERROR_STATUS)
        self.send_header("Content-Type", "application/msgpack")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if method != "HEAD":
            self.wfile.write(body)

    def _route_failed(self, name, error, status=500, trace=True):
        """Answer a failed game API call with an HTTP error instead of 200.

        An empty 200 made the client believe the change happened while the
        save did not; an error makes it reload from the server instead.
        """
        if trace:
            traceback.print_exc()
        print(f"  ! {name} failed: {error!r} -> {status}", flush=True)
        self.close_connection = True
        self.send_error(status)

    def _handle_request(self, method, advertised_host):
        p0 = self.path.split("?", 1)[0].rstrip("/")
        artwork_upload = p0 in ("/api/generated-contents/upload-icon",
                                "/api/generated-contents/upload-image")
        limit = ((profile_lib.MAX_IMAGE_BYTES + 2) // 3 * 4 + 65536 if artwork_upload
                 else MAX_BODY_BYTES)
        try:
            ln = http_util.content_length(self.headers, limit)
        except http_util.BadRequest as error:
            print(f"  ! {method} {p0}: {error}", flush=True)
            self.close_connection = True
            self.send_error(error.status)
            return
        body = self.rfile.read(ln) if ln else b""
        ts = datetime.datetime.now().strftime("%H:%M:%S.%f")[:-3]
        print(f"\n{'='*70}\n[{ts}] {method} {self.path}  (peer {self.client_address[0]})", flush=True)
        for k, v in self.headers.items():
            print(f"    {k}: {http_util.log_header(k, v)}", flush=True)
        if body and artwork_upload:
            print(f"  body: artwork upload ({len(body)}B)", flush=True)
        elif body and credential_body(p0):
            print(f"  body: {len(body)}B hidden (login identifiers)", flush=True)
        elif body:
            hx = body.hex() if len(body) <= 512 else body[:128].hex() + f"...({len(body)}B)"
            print(f"  body ({len(body)}B) hex: {hx}", flush=True)
            print(f"  body msgpack: {mp_decode(body)[:3000]}", flush=True)
        else:
            print("  body: <empty>", flush=True)
        if p0 in ACCOUNT_ROUTES and method == "POST" and HAVE_MSGPACK:
            self._account_route(method, p0, body, advertised_host)
            return
        if self._serve_savedata(method, body):
            return
        if self._serve_gacha_filter_apply(method):
            return
        if method in ("GET", "HEAD") and self._serve_profile_artwork(method, p0):
            return
        if self._serve_assist(method, p0, body):
            return
        if self._serve_profile(method, p0, body):
            return
        if self._serve_episode(method, p0, body):
            return
        if p0 == "/api/gacha/spin" and method == "POST" and HAVE_MSGPACK:
            try:
                obj = gacha_lib.handle_spin(body, msgpack)
                resp = msgpack.packb(obj, use_bin_type=True)
                prods = obj.get("gachaProduct") or {}
                pulled = ", ".join(
                    f"r{r.get('rarity')}:{r.get('resource', {}).get('referenceType')}"
                    f"/{r.get('resource', {}).get('referenceId')}"
                    for r in obj.get("gachaRewards") or [])
                print(f"  route=gacha:spin product={prods.get('id')} "
                      f"gacha={prods.get('gachaId')} [{pulled}]", flush=True)
            except gacha_lib.SpinRefused as e:
                self._route_failed("gacha spin refused", e, 409, trace=False)
                return
            except Exception as e:
                self._route_failed("gacha spin", e)
                return
            print(f"  -> 200 application/msgpack gacha spin ({len(resp)}B)",
                  flush=True)
            self.send_response(200)
            self.send_header("Content-Type", "application/msgpack")
            self.send_header("Content-Length", str(len(resp)))
            self.end_headers()
            if method != "HEAD":
                self.wfile.write(resp)
            return
        if p0 == "/api/payments/android-deposit" and method == "POST" and HAVE_MSGPACK:
            try:
                obj = android_deposit(body)
            except Exception as e:
                traceback.print_exc()
                print(f"  ! deposit failed: {e!r}", flush=True)
                obj = {"paymentResult": 202}
            resp = msgpack.packb(obj, use_bin_type=True)
            print(f"  route=deposit:android paymentResult={obj.get('paymentResult')}", flush=True)
            self.send_response(200)
            self.send_header("Content-Type", "application/msgpack")
            self.send_header("Content-Length", str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)
            return
        if p0 == "/api/chara/set-player" and method == "POST" and HAVE_MSGPACK:
            try:
                obj = chara_set_player(body)
            except Exception as e:
                self._route_failed("set-player", e)
                return
            resp = msgpack.packb(obj, use_bin_type=True)
            print(f"  route=chara:set-player ({len(resp)}B)", flush=True)
            self.send_response(200)
            self.send_header("Content-Type", "application/msgpack")
            self.send_header("Content-Length", str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)
            return
        read_chara = method == "GET" and p0 in _CHARA_READ_ROUTES
        write_chara = method == "POST" and p0 in _CHARA_WRITE_ROUTES
        if HAVE_MSGPACK and (read_chara or write_chara):
            name = p0.rsplit("/", 1)[-1]
            try:
                if write_chara:
                    with gacha_lib._LOCK:
                        obj = _CHARA_WRITE_ROUTES[p0](body)
                else:
                    query = dict(parse_qsl(self.path.partition("?")[2]))
                    obj = _CHARA_READ_ROUTES[p0](query)
            except Exception as e:
                self._route_failed(name, e)
                return
            resp = msgpack.packb(obj, use_bin_type=True)
            print(f"  route=chara:{name} ({len(resp)}B)", flush=True)
            self.send_response(200)
            self.send_header("Content-Type", "application/msgpack")
            self.send_header("Content-Length", str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)
            return
        if (p0 == "/api/custom-match/local-start"
                and method in ("GET", "HEAD") and HAVE_MSGPACK):
            q = dict(parse_qsl(self.path.partition("?")[2], keep_blank_values=True))
            try:
                pending = custom_battle.pending_room_start()
                if pending is None:
                    raise ValueError("No accepted start for a local custom room")
                rule_id = pending['matchRuleId']
                account, slot, _state, _slot_state = _merged_top()
                obj = custom_battle.local_start(int(q.get("charaId") or 0),
                                               int(q.get("playerCharaType") or 1),
                                               account=account, rule_id=rule_id)
                player = obj['players'][0]
                player['playerChara']['assistUnitIds'] = assist_lib.equipped_unit_ids(slot, account)
                match = obj['matchFixedData']['matchData']
                if method == "GET":
                    history_match = match_history.LocalMatch.start(pending, slot, match, player)
                    remember_local_start(history_match.rule, history_match)
            except (OSError, ValueError, KeyError) as e:
                print(f"  ! custom battle data rejected: {e}", flush=True)
                self.send_error(409, "Custom battle configuration unavailable")
                return
            resp = msgpack.packb(obj, use_bin_type=True)
            human = player['playerChara']
            cpu_ids = [p['playerChara']['charaId'] for p in obj['players'][1:]]
            print(f"  route=custom-match:local-start players={len(obj['players'])} "
                  f"ruleId={rule_id} ruleType={match['rule']['matchRuleType']} "
                  f"stage={match['stageSetting']['stage']['id']} "
                  f"hero={human['charaId']} skin={human.get('equipSkinId')}/"
                  f"{human.get('equipSkinColorId')} cpus={cpu_ids} "
                  f"({len(resp)}B)", flush=True)
            self.send_response(200)
            self.send_header("Content-Type", "application/msgpack")
            self.send_header("Content-Length", str(len(resp)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if method != "HEAD":
                self.wfile.write(resp)
            return
        if p0 == "/internal/dgs/battle-finish" and HAVE_MSGPACK:
            # In-process server settlement. InternalDgsBattleFinishResponse has
            # no fields; an empty map is the success body. The client asks for
            # the same outcome afterwards on /api/match/battle-finish.
            try:
                if method == "POST":
                    remember_dgs_finish(body)
            except Exception as e:
                print(f"  ! remember battle-finish failed: {e}", flush=True)
            resp = msgpack.packb({}, use_bin_type=True)
            print(f"  route=internal:battle-finish ({len(resp)}B)", flush=True)
            self.send_response(200)
            self.send_header("Content-Type", "application/msgpack")
            self.send_header("Content-Length", str(len(resp)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if method != "HEAD":
                self.wfile.write(resp)
            return
        if p0 == "/api/match/battle-finish" and method == "POST" and HAVE_MSGPACK:
            try:
                battle_match_id = None
                if _LOCAL_CUSTOM_RULE_TYPE in (4, 5):
                    try:
                        finish_request = msgpack.unpackb(body, raw=False, strict_map_key=False)
                        battle_match_id = finish_request.get("battleMatchId")
                    except (AttributeError, ValueError, TypeError, msgpack.UnpackException) as e:
                        error = LastHeroSettlementError if _LOCAL_CUSTOM_RULE_TYPE == 5 else CannonEscortSettlementError
                        raise error("Invalid local finish request") from e
                resp = client_battle_finish_body(battle_match_id)
                battle = msgpack.unpackb(resp, raw=False, strict_map_key=False)
                result = battle.get("battleResult") or {}
                match = result.get("matchResult") or {}
                ranking = result.get("playerRanking") or []
                top = ranking[0] if ranking else {}
                print(f"  route=match:battle-finish winTeam={match.get('winTeam')} "
                      f"cause={match.get('finishCause')} "
                      f"rank1=player {top.get('playerId')} {top.get('score')}pt "
                      f"rows={len(ranking)} ({len(resp)}B)", flush=True)
            except TeamSurvivalSettlementError as e:
                print(f"  ! {e}", flush=True)
                self.send_error(409, "Team Survival settlement unavailable")
                return
            except (CannonEscortSettlementError, LastHeroSettlementError) as e:
                print(f"  ! {e}", flush=True)
                self.send_error(409, str(e))
                return
            except Exception as e:
                traceback.print_exc()
                print(f"  ! battle-finish synthesis failed: {e}", flush=True)
                if _LOCAL_CUSTOM_RULE_TYPE in (4, 5):
                    self.send_error(409, "Local battle settlement unavailable")
                    return
                resp, _extra = response_for(self.path)
            self.send_response(200)
            self.send_header("Content-Type", "application/msgpack")
            self.send_header("Content-Length", str(len(resp)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(resp)
            return
        if (p0 in ("/api/training/start", "/api/training/finish")
                and method in ("GET", "HEAD") and HAVE_MSGPACK):
            # 練習場 (practice ground): the client runs the battle with its own
            # in-process server world, so a TrainingStartResponse with real
            # MatchFixedData + the archived player roster is enough to play.
            name = p0.rsplit("/", 1)[-1]
            q = dict(parse_qsl(self.path.partition("?")[2], keep_blank_values=True))
            if name == "start":
                try:
                    obj = battle_lib.training_start(
                        int(q.get("charaId") or 0),
                        int(q.get("playerCharaType") or 1))
                    if method == "GET":
                        remember_local_start(None)
                except Exception as e:
                    traceback.print_exc()
                    print(f"  ! training start failed: {e}", flush=True)
                    obj = {}
            else:
                obj = {}
            resp = msgpack.packb(obj, use_bin_type=True)
            print(f"  route=training:{name} chara={q.get('charaId')} "
                  f"players={len(obj.get('players') or [])} ({len(resp)}B)",
                  flush=True)
            self.send_response(200)
            self.send_header("Content-Type", "application/msgpack")
            self.send_header("Content-Length", str(len(resp)))
            self.end_headers()
            if method != "HEAD":
                self.wfile.write(resp)
            return
        if method in ("GET", "HEAD") and self._serve_fixed_data():
            return
        if method in ("GET", "HEAD") and self._serve_static():
            return
        p = self.path.split("?", 1)[0].rstrip("/")
        if p.startswith("/web/"):
            html = web_page(p).encode("utf-8")
            print(f"  route=web:{p}", flush=True)
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if method != "HEAD":
                self.wfile.write(html)
            print(f"  -> 200 text/html ({len(html)}B)", flush=True)
            return
        if EMPTY_MODE:
            route = "EMPTY-MODE"
        elif p in CAPTURED or (USE_CAPTURED and p in CAPTURE_INDEX):
            route = "captured:" + p.rsplit("/", 1)[-1]
        elif p in ROUTES:
            route = "structured:" + p.rsplit("/", 1)[-1]
        else:
            route = "fallback-empty"
        resp, extra = response_for(self.path, advertised_host)
        print(f"  route={route}", flush=True)
        self.send_response(200)
        self.send_header("Content-Type", "application/msgpack")
        self.send_header("Content-Length", str(len(resp)))
        for k, v in extra.items():
            self.send_header(k, v)
            print(f"  res-header {k}: {http_util.log_header(k, v)}", flush=True)
        self.end_headers()
        self.wfile.write(resp)
        preview = resp.hex() if len(resp) <= 512 else resp[:32].hex() + "..."
        print(f"  -> 200 application/msgpack ({len(resp)}B): {preview}", flush=True)

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_PUT(self):
        self._handle("PUT")

    def do_HEAD(self):
        self._handle("HEAD")


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 443
    profile_lib.configure_client_cache(sdsrv.ADB, sdsrv.SERIAL, sdsrv.PACKAGE)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(CERT, KEY)
    srv = ThreadingHTTPServer((net.BIND_HOST, port), H)
    srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    print(f"[dgs-bootstrap] HTTPS {net.BIND_HOST}:{port}  cert={os.path.basename(CERT)}  "
          f"msgpack_lib={HAVE_MSGPACK} — waiting for api.gvg.colopl.jp traffic…", flush=True)
    prepare_languages_in_background()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
