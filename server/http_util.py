"""Small HTTP parsing helpers shared by the local servers."""

UNSATISFIABLE = "unsatisfiable"

# Headers whose values are credentials; logs show only their scheme.
SECRET_HEADERS = {"authorization", "proxy-authorization", "cookie", "set-cookie"}


def _digits(text):
    return text.isascii() and text.isdigit()


class BadLength(ValueError):
    """Content-Length the server will not read; `status` is the reply code."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def content_length(headers, limit):
    """Return the request body length, or raise BadLength.

    A non-numeric or negative length is rejected (400) so a request can
    neither crash the handler nor make `rfile.read` wait for the peer to
    close; a length above `limit` is refused (413) before anything is read.
    """
    raw = headers.get("Content-Length")
    if raw is None or raw.strip() == "":
        return 0
    raw = raw.strip()
    if not _digits(raw):
        raise BadLength(400, f"invalid Content-Length {raw[:20]!r}")
    length = int(raw)
    if length > limit:
        raise BadLength(413, f"body of {length} bytes exceeds {limit}")
    return length


def parse_range(header, size):
    """Resolve a single `Range: bytes=...` header against a file size.

    Returns (start, end) inclusive for a satisfiable range, UNSATISFIABLE when
    the range lies outside the file, or None when the whole file should be
    sent (no header, a malformed one, or several ranges, which a server may
    ignore under RFC 9110).
    """
    if not header:
        return None
    unit, _, spec = header.strip().partition("=")
    if unit.strip().lower() != "bytes" or "," in spec:
        return None
    first, dash, last = spec.strip().partition("-")
    first, last = first.strip(), last.strip()
    if not dash or (first and not _digits(first)) or (last and not _digits(last)):
        return None
    if not first:
        if not last:
            return None
        suffix = int(last)
        if suffix == 0 or size == 0:
            return UNSATISFIABLE
        return max(0, size - suffix), size - 1
    start = int(first)
    if last and int(last) < start:
        return None
    if start >= size:
        return UNSATISFIABLE
    end = int(last) if last else size - 1
    return start, min(end, size - 1)


def log_header(name, value):
    """Header value safe for a console log (tokens and cookies hidden)."""
    lowered = name.lower()
    if lowered not in SECRET_HEADERS:
        return value
    # Keep only the auth scheme ("Bearer"); cookies show nothing at all.
    parts = value.split(None, 1)
    if lowered.endswith("authorization") and len(parts) == 2:
        return f"{parts[0]} <redacted>"
    return "<redacted>"
