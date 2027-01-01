"""Who owns a path, for herdr-parallel-worktree's hooks, and which worktrees the skill's briefs name:
  ("main-checkout", None, top)  the main checkout of the writer's own repository
  ("none", None, worktree)      a linked worktree of the writer's repository (its worker: owner_name; the main
                                session's when no brief names it at all: named)
  None                          anything else (outside git, other repositories): out of scope
A brief names a worktree by its `- Worktree:` line in `## Environment`, and gives it its worker while the branch on
that line is the one checked out there (when those give no name, owner_name falls back to every brief naming it);
its `- Repository:` line names the main checkout the worktree belongs to (a brief written
before that line has none). Hooks skip unreadable briefs and fail open on unknown git results.
The repository_root command helper raises RootError for an unknown checkout.
"""
from __future__ import annotations

import collections
import json
import os
import re

from hpw.adapters import git_cli
from hpw.state import tabs

Checkout = collections.namedtuple("Checkout", "git_dir common_dir top")   # absolute, as git prints them


WORKTREE_LINE = re.compile(r"^- Worktree: `(.+?)`(?: \(branch `(.+?)`\))?\s*$")
REPOSITORY_LINE = re.compile(r"^- Repository: `(.+?)`\s*$")
WORKER_LINE = re.compile(r"^- Worker: `(.+?)`\s*$")
BRIEF_MODES = {"worktree": "owner", "tab-of": "read-only", "dir": "dir"}
WORKDIR_LINE = re.compile(r"^- Working directory: `(.+?)`")
MODE_LINE = re.compile(r"^- Mode: `(.+?)`\s*$")
AGENT_LINE = re.compile(r"^- Agent: `(.+?)`\s*$")
TITLE = re.compile(r"^# \[([^\]]+)\]\s*(.*?)\s*$")


def briefs_dir(env=None):
    return os.path.join(tabs.data_dir(env), "briefs")


def environment(lines):
    """The lines of the brief's `## Environment` section."""
    if "## Environment" not in lines:
        return []
    i = lines.index("## Environment") + 1
    j = next((k for k in range(i, len(lines)) if re.match(r"^#{1,2}\s", lines[k])), len(lines))
    return lines[i:j]


def read_text(path, mention):
    """(the file's text, its mtime) when it holds `mention`, else (None, None); never raises."""
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
        return (text, os.path.getmtime(path)) if mention in text else (None, None)
    except (OSError, ValueError):
        return None, None


def brief_worker(lines):
    """An explicit Worker line takes precedence over the name in the title."""
    worker = next((m[1] for m in map(WORKER_LINE.match, environment(lines)) if m), None)
    return worker or next((m[1] for m in map(TITLE.match, lines) if m), None)


def launch_fields(env, text):
    workdir = next((m[1] for m in map(WORKDIR_LINE.match, env) if m), None)
    agent = next((m[1] for m in map(AGENT_LINE.match, env) if m), None)
    label = next((m[1] for m in map(MODE_LINE.match, env) if m), None)
    mode = next((key for key, value in BRIEF_MODES.items() if label == value), None)
    if not mode:
        mode = "dir" if workdir else "worktree"
        if "You are a read-only worker" in text:
            mode = "tab-of"
    return {"mode": mode, "agent": agent, "workdir": workdir}


def read_brief(path, mention="", *, include_tabs=False):
    """{path, name, summary, worktree, branch, repository, mtime, mode, agent, workdir}, or None when the brief lacks `mention` or
    names no worktree. With include_tabs, also return briefs without a worktree, with worktree and branch None."""
    text, mtime = read_text(path, mention)
    if mtime is None:
        return None
    lines = text.splitlines()
    env = environment(lines)
    found = next((m for m in map(WORKTREE_LINE.match, env) if m), None)
    if not found and not include_tabs:
        return None
    repository = next((m[1] for m in map(REPOSITORY_LINE.match, env) if m), None)
    title = next((m for m in map(TITLE.match, lines) if m), None)
    return {"path": path, "name": brief_worker(lines), "summary": (title[2] or None) if title else None,
            "worktree": found[1] if found else None, "branch": found[2] if found else None,
            "repository": repository, "mtime": mtime, **launch_fields(env, text)}


def worktree_briefs(env=None, mention="", *, include_tabs=False):
    """Every brief directly in the briefs folder that names a worktree and holds `mention`, oldest first.
    With include_tabs, also include briefs holding `mention` that name no worktree."""
    folder = briefs_dir(env)
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    found = [read_brief(os.path.join(folder, n), mention, include_tabs=include_tabs)
             for n in names if n.endswith(".md")]
    return sorted((b for b in found if b), key=lambda b: (b["mtime"], b["path"]))


