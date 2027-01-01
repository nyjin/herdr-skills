"""Give a worker its own shell in workspace W, after herdr's plugins have laid out that workspace.

Usage:
  worker-pane.py --workspace W --worktree WT --name N --since MS [--home H] [--root-tab T --root-pane P]
                 [--timeout-ms 15000] [--quiet-ms 2000] [--poll-ms 200]

A plugin may fill a new workspace with tabs and start programs in them, the root pane included, so:
1. Wait until every plugin handler of worktree.created/opened since --since has finished and none started for
   --quiet-ms.
2. Reuse the root tab (--root-tab/--root-pane, from place.py) only when the plugin log shows no handler at all and
   the tab holds that one idle shell in WT: split it, check again, close the root pane, rename the tab N.
3. Otherwise create a tab labelled N in W, cwd WT, with HERDR_PW_WORKER=N, HERDR_PW_DIR=WT, HERDR_PW_HOME=H when --home is given
   (empty: no worktree of its own) and HERDR_SKILLS_DATA_HOME when set.
4. Wait until the worker's shell is idle at its prompt.

Prints JSON: {"tab", "pane", "settled", "handlers": [{"plugin", "event", "status"}], "still_running", "log_error",
"shell_ready", "reused_root_tab", "reuse_skipped"}. "reuse_skipped" is null, or why the root tab was not reused:
not-offered, no-plugin-log, log-error, not-settled, plugins-reacted, tab-changed, pane-changed, agent-running,
shell-busy, split-failed, new-shell-not-ready, root-changed, close-failed, or rename-failed when it was reused but
kept its label. A late plugin or shell is reported, not fatal. Exits 1, herdr's error on stderr, only when the tab
cannot be created.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from dataclasses import dataclass

from hpw.adapters import herdr_cli


class PaneError(Exception):
    """The worker tab could not be created."""


@dataclass(frozen=True)
class Spec:
    workspace: str
    worktree: str
    name: str
    since: int
    agent: str | None = None
    home: str | None = None
    root_tab: str | None = None
    root_pane: str | None = None
    timeout_ms: int = 15000
    quiet_ms: int = 2000
    poll_ms: int = 200


def parser(description=None):
    p = argparse.ArgumentParser(prog="worker-pane.py", description=description,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--workspace", required=True)
    p.add_argument("--worktree", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--home", help="HERDR_PW_HOME, the worktree the worker writes in (empty: none of its own)")
    p.add_argument("--since", type=int, required=True)
    p.add_argument("--root-tab", help="the first tab of the workspace herdr just made (place.py root_tab)")
    p.add_argument("--root-pane", help="that tab's pane (place.py root_pane)")
    p.add_argument("--timeout-ms", type=int, default=Spec.timeout_ms)
    p.add_argument("--quiet-ms", type=int, default=Spec.quiet_ms)
    p.add_argument("--poll-ms", type=int, default=Spec.poll_ms)
    return p


def quiet_ms(value):
    """Keep the command's diagnostic for a malformed start override so start still rolls back."""
    if not value:
        return Spec.quiet_ms
    try:
        return int(value)
    except ValueError as e:
        usage = parser().format_usage()
        raise PaneError(f"{usage}worker-pane.py: error: argument --quiet-ms: invalid int value: {value!r}") from e


EVENTS = ("worktree.created", "worktree.opened")


UNSUPPORTED = ("unrecognized subcommand", "unsupported", "not_supported", "unknown_command")


def handlers(since, events=EVENTS):
    """(handlers, error, logged) for handlers of `events` (None: any) since `since`. A herdr without plugin logs
    gives ([], None, False): nothing to wait for, and no evidence that no plugin reacted."""
    try:
        logs = herdr_cli.result("plugin", "log", "list", "--limit", "100", timeout=30).get("logs") or []
    except RuntimeError as e:
        return ([], None, False) if any(k in str(e) for k in UNSUPPORTED) else ([], str(e), False)
    return [{"plugin": e.get("plugin_id"), "event": e.get("event"), "status": e.get("status"),
             "started": e.get("started_unix_ms") or 0}
            for e in logs if (events is None or e.get("event") in events)
            and (e.get("started_unix_ms") or 0) >= since], None, True


