"""Range, Content-Length and log-redaction helpers (no local data needed)."""

from email.message import Message
import unittest

import http_util
from http_util import UNSATISFIABLE, parse_range


def headers(**values):
    message = Message()
    for key, value in values.items():
        message[key.replace("_", "-")] = value
    return message


class ParseRangeTest(unittest.TestCase):
    def test_satisfiable_ranges(self):
        for header, expected in (
            ("bytes=0-99", (0, 99)),
            ("bytes=100-", (100, 999)),
            ("bytes=990-2000", (990, 999)),  # end clamped to the file
            ("bytes=-500", (500, 999)),       # last 500 bytes, not the first
            ("bytes=-5000", (0, 999)),        # suffix longer than the file
            ("bytes = 5-9", (5, 9)),
        ):
            with self.subTest(header=header):
                self.assertEqual(parse_range(header, 1000), expected)

    def test_whole_file_for_missing_malformed_or_multiple_ranges(self):
        for header in (None, "", "bytes=0-1,5-6", "items=0-9", "bytes=a-b",
                       "bytes=9-5", "bytes=-", "bytes=5", "bytes=٣-٥"):
            with self.subTest(header=header):
                self.assertIsNone(parse_range(header, 1000))

    def test_unsatisfiable_ranges(self):
        self.assertEqual(parse_range("bytes=1000-", 1000), UNSATISFIABLE)
        self.assertEqual(parse_range("bytes=-0", 1000), UNSATISFIABLE)
        self.assertEqual(parse_range("bytes=-10", 0), UNSATISFIABLE)


class ContentLengthTest(unittest.TestCase):
    def test_valid_lengths(self):
        self.assertEqual(http_util.content_length(headers(), 10), 0)
        self.assertEqual(http_util.content_length(headers(Content_Length=" 7 "), 10), 7)
        self.assertEqual(http_util.content_length(headers(Content_Length="10"), 10), 10)

    def test_invalid_and_oversized_lengths(self):
        for value, status in (("abc", 400), ("-1", 400), ("1e3", 400), ("٣", 400), ("11", 413)):
            with self.subTest(value=value):
                with self.assertRaises(http_util.BadRequest) as caught:
                    http_util.content_length(headers(Content_Length=value), 10)
                self.assertEqual(caught.exception.status, status)


class LogHeaderTest(unittest.TestCase):
    def test_credentials_are_hidden(self):
        self.assertEqual(http_util.log_header("Authorization", "Bearer abc.def"), "Bearer <redacted>")
        self.assertEqual(http_util.log_header("cookie", "sid=1"), "<redacted>")
        self.assertEqual(http_util.log_header("Set-Cookie", "sid=1; Path=/"), "<redacted>")
        self.assertEqual(http_util.log_header("Content-Type", "application/msgpack"),
                         "application/msgpack")


if __name__ == "__main__":
    unittest.main()
