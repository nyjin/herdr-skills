"""Stored turn-end reports shared by wait.py and the prompt reminder."""
import fcntl
import glob
import json
import os
import shutil
from collections import defaultdict
from contextlib import suppress

import herdr_cli
import tabs

REPORT_KINDS = ("done", "question", "stopped")


def orchestrator(old):
    """The starting caller's pane and session, keeping the previous identity if replacing from outside herdr."""
    pane = os.environ.get("HERDR_PANE_ID")
    if not pane:
        return {key: (old or {}).get(key) for key in ("orchestrator_pane", "orchestrator_session")}
    info, _ = herdr_cli.call("pane", "get", pane, timeout=2)
    session = ((info or {}).get("pane") or {}).get("session_id")
    return {"orchestrator_pane": pane, "orchestrator_session": session}


def workers_of(pane):
    """Names recorded for this orchestrator's pane, including when its session has changed."""
    if not pane:
        return []
    return [name for name, entry in tabs.read_all().items() if isinstance(entry, dict)
            and entry.get("orchestrator_pane") == pane]


def unseen_events(names):
    """[(stamp, path, event)] of the named workers, oldest first."""
    found = []
    for name in names:
        for path in glob.glob(os.path.join(tabs.data_dir(), "events", f"{glob.escape(name)}-*.json")):
            try:
                with open(path, encoding="utf-8") as f:
                    event = json.load(f)
            except (OSError, ValueError):
                continue
            if isinstance(event, dict) and event.get("name") == name:
                found.append((os.path.basename(path)[len(name) + 1:-5], path, event))
    return sorted(found, key=lambda e: e[0])


def mark_seen(path):
    """Move an event to events/seen/; False when another wait took it first."""
    seen = os.path.join(os.path.dirname(path), "seen")
    try:
        os.makedirs(seen, exist_ok=True)
        shutil.move(path, os.path.join(seen, os.path.basename(path)))
    except OSError:
        return False
    return True


def pending_reports(names):
    """(stamp, path, event, superseded paths) for each report that must be returned, oldest first."""
    pending, groups = [], defaultdict(list)
    for stamp, path, event in unseen_events(names):
        if event.get("kind") == "done":
            pending.append((stamp, path, event, []))
        elif event.get("kind") in ("question", "stopped"):
            groups[event["name"], event.get("agent"), event.get("session")].append((stamp, path, event))
    for group in groups.values():
        stamp, path, event = group[-1]
        pending.append((stamp, path, event, [item[1] for item in group[:-1]]))
    return sorted(pending, key=lambda item: item[0])


def claim_grouped(names):
    """Claim one unread report, consuming older questions/stops only when the latest is claimed."""
    for _, path, event, older in pending_reports(names):
        if not mark_seen(path):
            continue
        if event["kind"] != "done":
            event["replaces"] = sum(mark_seen(previous) for previous in older)
        with suppress(OSError):  # the report must still reach the caller if bookkeeping fails
            tab = tabs.get(event["name"]) or {}
            if (event.get("agent"), event.get("session")) == (tab.get("agent"), tab.get("session")):
                tabs.update(event["name"], reported=True, quiet=False)
        return event
    return None


def take_grouped(names):
    """Serialize grouped waits so one cannot claim a report another is about to collapse."""
    if not names:
        return None
    try:
        with open(os.path.join(tabs.data_dir(), "events.lock"), "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            return claim_grouped(names)
    except OSError:
        return None
