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


def event_at(path):
    """Ignore corrupt files and ones another wait already took."""
    try:
        with open(path, encoding="utf-8") as f:
            event = json.load(f)
    except (OSError, ValueError):
        return None
    if isinstance(event, dict) and isinstance(event.get("name"), str):
        return event
    return None


def unseen_events(names=None):
    """Unread events in timestamp order, independent of the set of live tabs.

    Names may contain hyphens. Reading the payload first gives the exact length of
    the prefix to remove for ordering across workers. Never attribute a report from
    a longer name to a worker whose name happens to be its prefix.
    """
    found = []
    for path in glob.glob(os.path.join(tabs.data_dir(), "events", "*.json")):
        event = event_at(path)
        if not event:
            continue
        name = event["name"]
        if names is not None and name not in names:
            continue
        filename = os.path.basename(path)
        if filename.startswith(name + "-"):
            found.append((filename[len(name) + 1:-5], path, event))
    return sorted(found, key=lambda item: item[0])


def reports_for(pane):
    """Use the pane at turn end, even after a worker name changes hands.

    Only legacy files lack an address. A new file with an explicit null pane was
    started outside an orchestrator. It must stay available for a named wait.
    In particular, an unread result must survive replacement of the entire registry
    entry. Grouping by session happens after delivery has been decided.
    """
    if not pane:
        return
    legacy = workers_of(pane)
    for item in unseen_events():
        event = item[2]
        owner = event.get("orchestrator_pane", pane if event["name"] in legacy else None)
        if owner == pane and event.get("kind") in REPORT_KINDS:
            yield item


def mark_seen(path):
    """Move an event to events/seen/; False when another wait took it first."""
    seen = os.path.join(os.path.dirname(path), "seen")
    try:
        os.makedirs(seen, exist_ok=True)
        shutil.move(path, os.path.join(seen, os.path.basename(path)))
    except OSError:
        return False
    return True


def visible_reports(pane, focused):
    """A stop seen by the user cannot replace a question the orchestrator still owes an answer to."""
    for item in reports_for(pane):
        _, path, event = item
        if event["kind"] == "stopped" and focused(report_tab(event)):
            claim_report(path, event)
            continue
        yield item


def pending_reports(pane, focused):
    """(stamp, path, event, superseded paths) for each report that must be returned, oldest first."""
    pending, groups = [], defaultdict(list)
    for stamp, path, event in visible_reports(pane, focused):
        if event.get("kind") == "done":
            pending.append((stamp, path, event, []))
        else:  # reports_for has already restricted this stream to turn-end events
            groups[event["name"], event.get("agent"), event.get("session")].append((stamp, path, event))
    for group in groups.values():
        stamp, path, event = group[-1]
        pending.append((stamp, path, event, [item[1] for item in group[:-1]]))
    return sorted(pending, key=lambda item: item[0])


def report_tab(event, path=None):
    """A previous session has no current pane and cannot change the new worker's quiet timer."""
    tab = tabs.get(event["name"]) or {}
    if event.get("orchestrator_pane", tab.get("orchestrator_pane")) != tab.get("orchestrator_pane"):
        return {}
    if event.get("agent") != tab.get("agent"):
        return {}
    if path and tab.get("session") is None:
        # Codex can trust Stop alone. Use the named wait's start boundary until SessionStart identifies the session.
        with suppress(OSError):
            if os.path.getmtime(path) * 1000 >= (tab.get("started_at") or 0):
                return tab
        return {}
    return tab if event.get("session") == tab.get("session") else {}


def claim_report(path, event):
    """Only the wait that claims the file can count it toward the current start."""
    tab = report_tab(event, path)
    if not mark_seen(path):
        return False
    if tab:
        with suppress(OSError):  # deliver the report even when bookkeeping fails
            tabs.update(event["name"], reported=True, quiet=False)
    return True


def claim_grouped(pane, focused):
    """Claim one unread report, consuming older questions/stops only when the latest is claimed."""
    for _, path, event, older in pending_reports(pane, focused):
        if not claim_report(path, event):
            continue
        if event["kind"] != "done":
            event["replaces"] = sum(mark_seen(previous) for previous in older)
        return event
    return None


def take_grouped(pane, focused):
    """Serialize grouped waits so one cannot claim a report another is about to collapse."""
    if not pane:
        return None
    try:
        with open(os.path.join(tabs.data_dir(), "events.lock"), "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            return claim_grouped(pane, focused)
    except OSError:
        return None
