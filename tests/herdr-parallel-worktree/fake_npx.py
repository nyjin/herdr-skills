#!/usr/bin/env python3
"""A stand-in for `npx` that answers `ccusage@latest --version` and `ccusage@<version> session ...` with canned
output, so cost.py's tests never download or run ccusage.

  FAKE_CCUSAGE_DIR   directory holding listing.json (what an --offline call prints) and listing-online.json (what a
                     call without it prints; a missing file prints {}), and receiving calls.jsonl (one JSON array of
                     arguments per call)
  FAKE_CCUSAGE_VERSION  stdout for the version call (default: ccusage VERSION below)
  FAKE_CCUSAGE_FAIL_VERSION  set: print it to stderr and exit 3 on the version call
  FAKE_CCUSAGE_FAIL  set: print it to stderr and exit 3 on a session call
  FAKE_CCUSAGE_FAIL_ONLINE  the same, for a call without --offline only

Install it as `npx` on PATH with fake_npx.install(bin_dir).
"""
import json
import os
import sys

VERSION = "21.2.3"


def install(bin_dir):
    os.makedirs(bin_dir, exist_ok=True)
    path = os.path.join(bin_dir, "npx")
    with open(path, "w") as f:
        f.write(f"#!/bin/sh\nexec '{sys.executable}' '{os.path.abspath(__file__)}' \"$@\"\n")
    os.chmod(path, 0o755)


def main():
    folder = os.environ["FAKE_CCUSAGE_DIR"]
    with open(os.path.join(folder, "calls.jsonl"), "a") as f:
        f.write(json.dumps(sys.argv[1:]) + "\n")
    if "--version" in sys.argv:
        if os.environ.get("FAKE_CCUSAGE_FAIL_VERSION"):
            print(os.environ["FAKE_CCUSAGE_FAIL_VERSION"], file=sys.stderr)
            sys.exit(3)
        print(os.environ.get("FAKE_CCUSAGE_VERSION", f"ccusage {VERSION}"))
        return
    offline = "--offline" in sys.argv
    fail = os.environ.get("FAKE_CCUSAGE_FAIL") or (None if offline else os.environ.get("FAKE_CCUSAGE_FAIL_ONLINE"))
    if fail:
        print(fail, file=sys.stderr)
        sys.exit(3)
    try:
        with open(os.path.join(folder, "listing.json" if offline else "listing-online.json")) as f:
            print(f.read())
    except OSError:
        print("{}")


if __name__ == "__main__":
    main()
