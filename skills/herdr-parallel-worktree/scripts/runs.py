#!/usr/bin/env python3
"""The workers herdr-parallel-worktree started, derived when asked: cleanup and reopening.

Usage:
  runs.py root --path P                   {"root": the main checkout of P's repository, "checkout": P's checkout}
                                          outside git: exit 3 with {"target_folder": absolute path}; bare: exit 1
  runs.py scan (--root ROOT | --all) [--fetch] [--name NAME]
                                          {workers, open_elsewhere, untracked_worktrees, tab_workers}
                                          worktrees by status and the caller's running tabs without a worktree
  runs.py clean --root ROOT --worktree PATH --name NAME --branch BRANCH [--wait-ms 600000]
                                          clean one picked worker from scan (owner only)
  runs.py show --root ROOT [--name N]     the workers of ROOT's repository: open ones first, newest first; exits 1
                                          when herdr cannot say where an open one is

A worktree worker is a linked worktree named by a brief directly in DATA_DIR/briefs on its `- Worktree:` line, while the
branch on that line is checked out there; once its directory is gone and the branch is still in ROOT, it is cleaned,
when the brief's `- Repository:` line names ROOT (a brief from before that line: when the worktree was inside ROOT or
in herdr's default folder for ROOT's worktrees).
--root may be any checkout of the repository, named by its main checkout; a bare repository exits 1. `placement`:
"workspace" (herdr has the worktree open as a workspace), "tab" (tabs labelled with the worker's names, with a pane
in the worktree) or null.

scan:
  --all scans every repository known from briefs naming existing worktrees. --fetch runs git fetch --all --prune
  for each scanned repository before checking merge and push status. Without it remote-tracking refs may be stale;
  a failed fetch leaves the scan using the refs available locally.
  --name omits open_elsewhere and untracked_worktrees. Match NAME against any of names for a worktree, the record name
  for a tab, before grouping companions. No match gives two empty lists, exit 0.
  workers is sorted by agent_status (done, working, idle, then all others), oldest created_at first within each
  group. Each entry has:
    name (null for an unnamed worker), names (all brief names for the worktree), branch, root (main checkout),
    summary (brief title, or null), worktree, created_at, last_activity (last commit's date, or created_at when
    work.state is no_commits or unknown), workspace, pane, placement, tab, companions (other named tabs),
    agent_status (herdr status, e.g. idle, done, working, blocked, or null), focused (bool),
    agent (kind from herdr, else the agents.json entry for this worktree, or null),
    work: {state, into, text, commits, pushed}; cleanable (bool), blockers (list of strings),
    ignored: {files, bytes, paths, caches, text}, or null if git cannot tell;
    remove_command (shell command, or null when herdr cannot be queried).
  Work state describes integration, never blocks cleanup:
    no_commits: no commits since the recorded base
    merged: branch is an ancestor of the target
    same_patches: equivalent patches in the target (cherry-pick or rebase)
    same_content: all files changed since the base match the target (squash merge)
    pushed: origin/<branch> has every commit but the work has not landed
    not_merged: work has not landed or been pushed; commits counts what the target lacks
    unknown: repository/branch missing or commits cannot be counted
  work.into is the landing target or null; work.text is the display text. The base and from_branch come from the
  branch's creation reflog entry when available. If the starting branch cannot be named, use the default branch
  (origin/HEAD's local counterpart, main, or master); when the creation entry is gone (reflogs commonly expire
  after 90 days), use the merge-base with that branch unless it equals the tip. Targets are from_branch and
  origin/from_branch, when present.
  Blockers: working, blocked, "<name> is working/blocked", "user is viewing its workspace",
  "user is viewing its tab", "user is viewing <name>", "<n> uncommitted change(s)", "git status failed",
  "herdr could not be queried (<code>)", and "<name> is working/blocked in its worktree" for an otherwise unjudged
  live agent whose cwd or foreground_cwd is inside the worktree (name, else tab label, else pane id).
  ignored.paths are git's entries (directories end in /); ignored.files and bytes exclude caches, and ignored.text
  is the display text or null for zero files. Cache names: .venv, venv, node_modules, __pycache__, .pytest_cache,
  .mypy_cache, .ruff_cache, .tox, .nox, .cache, .gradle, .next, .turbo, .parcel-cache, .eggs, .DS_Store;
  suffixes .pyc, .pyo, .egg-info. Build outputs are counted. ignored.caches lists cache entries found while scanning.
  remove_command uses herdr worktree remove --workspace for an open workspace, otherwise git worktree remove,
  followed by herdr tab close for the worker's own and companion tabs (matching brief names with panes inside
  the worktree). open_elsewhere counts open workers in known repositories outside the scan.
  untracked_worktrees entries are {root, path, branch} for linked worktrees no brief names.

  tab_workers lists agents.json entries in mode dir or tab-of for this HERDR_PANE_ID (orchestrator_pane),
  across repositories, while herdr lists an agent on the recorded pane under the worker's exact name.
  The tab, focus check and close commands use that agent's current tab_id.
  Outside herdr: []; when herdr cannot
  tell which agents run: null with tab_workers_error (herdr error code), so these workers are unknown.
  A brief names its `- Worker:` first, else the name in its `# [<name>]` title. Use the newest matching title.
  Each entry has name, summary (newest task title, or null), beside (owner name for a
  read-only tab sharing its home, else null), home, tab, agent, agent_status, focused, cleanable, blockers
  and close_command (herdr tab close; files stay). Working, blocked, the user viewing its tab, its own background
  task running and a declaration or hook stop wait.py has yet to return block closing.
  A cleanable read-only tab goes with a cleanable owner in either list and is omitted unless sought by name.
  A directory owner's close_command also closes those omitted tabs, even with --name. A named scan reads
  only the named tab and its read-only companions and lists only the named entry.

clean:
  Clean the picked worker identified by root, worktree, name and branch from scan.
  Verify the owner and branch before steps and again before removal. For a null owner pass --name "";
  only the path and branch must match in that case. Recheck blockers, collect reopen clues, run
  pre-cleanup steps, recheck blockers and remove the worktree and its workspace or named tabs, then remove
  its agy trust entry. --wait-ms is the timeout for sending and waiting for each prompt step; prompts are
  skipped when the worker's own agent is absent. The branch and briefs remain.
  JSON: {name, root, worktree, branch, agent, session (id), resume (agent's resume command), steps
  (list of {name, kind, result: ok | skipped | failed, error?, reason?, dialog?}), removed (bool),
  agy_trust_removed (bool or null), failures (list of {stage, error})}. Missing agent/session/resume are null.
  Exit 0: removed successfully.
  Exit 1: worktree kept. An invalid root or stale selection before the first step writes a diagnostic
  to stderr only. Scan again before retrying with a new selection.
  A step may change the owner or branch even when it returns success. If the final identity check fails,
  stdout contains the JSON above: removed=false, the original selection, the steps already run and a
  failure with stage "check". Inspect the steps before retrying; their effects can survive this refusal.
  Exit 3: worktree removed but a later action failed; failures describes it.

show:
  Each entry has name, names, root, branch, worktree, state (open or cleaned), brief (path), summary, base,
  from_branch, created_at, workspace, pane, placement, agent, model and effort. --name matches any of names and
  enables session-store settings lookup when the worker's own agent is not running. Unknown values are null.

Output is JSON on stdout; root exits 3 for a target folder. Otherwise root, scan and show exit 0 on success,
1 on errors with a reason on stderr.
Invalid CLI arguments exit 2.
DATA_DIR is ${HERDR_SKILLS_DATA_HOME:-~/.local/share/herdr-skills}/herdr-parallel-worktree.
"""
import argparse
import datetime
import functools
import json
import os
import shlex
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "hooks"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cleanup  # noqa: E402
import git_cli  # noqa: E402
import herdr_cli  # noqa: E402
import metadata  # noqa: E402
import owners  # noqa: E402
import sessions  # noqa: E402
import tab_workers  # noqa: E402
import tabs  # noqa: E402
from tab_workers import herdr_blockers  # noqa: E402


