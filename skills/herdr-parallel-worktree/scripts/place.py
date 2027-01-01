#!/usr/bin/env python3
"""Place a worker under its repository's herdr space, or as a tab in this session's space.

Usage:
  place.py where --dir DIR
  place.py worktree --root ROOT --name N --branch B (--base SHA | --existing) [--path P]
  place.py reopen --root ROOT --name N --worktree WT

The space comes from scripts/hooks/spaces.py; with none, the worker is a tab in $HERDR_WORKSPACE_ID. herdr never
makes a new top-level space.
- where: only decide, for a worker without a worktree in DIR.
- worktree: decide and create the worktree: `herdr worktree create` for placement "workspace", else `git worktree
  add` at --path or herdr's default path. A registered worktree whose directory is gone is pruned first.
- reopen: give the existing worktree WT its workspace back (placement "workspace"); a tab has nothing to open.

Prints JSON: {"placement": "workspace"|"tab", "space", "why", "root_tab", "root_pane"}, plus "workspace" (where the
worker's tab goes), "worktree" and "since" (ms, just before herdr or git acted) for worktree and reopen.
"root_tab"/"root_pane" name a workspace herdr just made, else null. Exits 1 with the reason on stderr, and nothing
overwritten, on an existing branch with --base (a missing one with --existing), an occupied path, or a failed git
or herdr call (including an untrusted repository). Exits 0 on success, 2 for invalid arguments.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "hooks"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import git_cli  # noqa: E402
import herdr_cli  # noqa: E402
import owners  # noqa: E402
import spaces  # noqa: E402


class PlaceError(Exception):
    """Placement failed before the worker could start."""


def toplevel(path):
    rc, out, err = git_cli.run(["rev-parse", "--show-toplevel"], cwd=path)
    if rc is None:
        raise PlaceError(err)
    return out.strip() if rc == 0 else None


def now_ms():
    return int(time.time() * 1000)


def current():
    ws = os.environ.get("HERDR_WORKSPACE_ID")
    if not ws:
        raise PlaceError("HERDR_WORKSPACE_ID is not set: this is not a session inside a herdr workspace")
    return ws


def decide(root, cur):
    """(placement, space, why) for a worktree of the repository at root."""
    space, why = spaces.repo_space(root, cur, lambda args: herdr_cli.reply(args)[0])
    if why == "herdr-error":
        raise PlaceError(f"herdr could not tell which space {root} belongs under (herdr worktree list / workspace get failed)")
    return ("workspace", space, why) if space else ("tab", cur, why)


def repo_name(root):
    listed = (herdr_cli.reply(["worktree", "list", "--cwd", root])[0] or {}).get("result") or {}
    name = (listed.get("source") or {}).get("repo_name")
    if isinstance(name, str) and name:
        return name
    rc, common, _ = git_cli.run(["rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=root)
    return os.path.basename(os.path.dirname(common.strip())) if rc == 0 else os.path.basename(root)


def default_path(root, branch):
    """herdr's default worktree path: ~/.herdr/worktrees/<repo>/<branch, "/" as "-">."""
    return os.path.join(owners.herdr_worktrees(repo_name(root)), branch.replace("/", "-"))


def prune_if_stale(root, path):
    """git refuses to add a worktree whose deleted directory it still lists: forget missing worktrees first."""
    if os.path.exists(path):
        return

    def norm(p):   # the directory is gone, so resolve symlinks (macOS /var -> /private/var) through its parent
        return os.path.join(os.path.realpath(os.path.dirname(p)), os.path.basename(p))
    rc, listed, _ = git_cli.run(["worktree", "list", "--porcelain"], cwd=root)
    registered = {norm(l[len("worktree "):]) for l in listed.strip().splitlines() if l.startswith("worktree ")}
    if rc == 0 and norm(path) in registered:
        git_cli.run(["worktree", "prune"], cwd=root, finish_on_interrupt=True)


def roots(result, fresh):
    tab = (result.get("tab") or {}).get("tab_id") if fresh else None
    pane = (result.get("root_pane") or {}).get("pane_id") if fresh else None
    return (tab, pane) if tab and pane else (None, None)


def where(directory: str) -> dict:
    cur = current()
    if not os.path.isdir(directory):
        raise PlaceError(f"{directory} is not a directory: the worker's directory must exist before its tab opens there")
    root = toplevel(directory)
    placement, space, why = decide(root, cur) if root else ("tab", cur, "outside git")
    return {"placement": placement, "space": space, "why": why, "root_tab": None, "root_pane": None}


def repository(root):
    top = toplevel(root)
    if not top:
        raise PlaceError(f"not a git repository: {root}")
    return top


