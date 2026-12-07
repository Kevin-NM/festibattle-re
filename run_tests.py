"""Run every unit-test suite in the project: python run_tests.py [-v] [area ...]

Each area is discovered in its own interpreter, because modules import their
siblings by bare name (server/, lobby/, client/, research/).
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
AREAS = ("server", "lobby", "client", "research")


def main(argv):
    verbose = "-v" in argv
    wanted = [a for a in argv if not a.startswith("-")] or list(AREAS)
    failed = []
    for area in wanted:
        print(f"== {area}", flush=True)
        cmd = [sys.executable, "-m", "unittest", "discover", "-s", area, "-t", area, "-p", "test_*.py"]
        if verbose:
            cmd.append("-v")
        if subprocess.run(cmd, cwd=ROOT).returncode:
            failed.append(area)
    print("FAILED: " + ", ".join(failed) if failed else "All suites passed.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
