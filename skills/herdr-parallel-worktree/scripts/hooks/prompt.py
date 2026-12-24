"""Prompt reminder for Claude orchestrators. Reads unread reports without claiming them."""
import os
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from route import enabled
from inbox import REPORT_KINDS, unseen_events, workers_of


def note(pane):
    """One line per owned worker, counting all its unread turn-end reports."""
    reports = defaultdict(list)
    for _, _, event in unseen_events(workers_of(pane)):
        if event.get("kind") in REPORT_KINDS:
            reports[event["name"]].append(event)
    if not reports:
        return ""
    lines = ["Unread worker reports. Take them with wait.py without --name."]
    for name, events in sorted(reports.items()):
        latest = events[-1]
        lines.append(f"- {name}: {latest['kind']} at {latest.get('time', 'unknown time')} ({len(events)} unread)")
    return "\n".join(lines)


def output(event, pane):
    # A session with no pane cannot own a worker inbox.
    if not pane or not enabled():
        return None
    text = note(pane)
    if not text:
        return None
    return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": text}}
