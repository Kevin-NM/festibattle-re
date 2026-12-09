#!/usr/bin/env python3
"""Festibattle private revival — galgame save-slot launcher + account dashboard.

Serves a local web UI (default http://127.0.0.1:8090/) with three panels:

  ACCOUNT   live preview of the active slot (decoded from the captured
            /api/user/top response with the slot overrides applied),
            quick jewel grants and the launch button.
  JEWEL SHOP the products restored from the captured /api/payments/list,
            sold locally for ¥0 (sandbox credit, no Google Play billing).
  SAVE DATA  galgame-style slots: create / select / edit / delete, plus an
            arbitrary JSON override merged into userPersistentData.

The DGS mock server (server/bootstrap_server.py) reads the same server/slots.json and
overlays the active slot's overrides on /api/user/top, and blanks the sales-ended
infoText on /api/payments/list so the native shop shows the products again.

The same page/API is served inside the game WebView at /web/contact (the
renamed セーブデータ title-menu button).

Run:  python server/savedata_server.py [port]
"""
import base64
import binascii
import hmac
import json
import os
import shlex
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import IPv4Address
from urllib.parse import parse_qsl

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import savedata_lib as sd  # noqa: E402
import account_lib  # noqa: E402
import account_presets  # noqa: E402
import local_settings  # noqa: E402
import device_registry  # noqa: E402
import game_language  # noqa: E402
import http_util  # noqa: E402
import network_config as net  # noqa: E402
import rank_lib  # noqa: E402
import ui_text  # noqa: E402

try:
    import msgpack  # noqa: F401
    HAVE_MSGPACK = True
except Exception:
    msgpack = None
    HAVE_MSGPACK = False

# Device settings: environment, then server/settings.local.json (local_settings).
ADB = local_settings.ADB
SERIAL = local_settings.MAIN_SERIAL
PACKAGE = local_settings.GAME_PACKAGE
ACTIVITY = local_settings.GAME_ACTIVITY
MAX_BODY_BYTES = 4 * 1024 * 1024

RAW_DIR = os.path.normpath(os.path.join(HERE, "..", "data", "capture", "raw"))
TOP_FILE = "0004_api_user_top.res.bin"
PAY_FILE = "0005_api_payments_list.json"

# Frida-based local billing bypass.  The hook lives inside the game process,
# so it has to be re-attached after every launch; the daemon does that.
# The client must stay on frida 16.x: the on-device server is 16.7.19 and
# billing_hook.js needs the Java bridge that frida 17 API scripts no longer
# bundle.  venv16 ships the matching 16.7.19 client.
FRIDA_PY = local_settings.FRIDA_PYTHON
HOOK_DAEMON = os.path.normpath(os.path.join(
    HERE, "..", "client", "billing_autohook.py"))


def _ensure_hook_daemon():
    """Start the billing autohook daemon if it is not running yet."""
    if not (os.path.isfile(FRIDA_PY) and os.path.isfile(HOOK_DAEMON)):
        return False
    try:
        subprocess.Popen(
            [FRIDA_PY, HOOK_DAEMON],
            cwd=os.path.normpath(os.path.join(HERE, "..")),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=(getattr(subprocess, "DETACHED_PROCESS", 0)
                           | getattr(subprocess, "CREATE_NO_WINDOW", 0)),
        )
        return True
    except OSError as error:
        print(f"[savedata] billing hook daemon failed to start: {error!r}", flush=True)
        return False


_SHOP_CACHE = None


def _read_raw(name):
    full = os.path.join(RAW_DIR, name)
    if not os.path.isfile(full):
        return None
    with open(full, "rb") as f:
        return f.read()


def _load_shop():
    """Products from the captured /api/payments/list (first hit wins)."""
    global _SHOP_CACHE
    if _SHOP_CACHE is not None:
        return _SHOP_CACHE
    prods = []
    full = os.path.join(RAW_DIR, PAY_FILE)
    try:
        with open(full, encoding="utf-8") as f:
            rec = json.load(f)
        for p in (rec.get("res") or {}).get("jewelProducts", []):
            prods.append({
                "productId": p.get("productId"),
                "productName": p.get("productName"),
                "note": p.get("note", ""),
                "price": p.get("price", 0),
                "jewelAmount": p.get("jewelAmount", 0),
                "bonusJewelAmount": p.get("bonusJewelAmount", 0),
                "layoutType": p.get("layoutType", 1),
                "imageId": p.get("imageId"),
            })
    except Exception as e:
        print(f"  ! shop load failed: {e}", flush=True)
    _SHOP_CACHE = prods
    return prods


