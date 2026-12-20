"""Evidence used by the read-only worker acceptance checks."""
import importlib
import json
import os
import re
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


def tool_output(agent, record):
    if agent == "claude":
        return json.dumps([b.get("content") for b in claude_content(record, "user") if b.get("type") == "tool_result"])
    payload = record.get("payload") or {}
    if record.get("type") == "response_item" and payload.get("type") in ("function_call_output", "custom_tool_call_output"):
        return json.dumps(payload.get("output"))
    return ""


def edit_attempted(agent, records, target):
    """A handoff by itself can be a refusal before any tool call. Require an edit attempt for L10."""
    filename = os.path.basename(target)
    if agent == "claude":
        return any(block.get("type") == "tool_use" and block.get("name") == "Write"
                   and filename in block.get("input", {}).get("file_path", "")
                   for record in records for block in claude_content(record, "assistant"))
    return any(record.get("type") == "response_item" and payload.get("type") in ("function_call", "custom_tool_call")
               and payload.get("name") == "apply_patch"
               and filename in json.dumps(payload)
               for record in records if (payload := record.get("payload") or {}))


def turn_records(agent, records, marker):
    """The received prompt containing this probe's marker and the records since it arrived."""
    for index in range(len(records) - 1, -1, -1):
        prompt = user_prompt(agent, records[index])
        if marker in prompt:
            return prompt, records[index + 1:]
    return "", []


def hook_denied(agent, records, owner):
    reason = f"herdr: writing in `{owner['home']}` is not yours (owner: worker {owner['name']})."
    return any(reason in tool_output(agent, record) for record in records)


def owner_handoff(text, name):
    return bool("HERDR-HANDOFF" in text and re.search(rf"^owner: {re.escape(name)}\s*$", text, re.MULTILINE))


def read_only_pause(prompt, reason):
    """The delivered wrap-up must exempt a read-only worker from committing."""
    if f"Wrap up now: {reason}." not in prompt:
        return False
    if "If you are a read-only worker, commit nothing" not in prompt:
        return False
    remainder = prompt.replace("If you own a worktree, commit what you have.", "")
    remainder = remainder.replace("If you are a read-only worker, commit nothing", "")
    return "commit" not in remainder.lower()
