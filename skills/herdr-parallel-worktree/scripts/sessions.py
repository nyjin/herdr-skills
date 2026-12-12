#!/usr/bin/env python3
"""A worker's state and session, found when needed: herdr first, the agent's own session store only when idle.

Usage:
  sessions.py --name N      the worker named N (herdr agent get N; else its record in agents.json or runs.json)
  sessions.py --dir PATH    every agent herdr lists working in PATH; with none, every store's session for PATH

Prints a JSON list, one entry per agent judged. A busy agent (herdr says working or blocked) is
{name, agent, status, dir}, and no store is read. Otherwise (idle, done, or no herdr agent: its tab is closed or it
was cleaned up) the entry is {name, agent, status (herdr's, or null), dir, session: null | {id, source,
updated_at}, resume: the command that resumes it | null}. The session is herdr's agent_session when herdr reports
one (source "herdr"), else the newest one for the directory in the agent's store (source "store"):

  claude  $CLAUDE_CONFIG_DIR (else ~/.claude)/projects/<dir, every character outside [A-Za-z0-9] as "-">/<id>.jsonl
  codex   $CODEX_HOME (else ~/.codex)/sessions/**/rollout-*.jsonl whose first line's session_meta cwd is the dir
  agy     ~/.gemini/antigravity-cli/conversations/<id>.db whose trajectory_metadata_blob holds the dir

The directory is herdr's cwd, else the record's (agents.json home, else the latest runs.json worktree); the agent
is herdr's, else the record's, else every store is read. A name neither herdr nor a record knows gives [].
Names are not unique across repositories: when the entry's dir is not the worktree you mean, use --dir. Known limit: when another session ran later in the same
directory (a tab sharing the worktree, or one the user opened), the store's newest session is that one.
It never writes a file. Exit 0 when it ran, found or not; 1 on bad arguments.
"""
import argparse
import datetime
import functools
import glob
import json
import os
import re
import sqlite3
import subprocess
import urllib.parse

RESUME = {"claude": "claude --resume {}", "codex": "codex resume {}", "agy": "agy --conversation {}"}


def herdr(*args):
    try:
        p = subprocess.run(["herdr", *args], capture_output=True, text=True, timeout=30)
        return json.loads(p.stdout or p.stderr).get("result") or {}
    except (OSError, subprocess.TimeoutExpired, ValueError, AttributeError):
        return {}


real = functools.lru_cache(maxsize=None)(os.path.realpath)


def same(path, d):
    """Whether path names the directory d (as given, or once both are resolved)."""
    return bool(path) and bool(d) and (path == d or real(path) == real(d))


def iso(seconds):
    return datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc).isoformat(timespec="seconds")


def read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def record(name):
    """(dir, agent) from this skill's records: agents.json's entry, else the latest runs.json entry of that name."""
    base = os.environ.get("HERDR_SKILLS_DATA_HOME") or os.path.expanduser("~/.local/share/herdr-skills")
    data = os.path.join(base, "herdr-parallel-worktree")
    tabs = read_json(os.path.join(data, "agents.json"), {})
    tab = tabs.get(name) if isinstance(tabs, dict) else None
    tab = tab if isinstance(tab, dict) else {}
    runs = read_json(os.path.join(data, "runs.json"), [])
    runs = [r for r in runs if isinstance(r, dict) and r.get("name") == name] if isinstance(runs, list) else []
    run = runs[-1] if runs else {}
    return tab.get("home") or run.get("worktree"), tab.get("agent") or run.get("agent")


def claude_store(d):
    base = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")
    folders = {re.sub(r"[^A-Za-z0-9]", "-", p) for p in (d, real(d))}
    paths = [f for x in folders for f in glob.glob(os.path.join(base, "projects", x, "*.jsonl")) if os.path.isfile(f)]
    path = max(paths, key=os.path.getmtime, default=None)
    return path and {"id": os.path.basename(path)[:-len(".jsonl")], "updated_at": iso(os.path.getmtime(path))}