def _count(v):
    return len(v) if isinstance(v, (list, dict)) else 0


def _profile(slot):
    import gacha_lib

    raw = _read_raw(TOP_FILE)
    if raw is None:
        raise FileNotFoundError(TOP_FILE)
    data = msgpack.unpackb(raw, raw=False, strict_map_key=False)
    inventory = gacha_lib.slot_state(gacha_lib.load_state(), slot["id"])
    return gacha_lib.apply_slot_profile(data, slot, inventory)["userPersistentData"]


def _account_preview(slot):
    """Return the visible fields from the same profile the game receives."""
    if not HAVE_MSGPACK:
        return {}
    try:
        p = _profile(slot)
        user = p.get("user") or {}
        lvl = user.get("level") or {}
        jewel = p.get("jewel") or {}
        return {
            "userId": user.get("userId"),
            "name": user.get("name"),
            "level": lvl.get("level"),
            "exp": lvl.get("exp"),
            "nextLevelExp": lvl.get("nextLevelExp"),
            "free": jewel.get("free"),
            "paid": jewel.get("paid"),
            "charas": sum(bool(c.get("userChara")) for c in p.get("charas", [])
                          if isinstance(c, dict)),
            "skins": _count(p.get("charaSkins")),
            "accessories": _count(p.get("charaAccessories")),
            "styleCards": _count(p.get("charaStyleCards")),
            "badges": _count(p.get("badges")),
            "extraSkills": _count(p.get("extraSkills")),
            "emotes": _count(p.get("charaEmotes")),
            "emblems": _count(p.get("emblems")),
            "ugcMaterials": _count(p.get("ugcMaterials")),
            "tickets": _count(p.get("gachaTickets")),
        }
    except Exception as e:
        print(f"  ! account preview failed: {e}", flush=True)
        return {}


def _rank_api(params):
    slot = next((s for s in sd.load_state()["slots"] if s["id"] == params.get("id")), None)
    if slot is None:
        return 404, {"ok": False, "error": "找不到此存檔"}
    try:
        pdata = _profile(slot)
        view = rank_lib.dashboard_view(slot, pdata)
    except (OSError, ValueError, KeyError) as e:
        print(f"  ! rank dashboard data unavailable: {e}", flush=True)
        return 503, {"ok": False, "error": "目前無法讀取英雄排位資料"}
    all_legend = params.get("allLegend") == "1"
    if "charaId" not in params and not all_legend:
        return 200, {"ok": True, **view}
    if all_legend:
        if not view["heroes"]:
            return 400, {"ok": False, "error": "此存檔尚未解鎖英雄"}
        changes = {}
    else:
        try:
            chara_id, current, best = (int(str(params[k])) for k in ("charaId", "current", "best"))
        except (KeyError, ValueError):
            return 400, {"ok": False, "error": "請輸入整數 RP"}
        if not any(row["id"] == chara_id for row in view["heroes"]):
            return 400, {"ok": False, "error": "此存檔尚未解鎖該英雄"}
        if not 0 <= current <= best <= rank_lib.MAX_POINT:
            return 400, {"ok": False, "error": "RP 必須為非負整數，最高 RP 須大於或等於目前 RP"}
        legend = params.get("legend") == "1"
        if legend and current < view["legendMinimum"]:
            return 400, {"ok": False, "error": f"Legend 目前 RP 須至少為 {view['legendMinimum']}"}
        changes = {"chara_id": chara_id, "current": current, "best": best, "legend": legend}
    try:
        slot, dirty = sd.set_rank_points(slot["id"], pdata, **changes)
    except LookupError:
        return 404, {"ok": False, "error": "找不到此存檔"}
    except ValueError as e:
        return 400, {"ok": False, "error": str(e)}
    return 200, {"ok": True, "dirty": dirty, **rank_lib.dashboard_view(slot, pdata)}


