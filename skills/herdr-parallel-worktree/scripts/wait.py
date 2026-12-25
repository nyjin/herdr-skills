#!/usr/bin/env python3
"""Wait for the next report of an orchestrator's workers. Run it in the background: it ends with one JSON object.

Usage:
  wait.py [--name N [--name M]...] [--timeout-ms 1800000] [--grace-ms 120000] [--poll-ms 2000]

Without --name, watch the workers recorded for the caller's HERDR_PANE_ID whose agents herdr knows,
including those that disappear during this wait. Reports from closed tabs still count.
Reports go to the pane recorded when written, even after a worker name is reused. Every done
is returned; within a worker and session, only the latest question or stopped is returned, with
"replaces" counting older question/stopped reports moved to events/seen/. Legacy entries need --name.

What ends the wait, checked every --poll-ms (named waits keep their original event handling):
- The oldest unseen turn-end event of a named worker (DATA_DIR/events/): {name, agent, kind: done | question |
  stopped, time, result, excerpt, session, context_tokens, reason}, moved to events/seen/.
  done: the reply contains a line reading exactly ## Result (surrounding whitespace is ignored).
  question: likewise ## Question; the last such heading decides when both appear.
  stopped: neither heading, or a stop failure. reason is null for an ordinary turn end, the agent's error or
  error_type (e.g. API error or usage limit; fallback "stop failure") on a stop failure, or agy's terminationReason
  and/or error when provided.
  Both wait modes consume a stopped report silently while the user views the worker's pane.
  Named waits also discard events older than the current session. An unnamed wait keeps earlier
  results for the pane that started the session, even if a different pane now uses that name.
- {"name", "kind": "stopped", "reason": "report hooks are not live"} once per running session without a
  start marker 20 seconds after start or after the first readable screen that shows a start dialog has cleared,
  instead of "no report". An unreadable screen leaves the dialog pending. While start.py checks the opening
  screen, a wait cannot expire the marker.
- {"name", "kind": "approval", "screen"} when herdr shows the worker `blocked`, once per spell. Never answer it.
- {"name", "kind": "gone"} when herdr does not know the worker's agent three polls in a row; told once per absence.
- {"name", "kind": "stopped", "reason": "no report"} when the worker has been idle or done for --grace-ms without
  a report, once per quiet spell, if it has not reported yet or was seen working during this wait; not while its
  own background task runs or the user views its pane.
- {"kind": "timeout"} after --timeout-ms.

A name without an agents.json entry is watched for events only. Always exits 0.
DATA_DIR is ${HERDR_SKILLS_DATA_HOME:-~/.local/share/herdr-skills}/herdr-parallel-worktree.
"""
import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "hooks"))
import dialogs  # noqa: E402
import herdr_cli  # noqa: E402
import tabs  # noqa: E402
from inbox import mark_seen, take_grouped, unseen_events, workers_of

GONE_AFTER = 3   # polls in a row on which herdr no longer knows the agent


def now_ms():
    return int(time.time() * 1000)


def focused(tab):
    if not tab:
        return False
    info, _ = herdr_cli.call("pane", "get", tab.get("pane") or "")
    return bool(((info or {}).get("pane") or {}).get("focused"))


def take_event(names):
    """The oldest unseen event that wakes the caller, moved to events/seen/; None when there is none."""
    for _, path, event in unseen_events(names):
        tab = tabs.get(event["name"]) or {}
        try:
            stale = os.path.getmtime(path) * 1000 < (tab.get("started_at") or 0)
        except OSError:
            continue
        if not mark_seen(path) or stale:   # taken by another wait, or another tab's under the same name
            continue
        tabs.update(event["name"], reported=True, quiet=False)
        if event.get("kind") == "stopped" and focused(tab):
            continue
        return event
    return None


def hooks_dead(tab):
    """True when the report hooks are known dead, or still unconfirmed after their marker's deadline."""
    if tab.get("hooks_live") is False:
        return True
    if not tab or tab.get("starting"):
        return False
    return tab.get("hooks_live") is None and now_ms() > (tab.get("marker_until") or 0)


def gone(name, tab, s, err):
    """The gone event once herdr has not known the agent GONE_AFTER polls in a row, told once; else None."""
    s["errors"] = s.get("errors", 0) + (err != "herdr_unavailable")
    if s["errors"] < GONE_AFTER or tab.get("gone_told"):
        return None
    tabs.update(name, gone_told=True)
    return {"name": name, "kind": "gone"}