def die(msg):
    print(msg, file=sys.stderr)
    sys.exit(1)


git_out = owners.git_reader(timeout=60)


def main_checkout(path):
    """The main checkout of the repository holding the existing directory `path`, or None (owners.main_checkout_of)."""
    return owners.main_checkout_of(path, git_out) if os.path.isdir(path) else None


def norm_root(root, *, allow_target=False):
    """The repository `root` belongs to, named by its main checkout. Outside git, return None only for root --path."""
    main = main_checkout(root)
    if main:
        return main
    if not os.path.isdir(root):
        die(f"not a git repository: {root}")
    if git_cli.run(["rev-parse", "--git-dir"], cwd=root, timeout=60)[0] != 0:
        if allow_target:
            return None
        die(f"not a git repository: {root}")
    entries = owners.worktree_list(root, git_out)
    if entries and entries[0]["bare"]:
        die(f"{root} belongs to a bare repository: it has no main checkout")
    die(f"cannot tell the main checkout of {root}: git names no checkout as the repository's main worktree "
        "(a --separate-git-dir repository seen from a linked worktree, for example)")


def iso(seconds):
    return datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc).astimezone().isoformat(timespec="seconds")


CREATED = "branch: Created from "


def creation(root, branch):
    """(commit, start point, time) of the branch's oldest reflog entry when it records the creation, else None."""
    args = ["reflog", "show", "--date=iso-strict", "--format=%H%x09%gd%x09%gs", f"refs/heads/{branch}", "--"]
    rc, out, _ = git_cli.run(args, cwd=root, timeout=60)
    out = out.strip()
    oldest = out.splitlines()[-1].split("\t", 2) if rc == 0 and out else []
    if len(oldest) != 3 or not oldest[2].startswith(CREATED):
        return None
    sha, selector, subject = oldest
    when = selector[selector.find("@{") + 2:-1] if selector.endswith("}") and "@{" in selector else None
    return sha, subject[len(CREATED):], when