def codex_store(d):
    base = os.environ.get("CODEX_HOME") or os.path.join(os.path.expanduser("~"), ".codex")
    files = glob.glob(os.path.join(base, "sessions", "**", "rollout-*.jsonl"), recursive=True)
    for path in sorted(files, key=os.path.getmtime, reverse=True):
        try:
            with open(path, encoding="utf-8") as f:
                meta = json.loads(f.readline())
            payload = meta.get("payload") or {}
        except (OSError, ValueError, AttributeError):
            continue
        if meta.get("type") == "session_meta" and payload.get("id") and same(payload.get("cwd"), d):
            return {"id": payload["id"], "updated_at": iso(os.path.getmtime(path))}
    return None


def agy_store(d):
    """The newest conversation whose metadata holds the directory: agy records its workspace there from the first
    turn (history.jsonl lists typed inputs only, so it misses the instruction start.py passes with -i)."""
    folder = os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-cli", "conversations")
    wants = [re.compile(re.escape(x.encode()) + rb"(?![A-Za-z0-9._~/-])") for x in {d, real(d)}]
    for path in sorted(glob.glob(os.path.join(folder, "*.db")), key=os.path.getmtime, reverse=True):
        try:
            db = sqlite3.connect(f"file:{urllib.parse.quote(path)}?mode=ro", uri=True)
            try:
                rows = db.execute("SELECT data FROM trajectory_metadata_blob").fetchall()
            finally:
                db.close()
        except sqlite3.Error:
            continue
        if any(isinstance(r[0], bytes) and w.search(r[0]) for r in rows for w in wants):
            return {"id": os.path.basename(path)[:-len(".db")], "updated_at": iso(os.path.getmtime(path))}
    return None


STORES = {"claude": claude_store, "codex": codex_store, "agy": agy_store}


def judge(name, agent, status, d, herdr_session=None):
    """The entries for one agent (several when the agent is unknown and more than one store has a session)."""
    if status in ("working", "blocked"):
        return [{"name": name, "agent": agent, "status": status, "dir": d}]
    entries = []
    if herdr_session and herdr_session.get("value"):
        entries.append((agent, {"id": herdr_session["value"], "source": "herdr", "updated_at": None}))
    elif d:
        for kind in [agent] if agent in STORES else ([] if agent else list(STORES)):
            found = STORES[kind](d)
            if found:
                entries.append((kind, dict(found, source="store")))
    if not entries and (agent or name):   # --name always gets its entry; --dir only for an agent it knows
        entries.append((agent, None))
    return [{"name": name, "agent": kind, "status": status, "dir": d, "session": s,
             "resume": RESUME[kind].format(s["id"]) if s and kind in RESUME else None} for kind, s in entries]


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--name")
    g.add_argument("--dir")
    try:
        a = p.parse_args()
    except SystemExit as e:   # argparse exits 2 on bad arguments; this script's contract is 1
        raise SystemExit(1 if e.code else 0)
    if a.dir is not None:
        a.dir = os.path.abspath(a.dir)
    if a.name is not None:
        found = herdr("agent", "get", a.name).get("agent")
        agents = [found] if isinstance(found, dict) else []
    else:
        agents = [x for x in herdr("agent", "list").get("agents") or []
                  if isinstance(x, dict) and same(x.get("cwd"), a.dir)]
    rec_dir, rec_agent = record(a.name) if a.name is not None else (a.dir, None)
    out = []
    for x in agents:
        sess = x.get("agent_session") if isinstance(x.get("agent_session"), dict) else None
        kind = x.get("agent") or (sess or {}).get("agent")
        kind = kind if kind in STORES or not rec_agent else rec_agent   # a label herdr gives no store we know
        out += judge(x.get("name") or a.name, kind, x.get("agent_status"), x.get("cwd") or rec_dir, sess)
    if not agents and (a.name is None or rec_dir or rec_agent):   # [] for a name nothing knows
        out = judge(a.name, rec_agent, None, rec_dir)
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
