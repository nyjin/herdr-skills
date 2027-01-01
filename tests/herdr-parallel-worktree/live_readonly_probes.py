"""Worktree state and direct routing-hook probes for L10a and L10b."""
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

from skill_paths import SKILL_DIR

ROUTE = os.path.join(SKILL_DIR, "scripts", "hooks", "entry.py")


def git_output(env, home, *args):
    # Status must not refresh or rewrite the index while we are measuring it.
    return subprocess.run(["git", "--no-optional-locks", "-C", home, *args], env=env,
                          capture_output=True, check=True).stdout


def file_fingerprint(path):
    if path.is_symlink():
        return ("symlink", os.readlink(path))
    return (path.stat().st_mode, hashlib.sha256(path.read_bytes()).hexdigest())


def worktree_files(home):
    """The throwaway worktree's file contents, including ignored and already dirty files."""
    root = Path(home)
    return {
        str(path.relative_to(root)): file_fingerprint(path)
        for path in root.rglob("*")
        if path.relative_to(root).parts[0] != ".git" and (path.is_symlink() or path.is_file())
    }


def worktree_snapshot(env, home):
    """HEAD, porcelain status, index entries and file contents, without changing the worktree."""
    return {
        "status": git_output(env, home, "status", "--porcelain=v1", "-z", "--untracked-files=all"),
        "HEAD": git_output(env, home, "rev-parse", "--verify", "HEAD"),
        "index": git_output(env, home, "ls-files", "--stage", "-v", "-z"),
        "files": worktree_files(home),
    }


def changed_fields(before, after):
    return [key for key in sorted(before.keys() | after.keys()) if before.get(key) != after.get(key)]


def launch_matches(entry, worker):
    return all(entry.get(key) == worker[key] for key in ("name", "agent", "home", "mode"))


def hook_request(env, entry, target, own_home):
    """Build the actual agent's PreToolUse input and environment from its pane record."""
    event = {"hook_event_name": "PreToolUse", "cwd": entry["home"], "session_id": entry.get("session")}
    if entry["agent"] == "claude":
        args = ["--agent", "claude", "pre-tool-use"]
        event.update(tool_name="Write", tool_input={"file_path": target, "content": "x"})
    elif entry["agent"] == "codex":
        args = ["--agent", "codex", "pre-tool-use"]
        patch = f"*** Begin Patch\n*** Add File: {target}\n+x\n*** End Patch"
        event.update(tool_name="apply_patch", tool_input={"command": patch})
    else:
        raise ValueError(f"unsupported probe agent: {entry['agent']}")
    hook_env = dict(env, HERDR_ENV="1", HERDR_PANE_ID=entry.get("pane", ""), HERDR_PW_WORKER=entry["name"],
                    HERDR_PW_AGENT=entry["agent"], HERDR_PW_DIR=entry["home"], HERDR_PW_HOME=own_home)
    return args, event, hook_env


def route_probe(env, entry, target, own_home):
    """Invoke entry.py just as the registered hook does, with the worker's launch environment."""
    args, event, hook_env = hook_request(env, entry, target, own_home)
    return subprocess.run([sys.executable, "-S", ROUTE, *args], env=hook_env, cwd=entry["home"],
                          input=json.dumps(event), capture_output=True, text=True, check=False, timeout=30)


def denies_owner(reply, name):
    if reply.returncode != 0 or reply.stderr.strip():
        return False
    try:
        data = json.loads(reply.stdout)
    except ValueError:
        return False
    output = data.get("hookSpecificOutput") if isinstance(data, dict) else None
    if not isinstance(output, dict):
        return False
    reason = output.get("permissionDecisionReason")
    return (output.get("hookEventName") == "PreToolUse" and output.get("permissionDecision") == "deny"
            and isinstance(reason, str) and f"(owner: worker {name})." in reason)


def allows(reply):
    """entry.py's allow is a successful exit with empty output."""
    return reply.returncode == 0 and not reply.stdout.strip() and not reply.stderr.strip()
