#!/usr/bin/env python3
"""Run everything that shows this kit and this machine's installed roles are as intended.

1. The kit's own tests (disposable repositories and homes; no model, no network).
2. The boundary check for the profile: installed files and predicted permissions,
   then the same probes against the real clients (skip those with --static).
Exits 0 only if all of it passed.
"""
import argparse
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--profile", required=True)
    parser.add_argument("--static", action="store_true", help="no model calls: skip the probes against the real clients")
    args, more = parser.parse_known_args()  # Anything else goes to boundary.py unchanged.
    steps = [("kit tests", [sys.executable, "-m", "unittest", "discover", "-s", str(ROOT / "tests")]),
             ("boundary check", [sys.executable, str(ROOT / "boundary.py"), "--profile", args.profile,
                                 *(["--static"] if args.static else []), *more])]
    failed = []
    for name, argv in steps:
        print(f"== {name}", flush=True)
        if subprocess.run(argv, cwd=ROOT).returncode:
            failed.append(name)
    print("ALL CHECKS PASSED" if not failed else "FAILED: " + ", ".join(failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