def other_reaction(since, split_ms=None):
    """True unless the plugin log shows no handler of any event since `since`, besides pane and tab events of the
    worker's own split (at `split_ms`)."""
    seen, error, logged = handlers(since, None)
    if error or not logged:
        return True
    own = ("pane.", "tab.")
    return any(not (split_ms and h["started"] >= split_ms and (h["event"] or "").startswith(own)) for h in seen)


def public(seen):
    return [{k: h[k] for k in ("plugin", "event", "status")} for h in seen]


def settle(since, timeout_ms, quiet_ms, poll_ms):
    """(settled, handlers, still_running, log_error, logged); logged: the last answer came from a plugin log."""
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
    # prompt hooks (mise, direnv) run in the shell's group, and herdr refuses `agent start` while one runs
    shell = info.get("shell_pid")
    procs = [p.get("pid") for p in info.get("foreground_processes") or []]
    return bool(shell) and info.get("foreground_process_group_id") == shell and set(procs) <= {shell}


def shell_ready(pane, timeout_ms, poll_ms):
    start, streak = time.monotonic(), 0
    while True:
        try:
            info = herdr_cli.result("pane", "process-info", "--pane", pane, timeout=30)
            streak = streak + 1 if idle_shell(info.get("process_info") or {}) else 0
        except RuntimeError:
            streak = 0
        if streak >= 2:
            return True
        if (time.monotonic() - start) * 1000 >= timeout_ms:
            return False
        time.sleep(poll_ms / 1000)


def idle_now(pane):
    try:
        return idle_shell(herdr_cli.result("pane", "process-info", "--pane", pane, timeout=30).get("process_info") or {})
    except RuntimeError:
        return False


def same_dir(a, b):
    return bool(a) and bool(b) and os.path.realpath(a) == os.path.realpath(b)


def place_unfit(tab, pane, workspace, root_tab, worktree):
    """Reject a changed tab or pane before checking for a running agent."""
    if tab.get("workspace_id") != workspace or tab.get("pane_count") != 1:
        return "tab-changed"
    if pane.get("tab_id") != root_tab or pane.get("workspace_id") != workspace or not same_dir(pane.get("cwd"), worktree):
        return "pane-changed"
    if pane.get("agent"):
        return "agent-running"
    return None


def root_tab_unfit(a, settled, seen, log_error, logged):
    """Why the root tab may not be reused, or None when it may."""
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
        tab = herdr_cli.result("tab", "get", a.root_tab, timeout=30).get("tab") or {}
        pane = herdr_cli.result("pane", "get", a.root_pane, timeout=30).get("pane") or {}
    except RuntimeError:
        return "tab-changed"
    reason = place_unfit(tab, pane, a.workspace, a.root_tab, a.worktree)
    if reason:
        return reason
    if not shell_ready(a.root_pane, a.timeout_ms, a.poll_ms):
        return "shell-busy"
    return None


def worker_env(spec):
    env = ["--env", f"HERDR_PW_WORKER={spec.name}", "--env", f"HERDR_PW_DIR={spec.worktree}"]
    if spec.agent:
        env += ["--env", f"HERDR_PW_AGENT={spec.agent}"]
    if spec.home is not None:
        env += ["--env", f"HERDR_PW_HOME={spec.home}"]
    if os.environ.get("HERDR_SKILLS_DATA_HOME"):
        env += ["--env", f"HERDR_SKILLS_DATA_HOME={os.environ['HERDR_SKILLS_DATA_HOME']}"]
    return env


def pane_exists(pane):
    """A failed lookup counts as a lost pane."""
    try:
        herdr_cli.result("pane", "get", pane, timeout=30)
        return True
    except RuntimeError:
        return False


