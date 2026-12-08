import hashlib
import os
from pathlib import Path
import re
import tempfile
import unittest

import apk_split

INSTALLED = "/data/app/~~ab==/jp.colopl.gvg-cd==/split_UnityDataAssetPack.apk"


class FakeDevice:
    """Files and a few shell commands of a rooted device."""

    def __init__(self):
        self.files = {INSTALLED: b"original"}
        self.mtime = 100
        self.commands = []
        self.pushes = 0

    def md5(self, path):
        return hashlib.md5(self.files[path]).hexdigest() if path in self.files else None

    def stat(self, path):
        return f"{len(self.files[path])} {self.mtime}"

    def shell(self, command):
        self.commands.append(command)
        if command.startswith("pm path"):
            return f"package:/data/app/~~ab==/jp.colopl.gvg-cd==/base.apk\npackage:{INSTALLED}\n"
        if command.startswith("stat -c"):
            marker = self.files.get(apk_split.MARKER, b"").decode()
            return self.stat(INSTALLED) + "\n" + marker
        match = re.fullmatch(r"md5sum '([^']+)'( 2>/dev/null; true)?", command)
        if match:
            digest = self.md5(match.group(1))
            return f"{digest}  {match.group(1)}\n" if digest else ""
        if command.startswith("mkdir -p"):
            keep = re.search(r"\] \|\| rm", command) and re.search(r"= '([^']+)' \]", command).group(1)
            for path in [p for p in self.files if p.startswith(apk_split.DEVICE_CACHE + "/")
                         and p.endswith((".apk", ".part"))]:
                if os.path.basename(path) != keep:
                    del self.files[path]
            return ""
        match = re.fullmatch(r"mv '([^']+)' '([^']+)'", command)
        if match:
            self.files[match.group(2)] = self.files.pop(match.group(1))
            return ""
        match = re.match(r"cp '([^']+)' '([^']+)' && .* && echo \"(\w+) \$\(stat", command)
        if match:
            self.files[match.group(2)] = self.files[match.group(1)]
            self.mtime += 1
            self.files[apk_split.MARKER] = f"{match.group(3)} {self.stat(INSTALLED)}".encode()
            return ""
        raise AssertionError(f"unexpected command: {command}")

    def push(self, local, remote):
        self.pushes += 1
        self.files[remote] = Path(local).read_bytes()


class SyncTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.ja = Path(folder.name, "ja.apk")
        self.ja.write_bytes(b"japanese split")
        self.zh = Path(folder.name, "zh.apk")
        self.zh.write_bytes(b"chinese split")
        self.device = FakeDevice()

    def sync(self, local):
        return apk_split.sync(self.device.shell, self.device.push, "jp.colopl.gvg", local)

    def test_installs_once_and_switches_back_without_pushing(self):
        self.assertTrue(self.sync(self.zh))
        self.assertEqual(self.device.files[INSTALLED], b"chinese split")
        self.device.commands.clear()
        self.assertFalse(self.sync(self.zh))
        self.assertEqual(len(self.device.commands), 2)  # pm path, stat + marker

        self.assertTrue(self.sync(self.ja))
        self.assertEqual(self.device.files[INSTALLED], b"japanese split")
        self.assertTrue(self.sync(self.zh))
        self.assertEqual(self.device.files[INSTALLED], b"chinese split")
        self.assertEqual(self.device.pushes, 2)
        cached = [p for p in self.device.files if p.endswith(".apk") and p.startswith(apk_split.DEVICE_CACHE)]
        self.assertEqual(len(cached), 2)

    def test_reinstalls_when_the_split_was_replaced(self):
        self.sync(self.zh)
        self.device.files[INSTALLED] = b"something else"
        self.device.mtime += 5
        self.assertTrue(self.sync(self.zh))
        self.assertEqual(self.device.files[INSTALLED], b"chinese split")

    def test_rejects_unexpected_paths(self):
        with self.assertRaises(apk_split.SplitError):
            apk_split.installed_path(lambda command: "package:/sdcard/x'; rm -rf /;/split_UnityDataAssetPack.apk",
                                     "jp.colopl.gvg")


if __name__ == "__main__":
    unittest.main()
