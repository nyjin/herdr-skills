#!/usr/bin/env python3
"""The config's per-agent worker defaults, and the command line each agent is started with.

Usage:
  agents.py check-config     validate DATA_DIR/config.json; on the first run (no file) write the built-in defaults.
                             Prints {"config": path, "first_run": bool}; an invalid file exits 1 with the reason.
  agents.py argv --agent A [--model M] [--effort E] [--arg=X]... [--first-line L] [--worker N --pane P]
                             the arguments that follow `--` in `herdr agent start ... --kind A`, as a JSON list.
                             --worker (resume.md: a worker started again in pane P) also arms its turn-end reports:
                             claude gets --settings with its report hooks (DATA_DIR/settings/N.json), and the
                             worker's entry in DATA_DIR/agents.json gets the new pane and a fresh start marker
                             window, so the resumed session's SessionStart hook is taken as the worker's own.
                             --arg (repeatable) replaces the agent's configured args for this call; write it as
                             --arg=VALUE, since a value starting with "-" is otherwise read as an option.

DATA_DIR is ${HERDR_SKILLS_DATA_HOME:-~/.local/share/herdr-skills}/herdr-parallel-worktree. The config:

  {"agents": {"claude": {"args": [...], "model": "...", "effort": "..."}, "codex": {...}, "agy": {...}},
   "defaultAgent": "claude", "hooks": "on" | "off", "dispatchSkills": [...], "workerArgs": [...]}

Every key is optional. An agent without "args" gets the built-in default (DEFAULT_ARGS); without "model" or
"effort" it starts on its own default. "workerArgs" is the key of earlier versions: claude's args when
agents.claude.args is absent, so an existing config starts workers exactly as before. A value the orchestrator
passes (--model, --effort, --arg) replaces the configured one for that worker only.

How each agent is started (the measurements are in the design doc, sections 5.5 and 6):

- claude: ARGS [--model M] [--effort E] [--settings FILE] -- LINE. No --add-dir, although the brief lives outside
  the worktree: Claude Code asks whether to trust a folder added with --add-dir that it has never trusted (default
  answer "No, exit"; bypassing does not skip it), and herdr reports that dialog as `idle` (live check, 2026-12-12).
  In auto mode claude reads the brief and writes reports outside its workspace without asking, and bypassing
  arguments reach them anyway. An --arg the orchestrator passes still goes through as given.
- codex: ARGS [-m M] [-c model_reasoning_effort=E] LINE. Never --add-dir: --approve-for-me already reads a brief
  outside the workspace without asking.
- agy: ARGS [--model M] [--effort E] -i LINE. Never --add-dir: the added folder becomes agy's first workspace
  (its hooks' cwd), not the worktree.
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tabs  # noqa: E402

MARKER_WINDOW_MS = 40000   # herdr agent start waits up to 20 s; the SessionStart hook comes within that

AGENTS = ("claude", "codex", "agy")
DEFAULT_ARGS = {"claude": ["--permission-mode", "auto"], "codex": ["--approve-for-me"], "agy": []}
DEFAULT_CONFIG = {"agents": {a: {"args": list(DEFAULT_ARGS[a])} for a in AGENTS}, "defaultAgent": "claude",
                  "hooks": "on"}
TOP_KEYS = ("agents", "defaultAgent", "hooks", "dispatchSkills", "workerArgs")
AGENT_KEYS = ("args", "model", "effort")


class ConfigError(ValueError):
    pass


def data_dir(env=os.environ):
    base = env.get("HERDR_SKILLS_DATA_HOME") or os.path.expanduser("~/.local/share/herdr-skills")
    return os.path.join(base, "herdr-parallel-worktree")


def config_path(env=os.environ):
    return os.path.join(data_dir(env), "config.json")


def _strings(value, key):
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ConfigError(f"{key} must be an array of strings")
    return list(value)


def _optional_string(value, key):
    if value is not None and not isinstance(value, str):
        raise ConfigError(f"{key} must be a string")
    return value


def load_config(path):
    """The config with every default filled in. A missing file gives the defaults; anything invalid raises
    ConfigError naming the key."""
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
    except FileNotFoundError:
        raw = {}
    except (OSError, ValueError) as e:
        raise ConfigError(f"cannot read {path}: {e}")
    if not isinstance(raw, dict):
        raise ConfigError("the config must be a JSON object")
    unknown = sorted(set(raw) - set(TOP_KEYS))
    if unknown:
        raise ConfigError(f"unknown key {', '.join(unknown)} (known: {', '.join(TOP_KEYS)})")
    given = raw.get("agents", {})
    if not isinstance(given, dict):
        raise ConfigError("agents must be an object")
    for name, entry in given.items():
        if name not in AGENTS:
            raise ConfigError(f"agents.{name}: unknown agent (known: {', '.join(AGENTS)})")
        if not isinstance(entry, dict):
            raise ConfigError(f"agents.{name} must be an object")
        bad = sorted(set(entry) - set(AGENT_KEYS))
        if bad:
            raise ConfigError(f"agents.{name}: unknown key {', '.join(bad)} (known: {', '.join(AGENT_KEYS)})")
    legacy = _strings(raw["workerArgs"], "workerArgs") if "workerArgs" in raw else None
    out = {"agents": {}}
    for name in AGENTS:
        entry = given.get(name, {})
        if "args" in entry:
            args = _strings(entry["args"], f"agents.{name}.args")
        elif name == "claude" and legacy is not None:
            args = legacy
        else:
            args = list(DEFAULT_ARGS[name])
        out["agents"][name] = {"args": args,
                               "model": _optional_string(entry.get("model"), f"agents.{name}.model"),
                               "effort": _optional_string(entry.get("effort"), f"agents.{name}.effort")}
    out["defaultAgent"] = raw.get("defaultAgent", "claude")
    if out["defaultAgent"] not in AGENTS:
        raise ConfigError(f"defaultAgent must be one of {', '.join(AGENTS)}")
    out["hooks"] = raw.get("hooks", "on")
    if out["hooks"] not in ("on", "off"):
        raise ConfigError('hooks must be "on" or "off"')
    out["dispatchSkills"] = _strings(raw["dispatchSkills"], "dispatchSkills") if "dispatchSkills" in raw else None
    return out


def agent_argv(agent, cfg, first_line, model=None, effort=None, args=None, settings=None):
    """What follows `--` in `herdr agent start ... --kind <agent>`. Without first_line the instruction is left out
    (resume appends its own arguments)."""
    if agent not in AGENTS:
        raise ConfigError(f"unknown agent {agent} (known: {', '.join(AGENTS)})")
    conf = cfg["agents"][agent]
    args = list(conf["args"] if args is None else args)
    model = model or conf["model"]
    effort = effort or conf["effort"]
    out = list(args)
    if agent == "codex":
        out += (["-m", model] if model else []) + (["-c", f"model_reasoning_effort={effort}"] if effort else [])
        return out + ([first_line] if first_line is not None else [])
    out += (["--model", model] if model else []) + (["--effort", effort] if effort else [])
    if agent == "agy":
        return out + (["-i", first_line] if first_line is not None else [])
    if settings:
        out += ["--settings", settings]
    return out + (["--", first_line] if first_line is not None else [])


def claude_settings(name):
    """DATA_DIR/settings/<name>.json: the report hooks of a claude worker, passed with --settings (they run beside
    the user's own hooks; the user's settings are not touched)."""
    report = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hooks", "report.py")
    hook = lambda arg: {"hooks": [{"type": "command", "command": f'python3 -S "{report}" --agent claude {arg}'}]}  # noqa
    settings = {"hooks": {"SessionStart": [hook("session-start")], "Stop": [hook("stop")],
                          "StopFailure": [hook("stop-failure")],
                          "PreToolUse": [dict(matcher="AskUserQuestion", **hook("ask"))]}}
    path = os.path.join(tabs.data_dir(), "settings", f"{name}.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(settings, f, indent=2)
        f.write("\n")
    return path


def arm_worker(name, agent, pane):
    """A worker started again (resume): its registry entry gets the new pane and an open start marker window."""
    now = int(time.time() * 1000)
    entry = tabs.get(name) or {"name": name, "mode": "worktree",
                               "result_path": os.path.join(tabs.data_dir(), "results", f"{name}.md")}
    entry.update(agent=agent, pane=pane, session=None, hooks_live=None, started_at=now,
                 marker_until=now + MARKER_WINDOW_MS, background=False)
    tabs.record(entry)


def cmd_check_config(env=os.environ):
    path = config_path(env)
    first = not os.path.exists(path)
    try:
        if first:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(DEFAULT_CONFIG, f, indent=2)
                f.write("\n")
        load_config(path)
    except (ConfigError, OSError) as e:
        print(f"{path}: {e}", file=sys.stderr)
        return 1
    print(json.dumps({"config": path, "first_run": first}))
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check-config")
    s = sub.add_parser("argv")
    s.add_argument("--agent", choices=AGENTS, help="default: the config's defaultAgent")
    s.add_argument("--model")
    s.add_argument("--effort")
    s.add_argument("--arg", action="append", help="replaces the configured args; write --arg=VALUE")
    s.add_argument("--first-line")
    s.add_argument("--worker", metavar="N", help="a resumed worker: arm its turn-end reports (needs --pane)")
    s.add_argument("--pane", metavar="P", help="with --worker: the pane it starts in")
    a = p.parse_args(argv)
    if a.cmd == "argv" and bool(a.worker) != bool(a.pane):
        p.error("--worker and --pane go together")
    if a.cmd == "check-config":
        return cmd_check_config()
    try:
        cfg = load_config(config_path())
        agent = a.agent or cfg["defaultAgent"]
        settings = None
        if a.worker:
            arm_worker(a.worker, agent, a.pane)
            settings = claude_settings(a.worker) if agent == "claude" else None
        print(json.dumps(agent_argv(agent, cfg, a.first_line, model=a.model, effort=a.effort, args=a.arg,
                                    settings=settings)))
    except ConfigError as e:
        print(f"{config_path()}: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
