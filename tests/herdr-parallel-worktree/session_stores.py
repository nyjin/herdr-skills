"""The three agents' session stores under a temporary home, in the shapes scripts/sessions.py reads, for tests that
must not touch the real ones (the caller sets HOME to the home and unsets CLAUDE_CONFIG_DIR and CODEX_HOME)."""
import json
import os
import re
import sqlite3


def varint(n):
    out = b""
    while True:
        out, n = out + bytes([n & 0x7F | (0x80 if n > 0x7F else 0)]), n >> 7
        if not n:
            return out


def proto_field(number, data):
    """One length-delimited protobuf field."""
    return varint(number << 3 | 2) + varint(len(data)) + data


class Stores:
    def __init__(self, home):
        self.home = home

    def write_jsonl(self, rel, lines, mtime=None):
        """Write `lines` (JSON values) as a JSONL file at home/rel; returns its path."""
        path = os.path.join(self.home, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write("".join(json.dumps(line) + "\n" for line in lines))
        if mtime:
            os.utime(path, (mtime, mtime))
        return path

    def claude_session(self, cwd, sid, mtime, lines=None):
        """A claude session log of directory cwd (by default one bare user record)."""
        folder = re.sub(r"[^A-Za-z0-9]", "-", cwd)
        return self.write_jsonl(f".claude/projects/{folder}/{sid}.jsonl", lines or [{"type": "user"}], mtime)

    def codex_rollout(self, sid, cwd, mtime, lines=()):
        """A codex rollout whose session_meta names id sid and directory cwd."""
        meta = {"type": "session_meta", "payload": {"id": sid, "cwd": cwd}}
        return self.write_jsonl(f".codex/sessions/2026/12/01/rollout-2026-12-01T00-00-00-{sid}.jsonl",
                                [meta, *lines], mtime)

    def agy_conversation(self, cid, workspace, mtime, inputs=()):
        """An agy conversation database whose trajectory metadata holds `workspace`, with `inputs` as its user input
        steps (step_type 14, the text nested in the payload's protobuf as agy writes it)."""
        path = os.path.join(self.home, ".gemini", "antigravity-cli", "conversations", f"{cid}.db")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        db = sqlite3.connect(path)
        db.execute("CREATE TABLE trajectory_metadata_blob (id text, data blob)")
        metadata = b"\x0a\x12" + workspace.encode() + b"\x12\x00"
        db.execute("INSERT INTO trajectory_metadata_blob VALUES ('m', ?)", (metadata,))
        db.execute("CREATE TABLE steps (idx integer, step_type integer, step_payload blob)")
        db.execute("INSERT INTO steps VALUES (0, 15, ?)", (proto_field(1, b"model output"),))
        for i, text in enumerate(inputs, 1):
            payload = b"\x08\x0e" + proto_field(5, proto_field(1, cid.encode()) + proto_field(2, text.encode()))
            db.execute("INSERT INTO steps VALUES (?, 14, ?)", (i, payload))
        db.commit()
        db.close()
        os.utime(path, (mtime, mtime))
        return path
