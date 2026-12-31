#!/usr/bin/env python3
"""Wait for the next report of an orchestrator's workers. Run it in the background: it ends with one report.

Usage:
  wait.py [--plain] [--name N [--name M]...] [--timeout-ms 1800000] [--grace-ms 120000] [--poll-ms 2000]

Watch registered workers owned by HERDR_PANE_ID, or just the names specified. Subscribe on
HERDR_SOCKET_PATH and refresh workers every --poll-ms. Exit 0 with one report including
timeout, 2 for invalid arguments. Unknown names are skipped. Each pane has one agents.json
cursor (pane, mark, declared, seq, settled, seen, gone). Reopening starts a fresh cursor.

Print one JSON object by default. --plain prints one field: value per line for kind, then
name, reason and file when present, then replaces when positive. After a blank line print
the declaration reply verbatim (reply: none for null) or the approval screen. For stopped,
gone and timeout print the fields alone.

- At the turn-end mark return {name, agent, kind: result | question, seq (monotonic report id),
  reply (message by record reference), file (optional task output path), replaces (count),
  session (id), context_tokens, reason (same-turn error)}. Missing values are null.
  Resolve the declaring turn by Claude message UUID, Codex turn_id or agy transcript row.
  A missing marked message yields null. Clear only the returned declaration and stop.
  A hook error alone has kind stopped. Return declarations and hook stops even while
  the worker is focused or its own background task runs.
- With neither, return stopped with reason "no report". While focused or running a
  background task, withhold only this notice and advance the cursor.
- seq records the last state_change_seq handled or returned for this pane. Approval or a mark
  handled before idle or done sets settled to 0. The next newer idle or done without a declaration
  records its sequence in settled and returns nothing. At that state a new declaration still
  gets grace and a new mark counts as the first mark. A newer working state from agent get
  clears settled even if the pane has moved on. Status notifications alone have no sequence.
- After --grace-ms idle or done without a mark, even on first detection, use the last final message
  for a pending declaration, otherwise return stopped with "no report" or, without a start
  marker, "report hooks are not live". Viewing and dialogs withhold only this stop.
  Grace applies again when the dialog closes.
  A late mark can still deliver its declaration. A start dialog alone never starts grace.
  --grace-ms defaults to 120000. --poll-ms refreshes agents.json and catches up after disconnects.
- {"name", "kind": "approval", "screen"} when blocked, once per state_change_seq. Never answer it.
- {"name", "kind": "gone"} once per pane after any pending report on exit.
  An open pane without a detected agent is still starting until its first detection.
- {"kind": "timeout"} after --timeout-ms.
"""
import argparse
import json
import os
import select
import sys
import time

import dialogs
import herdr_cli
import metadata
import replies
import tabs


def report_for(tab, agent, tokens):
    name = tab["name"]
    report = {"name": name, "agent": tab["agent"], "kind": tokens.get("kind") or "stopped",
              "file": tokens.get("file"), "replaces": int(tokens.get("replaces", 0)), "reason": tokens.get("stop"),
              "seq": int(tokens.get("seq") or tokens.get("stop_seq") or 0)}
    report.update(replies.lookup(tab, agent, tokens))
    return report


def advance(tab, cursor, event=None, clear=None):
    """Compare and save before clearing. An uncertain clear cannot retract delivery."""
    if not tabs.update(tab["name"], expected=tab, cursor=cursor):
        return None
    tab["cursor"] = cursor
    if clear:
        try:
            metadata.consume(tab["pane"], clear)
        except RuntimeError as exc:
            print(f"wait.py: clear failed for {tab['name']}: {exc}", file=sys.stderr)
    return event


ACTIONS = ("deliver", "advance", "report", "approval", "unmarked")


def delivered(cursor, values):
    """Record the delivered declaration and keep the furthest stop mark."""
    cursor = cursor.copy()
    if values.get("stop_seq"):
        cursor["mark"] = max(cursor.get("mark", 0), int(values["stop_seq"]))
    if values.get("seq"):
        cursor["declared"] = int(values["seq"])
    return cursor


def deliver(tab, pane, cursor, values):
    """Save the delivery before clearing its tokens."""
    report = report_for(tab, pane, values)
    return advance(tab, delivered(cursor, values), report, values)


def cursor_for(tab):
    cursor = tab.get("cursor", {})
    return cursor.copy() if cursor.get("pane") == tab["pane"] else {"pane": tab["pane"]}


