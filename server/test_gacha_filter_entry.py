"""The gacha filter behind the gacha screen's 特定商取引法の表示 button.

Covers the per-save config (and the upgrade from the old single config), the
signed page token, the apply route used by the in-game page (also from LAN
devices whose fetch() carries no login token), and the page texts.
"""

from contextlib import redirect_stdout
from http.server import ThreadingHTTPServer
from io import StringIO
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import msgpack

import gacha_filter as gf
import gacha_web
from local_data import needs_local_data
import savedata_lib as sd


class _TempState(unittest.TestCase):
    def setUp(self):
        self.temp = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(sd, "STATE_PATH", str(self.temp / "slots.json")))
        self.enterContext(patch.object(gf, "FILTER_PATH", str(self.temp / "gacha_filter.json")))
        self.main_id = sd.load_state()["active"]
        self.other = sd.create_slot("Other")


class PerSaveConfigTest(_TempState):
    def test_old_single_config_becomes_mains_save_and_is_backed_up(self):
        old = {"hide_revival": True, "query": "初音", "group": "", "year_from": 2025, "year_to": 0}
        Path(gf.FILTER_PATH).write_text(json.dumps(old, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(gf.load_filter(self.main_id)["query"], "初音")
        self.assertEqual(gf.load_filter(), gf.load_filter(self.main_id))
        self.assertEqual(gf.load_filter(self.other["id"]), gf.DEFAULTS)

        gf.save_filter(self.other["id"], {"group": "shiro"})
        stored = json.loads(Path(gf.FILTER_PATH).read_text(encoding="utf-8"))
        self.assertEqual(stored["version"], 2)
        self.assertEqual(stored["saves"][self.main_id]["year_from"], 2025)
        self.assertEqual(stored["saves"][self.other["id"]]["group"], "shiro")
        backup = json.loads(Path(gf.FILTER_PATH + ".v1.bak").read_text(encoding="utf-8"))
        self.assertEqual(backup, old)

    def test_saves_keep_separate_filters(self):
        gf.save_filter(self.main_id, {"query": "白猫", "year_to": "2025"})
        gf.save_filter(self.other["id"], {"hide_revival": "1"})
        self.assertEqual(gf.load_filter(self.main_id),
                         dict(gf.DEFAULTS, query="白猫", year_to=2025))
        self.assertEqual(gf.load_filter(self.other["id"]), dict(gf.DEFAULTS, hide_revival=True))

    def test_unreadable_file_means_no_filter(self):
        Path(gf.FILTER_PATH).write_text("{broken", encoding="utf-8")
        self.assertEqual(gf.load_filter(self.main_id), gf.DEFAULTS)


class TokenTest(_TempState):
    def test_token_names_its_save_until_it_expires(self):
        token = gf.issue_token(self.other["id"], now=1000)
        self.assertEqual(gf.verify_token(token, now=1000 + gf.TOKEN_TTL), self.other["id"])
        self.assertIsNone(gf.verify_token(token, now=1001 + gf.TOKEN_TTL))

    def test_forged_tokens_are_refused(self):
        token = gf.issue_token(self.other["id"], now=1000)
        save_id, expiry, signature = token.rsplit(".", 2)
        for forged in (f"{self.main_id}.{expiry}.{signature}",
                       f"{save_id}.{int(expiry) + 60}.{signature}",
                       f"{save_id}.{expiry}.{'0' * len(signature)}",
                       "", "garbage", None):
            self.assertIsNone(gf.verify_token(forged, now=1000), forged)


class PageTextTest(unittest.TestCase):
    def test_both_languages_have_the_same_keys_and_placeholders(self):
        zh, ja = gacha_web.TEXT["zh-TW"], gacha_web.TEXT["ja-JP"]
        self.assertEqual(set(zh), set(ja))
        for key in zh:
            self.assertEqual(set(re.findall(r"\{(\w+)\}", zh[key])),
                             set(re.findall(r"\{(\w+)\}", ja[key])), key)

    def test_every_key_the_pages_use_exists(self):
        source = Path(gacha_web.__file__).read_text(encoding="utf-8")
        used = set(re.findall(r"""_tx\(\s*"\w+",\s*"([\w.]+)\"""", source))
        used |= set(re.findall(r"""_fill\("([\w.]+)\"""", source))
        used |= set(re.findall(r"""t\('([\w.]+)'""", source))
        used |= {"err." + code for code in ("expired", "cross_site", "no_save", "network", "unknown")}
        used = {key for key in used if not key.endswith(".")}  # "group." + key etc.
        used |= {"group." + key for key in gf.GROUP_LABELS}
        self.assertTrue(used)
        self.assertEqual(used - set(gacha_web.TEXT["zh-TW"]), set())


@needs_local_data
class InGameFilterTest(_TempState):
    def setUp(self):
        super().setUp()
        import bootstrap_server as bootstrap
        import device_registry
        import gacha_lib
        import network_config as net
        self.bootstrap, self.gacha_lib, self.net = bootstrap, gacha_lib, net
        self.enterContext(patch.object(gacha_lib, "STATE_PATH", str(self.temp / "gacha.json")))
        self.enterContext(patch.object(device_registry, "REGISTRY_PATH", self.temp / "devices.json"))
        self.enterContext(patch.object(net, "LAN_HOST", "127.0.0.1"))  # requests count as LAN
        self.enterContext(patch.object(net, "LAN_PEERS", {}))
        self.enterContext(redirect_stdout(StringIO()))
        server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), bootstrap.H))
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_port}"
        login = msgpack.packb({"loginId": bootstrap.account_lib.legacy_login_id(self.other)})
        with urlopen(Request(self.url + "/api/user/login", data=login), timeout=10) as response:
            self.guest_auth = response.headers["Authorization"]

    def get(self, route, headers=None):
        try:
            with urlopen(Request(self.url + route, headers=headers or {}), timeout=10) as response:
                return response.status, response.read().decode("utf-8")
        except HTTPError as error:
            return error.code, error.read().decode("utf-8", "replace")

    def guest_token(self):
        status, page = self.get("/web/gacha/commercial", {"Authorization": self.guest_auth})
        self.assertEqual(status, 200)
        self.assertIn("id='form'", page)
        return re.search(r'"token": "([^"]+)"', page).group(1)

    def test_guest_applies_with_the_page_token_only(self):
        token = self.guest_token()
        self.assertEqual(gf.verify_token(token), self.other["id"])
        status, body = self.get(f"{gacha_web.APPLY_PATH}?ft={token}&group=shiro&hide_revival=1")
        self.assertEqual(status, 200, body)
        result = json.loads(body)
        self.assertTrue(result["ok"])
        self.assertLess(result["shown"], result["total"])
        self.assertEqual(gf.load_filter(self.other["id"]),
                         dict(gf.DEFAULTS, group="shiro", hide_revival=True))
        self.assertEqual(gf.load_filter(self.main_id), gf.DEFAULTS)  # Main's save untouched

        # The guest's own gacha list follows its filter; Main's list does not.
        guest = next(slot for slot in sd.load_state()["slots"] if slot["id"] == self.other["id"])
        context = sd.REQUEST_SLOT.set(guest)
        try:
            guest_list = self.gacha_lib.patch_gacha_top(self.gacha_lib.gacha_top())["gachaList"]
        finally:
            sd.REQUEST_SLOT.reset(context)
        main_list = self.gacha_lib.patch_gacha_top(self.gacha_lib.gacha_top())["gachaList"]
        self.assertTrue(guest_list)
        self.assertLess(len(guest_list), len(main_list))
        self.assertEqual({gf.group_of(g["name"]) for g in guest_list}, {"shiro"})
        self.assertFalse(any("復刻" in g["name"] for g in guest_list))

    def test_bad_token_and_cross_site_requests_change_nothing(self):
        token = self.guest_token()
        status, body = self.get(f"{gacha_web.APPLY_PATH}?ft=forged&query=x")
        self.assertEqual((status, json.loads(body)["error"]), (403, "expired"))
        status, body = self.get(f"{gacha_web.APPLY_PATH}?ft={token}&query=x",
                                {"Origin": "http://evil.example", "Sec-Fetch-Site": "cross-site"})
        self.assertEqual((status, json.loads(body)["error"]), (403, "cross_site"))
        self.assertEqual(gf.load_filter(self.other["id"]), gf.DEFAULTS)
        self.assertFalse(Path(gf.FILTER_PATH).exists())

    def test_deleted_save_is_reported(self):
        token = self.guest_token()
        sd.delete_slot(self.other["id"])
        status, body = self.get(f"{gacha_web.APPLY_PATH}?ft={token}&query=x")
        self.assertEqual((status, json.loads(body)["error"]), (409, "no_save"))

    def test_device_without_login_gets_no_token(self):
        status, page = self.get("/web/tos/fund")
        self.assertEqual(status, 200)
        self.assertIn('data-t="guide.howTo"', page)
        self.assertNotIn('data-t="guide.current"', page)
        status, _ = self.get("/web/gacha/commercial")
        self.assertNotEqual(status, 200)

    def test_detail_tabs_show_the_banner_not_the_form(self):
        gid = self.gacha_lib._archive_entries()[0]["id"]
        for route in (f"/web/gacha/detail/{gid}", "/web/news/show/"):
            status, page = self.get(route, {"Authorization": self.guest_auth})
            self.assertEqual(status, 200, route)
            self.assertIn('data-t="hint.filter"', page)
            self.assertNotIn("id='form'", page)

    def test_dashboard_picks_the_save(self):
        import savedata_server as dashboard
        status, result = dashboard.api_dispatch(
            "/api/gacha_filter", {"save": self.other["id"], "query": "復刻"})
        self.assertEqual((status, result["save"]), (200, self.other["id"]))
        self.assertEqual(gf.load_filter(self.other["id"])["query"], "復刻")
        self.assertEqual(dashboard.api_dispatch("/api/gacha_filter", {})[1]["save"], self.main_id)
        status, result = dashboard.api_dispatch("/api/gacha_filter", {"save": "missing"})
        self.assertEqual((status, result["error"]), (400, "save slot no longer exists"))


if __name__ == "__main__":
    unittest.main()
