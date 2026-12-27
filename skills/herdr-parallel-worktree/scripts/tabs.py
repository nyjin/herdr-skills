#!/usr/bin/env python3
"""Registry of every tab the skill starts: DATA_DIR/agents.json, one entry per worker name.
DATA_DIR is ${HERDR_SKILLS_DATA_HOME:-~/.local/share/herdr-skills}/herdr-parallel-worktree, read at each call.

An entry: name, agent, model, effort, mode ("worktree" | "dir" | "tab-of"), pane, tab, placement, root
(the checkout a worktree worker started from), home (its worktree or directory), started_at (ms),
orchestrator_pane and orchestrator_session (the caller of start.py), and the
wait cursor for this pane (last handled mark, herdr sequence and declaration, and whether gone was returned).

Writes hold an exclusive flock on agents.json.lock and replace the file atomically.
"""
import contextlib
import fcntl
import json
import os
import tempfile

import herdr_cli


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
def _locked(*, write=True):
    """Hold the registry's lock; yield its entries, and write them back when the block ends without error."""
    os.makedirs(data_dir(), exist_ok=True)
    with open(registry_path() + ".lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        entries = read_all()
        yield entries
        if write:
            save(entries)


def save(entries):
    """Replace the registry while the caller still holds its lock."""
    fd, tmp = tempfile.mkstemp(dir=data_dir(), prefix=".agents-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(entries, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, registry_path())
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)


@contextlib.contextmanager
def report_turn(name, *, step=False):
    """Reserve a step's replies before sending. A regular poll skips a reserved worker.

    The lock carries no data. A crash releases it, including for agents started outside the registry.
    """
    os.makedirs(data_dir(), exist_ok=True)
    path = os.path.join(data_dir(), f".prompt-{os.path.basename(name)}.lock")
    with open(path, "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX if step else fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True


def record(entry):
    """Add the entry; it replaces the one recorded under the same name."""
    with _locked() as entries:
        entries[entry["name"]] = entry


def get(name):
    return read_all().get(name)


def update(name, *, expected=None, **fields):
    """Change fields of a recorded entry; return it, or None when the name is not recorded."""
    with _locked() as entries:
        if name not in entries or (expected is not None and entries[name] != expected):
            return None
        entries[name].update(fields)
        return entries[name]


def orchestrator(old):
    """The starting caller's pane and session, keeping the previous identity if replacing from outside herdr."""
    pane = os.environ.get("HERDR_PANE_ID")
    if not pane:
        return {key: (old or {}).get(key) for key in ("orchestrator_pane", "orchestrator_session")}
    info, _ = herdr_cli.call("pane", "get", pane, timeout=2)
    session = ((info or {}).get("pane") or {}).get("session_id")
    return {"orchestrator_pane": pane, "orchestrator_session": session}


def drop(name):
    with _locked() as entries:
        entries.pop(name, None)


def workers_of(pane):
    """A new session in this pane inherits its workers."""
    if not pane:
        return []
    return [name for name, entry in read_all().items() if isinstance(entry, dict)
            and entry.get("orchestrator_pane") == pane]
