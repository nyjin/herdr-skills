"""Find and place worker sessions for start.py, including existing worktrees whose tabs were closed."""
import os
import time

from hpw.adapters import git_cli, herdr_cli
from hpw.start import place as placement
from hpw.state import metadata, owners


class Failed(Exception):
    pass


def now_ms():
    return int(time.time() * 1000)


def current_workers():
    """Fail before changing placement when herdr cannot show the open panes."""
    try:
        return metadata.live()
    except RuntimeError as e:
        raise Failed(f"cannot list worker panes: herdr: {e}") from e


def require_mode(brief):
    if brief["mode"] is None:
        choices = " or ".join(f"- Mode: `{label}`" for label in owners.BRIEF_MODES.values())
        raise Failed(f"{brief['path']}: add {choices} under ## Environment and run again")


def recorded_tab(name, *, tab_of=False):
    """A surviving shell may have changed directories since the launch."""
    if entry := current_workers().get(name):
        if not entry["running"] and (brief := owners.latest(name)):
            require_mode(brief)
            entry = dict(entry, home=brief["home"], mode=brief["mode"], repository=brief["repository"])
        return dict(entry, pane_missing=False)
    _, error = herdr_cli.call("agent", "get", name, timeout=120)
    if error and error != "agent_not_found":
        raise Failed(f"cannot tell whether a herdr agent is named {name} (herdr: {error})")
    if error and (brief := owners.latest(name)):
        if tab_of:
            raise Failed(f"cannot tell the workspace of {name}: its tab is closed")
        require_mode(brief)
        return dict(brief, tab=None, pane_missing=True, tab_missing=True, focused=False)
    raise Failed(f"no tab named {name} is recorded")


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
    by name when the base is its tip, so the new branch's reflog names it (workers.py reads it back), else the commit.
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
    """A read-only launch beside a directory has a Working directory line even when that path later enters Git."""
    if entry["mode"] != "tab-of":
        return entry["mode"] == "worktree"
    brief = owners.latest(entry["name"])
    if brief and os.path.realpath(brief["home"]) == os.path.realpath(entry["home"]):
        return bool(brief["worktree"])
    return bool(owners.main_checkout_of(entry["home"]))


def reopen_place(a, entry):
    """Place a replacement on the same existing worktree or directory under the caller's current space."""
    if a.dir:
        placed = directory_place(a.dir)
    else:
        root = entry.get("repository") or entry["home"]
        if not os.path.isdir(root):
            root = entry["home"]
        placed = placement.reopen(root, a.name, entry["home"])
    return dict(placed, worktree=entry["home"], root=entry.get("repository"), mode=entry.get("mode"))


def recorded_repository(entry, briefs):
    """The original launch directory may have been a short-lived linked checkout.

    Prefer the main repository named in the owner's latest brief for this home.
    For older briefs without a Repository line, ask Git at the current path.
    """
    home = os.path.realpath(entry["home"])
    for brief in reversed(briefs):
        if brief["name"] == entry["name"] and os.path.realpath(brief["worktree"]) == home:
            return brief.get("repository") or owners.main_checkout_of(home)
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


def open_workspaces(home):
    """The worktree can be open as a workspace or only as a tab."""
    result, error = herdr_cli.call("worktree", "list", "--cwd", owners.main_checkout_of(home) or home)
    if error:
        raise Failed(f"cannot locate the worktree {home}: herdr: {error}")
    return {w.get("open_workspace_id") for w in result["worktrees"]
            if os.path.realpath(w.get("path") or "/") == os.path.realpath(home)}


def place_beside(a):
    """The place of the recorded tab a new tab joins (--tab-of) or replaces (--replace)."""
    entry = a.old_tab
    select_home(a, entry)
    if a.replace and entry.get("pane_missing"):
        return reopen_place(a, entry)
    if not entry.get("workspace"):
        raise Failed(f"cannot tell the workspace of {entry['name']}: its pane {entry.get('pane')} is gone")
    kind = "workspace" if entry["mode"] == "worktree" and entry["workspace"] in open_workspaces(entry["home"]) else "tab"
    return {"placement": "tab-of" if a.tab_of else kind, "space": entry["workspace"],
            "workspace": entry["workspace"], "why": "beside " + (a.tab_of or a.name), "since": now_ms(),
            "worktree": entry["home"], "root": entry.get("repository"), "mode": entry.get("mode")}


def directory_place(directory):
    since = now_ms()
    placed = placement.where(directory)
    return dict(placed, since=since, workspace=placed["space"])


def place(a, start):
    try:
        if a.tab_of or a.replace:
            return place_beside(a)
        if a.dir:
            return directory_place(a.dir)
        return placement.add(a.root, a.label or a.name, a.branch, base=start, existing=a.existing, path=a.path)
    except placement.PlaceError as e:
        raise Failed(str(e).strip() or "worker placement failed") from e
