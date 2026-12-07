"""Restore the tested scripts into their prepared, ignored local lab directory."""

import argparse
from pathlib import Path

from bootstrap_patch import patched_source


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="apply the checked local source changes")
    args = parser.parse_args()
    here = Path(__file__).resolve().parent
    root = here.parents[1]
    destination = root / "work/guest-re"
    bootstrap = root / "server/bootstrap_server.py"
    source = bootstrap.read_text(encoding="utf-8")
    result = patched_source(source)
    if not (destination / "live-re-run/session.json").is_file():
        raise SystemExit("Prepare the local Android lab and session first; see docs/native-re-multiplayer.md")
    files = sorted(path for path in (here / "lab").iterdir()
                   if path.is_file() and path.suffix in {".py", ".java"})
    for path in files:
        if path.suffix == ".py":
            compile(path.read_text(encoding="utf-8"), str(path), "exec")
    if args.write:
        if source != result:
            bootstrap.write_text(result, encoding="utf-8")
        for path in files:
            (destination / path.name).write_bytes(path.read_bytes())
    print(f"{'Installed' if args.write else 'Checked'} {len(files)} lab source files and the local settlement fix")


if __name__ == "__main__":
    main()
