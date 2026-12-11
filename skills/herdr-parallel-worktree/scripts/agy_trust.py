"""agy's folder trust for worktrees the skill makes: `trustedWorkspaces` in agy's settings file.

agy asks "Do you trust the contents of this project?" for every new path, also under a trusted repository and
with --dangerously-skip-permissions (design doc, section 6; decision 15). start.py adds a worktree it has just
made before starting an agy worker there, and records that it did; runs.py mark-cleaned takes exactly that entry
out again. A path that was already trusted is the user's: it is never added or removed.

The file is $HERDR_PW_AGY_SETTINGS, default ~/.gemini/antigravity-cli/settings.json. Writes are atomic (a
temporary file, then a rename), keep every other key, and back the file up once (settings.json.herdr-pw.bak)
before the skill first changes it. Each change holds an exclusive flock on settings.json.herdr-pw.lock from read to
rename, so two starts, or a start and a cleanup, never lose each other's entry. A file that cannot be read as a JSON object is left untouched: AgyTrustError.
"""
import contextlib
import fcntl
import json
import os
import shutil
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
        raise AgyTrustError(f"cannot read {path}: {e}")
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
    """Take `path` out of agy's trusted workspaces. Returns whether it was there."""
    settings = settings_path()
    with _locked(settings):
        data = _load(settings)
        if not data or path not in data.get("trustedWorkspaces", []):
            return False
        data["trustedWorkspaces"] = [p for p in data["trustedWorkspaces"] if p != path]
        _save(settings, data)
        return True
