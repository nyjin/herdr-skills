#!/usr/bin/env python3
"""Turn herdr-parallel-worktree's hooks on or off, or remove them.

Usage: manage.py <on|off|remove|status> --skill-dir <skill directory as installed>

- on: (re)registers the Claude hooks and the codex and agy hooks for agents found on PATH, and sets
  "hooks": "on" in DATA_DIR/config.json.
- off: sets "hooks": "off"; the guards and prompt reminders stay silent, while worker report hooks keep reporting.
- remove: sets "off" and unregisters every skill hook, including those of agents no longer installed.
- status: reports the switch, registration of each agent, and prompt reminder registration.
Claude's hooks are in ~/.claude/settings.json ($HERDR_PW_CLAUDE_SETTINGS), codex's in ~/.codex/hooks.json
($HERDR_PW_CODEX_HOOKS), agy's in ~/.gemini/config/hooks.json ($HERDR_PW_AGY_HOOKS).
Every settings change keeps what it does not own and backs the file up first.

JSON on stdout:
  {config (user config path), mode ("on" or "off"), registered_in_settings (Claude registration bool),
   codex (registration bool), agy (registration bool), prompt_hooks (registration bool per agent),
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
MARK = f"{SKILL}/scripts/hooks/route.py"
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
PROMPT_EVENTS = {"claude": "UserPromptSubmit", "codex": "UserPromptSubmit", "agy": "PreInvocation"}


def prompt_entry(skill_dir, agent):
    path = os.path.join(skill_dir, "scripts", "hooks", "prompt.py")
    return {"type": "command", "command": f'{PROMPT_GUARD}python3 -S "{path}" {agent}', "timeout": 1}


def hook_entries(skill_dir):
    route = f'python3 -S "{os.path.join(skill_dir, "scripts", "hooks", "route.py")}"'

    def group(matcher, arg, rule=None):
        hook = {"type": "command", "command": f"{GUARD}{route} {arg}"}
        if rule:
            hook["if"] = rule
        return {"matcher": matcher, "hooks": [hook]} if matcher else {"hooks": [hook]}

    return {
        "PreToolUse": [
            group("Bash", "pre-tool-use", "Bash(*worktree add*)"),
            group("EnterWorktree|Agent|Task", "pre-tool-use"),
            group("Write|Edit|MultiEdit|NotebookEdit", "pre-tool-use-write"),
        ],
        "SessionStart": [
            group(None, "session-start"),
        ],
        "UserPromptSubmit": [{"hooks": [prompt_entry(skill_dir, "claude")]}],
    }


def strip_ours(settings):
    """Remove every hook group whose commands point at this skill's hooks; return how many were removed."""
    removed = 0
    hooks = settings.get("hooks") or {}
    for event in list(hooks):
        kept = []
        for group in hooks[event]:
            if _ours(group):
                removed += 1
            else:
                kept.append(group)
        if kept:
            hooks[event] = kept
        else:
            del hooks[event]
    if not hooks:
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
    return any(_ours(g, MARK) for groups in (s.get("hooks") or {}).values() for g in groups)


def agent_file(agent):
    var, default = AGENT_FILES[agent]
    return os.environ.get(var) or os.path.expanduser(default)


def agent_hook_entries(agent, skill_dir):
    """{event: [entries]} for codex (Claude Code's groups) or agy (inside its named group). A command is fixed per
    skill_dir: codex trusts a hook by its definition's hash."""
    def cmd(script, arg):
        path = os.path.join(skill_dir, "scripts", "hooks", script)
        return {"type": "command",
                "command": f'[ -n "$HERDR_PW_WORKER" ] || exit 0; python3 -S "{path}" --agent {agent} {arg}'}
    if agent == "codex":
        return {"SessionStart": [{"hooks": [cmd("route.py", "session-start")]},
                                 {"hooks": [cmd("report.py", "session-start")]}],
                "Stop": [{"hooks": [cmd("report.py", "stop")]}],
                "UserPromptSubmit": [{"hooks": [prompt_entry(skill_dir, agent)]}],
                "PreToolUse": [{"matcher": "Bash|apply_patch", "hooks": [cmd("route.py", "pre-tool-use")]}]}
    return {"SessionStart": [cmd("report.py", "session-start")],
            "Stop": [cmd("report.py", "stop")],
            "PreInvocation": [prompt_entry(skill_dir, agent)],
            "PreToolUse": [{"matcher": "*", "hooks": [cmd("route.py", "pre-tool-use")]}]}


def _ours(entry, marker=OURS):
    hooks = entry.get("hooks", [entry]) if isinstance(entry, dict) else []
    return any(marker in (h.get("command") or "") for h in hooks if isinstance(h, dict))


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
    hooks = data.get("hooks")
    if not isinstance(hooks, dict):
        return False
    removed = False
    for event in list(hooks):
        kept = [g for g in hooks[event] if not _ours(g)]
        removed |= len(kept) != len(hooks[event])
        if kept:
            hooks[event] = kept
        else:
            del hooks[event]
    if not hooks:
        data.pop("hooks")
    return removed


def save_agent_file(path, data):
    backup = path + ".herdr-pw.bak"
    if os.path.exists(path) and not os.path.exists(backup):
        shutil.copy2(path, backup)
    write_json(path, data)


def agent_registered(agent):
    data = read_json(agent_file(agent), {})
    if not isinstance(data, dict):
        return False
    if agent == "agy":
        return GROUP in data
    return any(_ours(g) for groups in (data.get("hooks") or {}).values() for g in groups)


def prompt_registered(agent):
    """Whether this agent has the reminder installed, even if only older hooks were registered before."""
    data = read_json(SETTINGS if agent == "claude" else agent_file(agent), {})
    hooks = data.get(GROUP if agent == "agy" else "hooks") if isinstance(data, dict) else None
    return isinstance(hooks, dict) and any(_ours(g, OURS + "prompt.py") for g in hooks.get(PROMPT_EVENTS[agent], []))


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


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("action", choices=["on", "off", "remove", "status"])
    p.add_argument("--skill-dir", required=True)
    a = p.parse_args()
    skill_dir = os.path.abspath(os.path.expanduser(a.skill_dir))
    out = {"config": data_config()}

    if a.action in ("on", "off", "remove"):
        set_mode("on" if a.action == "on" else "off")
    if a.action in ("on", "remove"):
        settings = read_json(SETTINGS, {})
        if not isinstance(settings, dict):
            die(f"{SETTINGS} must contain a JSON object")
        removed = strip_ours(settings)
        if a.action == "on":
            hooks = settings.setdefault("hooks", {})
            for event, groups in hook_entries(skill_dir).items():
                hooks.setdefault(event, []).extend(groups)
        if a.action == "on" or removed:
            out["settings_backup"] = save_settings(settings)
        out["settings"] = SETTINGS
    for agent in AGENT_FILES:
        if a.action == "on" and shutil.which(agent):
            agent_hooks("on", agent, skill_dir)
        elif a.action == "remove":
            agent_hooks("off", agent, skill_dir)

    cfg = read_json(data_config(), {})
    out["mode"] = cfg.get("hooks", "on") if isinstance(cfg, dict) else "on"
    out["registered_in_settings"] = registered()
    out.update({agent: agent_registered(agent) for agent in AGENT_FILES})
    out["prompt_hooks"] = {agent: prompt_registered(agent) for agent in PROMPT_EVENTS}
    out["codex_trust"] = CODEX_TRUST
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