def approval(name, tab, info, status):
    """The approval event when the worker turns blocked, once per spell; else None."""
    if status != "blocked":
        if tab.get("approval_told"):
            tabs.update(name, approval_told=False)
        return None
    if tab.get("approval_told"):
        return None
    tabs.update(name, approval_told=True)
    pane = ((info or {}).get("agent") or {}).get("pane_id") or tab.get("pane") or ""
    return {"name": name, "kind": "approval", "screen": herdr_cli.pane_text(pane)}


def owes_report(tab, s):
    """True when a quiet worker is worth telling about: no background task, not told yet, and work unreported."""
    return not tab.get("background") and not tab.get("quiet") and (s["worked"] or not tab.get("reported"))


def quiet_stop(name, tab, s, status, grace_ms):
    """Track the worker's quiet spell; the stopped event once it lasts grace_ms without a report, else None."""
    if status == "working":
        s["worked"] = True
        s.pop("since", None)
        if tab.get("quiet"):
            tabs.update(name, quiet=False)
        return None
    if status not in ("idle", "done"):
        s.pop("since", None)
        return None
    s.setdefault("since", now_ms())
    if now_ms() - s["since"] < grace_ms or not owes_report(tab, s) or focused(tab):
        return None
    tabs.update(name, quiet=True)
    return {"name": name, "kind": "stopped", "reason": "no report"}


def check_worker(name, tab, state, grace_ms):
    """The event herdr's view of a started worker gives, else None."""
    info, err = herdr_cli.call("agent", "get", name)
    s = state.setdefault(name, {"worked": False})
    if err:   # gone only when herdr keeps saying so: a passing error must not drop a worker
        return gone(name, tab, s, err)
    s["errors"] = 0
    if tab.get("gone_told"):
        tabs.update(name, gone_told=False)
    status = ((info or {}).get("agent") or {}).get("agent_status")
    dialog = approval(name, tab, info, status)
    if status == "blocked":
        return dialog
    if tab.get("hooks_live") is True:
        return quiet_stop(name, tab, s, status, grace_ms)
    return marker_notice(name, tab)


def marker_notice(name, tab):
    """Report a missed start marker once, even across waits."""
    if tab.get("starting"):
        return None
    if tab.get("marker_until") is None and tab.get("hooks_live") is None:
        # Folder trust can look idle in herdr while the screen still asks for permission.
        screen = herdr_cli.pane_text(tab.get("pane") or "")
        if screen and not dialogs.open_dialog(screen):
            tabs.update(name, marker_until=now_ms() + tabs.MARKER_WINDOW_MS)
    elif hooks_dead(tab) and not tab.get("hooks_told") and tabs.claim_missing_marker(name, tab.get("started_at")):
        return {"name": name, "kind": "stopped", "reason": "report hooks are not live"}
    return None


def worker_event(name, state, grace_ms, check_agent=True):
    """Check a recorded worker while its agent is in scope."""
    tab = tabs.get(name)
    if tab and check_agent:
        return check_worker(name, tab, state, grace_ms)
    return None


def owned_workers(state):
    """For each owned worker, whether it needs an agent status check.

    The first agent listing excludes closed tabs from status checks. A later
    listing can lose an agent during the wait, so keep names already in state until
    individual polls establish that the agent is gone. A pane transfer always wins.
    """
    names = workers_of(os.environ.get("HERDR_PANE_ID"))
    if not names:
        return []
    info, _ = herdr_cli.call("agent", "list")
    known = {agent.get("name") for agent in ((info or {}).get("agents") or [])}
    return [(name, name in known or name in state) for name in names]


def poll(names, state, grace_ms):
    event = take_event(names) if names is not None else take_grouped(os.environ.get("HERDR_PANE_ID"), focused)
    if event:
        return event
    workers = owned_workers(state) if names is None else [(name, True) for name in names]
    for name, check_agent in workers:
        event = worker_event(name, state, grace_ms, check_agent)
        if event:
            return event
    return None


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--name", action="append")
    p.add_argument("--timeout-ms", type=int, default=1800000)
    p.add_argument("--grace-ms", type=int, default=120000)
    p.add_argument("--poll-ms", type=int, default=2000)
    a = p.parse_args(argv)
    deadline = now_ms() + a.timeout_ms
    state = {}
    while True:
        event = poll(a.name, state, a.grace_ms)
        if event:
            print(json.dumps(event, ensure_ascii=False))
            return 0
        if now_ms() >= deadline:
            print(json.dumps({"kind": "timeout"}))
            return 0
        time.sleep(a.poll_ms / 1000)


if __name__ == "__main__":
    sys.exit(main())
