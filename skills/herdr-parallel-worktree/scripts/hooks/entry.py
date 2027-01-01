#!/usr/bin/env python3
# A missing hook script exits 2 and blocks the call.
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def main():
    args = sys.argv[1:]
    if len(args) == 1:
        args = ["--agent", "claude"] + args
    if args in (["--agent", "claude", "session-start"], ["--agent", "claude", "stop"]):
        scripts = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        skill = os.path.dirname(scripts)
        message = (
            'To keep the hooks, run python3 "{0}/hooks.py" on --skill-dir "{1}". '
            'To turn them off and unregister all of them, run python3 "{0}/hooks.py" remove --skill-dir "{1}".'
        ).format(scripts, skill)
        print(json.dumps({"systemMessage": message}))


if __name__ == "__main__":
    main()
