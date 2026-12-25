#!/usr/bin/env python3
"""The skill's config: one schema (references/config.schema.json) read from three layers and merged in this order:
built-in (the skill's assets/config.json), user (DATA_DIR/config.json) and repository
(DATA_DIR/repos/<key>/config.json, <key> the repository's main checkout path with every character outside
[A-Za-z0-9] replaced by -). A missing user or repository file is an empty layer.

Usage:
  config.py show [--root CHECKOUT]   print the merged config as JSON (without --root: no repository layer), with
                                     `files`: each layer's path (built-in, user and repository, with files.repository
                                     null when no repository is selected). An invalid layer exits 1, naming its file
                                     and key.

Events: pre-start (run only), post-start and pre-cleanup (run, prompt or prompt_file). The output includes agents,
defaultAgent, hooks, events, initialized and files. Exit 0 on success, 2 for invalid arguments.

DATA_DIR is ${HERDR_SKILLS_DATA_HOME:-~/.local/share/herdr-skills}/herdr-parallel-worktree.
"""
import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "hooks"))
import owners  # noqa: E402
import tabs  # noqa: E402

BUILT_IN = os.path.join(os.path.dirname(HERE), "assets", "config.json")
AGENTS = ("claude", "codex", "agy")
AGENT_KEYS = ("args", "model", "effort")
EVENTS = {"pre-start": ("run",), "post-start": ("run", "prompt"), "pre-cleanup": ("run", "prompt")}
ACTIONS = ("run", "prompt", "prompt_file")
STEP_KEYS = ("name", "skip") + ACTIONS
LAYER_KEYS = {"built-in": ("agents", "defaultAgent", "hooks", "events"),
              "user": ("agents", "defaultAgent", "hooks", "events"),
              "repository": ("agents", "defaultAgent", "events", "initialized")}


class ConfigError(ValueError):
    pass


def main_checkout(path):
    """The main checkout of the repository holding `path`, or None (outside git, or a bare repository)."""
    return owners.main_checkout_of(path) if path and os.path.isdir(path) else None


def repo_config_path(main):
    return os.path.join(tabs.data_dir(), "repos", re.sub(r"[^A-Za-z0-9]", "-", main), "config.json")


def read_json(path):
    """The file's object; {} when it is missing."""
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        raise ConfigError(f"cannot read it: {e}") from e
    if not isinstance(raw, dict):
        raise ConfigError("the config must be a JSON object")
    return raw


def known(keys, allowed, where):
    bad = sorted(set(keys) - set(allowed))
    if bad:
        raise ConfigError(f"{where}unknown key {', '.join(bad)} (known here: {', '.join(allowed)})")


def strings(value, where):
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ConfigError(f"{where} must be an array of strings")


def check_agent(name, entry):
    if name not in AGENTS:
        raise ConfigError(f"agents.{name}: unknown agent (known: {', '.join(AGENTS)})")
    if not isinstance(entry, dict):
        raise ConfigError(f"agents.{name} must be an object")
    known(entry, AGENT_KEYS, f"agents.{name}: ")
    strings(entry.get("args", []), f"agents.{name}.args")
    for key in ("model", "effort"):
        optional_string(entry.get(key), f"agents.{name}.{key}")


def optional_string(value, where):
    if value is not None and not isinstance(value, str):
        raise ConfigError(f"{where} must be a string")


def check_skip(where, step):
    """Whether the step is a skip; ConfigError for a skip that is not true or names no step."""
    if "skip" not in step:
        return False
    if step["skip"] is not True:
        raise ConfigError(f"{where}.skip must be true")
    if not isinstance(step.get("name"), str):
        raise ConfigError(f"{where}: skip needs a name (the step it removes)")
    return True


KINDS = {"run": "run", "prompt": "prompt", "prompt_file": "prompt"}


def non_empty(value):
    return isinstance(value, str) and bool(value)


def step_kind(where, step):
    """The step's kind (run or prompt), or None for a skip without an action; ConfigError for a malformed step."""
    actions = [k for k in ACTIONS if k in step]
    wanted = 0 if check_skip(where, step) and not actions else 1
    if len(actions) != wanted:
        raise ConfigError(f"{where} needs exactly one of run, prompt, prompt_file")
    check_texts(where, step)
    return KINDS[actions[0]] if actions else None


def check_texts(where, step):
    if not all(non_empty(step[k]) for k in set(step) & {"name", *ACTIONS}):
        raise ConfigError(f"{where}: name, run, prompt and prompt_file must be non-empty strings")


def check_step(event, i, step, folder):
    """The step with its prompt_file made absolute against the layer's folder."""
    where = f"events.{event}[{i}]"
    if not isinstance(step, dict):
        raise ConfigError(f"{where} must be an object")
    known(step, STEP_KEYS, f"{where}: ")
    kind = step_kind(where, step)
    if kind and kind not in EVENTS[event]:
        raise ConfigError(f"{where}: {event} allows {' and '.join(EVENTS[event])} steps only")
    out = dict(step, name=step.get("name"))
    if "prompt_file" in step:
        out["prompt_file"] = os.path.join(folder, step["prompt_file"])
    return out


