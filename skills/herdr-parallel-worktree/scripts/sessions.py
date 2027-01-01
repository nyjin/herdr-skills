#!/usr/bin/env python3
"""Run sessions.py."""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hpw.state import sessions


def main():
    parser = argparse.ArgumentParser(description=sessions.__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--name")
    group.add_argument("--dir", type=os.path.abspath)
    try:
        args = parser.parse_args()
    except SystemExit as exc:
        return 1 if exc.code else 0
    try:
        print(json.dumps(sessions.entries(args.name, args.dir), ensure_ascii=False, indent=2))
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
