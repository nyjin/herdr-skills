"""Read and build the skill's hook registrations."""
import json
import os

from hpw import commands


class RegistrationError(ValueError):
    """An agent's hook settings could not be read."""


SKILL = "herdr-parallel-worktree"
SETTINGS = os.environ.get("HERDR_PW_CLAUDE_SETTINGS") or os.path.expanduser("~/.claude/settings.json")
CURRENT = f'/{SKILL}/scripts/hook.py"'
OURS = (CURRENT, f"/{SKILL}/scripts/hooks/")
GROUP = SKILL                      # agy's named group
AGENT_FILES = {"codex": ("HERDR_PW_CODEX_HOOKS", "~/.codex/hooks.json"),
               "agy": ("HERDR_PW_AGY_HOOKS", "~/.gemini/config/hooks.json")}


def read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default
    except (OSError, ValueError) as e:
        raise RegistrationError(f"cannot read {path}: {e}")


GUARD = '[ "$HERDR_ENV" = 1 ] || exit 0; '   # outside herdr, never start python


NOTE_GUARD = GUARD + '[ -z "$HERDR_PW_WORKER" ] || exit 0; '


def command(skill_dir, agent, event):
    path = os.path.join(skill_dir, "scripts", "hook.py")
    guard = NOTE_GUARD if (agent, event) == ("claude", "stop") else GUARD
    if agent != "claude":
        guard += '[ -n "$HERDR_PW_WORKER" ] || exit 0; '
    return {"type": "command", "command": guard + commands.hook(path, agent, event)}


def hook_entries(skill_dir):
    tools = "Bash|EnterWorktree|Agent|Task|Write|Edit|MultiEdit|NotebookEdit"
    pre = command(skill_dir, "claude", "pre-tool-use")
    note = command(skill_dir, "claude", "stop")
    return {"PreToolUse": [{"matcher": tools, "hooks": [pre]}],
            "Stop": [{"hooks": [dict(note, timeout=5)]}]}


def strip_ours(settings):
    """Strip skill commands, keeping unrelated commands even within a group. Return the number of groups changed."""
    groups = settings.get("hooks") or {}
    removed = 0
    for event in list(groups):
        for group in groups[event]:
            if _ours(group):
                removed += 1
                group["hooks"] = [cmd for cmd in group["hooks"] if not _ours(cmd)]
        groups[event] = [group for group in groups[event] if group.get("hooks")]
        if not groups[event]:
            del groups[event]
    if not groups:
        settings.pop("hooks", None)
    return removed


def registered():
    s = read_json(SETTINGS, {})
    return any(_ours(g, (CURRENT,)) for g in (s.get("hooks") or {}).get("PreToolUse", []))


def agent_file(agent):
    var, default = AGENT_FILES[agent]
    return os.environ.get(var) or os.path.expanduser(default)


def agent_hook_entries(agent, skill_dir):
    """{event: [entries]} for codex (Claude Code's groups) or agy (inside its named group). A command is fixed per
    skill_dir: codex trusts a hook by its definition's hash."""
    start = command(skill_dir, agent, "session-start")
    stop = command(skill_dir, agent, "stop")
    pre = command(skill_dir, agent, "pre-tool-use")
    if agent == "codex":
        return {"SessionStart": [{"hooks": [start]}], "Stop": [{"hooks": [stop]}],
                "PreToolUse": [{"matcher": "Bash|apply_patch", "hooks": [pre]}]}
    return {"SessionStart": [start], "Stop": [stop], "PreToolUse": [{"matcher": "*", "hooks": [pre]}]}


def _ours(entry, markers=OURS):
    hooks = entry.get("hooks", [entry]) if isinstance(entry, dict) else []
    return any(mark in (h.get("command") or "")
               for h in hooks if isinstance(h, dict) for mark in markers)


def load_agent_file(agent):
    path = agent_file(agent)
    data = read_json(path, {})
    if not isinstance(data, dict):
        raise RegistrationError(f"{path} must contain a JSON object")
    return path, data


def strip_agent(agent, data):
    """Remove the skill's entries; return whether anything was removed."""
    if agent == "agy":
        return data.pop(GROUP, None) is not None
    return isinstance(data.get("hooks"), dict) and bool(strip_ours(data))


def same_report_command(entry, expected):
    """Compare the entire command, allowing a filesystem alias only for hook.py."""
    if not isinstance(entry, dict) or entry.keys() != expected.keys() or entry.get("type") != expected["type"]:
        return False
    command_text = entry.get("command")
    if not isinstance(command_text, str):
        return False
    path = command_text.partition(commands.HOOK_PREFIX)[2].partition('"')[0]
    wanted = expected["command"].partition(commands.HOOK_PREFIX)[2].partition('"')[0]
    if not os.path.isabs(path) or command_text.replace(f'"{path}"', f'"{wanted}"', 1) != expected["command"]:
        return False
    try:
        return path == wanted or os.path.samefile(path, wanted)
    except OSError:
        return False


def report_registered(agent, groups, required):
    """Codex wraps the command in a hooks group. Agy stores the command directly."""
    for group in groups:
        if agent == "codex":
            if not isinstance(group, dict) or set(group) != {"hooks"}:
                continue
            commands = group["hooks"]
            if not isinstance(commands, list) or len(commands) != 1:
                continue
            group = commands[0]
        if same_report_command(group, required):
            return True
    return False


def agent_registered(agent: str, skill_dir: str) -> bool:
    """Both worker report entries must be registered.

    Match the commands for this installation. A tool guard or a hook from another copy of the skill
    cannot establish that the worker will send reports to this installation.
    """
    path, data = load_agent_file(agent)
    group = GROUP if agent == "agy" else "hooks"
    hooks = data.get(group)
    if not isinstance(hooks, dict):
        return False
    events = (("SessionStart", "session-start"), ("Stop", "stop"))
    for event, _ in events:
        if not isinstance(hooks.get(event, []), list):
            raise RegistrationError(f"{path}: {group}.{event} must be a list. Correct the value and run hooks.py on.")
    return all(report_registered(agent, hooks.get(event, []), command(skill_dir, agent, action))
               for event, action in events)


def note_registered():
    """Whether Claude has the orchestrator's turn-end reminder installed."""
    settings = read_json(SETTINGS, {})
    hooks = settings.get("hooks") if isinstance(settings, dict) else None
    return isinstance(hooks, dict) and any(_ours(g, (CURRENT,)) for g in hooks.get("Stop", []))
