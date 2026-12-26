#!/usr/bin/env python3
"""Forward older worker hook commands to entry.py. Pass --help for events and exit codes."""
import os
import sys

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, SCRIPTS)

import declare
import metadata
import tabs

ASK_DENY = (f'Run python3 "{os.path.join(SCRIPTS, "declare.py")}" --kind question as your last command, '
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


def mark_transcript(pane, path):
    """Pin the first Stop after a declaration, even when later turns append to the same log."""
    current = metadata.tokens(pane)
    seq = current.get("seq")
    if seq and current.get("transcript_turn") == seq:
        return
    fields = {"transcript": path, "transcript_seq": metadata.now_ms()}
    if seq:
        try:
            with open(path, "rb") as log:
                end = str(log.seek(0, os.SEEK_END))
        except OSError:
            end = "retry"
        fields.update(transcript_turn=seq, transcript_end=end)
    metadata.update(pane, fields)


def finish(agent, arg, event, pane):
    declare.deliver(pane)
    reason = stop_reason(agent, arg, event)
    if reason:
        metadata.publish(pane, {"stop": reason, "stop_seq": metadata.now_ms()}, metadata.tokens(pane))
    if agent == "claude":
        running = background_running(event)
        if running:
            metadata.update(pane, {"background": "1"})
        else:
            metadata.clear(pane, ["background"])
    if agent == "agy" and event.get("transcriptPath"):
        mark_transcript(pane, event["transcriptPath"])


def handle(agent, arg, event):
    name = os.environ.get("HERDR_PW_WORKER")
    pane = os.environ.get("HERDR_PANE_ID")
    tab = tabs.get(name) if name else None
    if not tab or tab.get("agent") != agent:
        return None
    session = event.get("session_id") or event.get("conversationId")
    if not metadata.matches(tab, pane, session):
        return None
    if arg == "ask":
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                       "permissionDecisionReason": ASK_DENY}}
    if pane and session:
        if arg == "session-start":
            metadata.update(pane, {"hpw_live": session})
        else:
            finish(agent, arg, event, pane)
    return None


# Existing tabs retain commands registered before entry.py was installed.
if __name__ == "__main__":
    from entry import main
    args = sys.argv[1:]
    if args == ["--agent", "claude", "ask"]:
        args[-1] = "pre-tool-use"
    main(args)
