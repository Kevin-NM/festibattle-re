"""Run every unit-test suite in the project: python run_tests.py [-v] [area ...]

Each area is discovered in its own interpreter, because modules import their
siblings by bare name (server/, lobby/, client/, research/).
"""
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
AREAS = ("server", "lobby", "client", "research", "i18n")


def main(argv):
    verbose = "-v" in argv
    wanted = [a for a in argv if not a.startswith("-")] or list(AREAS)
    failed = []
    ran = skipped = 0
    for area in wanted:
        print(f"== {area}", flush=True)
        cmd = [sys.executable, "-m", "unittest", "discover", "-s", area, "-t", area, "-p", "test_*.py"]
        if verbose:
            cmd.append("-v")
        # unittest reports on stderr; pass it through and keep the totals.
        proc = subprocess.Popen(cmd, cwd=ROOT, stderr=subprocess.PIPE, text=True,
                                encoding="utf-8", errors="replace")
        for line in proc.stderr:
            sys.stderr.write(line)
            if match := re.match(r"Ran (\d+) tests?", line):
                ran += int(match.group(1))
            if match := re.search(r"skipped=(\d+)", line):
                skipped += int(match.group(1))
        if proc.wait():
            failed.append(area)
    sys.stderr.flush()
    summary = f"{ran} tests, {skipped} skipped"
    if skipped:
        summary += " (missing local data; see data/README.md)"
    print(summary)
    print("FAILED: " + ", ".join(failed) if failed else "All suites passed.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
