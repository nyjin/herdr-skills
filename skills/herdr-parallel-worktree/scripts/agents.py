#!/usr/bin/env python3
"""The command line each agent is started with, from the merged config (config.py).

Usage:
  agents.py argv [--agent A] [--model M] [--effort E] [--arg=X]... [--root CHECKOUT] [--worker N --pane P]
                             the arguments after `--` in `herdr agent start ... --kind A`, as a JSON list, from the
                             config of CHECKOUT's repository. --worker (a worker reopened in pane P) also arms its
                             reports: claude's --settings, and a fresh pane for its session marker.
                             Reopening preserves placement and caller identity and removes legacy result_path and result_seen.
                             --arg replaces the configured args.
Exit 0 on success, 1 on invalid config, 2 for invalid arguments.

Claude worker settings attach entry.py for SessionStart, Stop, StopFailure and PreToolUse (AskUserQuestion).
No agent gets --add-dir, although the brief lives outside the worktree. claude asks whether to trust an added
folder (bypassing does not skip it) and herdr reports that dialog as `idle`; in auto mode claude reads the brief
anyway. codex --approve-for-me reads it too. For agy the added folder becomes its first workspace, not the worktree.

DATA_DIR is ${HERDR_SKILLS_DATA_HOME:-~/.local/share/herdr-skills}/herdr-parallel-worktree.
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config  # noqa: E402
import tabs  # noqa: E402


AGENTS = config.AGENTS


def agent_argv(agent, cfg, first_line, model=None, effort=None, args=None, settings=None):
    """What follows `--` in `herdr agent start`; without first_line, no instruction (a reopened worker gets its own)."""
    if agent not in AGENTS:
        raise config.ConfigError(f"unknown agent {agent} (known: {', '.join(AGENTS)})")
    conf = cfg["agents"][agent]
    args = list(conf["args"] if args is None else args)
    model = model or conf["model"]
    effort = effort or conf["effort"]
    out = list(args)
    if agent == "codex":
        out += (["-m", model] if model else []) + (["-c", f"model_reasoning_effort={effort}"] if effort else [])
        return out + ([first_line] if first_line is not None else [])
    out += (["--model", model] if model else []) + (["--effort", effort] if effort else [])
    if agent == "agy":
        return out + (["-i", first_line] if first_line is not None else [])
    if settings:
        out += ["--settings", settings]
    return out + (["--", first_line] if first_line is not None else [])


def claude_settings(name):
    """Write DATA_DIR/settings/<name>.json, a claude worker's report hooks for --settings, and return its path."""
    entry = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hooks", "entry.py")
    hook = lambda arg: {"hooks": [{"type": "command", "command": f'python3 -S "{entry}" --agent claude {arg}'}]}  # noqa
    settings = {"hooks": {"SessionStart": [hook("session-start")], "Stop": [hook("stop")],
                          "StopFailure": [hook("stop-failure")],
                          "PreToolUse": [dict(matcher="AskUserQuestion", **hook("pre-tool-use"))]}}
    path = os.path.join(tabs.data_dir(), "settings", f"{name}.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(settings, f, indent=2)
        f.write("\n")
    return path


def arm_worker(name, agent, pane):
    """Reset report state for a new session, keeping placement and caller identity."""
    now = int(time.time() * 1000)
    entry = tabs.get(name) or {"name": name, "mode": "worktree"}
    for obsolete in ("result_path", "result_seen", "starting", "marker_until", "hooks_told",
                     "session", "hooks_live", "background", "gone_told", "gone_pending", "approval_told"):
        entry.pop(obsolete, None)
    entry.pop("start_dialog", None)
    entry.update(agent=agent, pane=pane, started_at=now,
                 reported=False, quiet=False)
    tabs.record(entry)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("argv")
    s.add_argument("--agent", choices=AGENTS, help="default: the config's defaultAgent")
    s.add_argument("--model")
    s.add_argument("--effort")
    s.add_argument("--arg", action="append", help="replaces the configured args; write --arg=VALUE")
    s.add_argument("--root", metavar="CHECKOUT", help="a checkout of the repository whose config layer applies")
    s.add_argument("--worker", metavar="N", help="a reopened worker: arm its turn-end reports (needs --pane)")
    s.add_argument("--pane", metavar="P", help="with --worker: the pane it starts in")
    a = p.parse_args(argv)
    if a.cmd == "argv" and bool(a.worker) != bool(a.pane):
        p.error("--worker and --pane go together")
    try:
        cfg = config.load(os.path.abspath(a.root) if a.root else None)
        agent = a.agent or cfg["defaultAgent"]
        settings = None
        if a.worker:
            arm_worker(a.worker, agent, a.pane)
            settings = claude_settings(a.worker) if agent == "claude" else None
        print(json.dumps(agent_argv(agent, cfg, None, model=a.model, effort=a.effort, args=a.arg,
                                    settings=settings)))
    except config.ConfigError as e:
        print(str(e), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
