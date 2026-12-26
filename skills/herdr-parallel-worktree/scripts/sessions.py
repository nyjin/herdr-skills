#!/usr/bin/env python3
"""A worker's state and session, found when needed: herdr first, the agent's own session store only when idle.

Usage:
  sessions.py --name N      the worker named N (herdr agent get N; else agents.json's entry; else its newest brief)
  sessions.py --dir PATH    every agent herdr lists working in PATH; with none, every store's session for PATH

Prints a JSON list, one entry per agent judged. A working or blocked agent is {name, agent, status, dir}.
Otherwise the entry adds session (null | {id, source: "herdr" | "store", updated_at}) and resume (the command that
resumes it, or null). The session is herdr's when it reports one, else the newest for the directory in the store:
  claude  $CLAUDE_CONFIG_DIR (else ~/.claude)/projects/<dir, every character outside [A-Za-z0-9] as "-">/<id>.jsonl,
          unless the log's first cwd is another directory (w-1 and w_1 share a folder)
  codex   $CODEX_HOME (else ~/.codex)/sessions/**/rollout-*.jsonl whose session_meta cwd is the dir
  agy     ~/.gemini/antigravity-cli/conversations/<id>.db whose trajectory_metadata_blob holds the dir

An unknown agent reads every store. A name nothing knows gives []. Names are not unique across repositories: when
the entry's dir is not the worktree you mean, use --dir. A later session in the same directory is the store's
newest. It writes nothing. Exits 0 when it ran, found or not; 1 on bad arguments.
"""
import argparse
import datetime
import functools
import glob
import json
import os
import re
import sqlite3
import sys
import urllib.parse

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "hooks"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import herdr_cli  # noqa: E402
import owners  # noqa: E402
import tabs  # noqa: E402

RESUME = {"claude": "claude --resume {}", "codex": "codex resume {}", "agy": "agy --conversation {}"}


def herdr(*args):
    return herdr_cli.call(*args, timeout=30)[0] or {}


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
    """(dir, agent) from this skill's records: agents.json's entry, else the worktree of the newest brief naming the
    worker (agent unknown)."""
    entries = read_json(tabs.registry_path(), {})   # read_json, not tabs.get: an unreadable file is no record
    tab = entries.get(name) if isinstance(entries, dict) else None
    tab = tab if isinstance(tab, dict) else {}
    brief = next((b for b in reversed(owners.worktree_briefs()) if b["name"] == name), {})
    return tab.get("home") or brief.get("worktree"), tab.get("agent")


def newest_first(paths):
    return sorted(paths, key=lambda p: (os.path.getmtime(p), p), reverse=True)


def claude_cwd(path):
    """The first cwd a claude session log records, or None."""
    return next((rec["cwd"] for rec in records(path) if isinstance(rec.get("cwd"), str)), None)


def claude_sessions(d):
    """Every claude session of directory d, newest first: {id, updated_at, path}. The project folder name maps
    several directories to one (w-1, w_1, w.1), so a log whose cwd names another is left out."""
    base = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")
    folders = {re.sub(r"[^A-Za-z0-9]", "-", p) for p in (d, real(d))}
    paths = {f for x in folders for f in glob.glob(os.path.join(base, "projects", x, "*.jsonl")) if os.path.isfile(f)}
    for path in newest_first(paths):
        cwd = claude_cwd(path)
        if cwd is None or same(cwd, d):
            yield {"id": os.path.basename(path)[:-len(".jsonl")], "updated_at": iso(os.path.getmtime(path)),
                   "path": path}


def codex_home():
    return os.environ.get("CODEX_HOME") or os.path.join(os.path.expanduser("~"), ".codex")


def codex_sessions(d):
    """Every codex session whose session_meta cwd is directory d, newest first: {id, updated_at, path}."""
    files = glob.glob(os.path.join(codex_home(), "sessions", "**", "rollout-*.jsonl"), recursive=True)
    for path in newest_first(files):
        try:
            with open(path, encoding="utf-8") as f:
                meta = json.loads(f.readline())
            payload = meta.get("payload") or {}
        except (OSError, ValueError, AttributeError):
            continue
        if meta.get("type") == "session_meta" and payload.get("id") and same(payload.get("cwd"), d):
            yield {"id": payload["id"], "updated_at": iso(os.path.getmtime(path)), "path": path}


