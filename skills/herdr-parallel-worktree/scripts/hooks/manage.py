#!/usr/bin/env python3
"""Turn herdr-parallel-worktree's hooks on or off, or remove them.

Usage: manage.py <on|off|remove|status> --skill-dir <skill directory as installed> [--agent codex|agy]

- on: replaces old groups with one entry.py command per event. Claude gets PreToolUse and UserPromptSubmit.
  Codex and agy workers get SessionStart, Stop and PreToolUse for agents on PATH. Sets "hooks": "on"
  in DATA_DIR/config.json. Claude worker settings come from start.py on each launch.
- off: sets "hooks": "off"; the guards and prompt reminders stay silent, while worker report hooks keep reporting.
- remove: sets "off" and unregisters every skill hook, including those of agents no longer installed.
- status: reports the switch, both SessionStart and Stop for each worker agent, and prompt reminder registration.
  The registered command must use an absolute path to entry.py. A symlink to the same file is accepted.
  If SessionStart or Stop is not a list, status names the file and key on stderr and exits 1.
  status --agent reads only that agent's hook file and prints just its registration, e.g. {"codex": true}.
Claude's hooks are in ~/.claude/settings.json ($HERDR_PW_CLAUDE_SETTINGS), codex's in ~/.codex/hooks.json
($HERDR_PW_CODEX_HOOKS), agy's in ~/.gemini/config/hooks.json ($HERDR_PW_AGY_HOOKS).
Every settings change keeps what it does not own and backs the file up first.

JSON on stdout:
  {config (user config path), mode ("on" or "off"), registered_in_settings (Claude registration bool),
   codex (registration bool), agy (registration bool), prompt_hooks ({claude: registration bool}),
   codex_trust (instructions for trusting the hooks)};
  on and remove also include settings (Claude settings path), plus settings_backup (path or null) if rewritten.
Exit 0 on success, 1 with a message on stderr on failure, 2 for invalid CLI arguments.
DATA_DIR is ${HERDR_SKILLS_DATA_HOME:-~/.local/share/herdr-skills}/herdr-parallel-worktree.
"""
import argparse
import json
import os
import shutil
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import tabs  # noqa: E402

SKILL = "herdr-parallel-worktree"
SETTINGS = os.environ.get("HERDR_PW_CLAUDE_SETTINGS") or os.path.expanduser("~/.claude/settings.json")
OURS = f"{SKILL}/scripts/hooks/"   # our scripts in an agent's hook command
GROUP = SKILL                      # agy's named group
AGENT_FILES = {"codex": ("HERDR_PW_CODEX_HOOKS", "~/.codex/hooks.json"),
               "agy": ("HERDR_PW_AGY_HOOKS", "~/.gemini/config/hooks.json")}
CODEX_TRUST = ("codex runs a hook from ~/.codex/hooks.json only once it is trusted: open /hooks in a codex session "
               "once and trust the herdr-parallel-worktree entries")


def die(msg):
    print(msg, file=sys.stderr)
    sys.exit(1)


def data_config():
    return os.path.join(tabs.data_dir(), "config.json")


def read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default
    except (OSError, ValueError) as e:
        die(f"cannot read {path}: {e}")


def write_json(path, data):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp-", suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, path)
    except OSError as e:
        die(f"cannot write {path}: {e.strerror}")


def set_mode(mode):
    cfg = read_json(data_config(), {})
    if not isinstance(cfg, dict):
        die(f"{data_config()} must contain a JSON object")
    cfg["hooks"] = mode
    write_json(data_config(), cfg)


GUARD = '[ "$HERDR_ENV" = 1 ] || exit 0; '   # outside herdr, never start python


PROMPT_GUARD = GUARD + '[ -z "$HERDR_PW_WORKER" ] || exit 0; '


def command(skill_dir, agent, event):
    path = os.path.join(skill_dir, "scripts", "hooks", "entry.py")
    guard = PROMPT_GUARD if event == "user-prompt-submit" else GUARD
    if agent != "claude":
        guard += '[ -n "$HERDR_PW_WORKER" ] || exit 0; '
    return {"type": "command", "command": f'{guard}python3 -S "{path}" --agent {agent} {event}'}


def hook_entries(skill_dir):
    tools = "Bash|EnterWorktree|Agent|Task|Write|Edit|MultiEdit|NotebookEdit"
    pre = command(skill_dir, "claude", "pre-tool-use")
    note = command(skill_dir, "claude", "user-prompt-submit")
    return {"PreToolUse": [{"matcher": tools, "hooks": [pre]}],
            "UserPromptSubmit": [{"hooks": [dict(note, timeout=1)]}]}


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


def save_settings(settings):
    if os.path.exists(SETTINGS):
        backup = f"{SETTINGS}.bak-{time.strftime('%Y%m%d-%H%M%S')}"
        shutil.copy2(SETTINGS, backup)
    else:
        backup = None
    write_json(SETTINGS, settings)
    return backup


