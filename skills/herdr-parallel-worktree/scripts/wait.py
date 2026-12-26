#!/usr/bin/env python3
"""Wait for the next report of an orchestrator's workers. Run it in the background: it ends with one JSON object.

Usage:
  wait.py [--name N [--name M]...] [--timeout-ms 1800000] [--grace-ms 120000] [--poll-ms 2000]

Without --name, watch the workers recorded for the caller's HERDR_PANE_ID whose agents herdr knows or whose panes hold reports,
including those that disappear during this wait. With --name, watch just the named workers.
A name without an agents.json entry is skipped. Poll herdr every --poll-ms. Exit 0 with one JSON
object (including timeout), 2 for invalid arguments.

- A declaration after herdr shows idle or done: {name, agent, kind: result | question, seq (epoch ms),
  reply (final message of the declaring turn), file (optional task output path), replaces (number
  of pending reports superseded), session (id), context_tokens, reason (null)}. Missing values are
  null. Read the agent's session record, allowing --grace-ms for a late reply. Returning the
  declaration clears it and its labels from the pane.
- A hook error: the same fields, kind stopped with reason, cleared on return.
- {"name", "kind": "approval", "screen"} when blocked, once per spell. Never answer it.
- {"name", "kind": "gone"} when herdr loses the agent three polls in a row, once per absence.
- {"name", "kind": "stopped", "reason": "no report"} after --grace-ms idle or done without a
  declaration, once per quiet spell, for the first turn or work seen after the last returned report.
  Without a start marker the reason is "report hooks are not live". A dialog, the worker's own
  background task or the user viewing its pane suppresses this notice.
- {"kind": "timeout"} after --timeout-ms.
"""
import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "hooks"))
import dialogs
import herdr_cli
import metadata
import replies
import tabs

GONE_AFTER = 3   # polls in a row on which herdr no longer knows the agent


def now_ms():
    return int(time.time() * 1000)


def report_for(tab, agent, tokens):
    name = tab["name"]
    report = {"name": name, "agent": tab["agent"], "kind": tokens.get("kind") or "stopped",
              "file": tokens.get("file"), "replaces": int(tokens.get("replaces", 0)), "reason": tokens.get("stop"),
              "seq": int(tokens.get("seq") or tokens.get("stop_seq") or 0)}
    report.update(replies.lookup(tab, agent, tokens))
    return report


def settled_pane(pane_id, agent):
    """A pane snapshot supersedes the agent lookup made before the declaration was read."""
    pane = metadata.pane(pane_id)
    if agent.get("exited") or pane.get("agent_status", agent.get("agent_status")) in ("idle", "done"):
        return pane
    return None


def take_report(tab, agent, tokens, since_ms, consume=True):
    """A settled step's own report. The final step can leave it for the orchestrator."""
    pane_id = agent["pane_id"]
    if not (tokens.get("kind") or tokens.get("stop")):
        return None
    if int(tokens.get("seq") or tokens.get("stop_seq") or 0) < since_ms:
        return None
    if agent.get("agent_status") not in ("idle", "done"):
        return None
    report = report_for(tab, agent, tokens)
    if consume:
        metadata.consume(pane_id, tokens)
    return report


def claim(tab, agent, pane_id, tokens, elapsed, grace_ms):
    """Recheck the declaration under the registry lock so overlapping waits cannot both take it."""
    name = tab["name"]
    report = report_for(tab, agent, tokens)
    if not report["reply"] and not report["reason"] and elapsed < grace_ms:
        return None
    consumed = False
    try:
        with tabs._locked() as entries:
            latest = settled_pane(pane_id, agent)
            if entries.get(name) != tab or not latest or latest.get("tokens") != tokens:
                return None
            metadata.consume(pane_id, tokens)
            consumed = True
            entries[name].update(reported=True, quiet=False)
            if agent.get("exited"):
                entries[name].update(gone_pending=True, gone_told=False)
    except OSError:
        if not consumed:
            raise
        print(f"wait.py: could not save wait notes for {name} after taking the report", file=sys.stderr)
    return report


def gone(name, tab, s, err):
    """The gone event once herdr has not known the agent GONE_AFTER polls in a row, told once; else None."""
    s["errors"] = s.get("errors", 0) + (err != "herdr_unavailable")
    if s["errors"] < GONE_AFTER or tab.get("gone_told"):
        return None
    tabs.update(name, gone_told=True, gone_pending=False)
    return {"name": name, "kind": "gone"}


def approval(name, tab, agent):
    """The approval event when the worker turns blocked, once per spell; else None."""
    if tab.get("approval_told"):
        return None
    tabs.update(name, approval_told=True)
    pane = agent.get("pane_id") or tab.get("pane") or ""
    return {"name": name, "kind": "approval", "screen": herdr_cli.pane_text(pane)}


def dialog_pending(tab, pane_id, due):
    """A failed screen read cannot confirm that a launch dialog closed."""
    if not tab.get("start_dialog") and not due:
        return False
    screen = herdr_cli.pane_text(pane_id)
    if dialogs.open_dialog(screen):
        return True
    if tab.get("start_dialog"):
        if not screen:
            return True
        tabs.update(tab["name"], start_dialog=False)
    return False


