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


def deliver(tab, pane, cursor, values):
    report = report_for(tab, pane, values)
    if values.get("stop_seq"):
        cursor["mark"] = max(cursor.get("mark", 0), int(values["stop_seq"]))
    if values.get("seq"):
        cursor["declared"] = int(values["seq"])
    return advance(tab, cursor, report, values)


def cursor_for(tab):
    cursor = tab.get("cursor", {})
    return cursor.copy() if cursor.get("pane") == tab["pane"] else {"pane": tab["pane"]}


def marked(tab, pane, cursor, pending, agent):
    facts = pane["tokens"]
    if pending.get("kind") and "following" in facts:
        return deliver(tab, pane, cursor, pending)
    cursor["mark"] = int(facts["mark"])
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
    if pending.get("kind") and pending["seq"] == facts.get("declaration"):
        return deliver(tab, pane, cursor, pending)
    if "reply_ref" in pending and int(metadata.sequence(pending) or 0) < cursor["mark"] and not late:
        # A retry can replay a marked report immediately before a later, empty mark.
        return deliver(tab, pane, cursor, pending)
    if late:
        return advance(tab, cursor)
    if pending.get("stop_seq") == facts["mark"]:
        return deliver(tab, pane, cursor, pending)
    if facts.get("background") or pane.get("focused"):
        return advance(tab, cursor)
    return advance(tab, cursor, {"name": tab["name"], "kind": "stopped", "reason": "no report"})


def observe(tab, pane, agent, grace, timers):
    cursor = cursor_for(tab)
    tokens = pane.get("tokens") or {}
    pending = metadata.pending(tab, tokens)
    name = tab["name"]
    status = pane.get("agent_status")
    seq = agent.get("state_change_seq", 0)
    if not agent:
        if pane and not cursor.get("seen") and not pane.get("exited"):
            return None  # registration can precede herdr detecting the agent
        if pending:
            # A surviving pane without a mark has no record identity on exit.
            pending.setdefault("ref", "")
            return deliver(tab, pane, cursor, pending)
        return advance(tab, dict(cursor, gone=True), {"name": name, "kind": "gone"})
    cursor["seen"] = True
    if int(tokens.get("mark", 0)) > cursor.get("mark", 0):
        return marked(tab, pane, cursor, pending, agent)
    if seq <= cursor.get("seq", -1):
        return None
    if agent.get("agent_status") == "working" and "settled" in cursor:
        cursor.pop("settled")
        return advance(tab, dict(cursor, seq=seq))
    if status != agent.get("agent_status"):
        return None
    if status == "blocked":
        screen = herdr_cli.pane_text(tab["pane"])
        return advance(tab, dict(cursor, seq=seq, settled=0), {"name": name, "kind": "approval", "screen": screen})
    if status not in ("idle", "done"):
        return None
    if not pending.get("kind"):
        if cursor.get("settled") == seq:
            return None
        if cursor.get("settled") == 0:
            return advance(tab, dict(cursor, settled=seq))
    cursor.pop("settled", None)
    return unmarked(tab, pane, cursor, pending, seq, grace, timers)


def unmarked(tab, pane, cursor, pending, seq, grace, timers):
    target, name = tab["pane"], tab["name"]
    tokens = pane["tokens"]
    key = (target, tab.get("started_at"), seq)
    if not pending.get("kind") and (pane.get("focused") or dialogs.open_dialog(herdr_cli.pane_text(target))):
        timers.pop(key, None)
        return None
    now = time.monotonic()
    if now < timers.setdefault(key, now + grace / 1000):
        return None
    cursor["seq"] = seq
    if pending.get("kind"):
        declaration = {k: v for k, v in pending.items() if k not in ("ref", "stop", "stop_seq")}
        return deliver(tab, pane, cursor, declaration)
    reason = "no report" if tokens.get("hpw_live") else "report hooks are not live"
    return advance(tab, cursor, {"name": name, "kind": "stopped", "reason": reason})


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


def next_event(args):
    deadline = time.monotonic() + args.timeout_ms / 1000
    timers, workers, stream = {}, {}, None
    refresh = 0
    try:
        while True:
            if time.monotonic() >= refresh:
                latest = watched(args.name)
                if latest != workers or not stream:
                    if stream:
                        stream.close()
                    workers, stream = latest, connect(latest)
                refresh = time.monotonic() + args.poll_ms / 1000
                if report := poll(workers, timers, args.grace_ms):
                    return report
            now = time.monotonic()
            if now >= deadline:
                return {"kind": "timeout"}
            wake = min(deadline, refresh, *(t for t in timers.values() if t > now))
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
