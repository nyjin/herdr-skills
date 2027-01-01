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
        message = (  # noqa: UP032 - the migration stub runs on Python 3.0
            'To keep the hooks, use uv run --quiet --script "{0}/hooks.py" on --skill-dir "{1}". '
            'To turn them off and unregister all of them, use uv run --quiet --script "{0}/hooks.py" remove --skill-dir "{1}".'
        ).format(scripts, skill)
        print(json.dumps({"systemMessage": message}))


if __name__ == "__main__":
    main()
