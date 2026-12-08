"""Use Cloudflare R2 access keys without writing them anywhere you did not mean to.

Both commands ask for the key with a hidden prompt; the key is never put on
a command line or in rclone's config file.

  upload   copy the one-APK asset packs into the private bucket, using a
           read-and-write key (delete that key in Cloudflare afterwards)
  seedbox  store a read-only key in the seedbox's server/settings.local.json
           (mode 600), so the server can hand out expiring download addresses

  python deploy/seedbox/r2_keys.py upload  --account ID --bucket B --folder F --packs DIR
  python deploy/seedbox/r2_keys.py seedbox --account ID --bucket B --folder F [--host seedbox]
"""

import argparse
import getpass
import json
import os
from pathlib import Path
import re
import subprocess
import sys

NAME = re.compile(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]")
ACCOUNT = re.compile(r"[0-9a-f]{32}")
FOLDER = re.compile(r"[A-Za-z0-9_-]{1,64}")

# Runs on the seedbox (sent on stdin after a SETTINGS line): merges, keeps other keys.
MERGE = r"""
import json, os, sys
path = os.path.expanduser("~/festibattle/server/settings.local.json")
data = {}
if os.path.exists(path):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
data.update(json.loads(SETTINGS))
temp = path + ".tmp"
fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w", encoding="utf-8") as f:
    json.dump(data, f, indent=2)
os.replace(temp, path)
os.chmod(path, 0o600)
print("saved", path)
"""


def endpoint(account):
    return f"https://{account}.r2.cloudflarestorage.com"


def ask_key():
    key_id = getpass.getpass("Access Key ID (hidden): ").strip()
    secret = getpass.getpass("Secret Access Key (hidden): ").strip()
    if not re.fullmatch(r"[0-9a-f]{32}", key_id) or not re.fullmatch(r"[0-9a-f]{64}", secret):
        sys.exit("[X] That does not look like an R2 key (32 and 64 hex characters).")
    return key_id, secret


def upload(args):
    packs = args.packs
    if not (packs / "SHA256SUMS").is_file():
        sys.exit(f"[X] {packs} has no SHA256SUMS: not a one_apk.py packs folder")
    key_id, secret = ask_key()
    env = dict(os.environ,
               RCLONE_CONFIG_FESTIR2_TYPE="s3", RCLONE_CONFIG_FESTIR2_PROVIDER="Cloudflare",
               RCLONE_CONFIG_FESTIR2_ACCESS_KEY_ID=key_id,
               RCLONE_CONFIG_FESTIR2_SECRET_ACCESS_KEY=secret,
               RCLONE_CONFIG_FESTIR2_ENDPOINT=endpoint(args.account),
               RCLONE_CONFIG_FESTIR2_NO_CHECK_BUCKET="true")
    target = f"festir2:{args.bucket}/{args.folder}"
    subprocess.run(["rclone", "copy", str(packs), target, "--progress", "--transfers", "4",
                    "--s3-upload-concurrency", "4", "--s3-chunk-size", "64M"], env=env, check=True)
    subprocess.run(["rclone", "check", str(packs), target, "--size-only"], env=env, check=True)
    print("[OK] uploaded and checked:", target)


def seedbox(args):
    key_id, secret = ask_key()
    settings = {
        "guest_asset_base": f"{endpoint(args.account)}/{args.bucket}/{args.folder}/",
        "guest_asset_key_id": key_id,
        "guest_asset_secret": secret,
    }
    script = f"SETTINGS = {json.dumps(json.dumps(settings))}\n{MERGE}"
    subprocess.run(["ssh", args.host, "python3", "-"], input=script, text=True, check=True)
    print("[OK] restart the server on the seedbox to use it")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("upload", "seedbox"):
        command = sub.add_parser(name)
        command.add_argument("--account", required=True, help="Cloudflare account ID")
        command.add_argument("--bucket", required=True)
        command.add_argument("--folder", required=True, help="folder of the packs in the bucket")
        if name == "upload":
            command.add_argument("--packs", type=Path, required=True)
        else:
            command.add_argument("--host", default="seedbox", help="ssh host (default: seedbox)")
    args = parser.parse_args(argv)
    if not ACCOUNT.fullmatch(args.account) or not NAME.fullmatch(args.bucket) \
            or not FOLDER.fullmatch(args.folder):
        parser.error("account must be 32 hex characters, bucket and folder plain names")
    (upload if args.command == "upload" else seedbox)(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