def local_branch(root, point, branch):
    """The local branch other than `branch` a start point names (`origin/X` as X), or None for HEAD or a commit."""
    names = [point] + ([point[len("origin/"):]] if point.startswith("origin/") else [])
    return next((n for n in names if n not in ("HEAD", branch) and resolves(root, f"refs/heads/{n}")), None)


def default_branch(root):
    rc, out, _ = git_cli.run(["symbolic-ref", "--short", "-q", "refs/remotes/origin/HEAD"], cwd=root, timeout=60)
    out = out.strip()
    names = ([out.split("/", 1)[-1]] if rc == 0 and out else []) + ["main", "master"]
    return next((b for b in names if resolves(root, f"refs/heads/{b}")), None)


def source(root, branch):
    """{base, from_branch, created_at} from the branch's reflog; without its creation entry, from the default branch
    (a base equal to the branch's tip says nothing, so it is None)."""
    made = creation(root, branch)
    fb = (made and local_branch(root, made[1], branch)) or default_branch(root)
    if made:
        return {"base": made[0], "from_branch": fb, "created_at": made[2]}
    rc, base, _ = git_cli.run(["merge-base", fb, branch], cwd=root, timeout=60) if fb else (1, "", "")
    base = base.strip()
    tip = git_cli.run(["rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"], cwd=root, timeout=60)[1].strip()
    return {"base": base if rc == 0 and base and base != tip else None, "from_branch": fb, "created_at": None}


def linked_worktrees(root):
    """git's linked worktrees of root whose directory exists: [{path (resolved), branch or None}]."""
    return [e for e in owners.worktree_list(root, git_out)[1:] if not e["bare"] and os.path.isdir(e["path"])]


def entry(root, wt, named, state):
    """The derived view of one worker worktree ({path, branch}) from the briefs that name it (oldest first)."""
    name = owners.main_name(named)
    brief = next((b for b in reversed(named) if b["name"] == name), named[-1])
    out = {"name": name, "names": list(dict.fromkeys(b["name"] for b in named if b["name"])), "root": root,
           "branch": wt["branch"], "worktree": wt["path"], "state": state, "brief": brief["path"],
           "summary": brief["summary"], **source(root, wt["branch"])}
    out["created_at"] = out["created_at"] or iso(named[0]["mtime"])
    return out


def open_workers(root, briefs):
    """([open worker entries], [untracked worktrees]) of root's existing linked worktrees."""
    workers, untracked = [], []
    for wt in linked_worktrees(root):
        named = owners.naming(briefs, wt["path"], wt["branch"])
        if named:
            workers.append(entry(root, wt, named, "open"))
        else:
            untracked.append({"root": root, "path": wt["path"], "branch": wt["branch"]})
    return workers, untracked


def of_repository(root, brief):
    """Whether the brief's worktree belongs to root's repository (its main checkout): the brief's Repository line
    names root; a brief from before that line, when its worktree lies where root's worktrees go: inside root, or in
    herdr's default folder for them. A branch name alone never says it: two repositories may share one."""
    if brief["repository"]:
        return os.path.realpath(brief["repository"]) == root
    wt = os.path.realpath(brief["worktree"])
    places = (root, os.path.realpath(owners.herdr_worktrees(os.path.basename(root))))
    return any(owners.inside(wt, top) for top in places)


def cleaned(root, brief):
    """Whether the brief's worktree directory is gone while its branch is still in root, its repository."""
    return bool(brief["branch"]) and not os.path.lexists(brief["worktree"]) and of_repository(root, brief) \
        and resolves(root, f"refs/heads/{brief['branch']}")


def cleaned_workers(root, briefs, name=None):
    """Entries for the workers whose worktree is gone and whose branch is kept (only those `name` names, if given)."""
    groups = {}
    for b in briefs:
        if cleaned(root, b):
            groups.setdefault((b["worktree"], b["branch"]), []).append(b)
    return [entry(root, {"path": wt, "branch": branch}, named, "cleaned") for (wt, branch), named in groups.items()
            if name is None or any(b["name"] == name for b in named)]


