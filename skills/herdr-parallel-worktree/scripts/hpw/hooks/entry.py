#!/usr/bin/env python3
"""Dispatch one herdr hook. Read JSON on stdin, emit a decision or reminder only when needed.

Usage: entry.py --agent claude|codex|agy EVENT
  pre-tool-use       worktree and write rules, Claude task dispatch and headless agent runs, worker AskUserQuestion denial
  session-start      publish the worker session id on its own pane
  stop               Claude wait reminder or worker reports and turn mark (codex receives JSON)
  stop-failure       Claude worker failure report

HERDR_ENV=1 is required. Worker facts go to HERDR_PANE_ID.
HERDR_PW_WORKER identifies a worker, HERDR_PW_HOME its write area,
and agent_id a Claude subagent. An orchestrator's subagent may edit files in the main checkout
and linked worktrees no brief names, regardless of its working directory. Shell writes are unchecked.
Setting hooks off disables routing and reminders only. Pane tokens from herdr-pw include hpw_live
(session id), background (1 while running), stop and stop_seq (reason and turn id), transcript
(agy path), mark (increasing turn id), declaration (this turn's declaration id or empty) and ref
(message id, turn id or complete row position, empty if unavailable). Exit 0 for handled, skipped
and malformed events. Decisions and reminders are JSON on stdout. A failed retry remains queued.
"""
import json
import os
import sys


def pre_tool(agent, event):
    if agent == "claude" and event.get("tool_name") == "AskUserQuestion":
        from hpw.hooks import report
        return report.handle(agent, "ask", event)
    from hpw.hooks import route
    if not route.enabled():
        return None
    if agent == "claude":
        event.setdefault("hook_event_name", "PreToolUse")
        return route.decide(event, os.environ)
    return route.decide_agent(event, agent, os.environ)


def dispatch(agent, arg, event):
    worker = os.environ.get("HERDR_PW_WORKER")
    if agent != "claude" and not worker:
        return None
    if arg == "pre-tool-use":
        return pre_tool(agent, event)
    if event.get("agent_id"):
        return None
    if (agent, arg) == ("claude", "stop") and not worker:
        from hpw.hooks import wait_note
        pane = os.environ.get("HERDR_PANE_ID")
        return wait_note.output(event, pane)
    if worker and (arg in ("session-start", "stop") or (agent, arg) == ("claude", "stop-failure")):
        from hpw.hooks import report
        return report.handle(agent, arg, event)
    return None


def main(args):
    if args == ["--help"]:
        print(__doc__)
        return
    if len(args) != 3 or args[0] != "--agent" or args[1] not in ("claude", "codex", "agy"):
        return
    if os.environ.get("HERDR_ENV") != "1":
        return
    agent, arg = args[1:]
    try:
        event = json.load(sys.stdin)
        if not isinstance(event, dict):
            return
        if os.environ.get("HERDR_PW_WORKER") and os.environ.get("HERDR_PW_AGENT") != agent:
            return
        result = dispatch(agent, arg, event)
        if result is not None or (agent, arg) == ("codex", "stop"):
            print(json.dumps(result or {}))
    except Exception:  # noqa: BLE001  # never interrupt a session on a malformed input or broken hook
        return
