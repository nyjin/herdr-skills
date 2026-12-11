#!/usr/bin/env python3
"""Give a worker its own shell in a worktree workspace, after herdr's plugins have laid out that workspace.

Usage:
  worker-pane.py --workspace W --worktree WT --name N --since MS [--root-tab T --root-pane P]
                 [--timeout-ms 15000] [--quiet-ms 2000] [--poll-ms 200]

herdr runs plugins on `worktree.created` / `worktree.opened`, and a plugin may fill the new workspace with its
own tabs and start programs in them, including the root pane (herdr-plus, for example, starts claude there).
Whether a pane is free cannot be told from a moment's look: a plugin's command can still sit in the shell's input
queue. So the worker never types into the root pane, and takes over the root tab only when the plugin log shows
that no plugin reacted to this worktree at all:

1. Wait until every plugin handler for those events that started at or after --since (milliseconds, taken just
   before `herdr worktree create` or `worktree open`) has finished, as `herdr plugin log list` reports, and no
   new one has appeared for --quiet-ms after that (plugins' handlers need not show up at the same moment). With
   no such handler within --quiet-ms, no plugin reacted. A tab created before a plugin runs can make it skip its
   layout, so this comes first. A herdr without plugin logs has nothing to wait for, but then nobody knows
   whether a plugin reacted; any other failure of the log query is not read as "no plugins": the wait goes on
   and, if it never succeeds, is reported.
2. With --root-tab and --root-pane (the first tab and pane of a workspace herdr just made for this worktree,
   from place.py), reuse that tab when all of these hold: the log was read and showed no handler of any event
   since --since; the tab is still in W with that one pane; the pane's cwd is WT, no agent runs in it and its
   shell is idle at its prompt. Then split the root pane with a new pane (cwd WT, HERDR_PW_WORKER=N), wait for
   its shell, check again that the root pane is idle and the tab's only other pane and that the log still shows
   no handler (besides pane and tab events from the split), close the root pane and rename the tab N. The
   worker never types into the root pane; it only closes it. A failure before the close closes the new pane and
   falls back to step 3, as long as the root pane still keeps the tab; a pane this made is never closed as its
   tab's last one, so when the root pane went away by itself the new pane stays as the worker's.
3. Otherwise create a tab labelled N in workspace W, cwd WT, with HERDR_PW_WORKER=N in its environment (and
   HERDR_SKILLS_DATA_HOME when it is set here, so the worker's hooks read the same registry).
4. Wait until the worker's shell is idle at its prompt: the shell is the only foreground process, twice in a row.
   Owning the foreground is not enough: prompt hooks (mise, direnv, ...) run in the shell's own process group,
   and herdr refuses `agent start` with `agent_pane_busy` while one runs.

Prints JSON: {"tab", "pane", "settled", "handlers": [{"plugin", "event", "status"}], "still_running": [...],
"log_error", "shell_ready", "reused_root_tab", "reuse_skipped"}. "reused_root_tab" says whether step 2 gave the
worker the root tab; "reuse_skipped" is then null, or rename-failed when the tab kept its label. Otherwise it is
a short reason: not-offered, no-plugin-log, log-error, not-settled, plugins-reacted, tab-changed, pane-changed,
agent-running, shell-busy, split-failed, new-shell-not-ready, root-changed or close-failed. A plugin still running at --timeout-ms or a
shell not ready in time is reported, not fatal: the caller decides. Exits 1 with herdr's error on stderr only
when the tab cannot be created.
"""
import argparse
import json
import os
import subprocess
import sys
import time

EVENTS = ("worktree.created", "worktree.opened")


