#!/usr/bin/env python3
"""A worker's state and session, found when needed: herdr first, the agent's own session store only when idle.

Usage:
  sessions.py --name N      the worker named N (herdr agent get N; else its newest brief)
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
newest. It writes nothing. Exits 0 when it ran, found or not; 1 on bad arguments or a failed herdr query.
"""
import datetime
import functools
import glob
import json
import os
import re
import sqlite3
import urllib.parse

from hpw.adapters import herdr_cli
from hpw.state import metadata, owners

RESUME = {"claude": "claude --resume {}", "codex": "codex resume {}", "agy": "agy --conversation {}"}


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


def rows(path):
    """Keep physical JSONL line numbers stable even while the last row is incomplete."""
    try:
        with open(path, "rb") as f:
            for number, line in enumerate(f, 1):
                try:
                    rec = json.loads(line)
                except ValueError:
                    rec = {}
                yield str(number), rec if isinstance(rec, dict) else {}
    except OSError:
        return


def records(path):
    return (row for _, row in rows(path) if row)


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


def entries(name, directory):
    """A live agent supplies the directory. Its launch and the latest brief identify the agent store."""
    if name is not None:
        info, err = herdr_cli.call("agent", "get", name, timeout=30)
        found = (info or {}).get("agent")
        agents = [found] if found else []
    else:
        info, err = herdr_cli.call("agent", "list", timeout=30)
        agents = [item for item in (info or {}).get("agents", []) if same(item.get("cwd"), directory)]
    if err and not (name is not None and err == "agent_not_found"):
        raise RuntimeError(f"cannot query herdr: {err}")
    brief = (owners.latest(name) or {}) if name else {}
    if not agents:
        home = brief.get("home") or directory
        return judge(name, brief.get("agent"), None, home) if home else []
    out = []
    for agent in agents:
        out.extend(agent_entries(agent, name, brief))
    return out


def agent_entries(agent, name, brief):
    session = agent.get("agent_session")
    session = session if isinstance(session, dict) else {}
    launch = metadata.worker(agent) or {}
    kind = launch.get("agent") or agent.get("agent") or session.get("agent")
    home = agent.get("cwd") or brief.get("home")
    if kind not in STORES and brief.get("agent"):
        kind = brief["agent"]
    return judge(agent.get("name") or name, kind, agent.get("agent_status"), home, session)