def agy_home():
    return os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-cli")


def agy_sessions(d):
    """Every agy conversation whose metadata holds directory d, newest first: {id, updated_at, path}
    (history.jsonl misses the -i instruction)."""
    wants = [re.compile(re.escape(x.encode()) + rb"(?![A-Za-z0-9._~/-])") for x in {d, real(d)}]
    paths = glob.glob(os.path.join(agy_home(), "conversations", "*.db"))
    for path in newest_first(paths):
        try:
            db = sqlite3.connect(f"file:{urllib.parse.quote(path)}?mode=ro", uri=True)
            try:
                rows = db.execute("SELECT data FROM trajectory_metadata_blob").fetchall()
            finally:
                db.close()
        except sqlite3.Error:
            continue
        if any(isinstance(r[0], bytes) and w.search(r[0]) for r in rows for w in wants):
            yield {"id": os.path.basename(path)[:-len(".db")], "updated_at": iso(os.path.getmtime(path)), "path": path}


SESSIONS = {"claude": claude_sessions, "codex": codex_sessions, "agy": agy_sessions}


def newest(kind):
    return lambda d: next(SESSIONS[kind](d), None)


STORES = {kind: newest(kind) for kind in SESSIONS}


class IncompleteTurn(Exception):
    """The record covering Stop's byte position is still being written."""


def records(path, end=None):
    """Read through the record containing the last byte seen at Stop, never the following row."""
    try:
        with open(path, "rb") as f:
            for line in f:
                last = end is not None and f.tell() >= end
                try:
                    rec = json.loads(line)
                except ValueError:
                    if last:
                        raise IncompleteTurn from None
                    continue
                if isinstance(rec, dict):
                    yield rec
                if last:
                    return
    except OSError:
        if end is not None:
            raise IncompleteTurn from None
        return
    if end is not None:
        raise IncompleteTurn


def claude_settings(path):
    model = effort = None
    for rec in records(path):
        model, effort = rec.get("requestedModel") or model, rec.get("effort") or effort
    return model, effort


def codex_settings(path):
    model = effort = None
    for rec in records(path):
        payload = rec.get("payload") if rec.get("type") == "turn_context" else None
        if isinstance(payload, dict):
            model, effort = payload.get("model") or model, payload.get("effort") or effort
    return model, effort


SETTINGS = {"claude": claude_settings, "codex": codex_settings}


def settings(d, agent=None):
    """(agent, model, effort) of the newest session the stores keep for directory d (only `agent`'s store when
    given); the model and effort its last turn ran with, None where the store does not say (agy)."""
    found = [(kind, STORES[kind](d)) for kind in ([agent] if agent in STORES else STORES)]
    found = [(kind, s) for kind, s in found if s]
    if not found:
        return agent, None, None
    kind, newest = max(found, key=lambda f: f[1]["updated_at"])
    model, effort = SETTINGS[kind](newest["path"]) if kind in SETTINGS and newest.get("path") else (None, None)
    return kind, model, effort


def judge(name, agent, status, d, herdr_session=None):
    """The entries for one agent (several when the agent is unknown and more than one store has a session)."""
    if status in herdr_cli.LIVE:
        return [{"name": name, "agent": agent, "status": status, "dir": d}]
    entries = []
    if herdr_session and herdr_session.get("value"):
        entries.append((agent, {"id": herdr_session["value"], "source": "herdr", "updated_at": None}))
    elif d:
        for kind in [agent] if agent in STORES else ([] if agent else list(STORES)):
            found = STORES[kind](d)
            if found:
                entries.append((kind, {"id": found["id"], "source": "store", "updated_at": found["updated_at"]}))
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
        raise SystemExit(1 if e.code else 0) from e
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