def root_remains(a):
    """The root must still exist alongside another pane in the tab."""
    try:
        herdr_cli.result("pane", "get", a.root_pane, timeout=30)
        return (herdr_cli.result("tab", "get", a.root_tab, timeout=30).get("tab") or {}).get("pane_count", 0) >= 2
    except RuntimeError:
        return False


def rename_tab(a, pane, ready):
    """Retry the rename once and keep the worker pane even if both attempts fail."""
    for _ in range(2):
        try:
            herdr_cli.result("tab", "rename", a.root_tab, a.name, timeout=30)
            return pane, None, ready
        except RuntimeError:
            pass
    return pane, "rename-failed", ready


def undo_choice(new_exists, root_remains):
    """Keep the new pane if closing it would leave the tab empty."""
    if not new_exists:
        return "lost"
    return "close" if root_remains else "keep"


def undo_split(a, pane, reason, ready):
    """Close only a surviving new pane with a root to fall back to."""
    new_exists = pane_exists(pane)
    choice = undo_choice(new_exists, new_exists and root_remains(a))
    if choice == "keep":
        return rename_tab(a, pane, ready)
    if choice == "close":
        try:
            herdr_cli.result("pane", "close", pane, timeout=30)
        except RuntimeError:
            pass
    return None, reason, False


def reuse_root_tab(a):
    """The worker's pane in place of the root pane, never typing into it: (pane, None or "rename-failed", ready),
    or (None, reason, False)."""
    split_ms = int(time.time() * 1000)
    try:
        made = herdr_cli.result("pane", "split", a.root_pane, "--direction", "right", "--cwd", a.worktree,
                                *worker_env(a), "--no-focus", timeout=30)
    except RuntimeError:
        return None, "split-failed", False
    pane = (made.get("pane") or {}).get("pane_id")
    if not pane:
        return None, "split-failed", False
    ready = shell_ready(pane, a.timeout_ms, a.poll_ms)
    if not ready:
        return undo_split(a, pane, "new-shell-not-ready", ready)
    # look again: closing the root pane is the one step that cannot be undone
    try:
        tab = herdr_cli.result("tab", "get", a.root_tab, timeout=30).get("tab") or {}
    except RuntimeError:
        tab = {}
    if tab.get("pane_count") != 2 or not idle_now(a.root_pane) or other_reaction(a.since, split_ms):
        return undo_split(a, pane, "root-changed", ready)
    try:
        herdr_cli.result("pane", "close", a.root_pane, timeout=30)
    except RuntimeError:
        return undo_split(a, pane, "close-failed", ready)
    return rename_tab(a, pane, ready)


def open_tab(spec: Spec) -> dict:
    settled, seen, running, log_error, logged = settle(spec.since, spec.timeout_ms, spec.quiet_ms, spec.poll_ms)
    skipped = root_tab_unfit(spec, settled, seen, log_error, logged)
    pane, seen = None, public(seen)
    if skipped is None:
        pane, skipped, ready = reuse_root_tab(spec)
    reused = bool(pane)
    if reused:
        tab_id = spec.root_tab
    else:
        try:
            tab = herdr_cli.result("tab", "create", "--workspace", spec.workspace, "--cwd", spec.worktree,
                                   "--label", spec.name, *worker_env(spec), "--no-focus", timeout=30)
        except RuntimeError as e:
            raise PaneError(str(e)) from e
        tab_id, pane = (tab.get("tab") or {}).get("tab_id"), (tab.get("root_pane") or {}).get("pane_id")
        ready = bool(pane) and shell_ready(pane, spec.timeout_ms, spec.poll_ms)
    return {"tab": tab_id, "pane": pane, "settled": settled, "handlers": seen, "still_running": running,
            "log_error": log_error, "shell_ready": ready, "reused_root_tab": reused,
            "reuse_skipped": skipped}


def main():
    args = parser(__doc__).parse_args()
    try:
        result = open_tab(Spec(**vars(args)))
    except PaneError as e:
        print(e, file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0