def check_event(event, steps, folder):
    if event not in EVENTS:
        raise ConfigError(f"unknown event {event} (known: {', '.join(EVENTS)})")
    if not isinstance(steps, list):
        raise ConfigError(f"events.{event} must be an array of steps")
    checked = [check_step(event, i, s, folder) for i, s in enumerate(steps)]
    unique_names(event, checked)
    return checked


def unique_names(event, steps):
    """A name names one step of a layer's event: a second one would silently replace the first."""
    names = [s["name"] for s in steps if s["name"]]
    twice = [n for n in names if names.count(n) > 1]
    if twice:
        raise ConfigError(f"events.{event}: step name {twice[0]} appears twice")


def check_events(events, folder):
    if not isinstance(events, dict):
        raise ConfigError("events must be an object")
    return {event: check_event(event, steps, folder) for event, steps in events.items()}


SCALARS = {"defaultAgent": (lambda v: v in AGENTS, f"defaultAgent must be one of {', '.join(AGENTS)}"),
           "hooks": (lambda v: v in ("on", "off"), 'hooks must be "on" or "off"'),
           "initialized": (lambda v: isinstance(v, bool), "initialized must be true or false")}


def check_scalars(raw):
    for key, (valid, message) in SCALARS.items():
        if key in raw and not valid(raw[key]):
            raise ConfigError(message)


def check_layer(layer, raw, folder):
    """The layer's keys checked, its events' prompt_file paths made absolute."""
    known(raw, LAYER_KEYS[layer], "")
    agents = raw.get("agents", {})
    if not isinstance(agents, dict):
        raise ConfigError("agents must be an object")
    for name, entry in agents.items():
        check_agent(name, entry)
    check_scalars(raw)
    return dict(raw, events=check_events(raw.get("events", {}), folder))


def apply_step(steps, step):
    """Add one later layer's step: a step named like an earlier one replaces it in place, or with skip removes it."""
    at = next((i for i, s in enumerate(steps) if step["name"] and s["name"] == step["name"]), len(steps))
    steps[at:at + 1] = [] if step.get("skip") else [step]


def merge(cfg, layer):
    for name, entry in layer.get("agents", {}).items():
        cfg["agents"][name].update(entry)
    cfg.update({k: layer[k] for k in ("defaultAgent", "hooks", "initialized") if k in layer})
    for event, steps in layer["events"].items():
        for step in steps:
            apply_step(cfg["events"][event], step)


def layers(main):
    return [("built-in", BUILT_IN), ("user", os.path.join(tabs.data_dir(), "config.json")),
            ("repository", repo_config_path(main) if main else None)]


def require_built_in():
    if not os.path.isfile(BUILT_IN):
        raise ConfigError(f"{BUILT_IN}: the skill's built-in config is missing: reinstall the skill")


def load(root=None):
    """The merged config for the repository holding `root` (None: no repository layer), with `files` naming each
    layer's file. ConfigError names the invalid file."""
    return load_main(main_checkout(root))


def load_main(main):
    """Merge settings for a main checkout the caller has already verified.

    Cleanup already resolved the selected repository. A second Git lookup during removal could
    lose the repository's mandatory steps if it timed out.
    """
    cfg = {"agents": {a: {"args": [], "model": None, "effort": None} for a in AGENTS}, "defaultAgent": None,
           "hooks": None, "events": {e: [] for e in EVENTS}, "initialized": False, "files": {}}
    require_built_in()
    for layer, path in layers(main):
        cfg["files"][layer] = path
        if path:
            merge(cfg, read_layer(layer, path))
    return cfg


def read_layer(layer, path):
    """The layer's file, checked; ConfigError names the file."""
    try:
        return check_layer(layer, read_json(path), os.path.dirname(path))
    except ConfigError as e:
        raise ConfigError(f"{path}: {e}") from e


def mark_initialized(root):
    """Set `initialized` in the repository layer of `root`'s repository. Returns the file's path when this call set
    it (the one-time notice is due), else None (set before, or no repository)."""
    main = main_checkout(root)
    if not main:
        return None
    path = repo_config_path(main)
    raw = read_json(path)
    if raw.get("initialized") is True:
        return None
    raw["initialized"] = True
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(raw, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(path + ".tmp", path)   # the user may be editing it: never leave half a file
    return path


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("show")
    s.add_argument("--root", metavar="CHECKOUT", help="any checkout of the repository whose layer is read")
    a = p.parse_args(argv)
    try:
        cfg = load(os.path.abspath(a.root) if a.root else None)
    except ConfigError as e:
        print(str(e), file=sys.stderr)
        return 1
    print(json.dumps(cfg, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
