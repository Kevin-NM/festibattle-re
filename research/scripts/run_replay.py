"""Launch the replay private server via the mitmproxy package (not mitmdump.exe).

Some AV products heuristically flag the mitmdump.exe launcher by filename; running
the same tool through python.exe + the mitmproxy package avoids that file-based block.

Run from project root: python research/scripts/run_replay.py
"""
import sys

sys.argv = [
    "mitmdump",
    "--mode", "reverse:https://api.gvg.colopl.jp",
    "--listen-host", "0.0.0.0",
    "--listen-port", "443",
    "--set", "keep_host_header=true",
    "-s", "research/scripts/replay.py",
]

from mitmproxy.tools.main import mitmdump  # noqa: E402

mitmdump()
