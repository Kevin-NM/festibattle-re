"""Regression test for the debug force file."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import msgpack

from local_data import needs_local_data
import gacha_lib as gl
import savedata_lib as sd


@needs_local_data
class GachaForceFileTest(unittest.TestCase):
    def test_malformed_force_file_is_ignored_and_the_spin_still_succeeds(self):
        temp = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(sd, "STATE_PATH", str(temp / "slots.json")))
        self.enterContext(patch.object(gl, "STATE_PATH", str(temp / "gacha.json")))
        force = temp / "gacha_force.json"
        force.write_text("{not json", encoding="utf-8")
        sd.set_jewels(sd.DEFAULT_SLOT["id"], free=100000)
        product = gl.gacha_top()["gachaList"][0]["products"][0]
        with patch("traceback.print_exc"):
            result = gl.handle_spin(msgpack.packb({"gachaProductId": product["id"]}), msgpack)
        self.assertEqual(len(result["gachaRewards"]), product["spinCount"])
        self.assertFalse(force.exists())


if __name__ == "__main__":
    unittest.main()
