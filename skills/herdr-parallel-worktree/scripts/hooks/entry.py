#!/usr/bin/env python3
# A missing hook script exits 2 and blocks the call.
import json
import os
import sys


def main():
    args = sys.argv[1:]
    if len(args) == 1:
        args = ["--agent", "claude"] + args
    if args in (["--agent", "claude", "session-start"], ["--agent", "claude", "stop"]):
        script = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks.py")
        skill = os.path.dirname(os.path.dirname(script))
        print(json.dumps({"systemMessage": 'Register the updated hooks with python3 "{}" on --skill-dir "{}"'.format(
            script, skill)}))


if __name__ == "__main__":
    main()