def herdr(*args):
    """Return herdr's result, or raise RuntimeError with its error code or output."""
    try:
        p = subprocess.run(["herdr", *args], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise RuntimeError(f"herdr {' '.join(args[:2])}: {e}")
    out = p.stdout.strip() or p.stderr.strip()
    try:
        data = json.loads(out) if out else {}
    except json.JSONDecodeError:
        raise RuntimeError(f"herdr {' '.join(args[:2])}: {out[:200]}")
    if p.returncode != 0 or "result" not in data:
        code = (data.get("error") or {}).get("code") or out[:200]
        raise RuntimeError(f"herdr {' '.join(args[:2])}: {code}")
    return data["result"]


UNSUPPORTED = ("unrecognized subcommand", "unsupported", "not_supported", "unknown_command")


def handlers(since, events=EVENTS):
    """Return (handlers, error, logged) for handlers of `events` (None: any event) started at or after `since`.
    An older herdr without plugin logs gives ([], None, False): nothing to wait for, but also no evidence that no
    plugin reacted."""
    try:
        logs = herdr("plugin", "log", "list", "--limit", "100").get("logs") or []
    except RuntimeError as e:
        return ([], None, False) if any(k in str(e) for k in UNSUPPORTED) else ([], str(e), False)
    return [{"plugin": e.get("plugin_id"), "event": e.get("event"), "status": e.get("status"),
             "started": e.get("started_unix_ms") or 0}
            for e in logs if (events is None or e.get("event") in events)
            and (e.get("started_unix_ms") or 0) >= since], None, True


def other_reaction(since, split_ms=None):
    """True unless the plugin log shows no handler of any event since `since`: a plugin may lay out a new workspace
    on `workspace.created` or `tab.created` too. Pane and tab events from the worker's own split (at `split_ms`)
    are its own doing, not a reaction to the worktree."""
    seen, error, logged = handlers(since, None)
    if error or not logged:
        return True
    own = ("pane.", "tab.")
    return any(not (split_ms and h["started"] >= split_ms and (h["event"] or "").startswith(own)) for h in seen)


def public(seen):
    return [{k: h[k] for k in ("plugin", "event", "status")} for h in seen]


def settle(since, timeout_ms, quiet_ms, poll_ms):
    """Return (settled, handlers, still_running, log_error, logged); logged: the last answer came from a plugin log."""
    start, done_at, done_n = time.monotonic(), None, 0
    while True:
        seen, error, logged = handlers(since)
        now = time.monotonic()
        elapsed = (now - start) * 1000
        running = [h["plugin"] for h in seen if h["status"] == "running"]
        if error is None:
            if seen and not running:
                if done_at is None or len(seen) != done_n:   # all done for now; wait for a late handler
                    done_at, done_n = now, len(seen)
                elif (now - done_at) * 1000 >= quiet_ms:
                    return True, seen, [], None, logged
            else:
                done_at = None
                if not seen and elapsed >= quiet_ms:
                    return True, [], [], None, logged
        if elapsed >= timeout_ms:
            return False, seen, running, error, logged
        time.sleep(poll_ms / 1000)


def idle_shell(info):
    shell = info.get("shell_pid")
    procs = [p.get("pid") for p in info.get("foreground_processes") or []]
    return bool(shell) and info.get("foreground_process_group_id") == shell and set(procs) <= {shell}


def shell_ready(pane, timeout_ms, poll_ms):
    start, streak = time.monotonic(), 0
    while True:
        try:
            streak = streak + 1 if idle_shell(herdr("pane", "process-info", "--pane", pane).get("process_info") or {}) else 0
        except RuntimeError:
            streak = 0
        if streak >= 2:
            return True
        if (time.monotonic() - start) * 1000 >= timeout_ms:
            return False
        time.sleep(poll_ms / 1000)


def idle_now(pane):
    """True when the pane's shell is idle at this look (the wait before the split already saw it twice)."""
    try:
        return idle_shell(herdr("pane", "process-info", "--pane", pane).get("process_info") or {})
    except RuntimeError:
        return False


def same_dir(a, b):
    return bool(a) and bool(b) and os.path.realpath(a) == os.path.realpath(b)


def root_tab_unfit(a, settled, seen, log_error, logged):
    """Why the root tab may not be reused, or None when it may. Cheap checks first, the idle wait last."""
    if not (a.root_tab and a.root_pane):
        return "not-offered"
    if log_error:
        return "log-error"
    if not logged:
        return "no-plugin-log"   # unknown is not "no plugin reacted"
    if not settled:
        return "not-settled"
    if seen or other_reaction(a.since):
        return "plugins-reacted"
    try:
        tab = herdr("tab", "get", a.root_tab).get("tab") or {}
        pane = herdr("pane", "get", a.root_pane).get("pane") or {}
    except RuntimeError:
        return "tab-changed"
    if tab.get("workspace_id") != a.workspace or tab.get("pane_count") != 1:
        return "tab-changed"
    if pane.get("tab_id") != a.root_tab or pane.get("workspace_id") != a.workspace or not same_dir(pane.get("cwd"), a.worktree):
        return "pane-changed"
    if pane.get("agent"):
        return "agent-running"
    if not shell_ready(a.root_pane, a.timeout_ms, a.poll_ms):
        return "shell-busy"
    return None


def worker_env(name):
    """The worker's environment: HERDR_PW_WORKER, and HERDR_SKILLS_DATA_HOME when set here, so the worker's hooks
    read the registry start.py wrote."""
    env = ["--env", f"HERDR_PW_WORKER={name}"]
    if os.environ.get("HERDR_SKILLS_DATA_HOME"):
        env += ["--env", f"HERDR_SKILLS_DATA_HOME={os.environ['HERDR_SKILLS_DATA_HOME']}"]
    return env


def reuse_root_tab(a):
    """Put the worker's pane in the root tab in place of the root pane. Return (pane, None, ready),
    (pane, "rename-failed", ready) when the tab kept its label, or (None, reason, False)."""
    split_ms = int(time.time() * 1000)
    try:
        made = herdr("pane", "split", a.root_pane, "--direction", "right", "--cwd", a.worktree,
                     *worker_env(a.name), "--no-focus")
    except RuntimeError:
        return None, "split-failed", False
    pane = (made.get("pane") or {}).get("pane_id")
    if not pane:
        return None, "split-failed", False
    ready = False

    def exists(p):
        try:
            herdr("pane", "get", p)
            return True
        except RuntimeError:
            return False

    def root_still_there():
        try:
            herdr("pane", "get", a.root_pane)
            return (herdr("tab", "get", a.root_tab).get("tab") or {}).get("pane_count", 0) >= 2
        except RuntimeError:
            return False

    def rename():
        for _ in range(2):
            try:
                herdr("tab", "rename", a.root_tab, a.name)
                return pane, None, ready
            except RuntimeError:
                pass
        return pane, "rename-failed", ready

    def undo(reason):
        """Close the new pane while the root pane still keeps the tab; else the new pane is the tab's last one
        (the root pane went away by itself) and it stays, as the worker's. A new pane that is gone itself leaves
        nothing to undo or keep."""
        if not exists(pane):
            return None, reason, False
        if not root_still_there():
            return rename()
        try:
            herdr("pane", "close", pane)
        except RuntimeError:
            pass
        return None, reason, False
    ready = shell_ready(pane, a.timeout_ms, a.poll_ms)
    if not ready:
        return undo("new-shell-not-ready")
    # The new shell took a while: look again, since closing is the one step that cannot be undone.
    try:
        tab = herdr("tab", "get", a.root_tab).get("tab") or {}
    except RuntimeError:
        tab = {}
    if tab.get("pane_count") != 2 or not idle_now(a.root_pane) or other_reaction(a.since, split_ms):
        return undo("root-changed")
    try:
        herdr("pane", "close", a.root_pane)
    except RuntimeError:
        return undo("close-failed")
    return rename()


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--workspace", required=True)
    p.add_argument("--worktree", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--since", type=int, required=True)
    p.add_argument("--root-tab", help="the first tab of the workspace herdr just made (place.py root_tab)")
    p.add_argument("--root-pane", help="that tab's pane (place.py root_pane)")
    p.add_argument("--timeout-ms", type=int, default=15000)
    p.add_argument("--quiet-ms", type=int, default=2000)
    p.add_argument("--poll-ms", type=int, default=200)
    a = p.parse_args()

    settled, seen, running, log_error, logged = settle(a.since, a.timeout_ms, a.quiet_ms, a.poll_ms)
    skipped = root_tab_unfit(a, settled, seen, log_error, logged)
    pane, seen = None, public(seen)
    if skipped is None:
        pane, skipped, ready = reuse_root_tab(a)
    reused = bool(pane)
    if reused:
        tab_id = a.root_tab
    else:
        try:
            tab = herdr("tab", "create", "--workspace", a.workspace, "--cwd", a.worktree, "--label", a.name,
                        *worker_env(a.name), "--no-focus")
        except RuntimeError as e:
            print(e, file=sys.stderr)
            sys.exit(1)
        tab_id, pane = (tab.get("tab") or {}).get("tab_id"), (tab.get("root_pane") or {}).get("pane_id")
        ready = bool(pane) and shell_ready(pane, a.timeout_ms, a.poll_ms)
    print(json.dumps({"tab": tab_id, "pane": pane, "settled": settled, "handlers": seen, "still_running": running,
                      "log_error": log_error, "shell_ready": ready, "reused_root_tab": reused,
                      "reuse_skipped": skipped}))


if __name__ == "__main__":
    main()
