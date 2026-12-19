#!/usr/bin/env python3
"""A stand-in for `npx` that answers `npx -y ccusage@<version> [codex|antigravity] session ...` with canned JSON,
so cost.py's tests never download or run ccusage.

  FAKE_CCUSAGE_DIR   directory holding claude.json, codex.json and agy.json (the listing each agent's call prints;
                     a missing file prints {}) and receiving calls.jsonl (one JSON array of arguments per call)
  FAKE_CCUSAGE_FAIL  set: print it to stderr and exit 3

Install it as `npx` on PATH with fake_npx.install(bin_dir).
"""
import json
import os
import sys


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
    if os.environ.get("FAKE_CCUSAGE_FAIL"):
        print(os.environ["FAKE_CCUSAGE_FAIL"], file=sys.stderr)
        sys.exit(3)
    agent = "codex" if "codex" in sys.argv else "agy" if "antigravity" in sys.argv else "claude"
    try:
        with open(os.path.join(folder, f"{agent}.json")) as f:
            print(f.read())
    except OSError:
        print("{}")


if __name__ == "__main__":
    main()
