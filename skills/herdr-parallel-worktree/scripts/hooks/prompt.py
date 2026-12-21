"""Prompt reminder for Claude orchestrators. Reads unread reports without claiming them."""
import json
import os
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from inbox import REPORT_KINDS, unseen_events, workers_of
from route import enabled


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
    if not isinstance(event, dict) or event.get("agent_id"):
        return None
    text = note(pane)
    if not text:
        return None
    return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": text}}


def main():
    try:
        if sys.argv[1:] != ["claude"]:
            return   # a stale hook registered for another agent is silent
        if os.environ.get("HERDR_PW_WORKER") or not enabled():
            return
        pane = os.environ.get("HERDR_PANE_ID")
        if not pane:
            return
        result = output(json.load(sys.stdin), pane)
        if result:
            print(json.dumps(result))
    except Exception:  # noqa: BLE001 - a failed reminder must never interrupt the user's prompt
        return


if __name__ == "__main__":
    main()
