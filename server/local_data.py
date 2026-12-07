"""Skip tests that need this machine's game data, captures or certificates.

Those files are not in git (see data/README.md), so on a fresh clone the tests
that replay the archived account are reported as skipped instead of failing.
Call `require()` at the top of a test module, before importing server code
that reads the data, or decorate a class or test with `@needs_local_data`.
"""

import os
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

REQUIRED = {
    "captured account": os.path.join(ROOT, "data", "capture", "raw", "0004_api_user_top.res.bin"),
    "master data": os.path.join(ROOT, "data", "assets", "api", "fixed-data", "load", "101.msgpack"),
    "Prizm certificate": os.path.join(HERE, "certs", "prizm.crt"),
}


def missing():
    return [name for name, path in REQUIRED.items() if not os.path.isfile(path)]


def reason():
    return "needs local data: " + ", ".join(missing())


def require():
    """Skip the whole calling test module when local data is absent."""
    if missing():
        raise unittest.SkipTest(reason())


needs_local_data = unittest.skipIf(bool(missing()), reason() if missing() else "")
