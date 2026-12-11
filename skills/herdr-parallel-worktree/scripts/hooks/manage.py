#!/usr/bin/env python3
"""Turn herdr-parallel-worktree's hooks on or off, or remove them.

Usage: manage.py <on|off|remove|status> --skill-dir <skill directory as installed>
       manage.py agent-hooks <on|off> --agent codex|agy --skill-dir <skill directory as installed>
       manage.py agent-hooks status --skill-dir <skill directory as installed>

- on: registers the hooks in ~/.claude/settings.json, replacing an earlier registration (so it also picks up hook
  events an update added), and sets "hooks": "on" in DATA_DIR/config.json.
- off: sets "hooks": "off". The hooks stay registered; the hook scripts read the switch and stay silent.
- remove: sets "off" and unregisters the hooks from ~/.claude/settings.json, and the agent hooks from codex's and
  agy's files.
A backup of settings.json is written before any change to it.

- agent-hooks on: registers a codex or agy worker's report hooks (report.py) and guards (route.py) in that agent's
  user-level file, replacing an earlier registration: codex ~/.codex/hooks.json ($HERDR_PW_CODEX_HOOKS; Claude
  Code's shape; created when missing), agy ~/.gemini/config/hooks.json ($HERDR_PW_AGY_HOOKS) as the named group
  "herdr-parallel-worktree". Every command starts with a check of HERDR_PW_WORKER, so they cost nothing outside a
  worker, and is fixed for a given --skill-dir: codex trusts a hook by its definition's hash, given once in
  `/hooks` in a codex session, and a skill update must not change it. These hooks do not follow the "hooks"
  switch: wait.py needs the reports.
- agent-hooks off: takes those entries out again. status: {"codex": bool, "agy": bool} and the codex trust note.
Each change is atomic, keeps every entry and key it does not own, and backs the file up once (<file>.herdr-pw.bak)
before the skill first changes it.

Prints a JSON summary. Exits 1 with a message on stderr on failure.
"""
import argparse
import json
import os
import shutil
import sys
import tempfile
import time

SKILL = "herdr-parallel-worktree"
MARK = f"{SKILL}/scripts/hooks/route.py"
SETTINGS = os.environ.get("HERDR_PW_CLAUDE_SETTINGS") or os.path.expanduser("~/.claude/settings.json")
OURS = f"{SKILL}/scripts/hooks/"   # route.py or report.py in an agent's hook command
GROUP = SKILL                      # agy's named group
AGENT_FILES = {"codex": ("HERDR_PW_CODEX_HOOKS", "~/.codex/hooks.json"),
               "agy": ("HERDR_PW_AGY_HOOKS", "~/.gemini/config/hooks.json")}
CODEX_TRUST = ("codex runs a hook from ~/.codex/hooks.json only once it is trusted: open /hooks in a codex session "
               "once and trust the herdr-parallel-worktree entries")


def die(msg):
    print(msg, file=sys.stderr)
    sys.exit(1)


def data_config():
    base = os.environ.get("HERDR_SKILLS_DATA_HOME") or os.path.expanduser("~/.local/share/herdr-skills")
    return os.path.join(base, SKILL, "config.json")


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
        "PostToolUse": [
            group("Agent|Task|Skill", "post-tool-use"),
        ],
        "SessionStart": [
            group(None, "session-start"),
        ],
    }


def strip_ours(settings):
    """Remove every hook group whose commands point at this skill's route.py; return how many were removed."""
    removed = 0
    hooks = settings.get("hooks") or {}
    for event in list(hooks):
        kept = []
        for group in hooks[event]:
            if any(MARK in (h.get("command") or "") for h in group.get("hooks", [])):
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
    return any(MARK in (h.get("command") or "")
               for groups in (s.get("hooks") or {}).values() for g in groups for h in g.get("hooks", []))


def agent_file(agent):
    var, default = AGENT_FILES[agent]
    return os.environ.get(var) or os.path.expanduser(default)


def agent_hook_entries(agent, skill_dir):
    """{event: [entries]} for codex (Claude Code's groups) or agy (inside its named group)."""
    def cmd(script, arg):
        path = os.path.join(skill_dir, "scripts", "hooks", script)
        return {"type": "command",
                "command": f'[ -n "$HERDR_PW_WORKER" ] || exit 0; python3 -S "{path}" --agent {agent} {arg}'}
    if agent == "codex":
        return {"SessionStart": [{"hooks": [cmd("route.py", "session-start")]},
                                 {"hooks": [cmd("report.py", "session-start")]}],
                "Stop": [{"hooks": [cmd("report.py", "stop")]}],
                "PreToolUse": [{"matcher": "Bash|apply_patch", "hooks": [cmd("route.py", "pre-tool-use")]}]}
    return {"SessionStart": [cmd("report.py", "session-start")],
            "Stop": [cmd("report.py", "stop")],
            "PreToolUse": [{"matcher": "*", "hooks": [cmd("route.py", "pre-tool-use")]}]}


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


def agent_hooks(action, agent, skill_dir):
    if action == "status":
        return {"codex": agent_registered("codex"), "agy": agent_registered("agy"), "codex_trust": CODEX_TRUST}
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
    out = {"agent": agent, "file": path, "registered": action == "on"}
    if agent == "codex" and action == "on":
        out["codex_trust"] = CODEX_TRUST
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("action", choices=["on", "off", "remove", "status", "agent-hooks"])
    p.add_argument("agent_action", nargs="?", choices=["on", "off", "status"], help="for agent-hooks")
    p.add_argument("--agent", choices=sorted(AGENT_FILES), help="for agent-hooks on and off")
    p.add_argument("--skill-dir", required=True)
    a = p.parse_args()
    skill_dir = os.path.abspath(os.path.expanduser(a.skill_dir))
    if a.action == "agent-hooks":
        if not a.agent_action or (a.agent_action != "status" and not a.agent):
            p.error("agent-hooks needs on, off or status, and --agent for on and off")
        print(json.dumps(agent_hooks(a.agent_action, a.agent, skill_dir), ensure_ascii=False, indent=2))
        return
    if a.agent_action or a.agent:
        p.error("on|off|status and --agent go with agent-hooks only")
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
    if a.action == "remove":
        for agent in AGENT_FILES:
            if os.path.exists(agent_file(agent)):
                path, data = load_agent_file(agent)
                if strip_agent(agent, data):
                    save_agent_file(path, data)

    cfg = read_json(data_config(), {})
    out["mode"] = cfg.get("hooks", "on") if isinstance(cfg, dict) else "on"
    out["registered_in_settings"] = registered()
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
