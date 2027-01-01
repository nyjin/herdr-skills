"""Build agent arguments and inline report hooks for a worker."""
import json
import os

from hpw import commands, paths
from hpw.state import config


def agent_argv(agent, cfg, first_line, model=None, effort=None, args=None, settings=None):
    """What follows `--` in `herdr agent start`; without first_line, no instruction (a reopened worker gets its own)."""
    if agent not in config.AGENTS:
        raise config.ConfigError(f"unknown agent {agent} (known: {', '.join(config.AGENTS)})")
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


def claude_settings():
    """Inline JSON for a claude worker's --settings."""
    entry = os.path.join(paths.SCRIPTS, "hooks", "entry.py")
    hook = lambda arg: {"hooks": [{"type": "command", "command": commands.hook(entry, "claude", arg)}]}
    settings = {"hooks": {"SessionStart": [hook("session-start")], "Stop": [hook("stop")],
                          "StopFailure": [hook("stop-failure")],
                          "PreToolUse": [dict(matcher="AskUserQuestion", **hook("pre-tool-use"))]}}
    return json.dumps(settings)
