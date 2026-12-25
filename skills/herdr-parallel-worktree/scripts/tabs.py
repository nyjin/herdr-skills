#!/usr/bin/env python3
"""Registry of every tab the skill starts: DATA_DIR/agents.json, one entry per worker name.
DATA_DIR is ${HERDR_SKILLS_DATA_HOME:-~/.local/share/herdr-skills}/herdr-parallel-worktree, read at each call.

An entry: name, agent, model, effort, mode ("worktree" | "dir" | "tab-of"), pane, tab, workspace, placement, root
(the checkout a worktree worker started from), home (its worktree or directory), started_at and
marker_until (ms, null during a start dialog), starting (true until the opening screen is checked),
session and hooks_live (None until the SessionStart hook takes the start marker),
orchestrator_pane and orchestrator_session (the caller of start.py), and the
wait state: reported, quiet, background, gone_told, approval_told, hooks_told.

The start command records the deadline before launching the agent. SessionStart takes the marker;
wait.py may extend a pending window after a start dialog. A reopen arms a new session in the same
entry. Each wait checks the agent before reporting a missing marker. Only a running agent can
receive that notice, and only once for the recorded start.

Writes hold an exclusive flock on agents.json.lock and replace the file atomically.
"""
import contextlib
import fcntl
import json
import os


MARKER_WINDOW_MS = 20000


def data_dir(env=None):
    env = os.environ if env is None else env
    base = env.get("HERDR_SKILLS_DATA_HOME") or os.path.expanduser("~/.local/share/herdr-skills")
    return os.path.join(base, "herdr-parallel-worktree")


def registry_path(env=None):
    return os.path.join(data_dir(env), "agents.json")


def read_all():
    try:
        with open(registry_path(), encoding="utf-8") as f:
            data = json.load(f)
    except (FileNotFoundError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


@contextlib.contextmanager
def _locked():
    """Hold the registry's lock; yield its entries, and write them back when the block ends without error."""
    os.makedirs(data_dir(), exist_ok=True)
    with open(registry_path() + ".lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        entries = read_all()
        yield entries
        import tempfile   # only here: route.py and report.py read the registry on every call
        fd, tmp = tempfile.mkstemp(dir=data_dir(), prefix=".agents-", suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(entries, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, registry_path())


def record(entry):
    """Add the entry; it replaces the one recorded under the same name."""
    with _locked() as entries:
        entries[entry["name"]] = entry


def get(name):
    return read_all().get(name)


def update(name, **fields):
    """Change fields of a recorded entry; return it, or None when the name is not recorded."""
    with _locked() as entries:
        if name not in entries:
            return None
        entries[name].update(fields)
        return entries[name]


def take_marker(name, session, now_ms):
    """Accept SessionStart while the launcher checks the screen, then through the final deadline.

    A null deadline leaves the marker open until wait.py sees the dialog clear. The hook can run
    between the user's answer and that poll. Once closed, the window must reject even a marker
    timestamped in the same millisecond as the close.
    """
    with _locked() as entries:
        e = entries.get(name)
        if not e or e.get("session") is not None or e.get("hooks_live") is False:
            return False
        # The user may answer while there is no wait process. Accept the resulting hook even
        # before a caller has polled the agent and set the post-dialog deadline.
        if not e.get("starting") and now_ms > (e.get("marker_until") or float("inf")):
            return False
        e.update(session=session, hooks_live=True)
        return True


def claim_missing_marker(name, started_at):
    """Only one wait may announce a failed session, even if another wait or replacement races it.

    The name alone can refer to a fresh worker by the time the status poll returns. Compare the
    start time under the same lock as take_marker so a successful marker always wins.
    Store only the acknowledgement here. The notice belongs to the waiting caller.
    Two orchestrators can wait on the same name, for example after a pane transfer.
    Both can have read the entry before either poll returned from herdr.
    """
    with _locked() as entries:
        entry = entries.get(name)
        if not entry or entry.get("started_at") != started_at:
            return False
        if entry.get("starting") or entry.get("hooks_live") or entry.get("hooks_told"):
            return False
        # Unlike a quiet stop, a missed marker cannot recur after another working turn.
        # Keep the flag through task sends. Only arming a fresh session should reset it.
        entry.update(hooks_live=False, hooks_told=True)
        return True


def close_marker(name, now_ms):
    """Close the marker window unless a hook already took the marker.

    The synchronous start can time out just as the hook writes the registry. Test and set hooks_live
    together so the start command never undoes an accepted marker. Keep the closing timestamp for
    callers inspecting the session deadline. The waiting orchestrator still needs its own notification.
    """
    with _locked() as entries:
        e = entries.get(name)
        if not e or e.get("hooks_live") is not None:
            return False
        e.update(hooks_live=False, marker_until=now_ms)
        return True


def drop(name):
    with _locked() as entries:
        entries.pop(name, None)
