#!/usr/bin/env python3
"""Wait for the next report of any of a run's workers. Run it in the background (Claude Code's Bash
run_in_background): it ends with one JSON object on stdout, and the orchestrator stays free meanwhile.

Usage:
  wait.py --name N [--name M]... [--timeout-ms 1800000] [--grace-ms 120000] [--poll-ms 2000]

What ends the wait, checked every --poll-ms:
- The oldest unseen turn-end event of a named worker (DATA_DIR/events/, written by scripts/hooks/report.py): the
  event as report.py wrote it ({name, agent, kind: done | question | stopped, time, result, excerpt, session,
  context_tokens, reason}). It is moved to events/seen/, so no later wait returns it. An event written before the
  tab started (another worker under the same name) is moved there without waking. A `stopped` event of a worker
  whose pane the user is viewing (herdr `focused`) is moved to seen without waking: the user's own conversation
  there ends turns without a heading.
- For a worker whose report hooks are not live (`hooks_live: false` in DATA_DIR/agents.json, or no start marker
  by the end of its marker window), its result_path
  written since it started or since a wait last returned it: an event of the same shape, classified as report.py
  classifies a reply.
- {"name", "kind": "approval", "screen"} when herdr shows the worker `blocked` (an approval or a dialog). Told once
  per blocked spell. Never answer it: tell the user.
- {"name", "kind": "gone"} when herdr no longer knows the worker's agent, three polls in a row; told once. A name
  with no entry in DATA_DIR/agents.json (a tab not started yet) is watched for events only.
- {"name", "kind": "stopped", "reason": "no report"} when the worker has been `idle` or `done` for --grace-ms with
  no report: a turn that ended without its hook (an API error or usage limit, or hooks that did not run). Only for a
  worker that has not reported yet or was seen working during this wait, not while its own background task runs
  (report.py marks the tab) or while the user views its pane, and once per quiet spell.
- {"kind": "timeout"} after --timeout-ms.

DATA_DIR is ${HERDR_SKILLS_DATA_HOME:-~/.local/share/herdr-skills}/herdr-parallel-worktree. Always exits 0.
"""
import argparse
import glob
import json
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "hooks"))
import tabs  # noqa: E402
from report import classify  # noqa: E402


GONE_AFTER = 3   # polls in a row on which herdr no longer knows the agent


def now_ms():
    return int(time.time() * 1000)


def herdr(*args):
    """(result, error_code)."""
    try:
        p = subprocess.run(["herdr", *args], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None, "herdr_unavailable"
    out = p.stdout.strip() or p.stderr.strip()
    try:
        data = json.loads(out) if out else {}
    except ValueError:
        return None, "herdr_unavailable"
    if isinstance(data, dict) and data.get("error"):
        return None, (data["error"] or {}).get("code") or "herdr_error"
    if p.returncode != 0 or not isinstance(data, dict) or "result" not in data:
        return None, "herdr_unavailable"
    return data["result"], None


def screen(pane):
    try:
        p = subprocess.run(["herdr", "pane", "read", pane, "--source", "visible", "--lines", "40"],
                           capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return ""
    return p.stdout.rstrip() if p.returncode == 0 else ""


def focused(tab):
    info, _ = herdr("pane", "get", (tab or {}).get("pane") or "")
    return bool(((info or {}).get("pane") or {}).get("focused"))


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


def result_file_event(name, tab):
    """The result file of a worker without live hooks, when written since it started or was last returned."""
    path = tab.get("result_path")
    try:
        mtime = int(os.path.getmtime(path) * 1000)
        with open(path, encoding="utf-8") as f:
            reply = f.read()
    except (OSError, TypeError):
        return None
    if mtime <= max(tab.get("started_at") or 0, tab.get("result_seen") or 0):
        return None
    tabs.update(name, result_seen=mtime, reported=True, quiet=False)
    kind, excerpt = classify(reply)
    return {"name": name, "agent": tab.get("agent"), "kind": kind,
            "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(mtime / 1000)), "result": path,
            "excerpt": excerpt, "session": tab.get("session"), "context_tokens": None, "reason": None}


def poll(names, state, grace_ms):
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
    for name in names:
        tab = tabs.get(name) or {}
        if tab.get("hooks_live") is False or (tab and tab.get("hooks_live") is None
                                              and now_ms() > (tab.get("marker_until") or 0)):
            event = result_file_event(name, tab)
            if event:
                return event
        if not tab:
            continue   # never started (yet): only its events count
        info, err = herdr("agent", "get", name)
        s = state.setdefault(name, {"worked": False})
        if err:   # gone only when herdr keeps saying so: a passing error must not drop a worker
            s["errors"] = s.get("errors", 0) + (err != "herdr_unavailable")
            if s["errors"] >= GONE_AFTER and not tab.get("gone_told"):
                tabs.update(name, gone_told=True)
                return {"name": name, "kind": "gone"}
            continue
        s["errors"] = 0
        if tab.get("gone_told"):
            tabs.update(name, gone_told=False)
        status = ((info or {}).get("agent") or {}).get("agent_status")
        if status != "blocked" and tab.get("approval_told"):
            tabs.update(name, approval_told=False)
        if status == "blocked" and not tab.get("approval_told"):
            tabs.update(name, approval_told=True)
            pane = ((info or {}).get("agent") or {}).get("pane_id") or tab.get("pane") or ""
            return {"name": name, "kind": "approval", "screen": screen(pane)}
        if status == "working":
            s["worked"] = True
            s.pop("since", None)
            if tab.get("quiet"):
                tabs.update(name, quiet=False)
            continue
        if status not in ("idle", "done"):
            s.pop("since", None)
            continue
        s.setdefault("since", now_ms())
        if (now_ms() - s["since"] >= grace_ms and not tab.get("background") and not tab.get("quiet")
                and (s["worked"] or not tab.get("reported")) and not focused(tab)):
            if tab:
                tabs.update(name, quiet=True)
            return {"name": name, "kind": "stopped", "reason": "no report"}
    return None


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--name", action="append", required=True)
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