def herdr_worktree(action, args):
    try:
        result = herdr_cli.result("worktree", action, *args)
    except herdr_cli.HerdrError as e:
        message = f"herdr worktree {action} failed: {e.code or 'no answer'} {e.reported_message}"
        raise PlaceError(message.rstrip()) from e
    if not isinstance(result, dict):
        raise PlaceError(f"herdr worktree {action} failed: no answer")
    return result, (result.get("workspace") or {}).get("workspace_id")


def add_worktree(root: str, add: list[str]) -> tuple[int | None, str, str]:
    return git_cli.run(["worktree", "add", *add], cwd=root, timeout=None, finish_on_interrupt=True)


def check_branch(root, branch, base, existing):
    # herdr would check an existing branch out: a new worker must not start on its commits
    rc, _, err = git_cli.run(["rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"], cwd=root)
    if rc is None:
        raise PlaceError(err)
    exists = rc == 0
    if base and exists:
        raise PlaceError(f"branch {branch} already exists: nothing was created (reopen its worker, or pick another branch)")
    if existing and not exists:
        raise PlaceError(f"branch {branch} does not exist: nothing was created")


def add(root: str, name: str, branch: str, *, base: str | None = None, existing: bool = False,
        path: str | None = None) -> dict:
    cur = current()
    root = repository(root)
    path = os.path.normpath(os.path.join(root, os.path.expanduser(path))) if path else None
    check_branch(root, branch, base, existing)
    placement, space, why = decide(root, cur)
    prune_if_stale(root, path or default_path(root, branch))
    if placement == "workspace":
        args = ["--workspace", space, "--branch", branch]
        args += ["--base", base] if base else []
        args += ["--path", path] if path else []
        args += ["--label", name, "--no-focus"]
        since = now_ms()
        made, workspace = herdr_worktree("create", args)
        path = (made.get("worktree") or {}).get("path") or path
        if not workspace or not path:
            raise PlaceError(f"herdr worktree create gave no workspace or path: {json.dumps(made)[:300]}")
        root_tab, root_pane = roots(made, True)
    else:
        path = path or default_path(root, branch)
        if os.path.exists(path) and (not os.path.isdir(path) or os.listdir(path)):
            raise PlaceError(f"{path} already exists and is not empty: nothing was created")
        args = ["-b", branch, path, base] if base else [path, branch]
        since = now_ms()
        rc, _, err = add_worktree(root, args)
        if rc != 0:
            raise PlaceError(f"git worktree add failed: {err.strip()}")
        workspace = cur
        root_tab, root_pane = None, None
    return {"placement": placement, "space": space, "workspace": workspace, "worktree": path,
            "since": since, "why": why, "root_tab": root_tab, "root_pane": root_pane}


def reopen(root: str, name: str, worktree: str) -> dict:
    cur = current()
    root = repository(root)
    if not os.path.isdir(worktree):
        raise PlaceError(f"{worktree} does not exist: recreate it instead (place.py worktree --existing)")
    placement, space, why = decide(root, cur)
    since = now_ms()
    workspace, root_tab, root_pane = cur, None, None
    if placement == "workspace":
        args = ["--workspace", space, "--path", worktree, "--label", name, "--no-focus"]
        opened, workspace = herdr_worktree("open", args)
        if not workspace:
            raise PlaceError(f"herdr worktree open gave no workspace: {json.dumps(opened)[:300]}")
        # only an explicit "already_open": false says herdr made this workspace now
        root_tab, root_pane = roots(opened, opened.get("already_open") is False)
    return {"placement": placement, "space": space, "workspace": workspace, "worktree": worktree,
            "since": since, "why": why, "root_tab": root_tab, "root_pane": root_pane}


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("where", help="decide where a worker without a worktree goes")
    s.add_argument("--dir", required=True, help="the directory the worker works in")
    s = sub.add_parser("worktree", help="decide where a worker goes and create its worktree")
    s.add_argument("--root", required=True)
    s.add_argument("--name", required=True, help="the worker's name: the workspace label")
    s.add_argument("--branch", required=True)
    how = s.add_mutually_exclusive_group(required=True)
    how.add_argument("--base", help="create the branch from this commit")
    how.add_argument("--existing", action="store_true", help="check out an existing branch (reopen)")
    s.add_argument("--path", help="the worktree path from the repository's convention (relative: to ROOT)")
    s = sub.add_parser("reopen", help="give an existing worktree back its place")
    s.add_argument("--root", required=True)
    s.add_argument("--name", required=True)
    s.add_argument("--worktree", required=True)
    a = p.parse_args()
    try:
        if a.cmd == "where":
            result = where(a.dir)
        elif a.cmd == "worktree":
            result = add(a.root, a.name, a.branch, base=a.base, existing=a.existing, path=a.path)
        else:
            result = reopen(a.root, a.name, a.worktree)
    except PlaceError as e:
        print(e, file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