def plural(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


def resolves(root, ref):
    """Whether ref (None: no ref) names a commit in root."""
    if ref is None:
        return False
    return git_cli.run(["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"], cwd=root, timeout=60)[0] == 0


def count(root, *revs):
    rc, out, _ = git_cli.run(["rev-list", "--count", *revs], cwd=root, timeout=60)
    out = out.strip()
    return int(out) if rc == 0 and out.isdigit() else None


def lines(root, *args):
    rc, out, _ = git_cli.run(args, cwd=root, timeout=60)
    out = out.strip()
    return out.splitlines() if rc == 0 and out else ([] if rc == 0 else None)


def landed(r, has_base, targets):
    """(state, target, text) when one of the targets already holds the branch's work, else None."""
    root, branch = r["root"], r["branch"]
    def is_ancestor(target):
        """Check whether the target contains the branch tip."""
        return git_cli.run(["merge-base", "--is-ancestor", branch, target], cwd=root, timeout=60)[0] == 0

    def cherry(target):
        """Compare the branch's patches with the target."""
        return lines(root, "cherry", target, branch)

    def differ(ref):
        """List paths differing from the branch without pairing renames."""
        return lines(root, "diff", "--no-renames", "--name-only", ref, branch)

    def changed():
        """Measure changes from the recorded base only when it resolves."""
        return set(differ(r["base"]) or []) if has_base else set()

    return landing(targets, is_ancestor, cherry, changed, differ)


def landing(targets, is_ancestor, cherry, changed, differ):
    """Prefer ancestry across all targets, then equivalent patches, then matching content."""
    for t in targets:
        if is_ancestor(t):
            return "merged", t, f"merged into {t}"
    for t in targets:
        # "-" marks a commit whose patch t has; no line at all compares nothing
        out = cherry(t)
        if out and all(line.startswith("-") for line in out):
            return "same_patches", t, f"in {t} by patch (cherry-pick or rebase)"
    # A squash merge: the files changed since the recorded base (not the merge-base, which t may have moved) match t.
    paths = changed()
    for t in targets if paths else ():
        differences = differ(t)
        if differences is not None and paths.isdisjoint(differences):
            return "same_content", t, f"in {t} by content (squash merge)"
    return None


def work_state(r):
    """Where the worker's work stands against the branch it came from; never a blocker (the branch stays)."""
    root, branch, base = r["root"], r["branch"], r["base"]
    w = {"state": "unknown", "into": None, "commits": None, "pushed": False}
    if not os.path.isdir(root):
        return {**w, "text": "unknown: repository not found"}
    if not resolves(root, f"refs/heads/{branch}"):
        return {**w, "text": "unknown: branch not found"}
    if git_cli.run(["rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{branch}"], cwd=root, timeout=60)[0] == 0:
        w["pushed"] = count(root, f"origin/{branch}..{branch}") == 0
    own = count(root, f"{base}..{branch}") if resolves(root, base) else None
    fb = r.get("from_branch")
    targets = [t for t in (fb, f"origin/{fb}") if fb and resolves(root, t)]
    commits = count(root, f"{targets[0]}..{branch}") if targets else own
    return work_verdict(own, commits, w["pushed"], lambda: landed(r, own is not None, targets))


def work_verdict(own, commits, pushed, landed):
    """Check for own commits before landing, then report push or remaining commits."""
    w = {"state": "unknown", "into": None, "commits": commits, "pushed": pushed}
    if own == 0:
        return {**w, "state": "no_commits", "commits": 0, "text": "no commits"}
    found = landed()
    if found:
        state, into, text = found
        return {**w, "state": state, "into": into, "text": text}
    if pushed:
        return {**w, "state": "pushed", "text": "pushed, not merged"}
    if commits is None:
        return {**w, "text": "unknown: commits could not be counted"}
    return {**w, "state": "not_merged", "text": f"not merged ({plural(commits, 'commit')})"}


WORK_STATES = ("no_commits", "merged", "same_patches", "same_content", "pushed", "not_merged", "unknown")

# The cleanup list's order; any other status comes last, and the stable sort keeps creation order within one.
STATUS_ORDER = ("done", "working", "idle")


def status_rank(entry):
    s = entry.get("agent_status")
    return STATUS_ORDER.index(s) if s in STATUS_ORDER else len(STATUS_ORDER)


# Rebuilt by tools, so counted apart; build outputs are not here: generic names, and costly to make again.
CACHES = {".venv", "venv", "node_modules", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox",
          ".nox", ".cache", ".gradle", ".next", ".turbo", ".parcel-cache", ".eggs", ".DS_Store"}
CACHE_SUFFIXES = (".pyc", ".pyo", ".egg-info")


def is_cache(name):
    return name in CACHES or name.endswith(CACHE_SUFFIXES)


def size_text(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


IGNORED_KINDS = ("cache", "file", "dir")


def ignored_entries(porcelain):
    """Tag ignored paths in git order, giving cache parts priority over directory markers."""
    entries = []
    for item in porcelain.split("\0"):
        if not item.startswith("!! "):
            continue
        rel = item[3:]
        if any(is_cache(part) for part in rel.rstrip("/").split("/")):
            entries.append(("cache", rel))
        else:
            entries.append(("dir" if rel.endswith("/") else "file", rel))
    return entries


def ignored_listing(wt):
    """(git's ignored entries, those under a CACHES name (not walked), every other ignored file), relative paths;
    None when git cannot tell. A symlink is a file and is never followed."""
    args = ["status", "--porcelain", "-z", "--ignored=matching", "--untracked-files=normal"]
    rc, out, _ = git_cli.run(args, cwd=wt, timeout=60)
    out = out.strip()
    if rc != 0:
        return None
    paths, caches, files = [], [], []
    for kind, rel in ignored_entries(out):
        if kind == "cache":
            caches.append(rel)
            continue
        paths.append(rel)
        if kind == "file":
            files.append(rel)
            continue
        for top, dirs, names in os.walk(os.path.join(wt, rel)):
            for d in list(dirs):
                full = os.path.join(top, d)
                if is_cache(d):
                    dirs.remove(d)
                    caches.append(os.path.relpath(full, wt) + "/")
                elif os.path.islink(full):
                    dirs.remove(d)
                    names.append(d)
            files += [os.path.relpath(os.path.join(top, n), wt) for n in names if not is_cache(n)]
    return paths, caches, files


def lsize(path):
    try:
        return os.lstat(path).st_size
    except OSError:
        return 0


def ignored_files(wt):
    """{files, bytes, paths, caches, text} of what git ignores in the worktree, or None; never a blocker."""
    listing = ignored_listing(wt)
    if listing is None:
        return None
    paths, caches, files = listing
    size = sum(lsize(os.path.join(wt, f)) for f in files)
    shown = ", ".join(paths[:3]) + (", …" if len(paths) > 3 else "")
    text = f"{plural(len(files), 'ignored file')} ({size_text(size)}): {shown}" if files else None
    return {"files": len(files), "bytes": size, "paths": paths, "caches": caches, "text": text}


HERDR = {}


def herdr_list(*args):
    """(herdr's answer, error) for a listing, asked once per call of this script."""
    if args not in HERDR:
        HERDR[args] = herdr_cli.call(*args)
    return HERDR[args]


def all_agents():
    res, err = herdr_list("agent", "list")
    return (res or {}).get("agents") or [], err


def open_workspace(root, wt):
    """(the workspace herdr has open for the worktree or None, error)."""
    res, err = herdr_list("worktree", "list", "--cwd", root)
    for w in (res or {}).get("worktrees") or []:
        if os.path.realpath(w.get("path") or "/") == wt:
            return w.get("open_workspace_id"), err
    return None, err


def listing(*args):
    """(herdr's list of `args[0]`s, error)."""
    res, err = herdr_list(*args)
    return (res or {}).get(args[0] + "s") or [], err


def works_in(pane, wt):
    return owners.inside(os.path.realpath(pane.get("cwd") or "/"), wt)


def worker_tabs(names, wt):
    """([{tab, pane, workspace, label}] of the tabs labelled with one of the names whose pane works in the worktree,
    error)."""
    tabs, err = listing("tab", "list")
    panes, err2 = listing("pane", "list")
    if err or err2:
        return [], err or err2
    label = {t.get("tab_id"): t.get("label") for t in tabs}
    found = {}
    for p in (p for p in panes if label.get(p.get("tab_id")) in names and works_in(p, wt)):
        found.setdefault(p["tab_id"], {"tab": p["tab_id"], "pane": p.get("pane_id"), "workspace": p.get("workspace_id"),
                                       "label": label[p["tab_id"]]})
    return sorted(found.values(), key=lambda t: names.index(t["label"])), None


def place_of(w):
    """(workspace, pane, placement, tabs, error) of an open worker, from herdr."""
    ws, err = open_workspace(w["root"], w["worktree"])
    tabs, err2 = worker_tabs([w["name"]] + [n for n in w["names"] if n != w["name"]] if w["name"] else w["names"],
                             w["worktree"])
    err = err or err2
    own = next((t for t in tabs if t["label"] == w["name"]), None)
    placement = "workspace" if ws else "tab" if tabs else None
    return ws or (own or {}).get("workspace"), (own or {}).get("pane"), placement, tabs, err


def herdr_agent(w):
    """herdr's agent working in the worker's worktree, the one with its name first; None."""
    agents, _ = all_agents()
    there = [a for a in agents if owners.inside(os.path.realpath(a.get("cwd") or "/"), w["worktree"])]
    return next((a for a in there if w["name"] and a.get("name") == w["name"]), next(iter(there), None))


LIVE = herdr_cli.LIVE


def tab_label(tab_id):
    """Read the tab label when an agent has no name."""
    t, _ = herdr_cli.call("tab", "get", tab_id)
    return ((t or {}).get("tab") or {}).get("label")


def agents_in(wt, judged, agents, label_of=tab_label):
    """Blockers for agents working in the worktree that the worker's own checks did not judge."""
    top = os.path.realpath(wt)
    blockers = []
    for a in agents:
        if a.get("agent_status") not in LIVE or a.get("pane_id") in judged \
                or a.get("tab_id") in judged or a.get("workspace_id") in judged:
            continue
        if not any(owners.inside(os.path.realpath(a.get(k) or "/"), top) for k in ("cwd", "foreground_cwd")):
            continue
        name = a.get("name")
        if not name and a.get("tab_id"):
            name = label_of(a["tab_id"])
        blockers.append(f"{name or 'pane ' + a.get('pane_id', '?')} is {a['agent_status']} in its worktree")
    return blockers


def tab_states(tabs):
    """(the tabs with herdr's agent_status and focused, error)."""
    found = []
    for t in tabs:
        info, err = herdr_cli.call("tab", "get", t["tab"])
        if err and err != "tab_not_found":
            return None, err
        info = (info or {}).get("tab") or {}
        if info:
            found.append(dict(t, agent_status=info.get("agent_status"), focused=info.get("focused", False)))
    return found, None


def workspace_facts(ws, facts):
    """herdr's status of the worker's workspace into facts; an error or None."""
    info, err = herdr_cli.call("workspace", "get", ws)
    if err and err != "workspace_not_found":
        return err
    info = (info or {}).get("workspace") or {}
    facts.update(agent_status=info.get("agent_status"), focused=info.get("focused", False))
    return None


def tab_facts(name, tabs, facts):
    """herdr's status of the worker's own tab and the others named by its briefs into facts; an error or None."""
    tabs, err = tab_states(tabs)
    if err:
        return err
    own = next((t for t in tabs if t["label"] == name), {})
    facts.update(tab=own.get("tab"), companions=[t for t in tabs if t is not own],
                 agent_status=own.get("agent_status"), focused=own.get("focused", False))
    return None


def place_facts(w, facts):
    """The worker's herdr facts (placement, workspace, tab, companions, agent_status, focused); an error or None."""
    ws, pane, placement, tabs, err = place_of(w)
    facts.update(placement=placement, workspace=ws, pane=pane, tab=None, companions=[])
    if err:
        return err
    return workspace_facts(ws, facts) if placement == "workspace" else tab_facts(w["name"], tabs, facts)


def judged_ids(w, facts):
    """The tab or pane ids whose agents the worker's own checks already judged: its pane when it is in the workspace
    judged (a tab worker whose worktree the user opened as a workspace is not), or its tabs."""
    if facts["placement"] == "workspace":
        return {t["pane"] for t in place_of(w)[3] if t["label"] == w["name"] and t["workspace"] == facts["workspace"]}
    return {c["tab"] for c in facts["companions"]} | ({facts["tab"]} if facts["tab"] else set())


def herdr_view(w, facts):
    """(blockers, error) from herdr: the worker, its other tabs and any other agent in its worktree."""
    err = place_facts(w, facts)
    if err:
        return [f"herdr could not be queried ({err})"], err
    blockers = herdr_blockers(facts)
    agents, err = all_agents()
    if err:
        return blockers + [f"herdr could not be queried ({err})"], err
    return blockers + agents_in(w["worktree"], judged_ids(w, facts), agents), None


def git_blockers(wt):
    """(blockers, ignored files or None) from the worktree's git state."""
    rc, dirty, _ = git_cli.run(["status", "--porcelain", "--untracked-files=all"], cwd=wt, timeout=60)
    dirty = dirty.strip()
    if rc != 0:
        return ["git status failed"], None
    # a worker's branch is checked out (a detached worktree is no worker), so HEAD's commits are on a branch
    return [plural(len(dirty.splitlines()), "uncommitted change")] if dirty else [], ignored_files(wt)


def remove_command(w, facts):
    """git removes a worktree herdr has no open workspace for; the worker's own tabs close after it."""
    q = shlex.quote
    if facts["placement"] == "workspace":
        return f"herdr worktree remove --workspace {q(facts['workspace'])}"
    closing = ([facts["tab"]] if facts["tab"] else []) + [c["tab"] for c in facts["companions"]]
    return f"git -C {q(w['root'])} worktree remove {q(w['worktree'])}" + "".join(
        f" && herdr tab close {q(t)}" for t in closing)


def classify(w):
    """(facts, blockers): what would lose work or cut off a live agent; an unknown herdr status blocks too."""
    facts = {"agent_status": None, "focused": False}
    blockers, err = herdr_view(w, facts)
    found, facts["ignored"] = git_blockers(w["worktree"])
    facts["remove_command"] = None if err else remove_command(w, facts)
    return facts, blockers + found


def last_activity(w, work):
    """The branch's last commit (committer date), or when the worker started if it has no commits of its own."""
    if work["state"] not in ("no_commits", "unknown"):
        rc, out, _ = git_cli.run(["log", "-1", "--format=%cI", w["branch"]], cwd=w["root"], timeout=60)
        out = out.strip()
        if rc == 0 and out:
            return out
    return w["created_at"]


def recorded_kind(w):
    """The agent the worker's agents.json entry names, when that entry worked in this worktree; else None."""
    return cleanup.recorded_entry(w).get("agent")


def recorded_agent(w):
    """The agent kind herdr reports for the worker, else recorded_kind."""
    return (herdr_agent(w) or {}).get("agent") or recorded_kind(w)


def scan_entry(w):
    """The scan's entry for one open worker."""
    facts, blockers = classify(w)
    work = work_state(w)
    return {"name": w["name"], "names": w["names"], "branch": w["branch"], "root": w["root"],
            "summary": w["summary"], "worktree": w["worktree"], **facts, "created_at": w["created_at"],
            "last_activity": last_activity(w, work), "work": work, "cleanable": not blockers,
            "blockers": blockers, "agent": recorded_agent(w)}


def repositories(briefs):
    """The main checkouts of the repositories the briefs' existing worktrees belong to."""
    paths = dict.fromkeys(os.path.realpath(b["worktree"]) for b in briefs if os.path.isdir(b["worktree"]))
    return list(dict.fromkeys(m for m in map(main_checkout, paths) if m))


def scan_tabs(workers, name, briefs):
    """Read tab and pane state only for running workers in the selection."""
    caller = os.environ.get("HERDR_PANE_ID")
    if not caller:
        return [], None
    selected = tab_workers.select(tabs.read_all(), caller, name, workers)
    if not selected:
        return [], None
    agents, err = all_agents()
    if err:
        return None, err
    by_pane = {a.get("pane_id"): a for a in agents}
    states, err = tab_states(tab_workers.running(selected, by_pane))
    if err:
        return None, err
    try:
        tokens = {r["pane"]: metadata.tokens(r["pane"]) for r in states}
    except RuntimeError as e:
        return None, str(e)
    summaries = tab_workers.tab_summaries(briefs)
    return tab_workers.entries(states, by_pane, tokens, summaries, name, workers), None


def selected(workers, name):
    """List workers oldest first, matching any of their names."""
    return [w for w in sorted(workers, key=lambda w: w["created_at"]) if name is None or name in w["names"]]


def cmd_scan(a):
    records = owners.worktree_briefs(include_tabs=bool(os.environ.get("HERDR_PANE_ID")))
    briefs = [b for b in records if b["worktree"]]
    known = repositories(briefs)
    roots = known if a.all else [norm_root(a.root)]
    out = {"workers": []}
    untracked_paths = []
    for root in roots:
        if a.fetch:
            git_cli.run(["fetch", "--quiet", "--all", "--prune"], cwd=root, timeout=60)
        workers, untracked = open_workers(root, briefs)
        out["workers"] += [scan_entry(w) for w in selected(workers, a.name)]
        untracked_paths.extend(untracked)
    if a.name is None:
        elsewhere = sum(len(open_workers(r, briefs)[0]) for r in known if r not in roots)
        out.update(open_elsewhere=elsewhere, untracked_worktrees=untracked_paths)
    out["tab_workers"], err = scan_tabs(out["workers"], a.name, records)
    if err:
        out["tab_workers_error"] = err
    out["workers"].sort(key=status_rank)
    print(json.dumps(out, ensure_ascii=False, indent=2))


def own_agent(w):
    """herdr's agent in the worktree under the worker's own name (not a tab beside it), or None."""
    there = herdr_agent(w) or {}
    return there if w["name"] and there.get("name") == w["name"] else None


def selected_worker(root, path, name, branch):
    """Find the checkout the user picked, independent of its displayed status or scan order.

    Root and path are canonical paths from the selection. The root scopes the Git listing;
    taking the branch from the current brief would allow a new checkout to authorize itself.
    A null owner is represented on the command line by the empty string. In that case use
    the current entry for placement, without allowing a companion name as an alternate owner.
    """
    workers, _ = open_workers(root, owners.worktree_briefs())
    return next((w for w in workers if w["worktree"] == path and w["branch"] == branch
                 and (not name or w["name"] == name)), None)


def clean_classify(w, *, name, after_steps):
    # A step can replace a checkout without leaving a dirty file. Recheck both Git and the briefs.
    HERDR.clear()
    # Classification supplies the actual removal command, including which workspace or
    # tabs to close. Use the current companions and workspace, not the scan's cached command.
    current = selected_worker(w["root"], w["worktree"], name, w["branch"])
    if not current:
        reason = "the picked owner or branch changed; scan again"
        if not after_steps:
            die(reason)
        return {"remove_command": None}, [reason]
    return classify(current)


def cmd_clean(a):
    root, path = norm_root(a.root), os.path.realpath(a.worktree)
    # Reject a stale pick before even looking for a session to resume. No cleanup
    # prompt may reach a worker that took over the path between scan and clean.
    w = selected_worker(root, path, a.name, a.branch)
    if not w:
        die(f"{a.worktree}: expected owner {a.name} on branch {a.branch} in {root}; scan again")
    # Keep the caller's original name constraint for both passes, even for the empty
    # string. A worker line can appear in a formerly anonymous brief during cleanup.
    # That does not give us permission to follow the old branch to another checkout.
    out = cleanup.clean(w, a.wait_ms, functools.partial(clean_classify, name=a.name))
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 3 if out["removed"] and out["failures"] else 0 if out["removed"] else 1


def show_entry(w, settings):
    """The show view of a worker: its place, and the agent with its model and effort when known; exits 1 when herdr
    cannot be asked (a closed tab and a failed query must not look alike)."""
    ws, pane, placement, _, err = place_of(w) if w["state"] == "open" else (None, None, None, None, None)
    if err:
        die(f"herdr could not be queried ({err}): where {w['name'] or w['worktree']} is stays unknown")
    running = own_agent(w) if w["state"] == "open" else None
    agent = (running or {}).get("agent") or recorded_kind(w)
    model = effort = None
    if settings and not running:
        agent, model, effort = sessions.settings(w["worktree"], agent)
    return dict(w, workspace=ws, pane=pane, placement=placement, agent=agent, model=model, effort=effort)


def cmd_show(a):
    root = norm_root(a.root)
    briefs = owners.worktree_briefs()
    found = open_workers(root, briefs)[0] + cleaned_workers(root, briefs, a.name)
    found = [w for w in found if a.name is None or a.name in w["names"]]
    found.sort(key=lambda w: w["created_at"], reverse=True)
    found.sort(key=lambda w: w["state"] != "open")   # open first, then newest
    print(json.dumps([show_entry(w, a.name is not None) for w in found], ensure_ascii=False, indent=2))


def cmd_root(a):
    root = norm_root(a.path, allow_target=True)
    if root is None:
        print(json.dumps({"target_folder": os.path.realpath(a.path)}, ensure_ascii=False))
        return 3
    rc, checkout, _ = git_cli.run(["rev-parse", "--show-toplevel"], cwd=a.path, timeout=60)
    checkout = checkout.strip()
    if rc != 0:
        die(f"not inside a checkout: {a.path}")
    print(json.dumps({"root": root, "checkout": checkout}, ensure_ascii=False))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("root", description="Outside git, exit 3 with target_folder (absolute path). Bare repositories exit 1.")
    s.add_argument("--path", required=True)
    s = sub.add_parser("scan")
    s.add_argument("--name", help="match a worker by name before grouping read-only tabs")
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument("--root")
    g.add_argument("--all", action="store_true", help="scan every repository known from existing worker worktrees")
    s.add_argument("--fetch", action="store_true", help="fetch and prune remote refs before checking merge and push status")
    s = sub.add_parser("clean")
    s.add_argument("--root", required=True, help="the root from the picked scan entry")
    s.add_argument("--name", required=True, help="the owner name from scan (empty string for null)")
    s.add_argument("--branch", required=True, help="the branch from the picked scan entry")
    s.add_argument("--worktree", required=True, help="the worktree from the picked scan entry")
    s.add_argument("--wait-ms", type=int, default=600000, help="prompt wait timeout in milliseconds")
    s = sub.add_parser("show"); s.add_argument("--root", required=True); s.add_argument("--name")
    a = p.parse_args()
    return {"root": cmd_root, "scan": cmd_scan, "show": cmd_show, "clean": cmd_clean}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
