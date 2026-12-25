#!/usr/bin/env python3
"""Registry of every tab the skill starts: DATA_DIR/agents.json, one entry per worker name.
DATA_DIR is ${HERDR_SKILLS_DATA_HOME:-~/.local/share/herdr-skills}/herdr-parallel-worktree, read at each call.

An entry: name, agent, model, effort, mode ("worktree" | "dir" | "tab-of"), pane, tab, workspace, placement, root
(the checkout a worktree worker started from), home (its worktree or directory), started_at (ms),
session and hooks_live (None until the SessionStart hook takes the start marker),
orchestrator_pane and orchestrator_session (the caller of start.py), and the
wait state: start_dialog (an opening dialog still pending), reported, quiet, background, gone_told, approval_told.

The first SessionStart for a recorded worker sets session and hooks_live, even after start.py
has returned or wait.py has reported a quiet spell. Reopening resets both for the new session.

Writes hold an exclusive flock on agents.json.lock and replace the file atomically.
"""
import contextlib
import fcntl
import json
import os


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


def take_marker(name, session):
    """Accept the first SessionStart regardless of how long the worker took to launch."""
    with _locked() as entries:
        entry = entries.get(name)
        if not entry or entry.get("session") is not None or entry.get("hooks_live"):
            return False
        entry.update(session=session, hooks_live=True)
        return True


def drop(name):
    with _locked() as entries:
        entries.pop(name, None)
