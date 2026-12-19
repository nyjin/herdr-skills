"""The three agents' session stores under a temporary home, in the shapes scripts/sessions.py reads, for tests that
must not touch the real ones (the caller sets HOME to `home` and unsets CLAUDE_CONFIG_DIR and CODEX_HOME)."""
import json
import os
import re
import sqlite3


def write_jsonl(home, rel, lines, mtime=None):
    """Write `lines` (JSON values) as a JSONL file at home/rel; returns its path."""
    path = os.path.join(home, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("".join(json.dumps(line) + "\n" for line in lines))
    if mtime:
        os.utime(path, (mtime, mtime))
    return path


def claude_session(home, cwd, sid, mtime, lines=None):
    """A claude session log of directory cwd (by default one bare user record)."""
    folder = re.sub(r"[^A-Za-z0-9]", "-", cwd)
    return write_jsonl(home, f".claude/projects/{folder}/{sid}.jsonl", lines or [{"type": "user"}], mtime)


def codex_rollout(home, rel, sid, cwd, mtime, lines=()):
    """A codex rollout at home/.codex/sessions/rel whose session_meta names id sid and directory cwd."""
    meta = {"type": "session_meta", "payload": {"id": sid, "cwd": cwd}}
    return write_jsonl(home, os.path.join(".codex", "sessions", rel), [meta, *lines], mtime)


def agy_conversation(home, cid, workspace, mtime):
    """An agy conversation database whose trajectory metadata holds `workspace`."""
    path = os.path.join(home, ".gemini", "antigravity-cli", "conversations", f"{cid}.db")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE trajectory_metadata_blob (id text, data blob)")
    db.execute("INSERT INTO trajectory_metadata_blob VALUES ('m', ?)", (b"\x0a\x12" + workspace.encode() + b"\x12\x00",))
    db.commit()
    db.close()
    os.utime(path, (mtime, mtime))
    return path
