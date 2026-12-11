#!/usr/bin/env python3
"""The config's per-agent worker defaults, and the command line each agent is started with.

Usage:
  agents.py check-config     validate DATA_DIR/config.json; on the first run (no file) write the built-in defaults.
                             Prints {"config": path, "first_run": bool}; an invalid file exits 1 with the reason.
  agents.py argv --agent A [--model M] [--effort E] [--arg=X]... [--add-dir D] [--first-line L]
                             the arguments that follow `--` in `herdr agent start ... --kind A`, as a JSON list.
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

- claude: ARGS [--model M] [--effort E] [--add-dir BRIEFS] -- LINE. The brief lives in BRIEFS, outside the
  worktree, and so do the reports a dispatched worker writes there; --add-dir lets the worker read and write
  there whatever its permission settings. Arguments that bypass permissions (--dangerously-skip-permissions,
  --permission-mode bypassPermissions or --permission-mode=bypassPermissions) reach BRIEFS without it, and for
  them --add-dir only adds a stop: Claude Code asks whether to trust a directory added with --add-dir that
  workspace trust does not cover, bypassing does not skip that question, and its default answer, "No, exit",
  closes the worker. So --add-dir is left out under bypass. The `--` ends --add-dir's list of values, or the
  first line would be swallowed as another directory.
- codex: ARGS [-m M] [-c model_reasoning_effort=E] LINE. Never --add-dir: --approve-for-me already reads a brief
  outside the workspace without asking.
- agy: ARGS [--model M] [--effort E] -i LINE. Never --add-dir: the added folder becomes agy's first workspace
  (its hooks' cwd), not the worktree.
"""
import argparse
import json
import os
import sys

AGENTS = ("claude", "codex", "agy")
DEFAULT_ARGS = {"claude": ["--permission-mode", "auto"], "codex": ["--approve-for-me"], "agy": []}
DEFAULT_CONFIG = {"agents": {a: {"args": list(DEFAULT_ARGS[a])} for a in AGENTS}, "defaultAgent": "claude",
                  "hooks": "on"}
TOP_KEYS = ("agents", "defaultAgent", "hooks", "dispatchSkills", "workerArgs")
AGENT_KEYS = ("args", "model", "effort")
BYPASS = {
    "claude": ("--dangerously-skip-permissions", "--permission-mode=bypassPermissions"),
    "codex": ("--yolo", "--dangerously-bypass-approvals-and-sandbox"),
    "agy": ("--dangerously-skip-permissions",),
}


class ConfigError(ValueError):
    pass


def data_dir(env=os.environ):
    base = env.get("HERDR_SKILLS_DATA_HOME") or os.path.expanduser("~/.local/share/herdr-skills")
    return os.path.join(base, "herdr-parallel-worktree")


def config_path(env=os.environ):
    return os.path.join(data_dir(env), "config.json")


def briefs_dir(env=os.environ):
    return os.path.join(data_dir(env), "briefs")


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


def bypasses(agent, args):
    """Whether these arguments make the agent skip permission checks."""
    if any(a in BYPASS.get(agent, ()) for a in args):
        return True
    return agent == "claude" and any(a == "--permission-mode" and b == "bypassPermissions"
                                     for a, b in zip(args, args[1:]))


def agent_argv(agent, cfg, first_line, model=None, effort=None, args=None, add_dir=None, settings=None):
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
    if add_dir and not bypasses(agent, args):
        out += ["--add-dir", add_dir]
    return out + (["--", first_line] if first_line is not None else [])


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
    s.add_argument("--add-dir")
    s.add_argument("--first-line")
    a = p.parse_args(argv)
    if a.cmd == "check-config":
        return cmd_check_config()
    try:
        cfg = load_config(config_path())
        print(json.dumps(agent_argv(a.agent or cfg["defaultAgent"], cfg, a.first_line, model=a.model,
                                    effort=a.effort, args=a.arg, add_dir=a.add_dir)))
    except ConfigError as e:
        print(f"{config_path()}: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
