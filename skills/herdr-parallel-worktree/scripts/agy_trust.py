#!/usr/bin/env python3
"""agy's folder trust for the worktrees the skill makes: `trustedWorkspaces` in $HERDR_PW_AGY_SETTINGS (default
~/.gemini/antigravity-cli/settings.json). agy asks to trust every new path, also under a trusted repository.

Usage: agy_trust.py remove PATH
       agy_trust.py --help | -h
Take PATH out of trustedWorkspaces at cleanup (matching the resolved path). start.py adds a worktree it has
just made. Changes are locked and atomic, keep every other key, and back up the file once.

Exit 0: --help or -h prints this contract to stdout. remove prints JSON on stdout, {"removed": true} if the
entry was removed, {"removed": false} if absent (including when the settings file does not exist).
Exit 1: invalid usage, or a failure reading, validating or writing settings; stderr describes the
error. A file that is not a JSON object, or whose trustedWorkspaces is not a list, is left untouched.
"""
import contextlib
import fcntl
import json
import os
import shutil
import sys
import tempfile


class AgyTrustError(Exception):
    pass


def settings_path(env=None):
    env = os.environ if env is None else env
    return env.get("HERDR_PW_AGY_SETTINGS") or os.path.expanduser("~/.gemini/antigravity-cli/settings.json")


def _load(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        raise AgyTrustError(f"cannot read {path}: {e}") from e
    if not isinstance(data, dict):
        raise AgyTrustError(f"{path} is not a JSON object")
    trusted = data.get("trustedWorkspaces", [])
    if not isinstance(trusted, list):
        raise AgyTrustError(f"{path}: trustedWorkspaces is not a list")
    return data


def _save(path, data):
    backup = path + ".herdr-pw.bak"
    if os.path.exists(path) and not os.path.exists(backup):
        shutil.copy2(path, backup)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".settings-", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


@contextlib.contextmanager
def _locked(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".herdr-pw.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def readable():
    """Raise AgyTrustError when the settings file exists but add() could not change it."""
    _load(settings_path())


def add(path):
    """Trust `path` in agy. Returns True when this call added it, False when it was already trusted."""
    settings = settings_path()
    with _locked(settings):
        data = _load(settings)
        data = {} if data is None else data
        trusted = data.get("trustedWorkspaces", [])
        if path in trusted:
            return False
        data["trustedWorkspaces"] = trusted + [path]
        _save(settings, data)
        return True


def remove(path):
    """Take `path` out of agy's trusted workspaces, as given or resolved (start.py adds the path place.py gave).
    Returns whether it was there."""
    settings = settings_path()
    if not os.path.exists(settings):   # nothing trusted: no folder or lock file is made for it
        return False
    with _locked(settings):
        data = _load(settings)
        trusted = (data or {}).get("trustedWorkspaces", [])
        kept = [p for p in trusted if not isinstance(p, str) or os.path.realpath(p) != os.path.realpath(path)]
        if len(kept) == len(trusted):
            return False
        data["trustedWorkspaces"] = kept
        _save(settings, data)
        return True


def main(argv):
    if argv in (["--help"], ["-h"]):
        print(__doc__.strip())
        return 0
    if len(argv) != 2 or argv[0] != "remove":
        print(__doc__.strip(), file=sys.stderr)
        return 1
    try:
        print(json.dumps({"removed": remove(argv[1])}))
    except (AgyTrustError, OSError) as e:
        print(f"{argv[1]} stays in agy's trusted workspaces: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
