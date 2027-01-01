#!/usr/bin/env python3
"""Turn herdr-parallel-worktree's hooks on or off, or remove them.

Usage: manage.py <on|off|remove|status> --skill-dir <skill directory as installed> [--agent codex|agy]

- on: replaces old groups with one entry.py command per event. Claude gets PreToolUse and Stop.
  Codex and agy workers get SessionStart, Stop and PreToolUse for agents on PATH. Sets "hooks": "on"
  in DATA_DIR/config.json. Claude worker settings come from start.py on each launch.
- off: sets "hooks": "off"; the guards and turn-end reminders stay silent, while worker report hooks keep reporting.
- remove: sets "off" and unregisters every skill hook, including those of agents no longer installed.
- status: reports the switch, both SessionStart and Stop for each worker agent, and turn-end reminder registration.
  The registered command must use an absolute path to entry.py. A symlink to the same file is accepted.
  If SessionStart or Stop is not a list, status names the file and key on stderr and exits 1.
  status --agent reads only that agent's hook file and prints just its registration, e.g. {"codex": true}.
Claude's hooks are in ~/.claude/settings.json ($HERDR_PW_CLAUDE_SETTINGS), codex's in ~/.codex/hooks.json
($HERDR_PW_CODEX_HOOKS), agy's in ~/.gemini/config/hooks.json ($HERDR_PW_AGY_HOOKS).
Every settings change keeps what it does not own and backs the file up first.

JSON on stdout:
  {config (user config path), mode ("on" or "off"), registered_in_settings (Claude registration bool),
   codex (registration bool), agy (registration bool), prompt_hooks (legacy key for the Claude Stop note),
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
import registration  # noqa: E402
import tabs  # noqa: E402
from registration import (  # noqa: E402
    AGENT_FILES,
    GROUP,
    SETTINGS,
    agent_hook_entries,
    agent_registered,
    hook_entries,
    load_agent_file,
    note_registered,
    read_json,
    registered,
    strip_agent,
    strip_ours,
)

CODEX_TRUST = ("codex runs a hook from ~/.codex/hooks.json only once it is trusted: open /hooks in a codex session "
               "once and trust the herdr-parallel-worktree entries")


def die(msg):
    print(msg, file=sys.stderr)
    sys.exit(1)


def data_config():
    return os.path.join(tabs.data_dir(), "config.json")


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


def save_settings(settings):
    if os.path.exists(SETTINGS):
        backup = f"{SETTINGS}.bak-{time.strftime('%Y%m%d-%H%M%S')}"
        shutil.copy2(SETTINGS, backup)
    else:
        backup = None
    write_json(SETTINGS, settings)
    return backup


def save_agent_file(path, data):
    backup = path + ".herdr-pw.bak"
    if os.path.exists(path) and not os.path.exists(backup):
        shutil.copy2(path, backup)
    write_json(path, data)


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
    out["prompt_hooks"] = {"claude": note_registered()}
    out["codex_trust"] = CODEX_TRUST
    return out


def manage():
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


def main():
    try:
        manage()
    except registration.RegistrationError as e:
        die(str(e))


if __name__ == "__main__":
    main()