def registered():
    s = read_json(SETTINGS, {})
    return any(_ours(g) for g in (s.get("hooks") or {}).get("PreToolUse", []))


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


def _ours(entry):
    hooks = entry.get("hooks", [entry]) if isinstance(entry, dict) else []
    return any(OURS in (h.get("command") or "") for h in hooks if isinstance(h, dict))


def load_agent_file(agent):
    path = agent_file(agent)
    data = read_json(path, {})
    if not isinstance(data, dict):
        die(f"{path} must contain a JSON object")
    return path, data


def strip_agent(agent, data):
    """Remove the skill's entries; return whether anything was removed."""
    if agent == "agy":
        return data.pop(GROUP, None) is not None
    return isinstance(data.get("hooks"), dict) and bool(strip_ours(data))


def save_agent_file(path, data):
    backup = path + ".herdr-pw.bak"
    if os.path.exists(path) and not os.path.exists(backup):
        shutil.copy2(path, backup)
    write_json(path, data)


def same_report_command(entry, expected):
    """Compare the entire command, allowing a filesystem alias only for entry.py."""
    if not isinstance(entry, dict) or entry.keys() != expected.keys() or entry.get("type") != expected["type"]:
        return False
    command_text = entry.get("command")
    if not isinstance(command_text, str):
        return False
    path = command_text.partition('python3 -S "')[2].partition('"')[0]
    wanted = expected["command"].partition('python3 -S "')[2].partition('"')[0]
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


def agent_registered(agent, skill_dir):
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
            die(f"{path}: {group}.{event} must be a list. Correct the value and run manage.py on.")
    return all(report_registered(agent, hooks.get(event, []), command(skill_dir, agent, action))
               for event, action in events)


def prompt_registered():
    """Whether Claude has the orchestrator's prompt reminder installed."""
    settings = read_json(SETTINGS, {})
    hooks = settings.get("hooks") if isinstance(settings, dict) else None
    return isinstance(hooks, dict) and any(_ours(g) for g in hooks.get("UserPromptSubmit", []))


def agent_hooks(action, agent, skill_dir):
    path, data = load_agent_file(agent)
    removed = strip_agent(agent, data)
    if action == "on":
        entries = agent_hook_entries(agent, skill_dir)
        if agent == "agy":
            data[GROUP] = entries
        else:
            hooks = data.setdefault("hooks", {})
            for event, groups in entries.items():
                hooks.setdefault(event, []).extend(groups)
    if action == "on" or removed:
        save_agent_file(path, data)


def apply_settings(action, skill_dir):
    """Update Claude settings on install or removal and report any backup."""
    out = {}
    if action in ("on", "remove"):
        settings = read_json(SETTINGS, {})
        if not isinstance(settings, dict):
            die(f"{SETTINGS} must contain a JSON object")
        removed = strip_ours(settings)
        if action == "on":
            hooks = settings.setdefault("hooks", {})
            for event, groups in hook_entries(skill_dir).items():
                hooks.setdefault(event, []).extend(groups)
        if action == "on" or removed:
            out["settings_backup"] = save_settings(settings)
        out["settings"] = SETTINGS
    return out


def apply_agents(action, skill_dir):
    """Install hooks for available agents or remove them for every supported agent."""
    for agent in AGENT_FILES:
        if action == "on" and shutil.which(agent):
            agent_hooks("on", agent, skill_dir)
        elif action == "remove":
            agent_hooks("off", agent, skill_dir)


def status(skill_dir):
    """Report the configured mode, registrations and Codex trust instructions."""
    cfg = read_json(data_config(), {})
    mode = cfg.get("hooks", "on") if isinstance(cfg, dict) else "on"
    out = {"mode": mode, "registered_in_settings": registered()}
    out.update({agent: agent_registered(agent, skill_dir) for agent in AGENT_FILES})
    out["prompt_hooks"] = {"claude": prompt_registered()}
    out["codex_trust"] = CODEX_TRUST
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("action", choices=["on", "off", "remove", "status"])
    p.add_argument("--skill-dir", required=True)
    p.add_argument("--agent", choices=AGENT_FILES, metavar="AGENT", help="check just this worker agent (status only)")
    a = p.parse_args()
    skill_dir = os.path.abspath(os.path.expanduser(a.skill_dir))
    if a.agent:
        if a.action != "status":
            p.error("--agent requires status")
        print(json.dumps({a.agent: agent_registered(a.agent, skill_dir)}))
        return
    out = {"config": data_config()}

    if a.action in ("on", "off", "remove"):
        set_mode("on" if a.action == "on" else "off")
    out.update(apply_settings(a.action, skill_dir))
    apply_agents(a.action, skill_dir)
    out.update(status(skill_dir))
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
