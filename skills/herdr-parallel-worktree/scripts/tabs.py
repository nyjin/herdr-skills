#!/usr/bin/env python3
"""Registry of every tab the skill starts: DATA_DIR/agents.json, one entry per worker name.

runs.json keeps its meaning (worktree workers, for cleanup and resume); this registry holds what send.py and the
turn-end reports need for every tab, worktree or not: {name, agent, model, effort, mode ("worktree" | "dir" |
"tab-of"), pane, tab, workspace, placement, root (the checkout a worktree worker started from), home (the worktree
or directory), result_path, started_at (ms), marker_until (ms), session, hooks_live}. `session` and `hooks_live`
stay None until the worker's SessionStart hook takes the start marker (take_marker) while start.py waits for it.

Writes hold an exclusive flock on agents.json.lock and replace the file atomically, so concurrent starts and
hooks never lose each other's entries. DATA_DIR is ${HERDR_SKILLS_DATA_HOME:-~/.local/share/herdr-skills}/
herdr-parallel-worktree, read from the environment at each call.
"""
import contextlib
import fcntl
import json
import os
import tempfile


def data_dir(env=None):
    env = os.environ if env is None else env
    base = env.get("HERDR_SKILLS_DATA_HOME") or os.path.expanduser("~/.local/share/herdr-skills")
    return os.path.join(base, "herdr-parallel-worktree")


def registry_path(env=None):
    return os.path.join(data_dir(env), "agents.json")


def _read():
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
        entries = _read()
        yield entries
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
    return _read().get(name)


def update(name, **fields):
    """Change fields of a recorded entry; return it, or None when the name is not recorded."""
    with _locked() as entries:
        if name not in entries:
            return None
        entries[name].update(fields)
        return entries[name]


def take_marker(name, session, now_ms):
    """The start marker: the first session that reports for this worker while start.py waits (now_ms <=
    marker_until) is the worker's own. Returns whether this call took it."""
    with _locked() as entries:
        e = entries.get(name)
        if not e or e.get("session") is not None or now_ms > (e.get("marker_until") or 0):
            return False
        e.update(session=session, hooks_live=True)
        return True


def close_marker(name, now_ms):
    """start.py stopped waiting for the start marker: when none arrived (hooks_live still None), the reports are not
    live and the marker window closes. Returns whether this call closed it; a marker taken meanwhile stands."""
    with _locked() as entries:
        e = entries.get(name)
        if not e or e.get("hooks_live") is not None:
            return False
        e.update(hooks_live=False, marker_until=now_ms)
        return True


def drop(name):
    with _locked() as entries:
        entries.pop(name, None)