def latest(name: str) -> dict | None:
    """Newest brief naming this worker and its worktree or working directory."""
    for brief in reversed(worktree_briefs(mention=name, include_tabs=True)):
        home = brief["worktree"] or brief["workdir"]
        if brief["name"] == name and home:
            return dict(brief, home=home)
    return None


def naming(briefs, worktree, branch, realpath=os.path.realpath):
    """The briefs that name `worktree` (resolved) with `branch` on their line: they count while it is checked out."""
    return [b for b in briefs if branch and b["branch"] == branch and realpath(b["worktree"]) == worktree]


def tab_modes(env=None):
    """{name: mode} from DATA_DIR/agents.json; {} when it cannot be read."""
    try:
        with open(tabs.registry_path(env), encoding="utf-8") as f:
            entries = json.load(f)
    except (OSError, ValueError):
        return {}
    return {n: e.get("mode") for n, e in entries.items() if isinstance(e, dict)} if isinstance(entries, dict) else {}


def main_name(briefs, env=None):
    """The name a worktree goes by among the briefs naming it (oldest first): the newest that is not a tab beside
    another worker (agents.json mode `tab-of`), else the newest; None when none has a name."""
    named = list(dict.fromkeys(b["name"] for b in reversed(briefs) if b["name"]))
    modes = tab_modes(env) if named else {}
    return next((n for n in named if modes.get(n) != "tab-of"), named[0] if named else None)


def herdr_worktrees(repo_name):
    """The folder herdr puts a repository's worktrees in by default: ~/.herdr/worktrees/<repo>."""
    return os.path.join(os.path.expanduser("~"), ".herdr", "worktrees", repo_name)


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


def git_reader(timeout):
    """Build the stdout-or-None callback shared by ownership probes and ref lookups."""
    def read(args):
        rc, out, _ = git_cli.run(args, timeout=timeout, locks=False)
        return out if rc == 0 else None

    return read


git = git_reader(timeout=2)


def short_branch(ref):
    return ref.removeprefix("refs/heads/")


def parse_worktree_list_z(data):
    """Entries of `git worktree list --porcelain -z`: [{"path", "bare", "prunable", "branch"}] in git's order; branch
    is the short name, None when detached."""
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
            cur = {"path": value, "bare": False, "prunable": False, "branch": None}
        elif cur is not None and key in ("bare", "prunable", "branch"):
            cur[key] = short_branch(value) if key == "branch" else True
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


class RootError(ValueError):
    """The requested directory has no identifiable main checkout."""


def repository_root(root: str, *, allow_target: bool = False) -> str | None:
    """Return the main checkout, allowing a directory outside git only for root --path."""
    git_out = git_reader(timeout=60)
    if not os.path.isdir(root):
        raise RootError(f"not a git repository: {root}")
    main = main_checkout_of(root, git_out)
    if main:
        return main
    if git_cli.run(["rev-parse", "--git-dir"], cwd=root, timeout=60)[0] != 0:
        if allow_target:
            return None
        raise RootError(f"not a git repository: {root}")
    entries = worktree_list(root, git_out)
    if entries and entries[0]["bare"]:
        raise RootError(f"{root} belongs to a bare repository: it has no main checkout")
    raise RootError(f"cannot tell the main checkout of {root}: git names no checkout as the repository's main worktree "
        "(a --separate-git-dir repository seen from a linked worktree, for example)")


def owner_of(path, probe, writer_common, writer_main, realpath=os.path.realpath):
    """Owner of `path` (module doc). writer_common/writer_main (resolved) bound the scope to the writer's
    repository."""
    path = realpath(os.path.normpath(path))
    found = probe(path)
    if not found:
        return None
    top, common = realpath(found.top), realpath(found.common_dir)
    if found.git_dir != found.common_dir:        # a linked worktree
        return ("none", None, top) if writer_common and common == writer_common else None
    if writer_main and top == writer_main:       # the writer's own main checkout
        return ("main-checkout", None, top)
    return None


def current_branch(top, git=git):
    out = git(["-C", top, "symbolic-ref", "--short", "-q", "HEAD"])
    return (out or "").strip() or None


def named(top, env=None, realpath=os.path.realpath):
    """Whether any brief's worktree line names the linked worktree `top`, whatever its branch or worker line."""
    top = realpath(top)
    return any(realpath(b["worktree"]) == top for b in worktree_briefs(env, os.path.basename(top)))


def owner_name(top, env=None, git=git, realpath=os.path.realpath):
    """The worker a linked worktree belongs to: main_name of its counted briefs, else (they give no name: another
    branch or a detached HEAD checked out) of every brief naming it; None when none of them gives a name."""
    top = realpath(top)
    briefs = [b for b in worktree_briefs(env, os.path.basename(top)) if realpath(b["worktree"]) == top]
    if not briefs:
        return None
    return main_name(naming(briefs, top, current_branch(top, git), realpath), env) or main_name(briefs, env)
