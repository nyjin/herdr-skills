"""Decide which running tabs the caller can close together from one scan's facts."""
import shlex

from hpw.adapters import herdr_cli
from hpw.state import metadata

LIVE = herdr_cli.LIVE


def herdr_blockers(facts):
    """Blockers in herdr's view of the worker and the other tabs named by its briefs."""
    blockers = [facts["agent_status"]] if facts["agent_status"] in LIVE else []
    if facts["focused"]:
        blockers.append(f"user is viewing its {'workspace' if facts['placement'] == 'workspace' else 'tab'}")
    for c in facts["companions"]:
        if c["agent_status"] in LIVE:
            blockers.append(f"{c['label']} is {c['agent_status']}")
        if c["focused"]:
            blockers.append(f"user is viewing {c['label']}")
    return blockers


def tab_summaries(briefs):
    """Later titled briefs win; a follow-up without a task title leaves the summary alone."""
    return {b["name"]: b["summary"] for b in briefs if b["name"] and b["summary"]}


def beside(name, record, records, workers):
    """The panes identify a shared home; a worktree's briefs also identify its companions by name."""
    if record["mode"] != "tab-of":
        return None
    for worker in workers:
        if name in worker["names"] and worker["name"] != name:
            return worker["name"]
    return next((n for n, other in records.items() if other.get("mode") in ("dir", "worktree")
                 and other.get("home") == record["home"]), None)


def tab_entry(record, summary):
    """Only the worker's own turn, tab and reports block closing it."""
    status, focused, values = record["agent_status"], record["focused"], record["tokens"]
    blockers = herdr_blockers({"agent_status": status, "focused": focused, "placement": "tab", "companions": []})
    if values.get("background"):
        blockers.append("its own background task runs")
    if metadata.pending(record, values):
        blockers.append("its pane has an unreturned report")
    return {"name": record["name"], "summary": summary, "beside": record["beside"], "home": record["home"],
            "tab": record["tab"], "agent": record["agent"], "agent_status": status, "focused": focused,
            "cleanable": not blockers, "blockers": blockers,
            "close_command": "herdr tab close " + shlex.quote(record["tab"])}


def group_tabs(entries, workers):
    """Only a directory owner needs the extra close commands; worktree removal already covers companions."""
    owners_by_name = {w["name"]: w for w in workers + entries if w["cleanable"] and w["name"]}
    shown = []
    for entry in entries:
        owner = owners_by_name.get(entry["beside"])
        if not owner or not entry["cleanable"]:
            shown.append(entry)
        elif "close_command" in owner:
            owner["close_command"] += " && " + entry["close_command"]
    return shown


def select(records, caller, name, workers):
    """An owner's command needs its readers even when only the owner will be shown."""
    selected = {}
    for n, record in records.items():
        if record.get("orchestrator_pane") != caller or record.get("mode") not in ("dir", "tab-of"):
            continue
        owner = beside(n, record, records, workers)
        if name is None or name == n or name == owner:
            selected[n] = dict(record, name=n, beside=owner)
    return selected


def running(agents):
    """Ignore inherited launch tokens when a pane has a different or unnamed agent."""
    records = {}
    for agent in agents:
        record = metadata.worker(agent)
        if record and record["name"] == agent.get("name"):
            records[record["name"]] = record
    return records


def entries(states, summaries, name, workers):
    """Filter after grouping so a picked owner's command matches the full scan."""
    rows = [tab_entry(r, summaries.get(r["name"])) for r in states.values()]
    shown = group_tabs(rows, workers)
    return shown if name is None else [row for row in rows if row["name"] == name]