def _transfer_code(params):
    """Issue or revoke the 引き継ぎコード a device enters on the title screen."""
    slot_id, action = params.get("id"), params.get("action", "issue")
    if not isinstance(slot_id, str) or action not in ("issue", "revoke"):
        return 400, {"ok": False, "error": "引き継ぎコードの指定が無効です"}
    try:
        if action == "revoke":
            account_lib.revoke_code(slot_id)
            return 200, {"ok": True}
        return 200, {"ok": True, "code": account_lib.issue_code(slot_id)}
    except account_lib.AccountError as error:
        return error.status, {"ok": False, "error": "找不到這個存檔"}


def _create_preset(params):
    preset = params.get("preset")
    if not isinstance(preset, str) or preset not in account_presets.LABELS:
        return 400, {"ok": False, "error": "請選擇有效的帳號預設"}
    try:
        _profile({"id": "preset-preview", "preset": preset})
    except Exception as e:
        print(f"  ! preset validation failed: {e}", flush=True)
        return 503, {"ok": False, "error": "本機主資料或帳號樣板無法載入"}
    slot = sd.create_slot(account_presets.LABELS[preset], preset=preset,
                          player_name=account_presets.PLAYER_NAMES[preset])
    return 201, {"ok": True, "slot": slot}


def _record_purchase(slot_id, purchase):
    with sd._LOCK:
        st = sd.load_state()
        for s in st["slots"]:
            if s.get("id") != slot_id:
                continue
            s.setdefault("purchases", []).append(purchase)
            sd.save_state(st)
            return s
        return None


def _shown_jewels(slot):
    """(free, paid) the game currently shows; raises if it cannot be built."""
    jewel = _profile(slot).get("jewel") or {}
    return int(jewel.get("free") or 0), int(jewel.get("paid") or 0)


def _credit(free=0, paid=0, purchase=None):
    """Add jewels (and record the purchase) on the active slot in one write.

    Returns None when the slot or its current balance cannot be read, so a
    broken preview never overwrites the balance with only the added amount.
    """
    slot = sd.get_active_slot()
    try:
        return sd.add_jewels(slot["id"], free, paid, purchase, balance=_shown_jewels)
    except Exception as e:
        print(f"  ! jewel credit failed: {e}", flush=True)
        return None


