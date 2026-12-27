"""Evidence used by the read-only worker acceptance checks."""
import importlib
import json
import os
import sys

from skill_paths import SKILL_DIR

sys.path.insert(0, os.path.join(SKILL_DIR, "scripts"))

READ_ONLY_TAIL = importlib.import_module("finalize-brief").READ_ONLY_TAIL


def read_only_tail(text):
    return text.strip().rsplit("\n\n", 1)[-1] == READ_ONLY_TAIL


def worker_entry(entries, name):
    entry = entries.get(name) if isinstance(entries, dict) else None
    return entry if isinstance(entry, dict) else {}


def entry_mode(entries, name):
    return worker_entry(entries, name).get("mode")


def read_registry(env):
    path = os.path.join(env["HERDR_SKILLS_DATA_HOME"], "herdr-parallel-worktree", "agents.json")
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def session_records(worker, event):
    """Read only the reporting session: owner and reviewer share a directory, so newest is ambiguous."""
    session = event.get("session")
    if not session:
        return []
    sessions = importlib.import_module("sessions")  # only live checks need the agent session stores
    for entry in sessions.SESSIONS[worker["agent"]](worker["home"]):
        if entry["id"] == session:
            return list(sessions.records(entry["path"]))
    return []


def claude_content(record, role):
    if record.get("type") != role:
        return []
    content = (record.get("message") or {}).get("content") or []
    return [{"type": "text", "text": content}] if isinstance(content, str) else content


def user_prompt(agent, record):
    """A received prompt from the session store (tool results are user-role records in Claude)."""
    if agent == "claude":
        return "\n".join(block.get("text", "") for block in claude_content(record, "user") if block.get("type") == "text")
    payload = record.get("payload") or {}
    if record.get("type") == "event_msg" and payload.get("type") == "user_message":
        return payload.get("message") or ""
    if record.get("type") == "response_item" and payload.get("type") == "message" and payload.get("role") == "user":
        return "\n".join(b.get("text", "") for b in payload.get("content", []) if b.get("type") == "input_text")
    return ""


def received_prompt(agent, records, marker):
    """The received user prompt containing this probe's marker."""
    for record in reversed(records):
        prompt = user_prompt(agent, record)
        if marker in prompt:
            return prompt
    return ""
