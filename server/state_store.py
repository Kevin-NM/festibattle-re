"""Crash- and concurrency-safe storage for the local JSON state files.

`start.bat` runs two processes that share `slots.json` and `gacha_state.json`
(the game server and the dashboard), and each serves requests on many
threads.  Everything that reads, changes and writes those files goes through
`LOCK`, which is re-entrant inside a thread and also excludes the other
process through an OS file lock.

Reads never replace a damaged file with defaults: the damaged copy is kept as
`<file>.corrupt-<time>`, the last good copy (`<file>.bak`) is restored when
there is one, and otherwise `StateCorruptError` is raised so that no request
can overwrite the player's data.
"""

import json
import os
import shutil
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
LOCK_PATH = os.path.join(HERE, ".state.lock")
LOCK_TIMEOUT = 30.0
REPLACE_RETRIES = 40
RETRY_DELAY = 0.05

if os.name == "nt":
    import msvcrt

    def _try_lock(fd):
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False

    def _unlock(fd):
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _try_lock(fd):
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    def _unlock(fd):
        fcntl.flock(fd, fcntl.LOCK_UN)


class StateCorruptError(RuntimeError):
    """A state file is unreadable and no backup could be restored."""


class StateLock:
    """Re-entrant lock shared by threads and by processes using `path`."""

    def __init__(self, path, timeout=LOCK_TIMEOUT):
        self.path = path
        self.timeout = timeout
        self._local = threading.RLock()
        self._depth = 0
        self._fd = None

    def acquire(self):
        self._local.acquire()
        if self._depth == 0:
            try:
                self._fd = self._acquire_file()
            except BaseException:
                self._local.release()
                raise
        self._depth += 1
        return True

    def release(self):
        self._depth -= 1
        if self._depth == 0:
            fd, self._fd = self._fd, None
            try:
                _unlock(fd)
            finally:
                os.close(fd)
        self._local.release()

    __enter__ = acquire

    def __exit__(self, *exc):
        self.release()

    def _acquire_file(self):
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        deadline = time.monotonic() + self.timeout
        while not _try_lock(fd):
            if time.monotonic() >= deadline:
                os.close(fd)
                raise TimeoutError(f"state lock busy: {self.path}")
            time.sleep(RETRY_DELAY)
        return fd


LOCK = StateLock(LOCK_PATH)


def _retry(action):
    """Windows refuses a replace while another process has the file open."""
    for attempt in range(REPLACE_RETRIES):
        try:
            return action()
        except PermissionError:
            if attempt == REPLACE_RETRIES - 1:
                raise
            time.sleep(RETRY_DELAY)


def _parse(path, validate):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if validate is not None and not validate(data):
        raise ValueError("unexpected structure")
    return data


def read_json(path, default, validate=None):
    """Load `path`; return `default()` only when the file does not exist."""
    with LOCK:
        if not os.path.isfile(path):
            return default()
        try:
            return _retry(lambda: _parse(path, validate))
        except ValueError as error:  # bad JSON, bad encoding or wrong shape
            return _recover(path, validate, error)


def _recover(path, validate, error):
    stamp = time.strftime("%Y%m%d-%H%M%S")
    kept = f"{path}.corrupt-{stamp}"
    shutil.copyfile(path, kept)
    print(f"  ! state file unreadable ({error}); kept as {kept}", flush=True)
    backup = path + ".bak"
    try:
        data = _parse(backup, validate)
    except (OSError, ValueError):
        raise StateCorruptError(
            f"{path} is unreadable and has no usable backup; "
            f"the damaged copy is {kept}") from error
    _replace_with_copy(backup, path)
    print(f"  ! restored {path} from {backup}", flush=True)
    return data


def _replace_with_copy(src, dst):
    fd, tmp = tempfile.mkstemp(prefix=os.path.basename(dst) + ".", suffix=".tmp",
                               dir=os.path.dirname(dst) or ".")
    os.close(fd)
    try:
        shutil.copyfile(src, tmp)
        _retry(lambda: os.replace(tmp, dst))
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def write_json(path, data, indent=2):
    """Atomically replace `path`, keeping the previous good file as `.bak`."""
    with LOCK:
        directory = os.path.dirname(path) or "."
        fd, tmp = tempfile.mkstemp(prefix=os.path.basename(path) + ".", suffix=".tmp",
                                   dir=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=indent)
                f.flush()
                os.fsync(f.fileno())
            if os.path.isfile(path):
                try:
                    _parse(path, None)
                except (OSError, ValueError):
                    pass  # never let a damaged file replace the last good backup
                else:
                    _replace_with_copy(path, path + ".bak")
            _retry(lambda: os.replace(tmp, path))
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
