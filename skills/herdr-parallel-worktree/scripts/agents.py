#!/usr/bin/env python3
"""The command line each agent is started with, from the merged config (config.py).

Usage:
  agents.py argv [--agent A] [--model M] [--effort E] [--arg=X]... [--root CHECKOUT] [--worker N --pane P]
                             the arguments after `--` in `herdr agent start ... --kind A`, as a JSON list, from the
                             config of CHECKOUT's repository. --worker with --pane includes the report hooks
                             for a claude session through --settings.
                             --arg replaces the configured args.
Exit 0 on success, 1 on invalid config, 2 for invalid arguments.

Claude worker settings attach entry.py for SessionStart, Stop, StopFailure and PreToolUse (AskUserQuestion).
No agent gets --add-dir, although the brief lives outside the worktree. claude asks whether to trust an added
folder (bypassing does not skip it) and herdr reports that dialog as `idle`; in auto mode claude reads the brief
anyway. codex --approve-for-me reads it too. For agy the added folder becomes its first workspace, not the worktree.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hpw.start import agents
from hpw.state import config


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("argv")
    s.add_argument("--agent", choices=config.AGENTS, help="default: the config's defaultAgent")
    s.add_argument("--model")
    s.add_argument("--effort")
    s.add_argument("--arg", action="append", help="replaces the configured args; write --arg=VALUE")
    s.add_argument("--root", metavar="CHECKOUT", help="a checkout of the repository whose config layer applies")
    s.add_argument("--worker", metavar="N", help="include a worker's report hooks (needs --pane)")
    s.add_argument("--pane", metavar="P", help="with --worker: the pane it starts in")
    a = p.parse_args(argv)
    if a.cmd == "argv" and bool(a.worker) != bool(a.pane):
        p.error("--worker and --pane go together")
    try:
        cfg = config.load(os.path.abspath(a.root) if a.root else None)
        agent = a.agent or cfg["defaultAgent"]
        settings = agents.claude_settings() if a.worker and agent == "claude" else None
        argv = agents.agent_argv(agent, cfg, None, model=a.model, effort=a.effort, args=a.arg, settings=settings)
        print(json.dumps(argv))
    except config.ConfigError as e:
        print(str(e), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