def marked_step(cursor, tokens, pending, agent, focused):
    """Deliver queued declarations in order before handling an empty mark."""
    cursor = cursor.copy()
    if pending.get("kind") and "following" in tokens:
        return cursor, "deliver", pending
    cursor["mark"] = int(tokens["mark"])
    status = agent.get("agent_status")
    seq = agent.get("state_change_seq", 0)
    quiet = status in ("idle", "done")
    late = quiet and seq <= cursor.get("seq", -1)
    if quiet:
        cursor.pop("settled", None)
    else:
        cursor["settled"] = 0
    if status != "blocked":  # leave the approval for the next wait
        cursor["seq"] = max(cursor.get("seq", -1), seq)
    if pending.get("kind") and pending["seq"] == tokens.get("declaration"):
        return cursor, "deliver", pending
    if "reply_ref" in pending and int(metadata.sequence(pending) or 0) < cursor["mark"] and not late:
        # A retry can replay a marked report immediately before a later, empty mark.
        return cursor, "deliver", pending
    if late:
        return cursor, "advance", None
    if pending.get("stop_seq") == tokens["mark"]:
        return cursor, "deliver", pending
    if tokens.get("background") or focused:
        return cursor, "advance", None
    return cursor, "report", {"kind": "stopped", "reason": "no report"}


def observe_step(cursor, pane, agent, pending):
    """Handle exit and new marks before considering a newer agent state."""
    cursor = cursor.copy()
    tokens = pane.get("tokens") or {}
    status = pane.get("agent_status")
    seq = agent.get("state_change_seq", 0)
    if not agent:
        if pane and not cursor.get("seen") and not pane.get("exited"):
            return cursor, None, None  # registration can precede herdr detecting the agent
        if pending:
            # A surviving pane without a mark has no record identity on exit.
            return cursor, "deliver", {"ref": "", **pending}
        return dict(cursor, gone=True), "report", {"kind": "gone"}
    cursor["seen"] = True
    if int(tokens.get("mark", 0)) > cursor.get("mark", 0):
        return marked_step(cursor, tokens, pending, agent, pane.get("focused"))
    if seq <= cursor.get("seq", -1):
        return cursor, None, None
    if agent.get("agent_status") == "working" and "settled" in cursor:
        cursor.pop("settled")
        return dict(cursor, seq=seq), "advance", None
    if status != agent.get("agent_status"):
        return cursor, None, None
    if status == "blocked":
        return dict(cursor, seq=seq, settled=0), "approval", None
    if status not in ("idle", "done"):
        return cursor, None, None
    return quiet_step(cursor, pending, seq)


def quiet_step(cursor, pending, seq):
    """Absorb the first quiet state after approval unless a declaration needs grace."""
    cursor = cursor.copy()
    if not pending.get("kind"):
        if cursor.get("settled") == seq:
            return cursor, None, None
        if cursor.get("settled") == 0:
            return dict(cursor, settled=seq), "advance", None
    cursor.pop("settled", None)
    return cursor, "unmarked", {"seq": seq}


def observe(tab, pane, agent, grace, timers):
    """Read the screen or write the cursor only as requested by the observation."""
    pending = metadata.pending(tab, pane.get("tokens") or {})
    cursor, action, values = observe_step(cursor_for(tab), pane, agent, pending)
    if action is None:
        return None
    if action == "unmarked":
        return unmarked(tab, pane, cursor, pending, values["seq"], grace, timers)
    if action == "approval":
        values = {"kind": "approval", "screen": herdr_cli.pane_text(tab["pane"])}
    return apply_step(tab, pane, cursor, action, values)


def apply_step(tab, pane, cursor, action, values):
    """Save a delivery, a named event or just the cursor."""
    if action == "deliver":
        return deliver(tab, pane, cursor, values)
    if action == "advance":
        return advance(tab, cursor)
    return advance(tab, cursor, {"name": tab["name"], **values})


def grace_step(cursor, pending, seq, live):
    """After grace, deliver without a turn reference or explain the missing report."""
    cursor = dict(cursor, seq=seq)
    if pending.get("kind"):
        declaration = {k: v for k, v in pending.items() if k not in ("ref", "stop", "stop_seq")}
        return cursor, "deliver", declaration
    reason = "no report" if live else "report hooks are not live"
    return cursor, "report", {"kind": "stopped", "reason": reason}


def unmarked(tab, pane, cursor, pending, seq, grace, timers):
    target = tab["pane"]
    tokens = pane["tokens"]
    key = (target, tab.get("started_at"), seq)
    if not pending.get("kind") and (pane.get("focused") or dialogs.open_dialog(herdr_cli.pane_text(target))):
        timers.pop(key, None)
        return None
    now = time.monotonic()
    if now < timers.setdefault(key, now + grace / 1000):
        return None
    return apply_step(tab, pane, *grace_step(cursor, pending, seq, tokens.get("hpw_live")))


