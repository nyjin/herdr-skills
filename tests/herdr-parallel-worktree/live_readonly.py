"""Evidence used by the read-only worker acceptance checks."""
import importlib
import json
import os
import sys

from skill_paths import SKILL_DIR

sys.path.insert(0, os.path.join(SKILL_DIR, "scripts"))

READ_ONLY_TAIL = (
    "When the work is done, end your final response with a `## Result` heading that covers what you did, "
    "test results and open issues. You are a read-only worker: do not commit, and write only in the owner's worker "
    "folder your brief gives. If you need a decision before you can go on, end your turn with a `## Question` "
    "heading that says what you need, instead of asking in this pane. The heading is a line that reads exactly "
    "`## Result` or `## Question`. Do not push or open a pull request."
)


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


def read_only_pause(prompt, reason):
    """The delivered wrap-up must exempt a read-only worker from committing."""
    if f"Wrap up now: {reason}." not in prompt:
        return False
    if "If you are a read-only worker, commit nothing" not in prompt:
        return False
    remainder = prompt.replace("If you own a worktree, commit what you have.", "")
    remainder = remainder.replace("If you are a read-only worker, commit nothing", "")
    return "commit" not in remainder.lower()