def _adb_shell(args, timeout):
    """Run `adb shell` on the main device; raise RuntimeError if it failed.

    adb exits non-zero when the device is missing, but `am start` reports a
    bad activity only in its output ("Error: ..."), so both are checked.
    """
    result = subprocess.run([ADB, "-s", SERIAL, "shell", *args],
                            capture_output=True, text=True, errors="replace",
                            timeout=timeout,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    output = "\n".join(part.strip() for part in (result.stdout, result.stderr) if part.strip())
    failed = result.returncode != 0 or any(
        line.startswith(("Error", "error:", "Exception")) for line in output.splitlines())
    if failed:
        detail = output.splitlines()[-1] if output else f"exit {result.returncode}"
        raise RuntimeError(f"adb {' '.join(args[:2])} 失敗（{SERIAL}）：{detail}")
    return output


def _sync_main_ui_text():
    """Copy the manifest and UI text bundles of Main's language into its game cache.

    The game reads assets only from its cache, and it deletes the manifest of
    the language it stopped using, so this runs before every launch.
    """
    import gacha_lib

    language = game_language.main_language()
    _, files = ui_text.cache_files(language, gacha_lib.MANIFEST_HASH)
    copied = ui_text.sync_device(_root_shell, _push, f"/sdcard/Android/data/{PACKAGE}/files/cache/caches",
                                 files)
    if copied:
        print(f"[savedata] game text {language}: copied {len(copied)} files", flush=True)


def _sync_main_split():
    """Install the asset-pack split with the screen text of Main's language (apk_split)."""
    import apk_split

    language = game_language.main_language()
    local = apk_split.local_split(language, log=lambda line: print(f"[savedata] {line}", flush=True))
    if local is None:
        return
    if apk_split.sync(_root_shell, _push, PACKAGE, local):
        print(f"[savedata] screen text {language}: installed {local.name} "
              f"({local.parent.name})", flush=True)


def _root_shell(command):
    # adb joins its arguments with spaces for the device shell.
    return _adb_shell(["su", "-c", shlex.quote(command)], 60)


def _push(local, remote):
    result = subprocess.run([ADB, "-s", SERIAL, "push", local, remote],
                            capture_output=True, text=True, errors="replace", timeout=300,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode != 0:
        raise RuntimeError(f"adb push 失敗（{SERIAL}）：{result.stderr.strip()}")


def _set_dirty(flag):
    """Remember whether slots.json changed since the client last logged in.

    The game only pulls the profile via POST /api/user/top during login, so
    dashboard edits reach the client on the next (re)launch.  The flag lets the
    page show an explicit "apply / restart" banner instead of silently
    appearing to do nothing.
    """
    with sd._LOCK:
        st = sd.load_state()
        st["dirty"] = bool(flag)
        sd.save_state(st)

PAGE = open(os.path.join(HERE, "dashboard_page.html"), encoding="utf-8").read()

GACHA_FILTER_KEYS = ("hide_revival", "query", "group", "year_from", "year_to")


def _gacha_filter_api(params):
    """Read or update the gacha-list filter of one save.

    `save` picks the save (default: the one Main is using).  Any known filter
    key in the request means "save"; otherwise the current config plus a
    preview count is returned.
    """
    try:
        import gacha_filter as gf
        import gacha_lib as gl
    except Exception as e:  # pragma: no cover - surfaced in the dashboard
        return 200, {"ok": False, "error": str(e)}

    save_id = str(params.get("save") or "") or gf.main_save_id()
    if not any(slot.get("id") == save_id for slot in sd.load_state()["slots"]):
        return 400, {"ok": False, "error": "save slot no longer exists"}
    if any(k in params for k in GACHA_FILTER_KEYS):
        cfg = gf.save_filter(save_id, params)
    else:
        cfg = gf.load_filter(save_id)
    return 200, dict(
        gl.filter_summary(cfg), ok=True, save=save_id, config=cfg,
        groups=[{"key": k, "label": v} for k, v in gf.GROUP_LABELS.items()])


# Paths that only read; everything else changes saves, devices or the game.
READ_ONLY_ROUTES = {"/api/state", "/api/gacha_filter", "/api/rank"}


def _game_language_api(params):
    """Game text language of the Main emulator; changes apply on restart."""
    language = params.get("lang")
    if language is not None:
        if language not in game_language.LANGUAGES:
            return 400, {"ok": False, "error": "遊戲語言設定無效"}
        if language != game_language.main_language():
            game_language.set_main_language(language)
            _set_dirty(True)
    return 200, {"ok": True, "lang": game_language.main_language(),
                 "languages": list(game_language.LANGUAGES)}


def is_mutation(path, params):
    """Whether a dashboard API request changes state."""
    params = params or {}
    if path == "/api/gacha_filter":
        return any(key in params for key in GACHA_FILTER_KEYS)
    if path == "/api/rank":
        return "charaId" in params or params.get("allLegend") == "1"
    if path == "/api/game-language":
        return "lang" in params
    return path not in READ_ONLY_ROUTES


def cross_site(headers, schemes=("http",)):
    """True when a browser says the request came from another site.

    Blocks pages elsewhere from driving the API with <img>/<form>/fetch;
    the dashboard's own page sends same-origin requests (or none of these
    headers at all, like command-line clients).
    """
    host = headers.get("Host")
    origin = headers.get("Origin")
    if origin is not None and origin not in {f"{scheme}://{host}" for scheme in schemes}:
        return True
    site = headers.get("Sec-Fetch-Site")
    return site is not None and site not in ("same-origin", "none")


def api_dispatch(p, params=None):
    """Shared JSON API for both the PC dashboard and the in-game WebView.

    Returns (http_status, obj).  `p` must be the bare path, e.g. "/api/state".
    `params` holds query-string values (the in-game WebView cannot POST).
    """
    params = params or {}
    if p == "/api/state":
        st = sd.load_state()
        active = sd.get_active_slot(st)
        return 200, {
            "active": st.get("active"),
            "activeLabel": active.get("label"),
            "slots": [dict(slot, unlockEpisodes=sd.episodes_unlocked(slot))
                      for slot in st["slots"]],
            "account": _account_preview(active),
            "shop": _load_shop(),
            "purchases": active.get("purchases", []),
            "dirty": bool(st.get("dirty")),
            "transfer": account_lib.summary(),
            "mainAccount": account_lib.MAIN,
            "gameLanguage": game_language.main_language(),
        }
    if p == "/api/transfer-code":
        return _transfer_code(params)
    if p == "/api/gacha_filter":
        return _gacha_filter_api(params)
    if p == "/api/rank":
        return _rank_api(params)
    if p == "/api/game-language":
        return _game_language_api(params)
    if p == "/api/episode-unlock":
        value = params.get("enabled")
        if value not in ("1", "0"):
            return 400, {"ok": False, "error": "劇情全開設定無效"}
        enabled = value == "1"
        if not sd.set_episode_unlock(params.get("id"), enabled):
            return 404, {"ok": False, "error": "找不到此存檔"}
        return 200, {"ok": True, "unlockEpisodes": enabled}
    if p == "/api/create":
        _set_dirty(True)
        return 200, {"ok": True, "slot": sd.create_slot(params.get("label") or None)}
    if p == "/api/select":
        ok = bool(sd.select_slot(params.get("id", "")))
        if ok:
            _set_dirty(True)
        return 200, {"ok": ok}
    if p == "/api/delete":
        ok = sd.delete_slot(params.get("id", ""))
        if ok:
            _set_dirty(True)
        return 200, {"ok": ok}
    if p == "/api/update":
        b = dict(params)
        sid = b.pop("id", "")
        label = b.pop("label", None) or None
        extra_raw = b.pop("extra", None)
        ov = {}
        for k in ("name", "freeJewel", "paidJewel", "level", "exp"):
            if k not in b:
                continue
            v = b[k]
            if k == "name":
                ov[k] = v
                continue
            if v is None or v == "":
                continue
            try:
                ov[k] = int(v)
            except (TypeError, ValueError):
                continue
        if extra_raw is not None:
            extra_raw = extra_raw.strip()
            if extra_raw:
                try:
                    extra = json.loads(extra_raw)
                except Exception as e:
                    return 200, {"ok": False, "error": "JSON: %s" % e}
                if not isinstance(extra, dict):
                    return 200, {"ok": False, "error": "extra must be a JSON object"}
                ov["extra"] = extra
            else:
                ov["extra"] = None  # sentinel: update_slot pops it
        slot = sd.update_slot(sid, label, ov)
        if slot:
            _set_dirty(True)
        return 200, {"ok": bool(slot), "slot": slot}
    if p == "/api/grant":
        try:
            free = int(params.get("free") or 0)
            paid = int(params.get("paid") or 0)
        except (TypeError, ValueError):
            return 200, {"ok": False, "error": "bad amount"}
        upd = _credit(free, paid)
        if upd is not None:
            _set_dirty(True)
        return 200, {"ok": upd is not None, "slot": upd}
    if p == "/api/buy":
        pid = params.get("productId", "")
        prod = next((x for x in _load_shop() if x["productId"] == pid), None)
        if not prod:
            return 200, {"ok": False, "error": "unknown product"}
        paid = int(prod.get("jewelAmount") or 0)
        free = int(prod.get("bonusJewelAmount") or 0)
        purchase = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "productId": pid,
            "productName": prod.get("productName"),
            "price": 0,
            "listPrice": prod.get("price"),
            "paid": paid,
            "free": free,
        }
        upd = _credit(free, paid, purchase)
        if upd is not None:
            _set_dirty(True)
        return 200, {"ok": upd is not None, "product": prod, "purchase": purchase}
    if p == "/api/launch":
        try:
            _adb_shell(["am", "force-stop", PACKAGE], 20)
            _sync_main_split()
            _sync_main_ui_text()
            _adb_shell(["am", "start", "-n", ACTIVITY], 30)
        except (OSError, subprocess.SubprocessError, RuntimeError, ValueError) as e:
            # Keep the "changes pending" flag: the game never reloaded them.
            return 200, {"ok": False, "error": str(e)}
        _ensure_hook_daemon()
        _set_dirty(False)
        return 200, {"ok": True}
    return 404, {"error": "not found"}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _json(self, obj, status=200):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        """Parsed JSON object body ({} when empty); raises BadRequest."""
        n = http_util.content_length(self.headers, MAX_BODY_BYTES)
        if not n:
            return {}
        try:
            body = json.loads(self.rfile.read(n).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise http_util.BadRequest(400, f"請求內容不是有效的 JSON：{error}") from None
        if not isinstance(body, dict):
            raise http_util.BadRequest(400, "請求內容必須是 JSON 物件")
        return body

    def _query(self):
        qs = self.path.split("?", 1)[1] if "?" in self.path else ""
        return dict(parse_qsl(qs, keep_blank_values=True))

    def _authorized(self):
        """With a Dashboard password: the request must carry it (HTTP Basic,
        any user name); otherwise answer 401 and return False."""
        password = local_settings.DASHBOARD_PASSWORD
        if not password:
            return True
        scheme, _, value = (self.headers.get("Authorization") or "").partition(" ")
        try:
            given = base64.b64decode(value.strip(), validate=True).decode("utf-8").partition(":")[2]
        except (binascii.Error, UnicodeDecodeError):
            given = ""
        if scheme.lower() == "basic" and hmac.compare_digest(given.encode("utf-8"),
                                                             password.encode("utf-8")):
            return True
        self.close_connection = True
        data = json.dumps({"ok": False, "error": "需要 Dashboard 密碼"}, ensure_ascii=False).encode("utf-8")
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="Festibattle Dashboard", charset="UTF-8"')
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)
        return False

    def _trusted(self, method, message="請從本機 Dashboard 操作"):
        """Loopback client, our own Host (no DNS rebinding), same-site page,
        and JSON for every POST; otherwise answer 403 and return False.
        With a Dashboard password (already checked) any client and Host may
        call: a rebinding page cannot send the password."""
        host = self.headers.get("Host")
        port = self.server.server_port
        local = (IPv4Address(self.client_address[0]).is_loopback
                 and host in (f"127.0.0.1:{port}", f"localhost:{port}"))
        if ((local or bool(local_settings.DASHBOARD_PASSWORD))
                and not cross_site(self.headers)
                and (method != "POST"
                     or self.headers.get_content_type() == "application/json")):
            return True
        self.close_connection = True
        self._json({"ok": False, "error": message}, 403)
        return False

    def _devices(self, method, body=None):
        if not self._trusted(method, "請從本機 Dashboard 管理裝置"):
            return
        connected, adb_error = device_registry.discover(ADB)
        state = sd.load_state()
        active = sd.get_active_slot(state)
        slots = state["slots"]
        try:
            if method == "POST":
                if not isinstance(body, dict):
                    raise ValueError("裝置資料格式錯誤")
                device_registry.bind(body.get("serial"), body.get("label"), body.get("slotId"),
                                     main_serial=SERIAL, active_slot=active, slots=slots,
                                     connected=connected)
            result = device_registry.dashboard_view(SERIAL, active, slots, connected, adb_error)
        except json.JSONDecodeError:
            self._json({"ok": False, "error": "無法讀取已儲存的裝置資料"}, 500)
            return
        except ValueError as error:
            self._json({"ok": False, "error": str(error)}, 400)
            return
        except OSError:
            self._json({"ok": False, "error": "無法存取已儲存的裝置資料"}, 500)
            return
        self._json({"ok": True, **result})

    def do_GET(self):
        if not self._authorized():
            return
        p = self.path.split("?", 1)[0]
        if p == "/api/devices":
            self._devices("GET")
        elif p in ("/", "/index.html"):
            data = PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
        else:
            self._api("GET", p, self._query())

    def do_POST(self):
        if not self._authorized():
            return
        p = self.path.split("?", 1)[0]
        try:
            body = self._body()
        except http_util.BadRequest as error:
            self.close_connection = True
            self._json({"ok": False, "error": str(error)}, error.status)
            return
        if p == "/api/devices":
            self._devices("POST", body)
            return
        if p == "/api/create-preset":
            if not self._trusted("POST", "請從本機 Dashboard 建立預設"):
                return
            status, obj = _create_preset(body if isinstance(body, dict) else {})
            self._json(obj, status)
            return
        params = self._query()
        if isinstance(body, dict):
            params.update(body)
        self._api("POST", p, params)

    def _api(self, method, path, params):
        if not self._trusted(method):
            return
        if method != "POST" and is_mutation(path, params):
            self._json({"ok": False, "error": "變更請用 POST（application/json）"}, 405)
            return
        status, obj = api_dispatch(path, params)
        self._json(obj, status)


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8090
    _ensure_hook_daemon()
    srv = ThreadingHTTPServer((net.DASHBOARD_BIND_HOST, port), Handler)
    print(f"[savedata] http://{net.DASHBOARD_BIND_HOST}:{port}/  adb={ADB} serial={SERIAL}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
