"""Download addresses of the Guest asset packs (one-APK Guest build).

The packs live in a folder of an S3-compatible bucket (Cloudflare R2), set
as local_settings guest_asset_base.  With an access key the bucket stays
private and every request gets a presigned address that expires after
EXPIRES seconds, so a leaked address stops working; without a key the
folder is taken to be public and the plain address is handed out.

The phone downloads straight from the bucket: none of the pack data passes
through this server.
"""

import datetime
import hashlib
import hmac
import re
import urllib.parse

import local_settings

PACK = re.compile(r"GuestCacheAssets[0-9]{2}")
EXPIRES = 12 * 3600          # long enough for the slowest pack over mobile data
REGION, SERVICE = "auto", "s3"   # R2 accepts "auto" as its region


def _quote(text, safe="-_.~"):
    return urllib.parse.quote(text, safe=safe)


def _hmac(key, text):
    return hmac.new(key, text.encode("utf-8"), hashlib.sha256).digest()


def presign(url, key_id, secret, expires=EXPIRES, now=None, region=REGION, service=SERVICE):
    """AWS Signature V4 query-string signature of a GET of url."""
    if not 1 <= expires <= 7 * 24 * 3600:
        raise ValueError("expires must be between 1 second and 7 days")
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.query or parts.fragment:
        raise ValueError(f"not a plain https object address: {url!r}")
    now = now or datetime.datetime.now(datetime.timezone.utc)
    stamp, day = now.strftime("%Y%m%dT%H%M%SZ"), now.strftime("%Y%m%d")
    scope = f"{day}/{region}/{service}/aws4_request"
    path = "/".join(_quote(urllib.parse.unquote(piece)) for piece in parts.path.split("/"))
    query = {
        "X-Amz-Algorithm": "AWS4-HMAC-SHA256",
        "X-Amz-Credential": f"{key_id}/{scope}",
        "X-Amz-Date": stamp,
        "X-Amz-Expires": str(expires),
        "X-Amz-SignedHeaders": "host",
    }
    canonical_query = "&".join(f"{_quote(k)}={_quote(v)}" for k, v in sorted(query.items()))
    canonical = "\n".join(("GET", path, canonical_query, f"host:{parts.netloc}", "", "host",
                           "UNSIGNED-PAYLOAD"))
    to_sign = "\n".join(("AWS4-HMAC-SHA256", stamp, scope,
                         hashlib.sha256(canonical.encode("utf-8")).hexdigest()))
    key = _hmac(("AWS4" + secret).encode("utf-8"), day)
    for part in (region, service, "aws4_request"):
        key = _hmac(key, part)
    signature = hmac.new(key, to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"https://{parts.netloc}{path}?{canonical_query}&X-Amz-Signature={signature}"


def pack_url(pack, settings=local_settings, now=None):
    """Address of one pack, or None when no download is configured.

    Raises ValueError for a name that is not a Guest asset pack.
    """
    if not PACK.fullmatch(pack or ""):
        raise ValueError(f"not a Guest asset pack: {pack!r}")
    base = settings.GUEST_ASSET_BASE
    if not (base.startswith("https://") and base.endswith("/")):
        return None
    url = f"{base}{pack}.zip"
    key_id, secret = settings.GUEST_ASSET_KEY_ID, settings.GUEST_ASSET_SECRET
    if key_id and secret:
        return presign(url, key_id, secret, now=now)
    return url
