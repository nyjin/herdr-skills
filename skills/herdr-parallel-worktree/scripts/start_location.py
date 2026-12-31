"""Find and place worker sessions for start.py, including existing worktrees whose tabs were closed."""
import json
import os
import subprocess
import sys
import time

import git_cli
import herdr_cli
import metadata
import tabs
from hooks import owners

HERE = os.path.dirname(os.path.abspath(__file__))
MISSING_LOCATION = ("pane_not_found", "tab_not_found", "workspace_not_found")


class Failed(Exception):
    pass


def now_ms():
    return int(time.time() * 1000)


def script(name):
    return os.path.join(HERE, name)


def run(cmd, env=None):
    p = subprocess.run(cmd, capture_output=True, text=True, env=env, check=False)
    return p.returncode, p.stdout.strip(), p.stderr.strip()


def location_of(kind, identifier):
    """Read a pane or tab, allowing only an explicit missing-location error."""
    if not identifier:
        return {}
    info, err = herdr_cli.call(kind, "get", identifier, timeout=120)
    if err and err not in MISSING_LOCATION:
        raise Failed(f"cannot tell the worker's {kind} {identifier}: herdr: {err}")
    return (info or {}).get(kind) or {}


def recorded_tab(name):
    """The registry entry at its current pane's location, or its last recorded location if closed."""
    entry = tabs.get(name)
    if not entry:
        raise Failed(f"no tab named {name} is recorded in {tabs.registry_path()}")
    pane = location_of("pane", entry.get("pane"))
    entry = dict(entry, tab=pane.get("tab_id") or entry.get("tab"),
                 workspace=pane.get("workspace_id"), tokens=metadata.decode(pane.get("tokens") or {}),
                 agent_status=pane.get("agent_status"), focused=bool(pane.get("focused")), pane_missing=not pane)
    if not pane:
        tab = location_of("tab", entry["tab"])
        entry["tab_missing"] = tab.get("label") != name
        entry["focused"] = bool(tab.get("focused")) and not entry["tab_missing"]
    return entry


def close_if_labelled(tab, name):
    """Close the tab only while it carries the worker's label: after a herdr restart its id may name another tab.
    Whether it was closed."""
    info, _ = herdr_cli.call("tab", "get", tab, timeout=120)
    if ((info or {}).get("tab") or {}).get("label") == name:
        return herdr_cli.call("tab", "close", tab, timeout=120)[1] is None
    return False


def home_branch(home):
    rc, branch, err = git_cli.run(["symbolic-ref", "--short", "-q", "HEAD"], cwd=home)
    if rc is None:
        raise Failed(err)
    branch = branch.strip()
    return branch if rc == 0 and branch else None


def resolve_source(a):
    """(base commit, start point) for worktree mode, read from the checkout ROOT. The start point is ROOT's branch
    by name when the base is its tip, so the new branch's reflog names it (runs.py reads it back), else the commit.
    With --existing, base is the existing branch's tip and the start point is None."""
    if a.existing:   # the branch's tip: what the worker starts from
        rc, base, err = git_cli.run(["rev-parse", "--verify", "--quiet", f"refs/heads/{a.branch}"], cwd=a.root)
        if rc != 0:
            raise Failed(f"branch {a.branch} does not exist in {a.root}")
        return base.strip(), None
    rc, base, err = git_cli.run(["rev-parse", "--verify", "--quiet", f"{a.base}^{{commit}}"], cwd=a.root)
    if rc != 0:
        raise Failed(f"cannot resolve --base {a.base} in {a.root}: {err.strip() or 'not a commit'}")
    base = base.strip()
    branch = home_branch(a.root)
    tip = None
    if branch:
        rc, tip, err = git_cli.run(["rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"], cwd=a.root)
        if rc is None:
            raise Failed(err)
        tip = tip.strip()
    return base, (branch if base == tip else base)


def checked_out_base(home):
    """The commit the newly checked-out worktree actually starts from."""
    rc, tip, err = git_cli.run(["rev-parse", "--verify", "HEAD"], cwd=home)
    if rc != 0:
        raise Failed(f"cannot read the starting commit in {home}: {err.strip()}")
    return tip.strip()


