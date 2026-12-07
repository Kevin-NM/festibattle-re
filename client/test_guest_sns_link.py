from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / "guest_re"))
import build  # noqa: E402


BASE = 0x88C0000
SIZE = 0x5000


def tiny_elf(path, words, base=BASE):
    """One PT_LOAD segment covering the patched methods."""
    header = bytearray(64)
    header[:4] = b"\x7fELF"
    header[4:7] = bytes((2, 1, 1))  # 64-bit, little endian, version 1
    struct.pack_into("<HHIQQQIHHHHHH", header, 16, 3, 183, 1, 0, 64, 0, 0, 64, 56, 1, 64, 0, 0)
    program = struct.pack("<IIQQQQQQ", 1, 5, 0, base, base, SIZE, SIZE, 0x1000)
    body = bytearray(SIZE)
    body[:120] = header + program
    for address, word in words.items():
        struct.pack_into("<I", body, address - base, word)
    path.write_bytes(body)


def word_at(path, address, base=BASE):
    return struct.unpack_from("<I", path.read_bytes(), address - base)[0]


class SnsLinkRedirectTest(unittest.TestCase):
    def original_words(self):
        words = {address: build.SNS_LINK_ENTRY for address in build.SNS_LINK_BUTTONS}
        words[build.CLICK_TRANSFER_CODE] = build.CLICK_TRANSFER_CODE_ENTRY
        return words

    def test_every_sns_button_branches_to_transfer_code(self):
        with TemporaryDirectory() as temporary:
            binary = Path(temporary) / "libil2cpp.so"
            tiny_elf(binary, self.original_words())
            build.redirect_sns_links(binary)
            for address in build.SNS_LINK_BUTTONS:
                word = word_at(binary, address)
                self.assertEqual(word >> 26, 0b000101)  # unconditional B
                offset = (word & 0x3FFFFFF) << 2
                self.assertEqual(address + offset, build.CLICK_TRANSFER_CODE)
            self.assertEqual(word_at(binary, build.CLICK_TRANSFER_CODE),
                             build.CLICK_TRANSFER_CODE_ENTRY)

    def test_unknown_library_is_left_untouched(self):
        with TemporaryDirectory() as temporary:
            binary = Path(temporary) / "libil2cpp.so"
            words = self.original_words()
            words[build.SNS_LINK_BUTTONS[-1]] = 0xD503201F  # nop: a different build
            tiny_elf(binary, words)
            before = binary.read_bytes()
            with self.assertRaises(ValueError):
                build.redirect_sns_links(binary)
            self.assertEqual(binary.read_bytes(), before)

    def test_patching_twice_is_rejected(self):
        with TemporaryDirectory() as temporary:
            binary = Path(temporary) / "libil2cpp.so"
            tiny_elf(binary, self.original_words())
            build.redirect_sns_links(binary)
            with self.assertRaises(ValueError):
                build.redirect_sns_links(binary)


class AccountLinkTrackingTest(unittest.TestCase):
    base = build.ADJUST_ACCOUNT_LINK & ~0xFFF

    def test_adjust_handler_returns_immediately(self):
        with TemporaryDirectory() as temporary:
            binary = Path(temporary) / "libil2cpp.so"
            tiny_elf(binary, {build.ADJUST_ACCOUNT_LINK: build.ADJUST_ACCOUNT_LINK_ENTRY}, self.base)
            build.skip_account_link_tracking(binary)
            self.assertEqual(word_at(binary, build.ADJUST_ACCOUNT_LINK, self.base), build.RET)
            with self.assertRaises(ValueError):
                build.skip_account_link_tracking(binary)


def conditional_target(address, word):
    if word >> 24 in (0x36, 0x37):  # tbz / tbnz: imm14
        return address + ((word >> 5) & 0x3FFF) * 4
    if word >> 24 in (0x34, 0x35):  # cbz / cbnz (32-bit): imm19
        return address + ((word >> 5) & 0x7FFFF) * 4
    raise AssertionError(f"unexpected branch {word:#x}")


class BillingFailureDialogTest(unittest.TestCase):
    def library(self, temporary, words):
        # One segment spanning both MoveNext methods, sparse on disk.
        checks = [check for check, _word, _done in build.BILLING_FAILURE_DIALOGS]
        base = min(checks) & ~0xFFF
        path = Path(temporary) / "libil2cpp.so"
        size = max(checks) + 4 - base
        header = bytearray(64)
        header[:4] = b"\x7fELF"
        header[4:7] = bytes((2, 1, 1))
        struct.pack_into("<HHIQQQIHHHHHH", header, 16, 3, 183, 1, 0, 64, 0, 0, 64, 56, 1, 64, 0, 0)
        program = struct.pack("<IIQQQQQQ", 1, 5, 0, base, base, size, size, 0x1000)
        with path.open("wb") as stream:
            stream.write(header + program)
            for address, word in words.items():
                stream.seek(address - base)
                stream.write(struct.pack("<I", word))
            stream.truncate(size)
        return path, base

    def test_store_failures_finish_like_success(self):
        with TemporaryDirectory() as temporary:
            originals = {check: word for check, word, _done in build.BILLING_FAILURE_DIALOGS}
            binary, base = self.library(temporary, originals)
            for check, word, done in build.BILLING_FAILURE_DIALOGS:
                # Each original branch already targets the completion block.
                self.assertEqual(conditional_target(check, word), done)
            build.skip_billing_failure_dialogs(binary)
            for check, _word, done in build.BILLING_FAILURE_DIALOGS:
                word = word_at(binary, check, base)
                self.assertEqual(word >> 26, 0b000101)  # unconditional B
                self.assertEqual(check + ((word & 0x3FFFFFF) << 2), done)
            with self.assertRaises(ValueError):
                build.skip_billing_failure_dialogs(binary)

    def test_unknown_library_is_left_untouched(self):
        with TemporaryDirectory() as temporary:
            check, word, _done = build.BILLING_FAILURE_DIALOGS[0]
            binary, _base = self.library(temporary, {check: word})  # home check missing
            before = binary.read_bytes()
            with self.assertRaises(ValueError):
                build.skip_billing_failure_dialogs(binary)
            self.assertEqual(binary.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
