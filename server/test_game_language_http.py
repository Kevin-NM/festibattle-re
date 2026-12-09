"""Game text language through the HTTP handlers, with the real fixed data."""

import local_data  # noqa: E402

local_data.require()  # skip on a clone without data/ and certs


from contextlib import redirect_stdout
import hashlib
from http.server import ThreadingHTTPServer
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import urlopen
import unittest
from unittest.mock import patch

import msgpack

import bootstrap_server as bootstrap
import game_language as gl
import savedata_server as dashboard

ZH = "zh-TW"
TRANSLATION = Path(gl.I18N_DIR) / ZH / "fixed-data" / "101.json"


class GameLanguageHttpTest(unittest.TestCase):
    def setUp(self):
        temp = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(gl, "STATE_PATH", str(temp / "game_language.json")))
        self.enterContext(redirect_stdout(StringIO()))
        server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), bootstrap.H))
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_port}"

    def get(self, path):
        with urlopen(self.url + path) as response:
            return response.read()

    def check_version(self):
        return msgpack.unpackb(self.get("/api/fixed-data/check-version"), raw=False)

    def chara_table(self):
        return self.get("/api/fixed-data/load?dataVersion=1&dataType=101")

    def test_loopback_switches_main_to_chinese_and_back(self):
        japanese_version = self.check_version()
        japanese = self.chara_table()
        answer = json.loads(self.get(f"/re/game-language?lang={ZH}"))
        self.assertEqual((answer["ok"], answer["lang"]), (True, ZH))
        self.assertEqual(answer["files"][0]["cache"], f"__manifests/manifest.abbm.{answer['assetHash']}")
        self.assertEqual(gl.main_language(), ZH)

        version = self.check_version()
        body = self.chara_table()
        summary = next(s for s in version["dataSummaries"] if s["type"] == 101)
        self.assertEqual(summary["hash"], hashlib.sha256(body).hexdigest())
        self.assertEqual(summary["size"], len(body))
        self.assertNotEqual(version["dataVersion"], japanese_version["dataVersion"])
        charas = msgpack.unpackb(body, raw=False)["fixedDataList"]["charas"]
        self.assertEqual(next(c for c in charas if c["id"] == 1)["name"], "紅髮冒險家")

        self.get("/re/game-language?lang=ja")
        self.assertEqual(self.chara_table(), japanese)
        self.assertEqual(self.check_version(), japanese_version)

    def test_prepared_languages_answer_from_the_cache(self):
        times = bootstrap.prepare_languages()
        self.assertEqual(set(times), set(gl.LANGUAGES))
        with patch.object(bootstrap.ui_text, "build_manifest", side_effect=AssertionError("rebuilt")), \
                patch.object(gl.msgpack, "unpackb", side_effect=AssertionError("re-read")):
            answer = json.loads(self.get(f"/re/game-language?lang={ZH}"))
            self.assertEqual(answer["files"][0]["cache"], f"__manifests/manifest.abbm.{answer['assetHash']}")
            for name in sorted(Path(gl.FIXED_DATA_DIR).glob("*.msgpack")):
                gl.localized_fixed_data(name.stem, ZH)

    def test_unknown_language_is_refused(self):
        with self.assertRaises(HTTPError) as caught:
            self.get("/re/game-language?lang=en")
        self.assertEqual(caught.exception.code, 400)
        self.assertEqual(gl.main_language(), "ja")

    def test_dashboard_sets_main_language_and_asks_for_a_restart(self):
        with patch.object(dashboard, "_set_dirty") as dirty:
            status, answer = dashboard.api_dispatch("/api/game-language", {"lang": ZH})
            self.assertEqual((status, answer["lang"]), (200, ZH))
            dirty.assert_called_once_with(True)
            status, answer = dashboard.api_dispatch("/api/game-language", {"lang": "xx"})
            self.assertEqual(status, 400)
        self.assertTrue(dashboard.is_mutation("/api/game-language", {"lang": ZH}))
        self.assertFalse(dashboard.is_mutation("/api/game-language", {}))


@unittest.skipUnless(TRANSLATION.is_file(), "no zh-TW character translation yet")
class StoredTranslationTest(unittest.TestCase):
    def test_every_character_translation_still_matches_the_japanese(self):
        with open(Path(gl.FIXED_DATA_DIR) / "101.msgpack", "rb") as f:
            data = msgpack.unpackb(f.read(), raw=False, strict_map_key=False)
        translations = json.loads(TRANSLATION.read_text(encoding="utf-8"))
        self.assertEqual(gl.apply_translations(data, translations), [])


if __name__ == "__main__":
    unittest.main()