def in_a_worktree(entry):
    """Whether the recorded tab works in a worker's worktree: only a --root worker and the tabs beside it carry the
    repository root; a --dir worker and a tab beside one do not."""
    return entry.get("mode") == "worktree" or (entry.get("mode") != "dir" and bool(entry.get("root")))


def reopen_place(a, entry):
    """Place a replacement on the same existing worktree or directory under the caller's current space."""
    if a.dir:
        args = ["where", "--dir", a.dir]
    else:
        root = entry.get("root") or entry["home"]
        if not os.path.isdir(root):
            root = entry["home"]
        args = ["reopen", "--root", root, "--name", a.name, "--worktree", entry["home"]]
    placed = call_place(args)
    return dict(placed, worktree=entry["home"], root=entry.get("root"), mode=entry.get("mode"))


def recorded_repository(entry, briefs):
    """The original launch directory may have been a short-lived linked checkout.

    Prefer the main repository named in the owner's latest brief for this home.
    Older briefs without a Repository line can still use the recorded root.
    """
    home = os.path.realpath(entry["home"])
    for brief in reversed(briefs):
        if brief["name"] == entry["name"] and os.path.realpath(brief["worktree"]) == home:
            return brief.get("repository") or entry.get("root") or home
    return None


def require_owner(entry):
    """A path can be recycled after cleanup. Check both the linked checkout and the name on this branch."""
    home = os.path.realpath(entry["home"])
    # Query the original repository. A different clone can have the same path and branch.
    # The first entry is the main checkout, never a worker worktree.
    briefs = owners.worktree_briefs()
    repo = recorded_repository(entry, briefs)
    worktrees = owners.worktree_list(repo) if repo else []
    branch = next((w["branch"] for w in worktrees[1:] if w["path"] == home), None)
    matching = owners.naming(briefs, home, branch)
    if owners.main_name(matching) != entry["name"]:
        raise Failed(f"{home}: that worktree now belongs to another worker or is gone; "
                     "use --existing to reopen a cleaned worker")
    return branch


def select_home(a, entry):
    """Only a worktree owner receives a writable home on replacement.

    A read-only companion can still sit beside an owner during a detached checkout.
    Directory workers never acquire ownership of a Git checkout at their path.
    """
    if not os.path.isdir(entry["home"]):
        raise Failed(f"recorded working directory {entry['home']} does not exist")
    if a.replace and entry.get("mode") not in ("tab-of", "dir"):
        a.branch = require_owner(entry)
    elif not in_a_worktree(entry):   # its brief must not name the directory as a worktree
        a.dir = entry["home"]
    else:
        a.branch = home_branch(entry["home"])


def place_beside(a):
    """The place of the recorded tab a new tab joins (--tab-of) or replaces (--replace)."""
    entry = recorded_tab(a.tab_of or a.name)
    a.old_tab = entry if a.replace else None
    select_home(a, entry)
    if a.replace and entry["pane_missing"]:
        return reopen_place(a, entry)
    if not entry.get("workspace"):
        raise Failed(f"cannot tell the workspace of {entry['name']}: its pane {entry.get('pane')} is gone")
    return {"placement": "tab-of" if a.tab_of else entry.get("placement"), "space": entry["workspace"],
            "workspace": entry["workspace"], "why": "beside " + (a.tab_of or a.name), "since": now_ms(),
            "worktree": entry["home"], "root": entry.get("root"), "mode": entry.get("mode")}


def place_args(a, start):
    if a.dir:
        return ["where", "--dir", a.dir]
    args = ["worktree", "--root", a.root, "--name", a.label or a.name, "--branch", a.branch]
    args += ["--existing"] if a.existing else ["--base", start]
    args += ["--path", a.path] if a.path else []
    return args


def call_place(args):
    """Get a placement from place.py, preserving its error and placement timestamp."""
    since = now_ms()
    rc, out, err = run([sys.executable, script("place.py"), *args])
    if rc != 0:
        raise Failed(err or "place.py failed")
    placed = json.loads(out)
    placed.setdefault("since", since)
    placed.setdefault("workspace", placed.get("space"))
    return placed


def place(a, start):
    if a.tab_of or a.replace:
        return place_beside(a)
    return call_place(place_args(a, start))
