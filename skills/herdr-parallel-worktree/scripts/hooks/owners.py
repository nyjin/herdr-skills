"""Who owns a path, for herdr-parallel-worktree's hooks:
  ("worker", name, worktree)    a worktree of an open run in DATA_DIR/runs.json (any repository)
  ("main-checkout", None, top)  the main checkout of the writer's own repository
  ("none", None, worktree)      a linked worktree of the writer's repository that no worker owns
  None                          anything else (outside git, other repositories): out of scope
Nothing here raises: an unreadable runs.json is [], a failed git call is unknown, and the hooks fail open on it.
"""
import collections
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import tabs  # noqa: E402

Checkout = collections.namedtuple("Checkout", "git_dir common_dir top")   # absolute, as git prints them


def runs_path(env):
    return os.path.join(tabs.data_dir(env), "runs.json")


def read_open_runs(path, realpath=os.path.realpath):
    """Open runs from runs.json with their worktree paths resolved. Never raises: anything unreadable is []."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return []
    if not isinstance(data, list):
        return []
    runs = []
    for r in data:
        if isinstance(r, dict) and r.get("state") == "open" \
                and isinstance(r.get("name"), str) and isinstance(r.get("worktree"), str):
            runs.append(dict(r, worktree=realpath(r["worktree"])))
    return runs


def inside(path, top):
    """True if `path` is `top` or below it, on a path-component boundary (/w/a does not contain /w/ab)."""
    top = top.rstrip(os.sep) or os.sep
    return path == top or path.startswith(top if top == os.sep else top + os.sep)


def nested_root(path, home):
    """The root of a linked worktree (a directory with a `.git` file) nested inside `home` that holds `path`, or
    None; stat calls only, no git."""
    d = path if os.path.isdir(path) else os.path.dirname(path)
    while d != home and inside(d, home):
        if os.path.isfile(os.path.join(d, ".git")):
            return d
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    return None


def git(args, timeout=2):
    """stdout of `git --no-optional-locks <args>`, or None on any failure."""
    try:
        r = subprocess.run(["git", "--no-optional-locks", *args], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def parse_worktree_list_z(data):
    """Entries of `git worktree list --porcelain -z`: [{"path", "bare", "prunable"}], in git's order."""
    entries, cur = [], None
    for field in data.split("\0"):
        if not field:            # an empty field ends a record
            if cur:
                entries.append(cur)
            cur = None
            continue
        key, _, value = field.partition(" ")
        if key == "worktree":
            if cur:
                entries.append(cur)
            cur = {"path": value, "bare": False, "prunable": False}
        elif cur is not None and key in ("bare", "prunable"):
            cur[key] = True
    if cur:
        entries.append(cur)
    return entries


def nearest_dir(path):
    d = path
    while not os.path.isdir(d):
        parent = os.path.dirname(d)
        if parent == d:
            return None
        d = parent
    return d


def probe(path, git=git):
    """The Checkout holding `path` (a file, or a directory that need not exist yet); None if unknown."""
    d = nearest_dir(path)
    out = git(["-C", d, "rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir",
               "--show-toplevel"]) if d else None
    lines = (out or "").splitlines()
    return Checkout(*lines) if len(lines) == 3 else None


def worktree_list(path, git=git, realpath=os.path.realpath):
    """Worktrees of the repository holding `path`, paths resolved; [] if unknown."""
    d = nearest_dir(path)
    out = git(["-C", d, "worktree", "list", "--porcelain", "-z"]) if d else None
    entries = parse_worktree_list_z(out or "")
    for e in entries:
        e["path"] = realpath(e["path"])
    return entries


def main_checkout_of(path, git=git, realpath=os.path.realpath):
    """The main checkout of the repository holding `path`; None for a bare repository or when unknown. git's first
    worktree is checked: for a --separate-git-dir repository it lists the git directory."""
    here = probe(path, git)
    if here and here.git_dir == here.common_dir:
        return realpath(here.top)
    entries = worktree_list(path, git, realpath)
    if not entries or entries[0]["bare"]:
        return None
    cand = entries[0]["path"]
    check = probe(cand, git) if os.path.isdir(cand) else None
    if check and check.git_dir == check.common_dir and realpath(check.top) == cand:
        return cand
    return None


def run_owning(path, runs):
    """The open run whose worktree holds `path` (the longest one when worktrees nest), or None."""
    best = None
    for r in runs:
        if inside(path, r["worktree"]) and (best is None or len(r["worktree"]) > len(best["worktree"])):
            best = r
    return best


def owner_of(path, runs, probe, writer_common, writer_main, realpath=os.path.realpath):
    """Owner of `path` (module doc). runs.json comes before git, so a submodule in a worker's worktree is the
    worker's. writer_common/writer_main (resolved) bound the scope to the writer's repository."""
    path = realpath(os.path.normpath(path))
    r = run_owning(path, runs)
    if r:
        return ("worker", r["name"], r["worktree"])
    found = probe(path)
    if not found:
        return None
    top, common = realpath(found.top), realpath(found.common_dir)
    if found.git_dir != found.common_dir:        # a linked worktree
        return ("none", None, top) if writer_common and common == writer_common else None
    if writer_main and top == writer_main:       # the writer's own main checkout
        return ("main-checkout", None, top)
    return None