def identity(tab):
    """Confirm missing names, distinguishing reuse from a temporary miss."""
    target, name = tab["pane"], tab["name"]
    info, error = herdr_cli.call("agent", "get", name)
    if error == "agent_not_found":
        listing, error = herdr_cli.call("agent", "list")
        if not error:
            return next((a for a in listing["agents"] if a.get("pane_id") == target), {})
    if error:
        raise RuntimeError(error)
    return info["agent"]


def snapshot(tab, data):
    """An event supplies a whole pane. Status-only notifications trigger a fresh read."""
    target = tab["pane"]
    agent = identity(tab)
    if agent and (agent.get("pane_id") != target or agent.get("name", tab["name"]) != tab["name"]):
        return {}, {}
    if data.get("type") in ("pane_closed", "pane_exited"):
        agent = {}
    if data.get("pane"):
        pane = data["pane"]
        return agent, dict(pane, tokens=metadata.decode(pane.get("tokens") or {}))
    try:
        return agent, metadata.pane(target)
    except RuntimeError as exc:
        if str(exc) == "pane_not_found" and not agent:
            return {}, {}
        raise


def poll(workers, timers, grace_ms, data=None):
    for name, tab in workers.items():
        if data and tab["pane"] != data.get("pane_id"):
            continue
        try:
            with tabs.report_turn(name) as available:
                if available and tabs.get(name) == tab:
                    agent, pane = snapshot(tab, data or {})
                    if data and data.get("type") in ("pane_closed", "pane_exited"):
                        pane = dict(pane, exited=True)
                    event = observe(tab, pane, agent, grace_ms, timers)
                    if event:
                        return event
                    if agent and not cursor_for(tab).get("seen"):
                        cursor = dict(cursor_for(tab), seen=True)
                        if tabs.update(name, expected=tab, cursor=cursor):
                            tab["cursor"] = cursor
        except (RuntimeError, OSError):
            continue
    return None


def watched(names):
    owner = os.environ.get("HERDR_PANE_ID")
    return {name: tab for name, tab in tabs.read_all().items()
            if tab.get("pane") and not cursor_for(tab).get("gone")
            and (name in names if names else owner and tab.get("orchestrator_pane") == owner)}


def connect(workers):
    if workers and os.environ.get("HERDR_SOCKET_PATH"):
        try:
            return herdr_cli.subscribe([tab["pane"] for tab in workers.values()])
        except (OSError, ValueError):
            return None  # retry at the next registry refresh
    return None


def receive(stream, delay):
    if not select.select([stream] if stream else [], [], [], max(0, delay))[0]:
        return None
    message = json.loads(stream.readline())
    data = message["data"]
    if pane := data.get("pane"):
        data["pane_id"] = pane["pane_id"]
    return data


def refreshed(args, workers, stream):
    """Reconnect only when the watch list changes or the stream is missing."""
    latest = watched(args.name)
    if latest != workers or not stream:
        if stream:
            stream.close()
        return latest, connect(latest)
    return workers, stream


def wake_at(deadline, refresh, timers, now):
    """Wake at the first future grace timer, refresh or deadline."""
    return min(deadline, refresh, *(t for t in timers.values() if t > now))


def next_event(args):
    deadline = time.monotonic() + args.timeout_ms / 1000
    timers, workers, stream = {}, {}, None
    refresh = 0
    try:
        while True:
            if time.monotonic() >= refresh:
                workers, stream = refreshed(args, workers, stream)
                refresh = time.monotonic() + args.poll_ms / 1000
                if report := poll(workers, timers, args.grace_ms):
                    return report
            now = time.monotonic()
            if now >= deadline:
                return {"kind": "timeout"}
            wake = wake_at(deadline, refresh, timers, now)
            try:
                data = receive(stream, wake - now)
            except (OSError, ValueError, KeyError):
                if stream:
                    stream.close()
                stream, refresh = None, 0
                continue
            if data is None:
                refresh = 0
            elif report := poll(workers, timers, args.grace_ms, data):
                return report
    finally:
        if stream:
            stream.close()


def plain(report):
    """Keep worker text intact below the report fields."""
    lines = [f"{key}: {report[key]}" for key in ("kind", "name", "reason", "file") if report.get(key) is not None]
    if report.get("replaces", 0) > 0:
        lines.append(f"replaces: {report['replaces']}")
    if report["kind"] in ("question", "result"):
        reply = report["reply"]
        lines.extend(("", "reply: none" if reply is None else reply))
    elif report["kind"] == "approval":
        lines.extend(("", report["screen"]))
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--name", action="append")
    parser.add_argument("--timeout-ms", type=int, default=1800000)
    parser.add_argument("--grace-ms", type=int, default=120000)
    parser.add_argument("--poll-ms", type=int, default=2000)
    parser.add_argument("--plain", action="store_true")
    args = parser.parse_args(argv)
    report = next_event(args)
    print(plain(report) if args.plain else json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
