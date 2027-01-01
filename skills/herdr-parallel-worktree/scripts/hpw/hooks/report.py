#!/usr/bin/env python3
"""Forward older worker hook commands to entry.py. Pass --help for events and exit codes."""
import os
import sys

from hpw import commands, paths
from hpw.state import declare, metadata, replies, tabs

ASK_DENY = (f'Run {commands.declare(os.path.join(paths.SCRIPTS, "declare.py"), "question")} as your last command, '
            'then end your turn with the question for the orchestrator.')


def stop_reason(agent, arg, event):
    if arg == "stop-failure":
        return str(event.get("error") or event.get("error_type") or "stop failure")
    if agent == "agy":
        reason = event.get("terminationReason")
        error = event.get("error")
        if error or (reason and reason != "NO_TOOL_CALL"):
            return ": ".join(str(part) for part in (reason, error) if part)
    return None


def background_running(event):
    return any(isinstance(task, dict) and task.get("status") == "running"
               for task in event.get("background_tasks") or [])


def finish(agent, arg, event, pane):
    previous = {}
    if agent == "agy":
        try:
            previous = metadata.tokens(pane)
        except RuntimeError:
            previous = {"transcript": event.get("transcriptPath")}  # unknown prior row
    turn = {"mark": metadata.counter(), "ref": replies.reference(agent, event, previous),
            "session": event.get("session_id") or event.get("conversationId")}
    if reason := stop_reason(agent, arg, event):
        turn["stop"] = reason
    if background_running(event):
        turn["background"] = "1"
    if agent == "agy" and event.get("transcriptPath"):
        turn["transcript"] = replies.agy_transcript(event["transcriptPath"])
    declare.deliver(pane, turn)


def handle(agent, arg, event):
    name = os.environ.get("HERDR_PW_WORKER")
    pane = os.environ.get("HERDR_PANE_ID")
    tab = tabs.get(name) if name else None
    if not tab or tab.get("agent") != agent:
        return None
    session = event.get("session_id") or event.get("conversationId")
    if pane and session and arg in ("stop", "stop-failure") and pane == tab.get("pane"):
        finish(agent, arg, event, pane)
        return None
    if not metadata.matches(tab, pane, session):
        return None
    if arg == "ask":
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                       "permissionDecisionReason": ASK_DENY}}
    if pane and session and arg == "session-start":
        metadata.update(pane, {"hpw_live": session})
    return None


# Existing tabs retain commands registered before entry.py was installed.
def main():
    from hpw.hooks.entry import main as dispatch
    args = sys.argv[1:]
    if args == ["--agent", "claude", "ask"]:
        args[-1] = "pre-tool-use"
    dispatch(args)