def quiet_stop(tab, pane, tokens, due):
    """Only alert about a new unreported turn outside a user interaction."""
    if not due or tokens.get("background") or pane.get("focused"):
        return None
    tabs.update(tab["name"], quiet=True)
    reason = "no report" if tokens.get("hpw_live") else "report hooks are not live"
    return {"name": tab["name"], "kind": "stopped", "reason": reason}


def settled(tab, agent, s, grace_ms):
    pane_id = agent.get("pane_id") or tab["pane"]
    pane = settled_pane(pane_id, agent)
    if not pane:
        s.pop("since", None)
        return None
    tokens = pane.get("tokens") or {}
    now = now_ms()
    elapsed = now - s.setdefault("since", now)
    if tokens.get("kind") or tokens.get("stop"):
        return claim(tab, agent, pane_id, tokens, elapsed, grace_ms)
    due = elapsed >= grace_ms and not tab.get("reported") and not tab.get("quiet")
    if dialog_pending(tab, pane_id, due):
        s.pop("since", None)
        return None
    return quiet_stop(tab, pane, tokens, due)


def observe(tab, agent, s, grace_ms):
    status = agent.get("agent_status")
    if status not in ("idle", "done"):
        s.pop("since", None)
    if status == "working" and (tab.get("quiet") or tab.get("reported")):
        tabs.update(tab["name"], quiet=False, reported=False)
    if status in ("idle", "done"):
        try:
            return settled(tab, agent, s, grace_ms)
        except RuntimeError:   # pane read or clear failed; leave it for a later poll
            return None
    return None


def remaining_report(tab, state, grace_ms, *, tracked=True):
    """An exited agent can leave a declaration on its still-open pane."""
    pane_id = tab.get("pane")
    if not pane_id:
        return gone(tab["name"], tab, state, "agent_not_found") if tracked else None
    try:
        facts = metadata.tokens(pane_id)
        if facts.get("kind") or facts.get("stop"):
            # No more turns can run. Return what the log has before telling the caller it is gone.
            return claim(tab, {"exited": True}, pane_id, facts, grace_ms, grace_ms)
    except RuntimeError as error:
        if str(error) not in ("pane_not_found", "agent_not_found"):
            return None
    if tracked:
        return gone(tab["name"], tab, state, "agent_not_found")
    return None


def check_worker(name, tab, state, grace_ms):
    """The event herdr's view of a started worker gives, else None."""
    # A replacement can keep the name or even the tab. A late SessionStart belongs to the same launch.
    launch = (tab.get("started_at"), tab.get("tab"))
    if state.get(name, {}).get("launch") != launch:
        state[name] = {"launch": launch}
    s = state[name]
    return worker_status(name, tab, s, grace_ms)


def worker_status(name, tab, s, grace_ms):
    info, err = herdr_cli.call("agent", "get", name)
    if err:   # gone only when herdr keeps saying so: a passing error must not drop a worker
        if err == "agent_not_found":
            return remaining_report(tab, s, grace_ms)
        return gone(name, tab, s, err)
    s["errors"] = 0
    if tab.get("gone_told") or tab.get("gone_pending"):
        tab = tabs.update(name, gone_told=False, gone_pending=False) or tab
    agent = (info or {}).get("agent") or {}
    status = agent.get("agent_status")
    if status == "blocked":
        s.pop("since", None)
        return approval(name, tab, agent)
    if tab.get("approval_told"):
        tab = tabs.update(name, approval_told=False) or tab
    return observe(tab, agent, s, grace_ms)


def worker_event(name, state, grace_ms, check_agent=True, owner=None):
    """Check a recorded worker while its agent is in scope."""
    with tabs.report_turn(name) as available:
        if not available or not (tab := tabs.get(name)):
            return None
        # The caller can lose a name between "agent list" and this lookup.
        # claim() compares this same entry under the lock before consuming it.
        if owner is not None and tab.get("orchestrator_pane") != owner:
            return None
        if not check_agent and not tab.get("gone_pending"):
            return remaining_report(tab, {}, grace_ms, tracked=False)
        return check_worker(name, tab, state, grace_ms)


def owned_workers(state):
    """For each owned worker, whether it needs an agent status check.

    An absent name still needs a pane check for a pending report. A later
    listing can lose an agent during the wait, so keep names already in state until
    individual polls establish that the agent is gone. A pane transfer always wins.
    """
    names = tabs.workers_of(os.environ.get("HERDR_PANE_ID"))
    if not names:
        return []
    info, _ = herdr_cli.call("agent", "list")
    known = {agent.get("name") for agent in ((info or {}).get("agents") or [])}
    return [(name, name in known or name in state) for name in names]


def poll(names, state, grace_ms):
    owner = os.environ.get("HERDR_PANE_ID") if names is None else None
    workers = owned_workers(state) if names is None else [(name, True) for name in names]
    for name, check_agent in workers:
        event = worker_event(name, state, grace_ms, check_agent, owner)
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
