#!/usr/bin/env python3
"""Registry of workers started by herdr-parallel-worktree: record, list for cleanup, resume clues.

The registry is DATA_DIR/runs.json (DATA_DIR = ${HERDR_SKILLS_DATA_HOME:-~/.local/share/herdr-skills}/herdr-parallel-worktree).
herdr does not know which worktrees this skill created, so cleanup only ever considers entries recorded here.
Which workers to clean up is the user's choice: `scan` reports every open run with where its work stands and what,
if anything, blocks cleaning it up now (an agent herdr lists working in the worktree, recorded or not, blocks too),
and which ignored files would go with the worktree; it never decides that a worker is finished.

A repository is named by its main checkout (scripts/hooks/owners.py main_checkout_of, which the hooks use too):
every `--root` may be any checkout of it, the main checkout or a linked worktree, and is normalized to the main
checkout, so the runs of one repository are found from wherever the orchestrator works. A bare repository, or one
whose main checkout git does not name, has none: `--root` there exits 1. A record written before roots were main
checkouts may name a linked worktree: while that worktree exists, the record counts as its main checkout's run
(read that way, never rewritten); a recorded root that no longer exists stays as it is.

Usage:
  runs.py root --path P                   the repository P belongs to: {"root": its main checkout, "checkout": the
                                          checkout P is in (git rev-parse --show-toplevel)}
  runs.py add --name N --root ROOT --branch B --base SHA --from-branch FB --worktree WT --workspace W --pane P
              --placement workspace|tab [--brief PATH] [--summary TEXT] [--agent A] [--model M] [--effort E]
              [--agy-trusted]                 scripts/start.py records each worktree worker this way
  runs.py scan (--root ROOT | --all) [--fetch]
                                          every open run of ROOT (or of every repository): where its work stands,
                                          cleanable or what blocks it (JSON), sorted by status: done, working,
                                          idle, then any other
  runs.py copy-ignored --root ROOT --name N (--plan | --apply [--approve PATH ...])
                                          before cleanup: copy the run's ignored files (caches left out) into the
                                          same paths in the main checkout; --plan shows what each would do, --apply
                                          backs up what it overwrites in the trash, checks every copy byte for byte,
                                          and exits 1 when any file failed
  runs.py mark-cleaned --root ROOT --name N [--agent A] [--session-id SID]
                                          also takes the run's worktree out of agy's trusted workspaces when
                                          start.py added it there (agy_trusted), and nothing else
  runs.py mark-open --root ROOT --name N --workspace W --pane P [--placement workspace|tab]
  runs.py relocate --root ROOT --name N --workspace W --pane P [--placement workspace|tab] [--agent A]
                   [--model M] [--effort E]
                                          an open run reopened in a new place (with the agent, model and effort
                                          start.py --replace started there)
  runs.py show --root ROOT [--name N]     print runs (JSON)

`placement` is what scripts/place.py decided: "workspace" (the worktree has a workspace of its own, recorded as
`workspace`) or "tab" (the worker is a tab in `workspace`, the space it runs in; herdr did not open the worktree).
A record without it was written before 0.9.0 and is a "workspace" run. A tab worker is judged and cleaned up by
its tab, never by the space it runs in, which is not this skill's to close; a dispatch plan's `<plan>-impl` tab
brings its unrecorded `<plan>-rev` tab in the same worktree along (references/dispatch.md).

It records clues, not procedures: which agent herdr saw in the pane and the session reference herdr's
integration reported (the same data herdr uses to resume agents after a server restart), plus the worktree
path and branch. How to resume a given agent is left to the orchestrator to work out at resume time.

All output is JSON on stdout; errors go to stderr with exit code 1.
"""
import argparse
import datetime
import fcntl
import filecmp
import json
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "hooks"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import agy_trust  # noqa: E402
import owners  # noqa: E402


def data_dir():
    base = os.environ.get("HERDR_SKILLS_DATA_HOME") or os.path.expanduser("~/.local/share/herdr-skills")
    return os.path.join(base, "herdr-parallel-worktree")


def registry_path():
    return os.path.join(data_dir(), "runs.json")


def load():
    try:
        with open(registry_path(), encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return []
    except (OSError, json.JSONDecodeError) as e:
        die(f"cannot read {registry_path()}: {e}")
    if not isinstance(data, list):
        die(f"{registry_path()} must contain a JSON array")
    return data


def save(runs):
    try:
        os.makedirs(data_dir(), exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=data_dir(), prefix=".runs-", suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(runs, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, registry_path())
    except OSError as e:
        die(f"cannot write {registry_path()}: {e.strerror}")


def die(msg):
    print(msg, file=sys.stderr)
    sys.exit(1)


def now():
    return datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat(timespec="seconds")


def run(cmd, cwd=None):
    """Run a command; return (returncode, stdout). Never raises for a non-zero exit."""
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)
    return p.returncode, p.stdout.strip()


def herdr_call(*args):
    """Return (result, error_code). error_code is None on success, herdr's code on a herdr error,
    or "herdr_unavailable" when herdr could not be run or its output was not JSON."""
    try:
        p = subprocess.run(["herdr", *args], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None, "herdr_unavailable"
    rc = p.returncode
    out = p.stdout.strip() or p.stderr.strip()   # herdr writes error JSON to stderr
    try:
        data = json.loads(out) if out else {}
    except json.JSONDecodeError:
        return None, "herdr_unavailable"
    if "error" in data:
        return None, (data["error"] or {}).get("code") or "herdr_error"
    if rc != 0 or "result" not in data:
        return None, "herdr_unavailable"
    return data["result"], None


def herdr_json(*args):
    return herdr_call(*args)[0]


def git(root, *args):
    return run(["git", "-C", root, *args])


def git_out(args):
    """owners.git with a longer timeout: the hooks fail open after 2 seconds, this script waits and fails clearly."""
    return owners.git(args, timeout=60)


def main_checkout(path):
    """The main checkout of the repository holding the existing directory `path`, or None (owners.main_checkout_of)."""
    return owners.main_checkout_of(path, git_out) if os.path.isdir(path) else None


def norm_root(root):
    """The repository `root` belongs to, named by its main checkout. Exits 1 when there is none to name."""
    main = main_checkout(root)
    if main:
        return main
    if not os.path.isdir(root) or git(root, "rev-parse", "--git-dir")[0] != 0:
        die(f"not a git repository: {root}")
    entries = owners.worktree_list(root, git_out)
    if entries and entries[0]["bare"]:
        die(f"{root} belongs to a bare repository: it has no main checkout to record workers under")
    die(f"cannot tell the main checkout of {root}: git names no checkout as the repository's main worktree "
        "(a --separate-git-dir repository seen from a linked worktree, for example)")


REPOS = {}


def repo_of(root):
    """The repository a recorded root counts under: its main checkout while the directory exists and git names one
    (a record written before roots were main checkouts may name a linked worktree), else the root as recorded.
    Resolved once per root and process."""
    if root not in REPOS:
        REPOS[root] = main_checkout(root) or root
    return REPOS[root]


def find(runs, root, name, state=None):
    hits = [r for r in runs
            if r["name"] == name and (state is None or r["state"] == state) and repo_of(r["root"]) == root]
    return hits[-1] if hits else None


def current_session(pane):
    """Return herdr's agent_session for the pane ({agent, kind, source, value}) or None."""
    info = herdr_json("pane", "get", pane)
    if not info:
        return None
    return (info.get("pane") or {}).get("agent_session") or None


def session_fields(sess):
    sess = sess or {}
    return {"agent": sess.get("agent"), "session_id": sess.get("value"), "session_source": sess.get("source")}


def cmd_add(a):
    runs = load()
    root = norm_root(a.root)
    if find(runs, root, a.name, "open"):
        die(f"an open run named {a.name} already exists for {root}")
    runs.append({
        "name": a.name, "root": root, "branch": a.branch, "base": a.base, "from_branch": a.from_branch,
        "worktree": a.worktree, "workspace": a.workspace, "pane": a.pane, "placement": a.placement,
        "brief": a.brief, "summary": a.summary, **session_fields(current_session(a.pane)),
        "model": a.model, "effort": a.effort, "agy_trusted": a.agy_trusted, "state": "open",
        "created_at": now(),
        "cleaned_at": None,
    })
    if a.agent:   # start.py knows the agent it started; herdr may not report one yet (codex reports no session)
        runs[-1]["agent"] = a.agent
    save(runs)
    print(json.dumps(runs[-1], ensure_ascii=False))


PLACEMENTS = ("workspace", "tab")


def placement(r):
    return r.get("placement") or "workspace"


def inside(path, top):
    return path == top or path.startswith(top.rstrip(os.sep) + os.sep)


def companion_tabs(r):
    """([tab ids], error): a dispatch plan's reviewer tab `<plan>-rev` beside its recorded implementer `<plan>-impl`
    (references/dispatch.md), in the same space, with a pane working in the same worktree. A workspace placement
    closes it with the workspace; a tab placement must judge and close it itself. Any other tab is left alone."""
    if not r["name"].endswith("-impl"):
        return [], None
    want = r["name"][:-len("-impl")] + "-rev"
    tabs, err = herdr_call("tab", "list", "--workspace", r["workspace"])
    if err:
        return None, err
    panes, err = herdr_call("pane", "list", "--workspace", r["workspace"])
    if err:
        return None, err
    ids = {t.get("tab_id") for t in (tabs or {}).get("tabs") or [] if t.get("label") == want}
    wt = os.path.realpath(r["worktree"])
    return sorted({p["tab_id"] for p in (panes or {}).get("panes") or []
                   if p.get("tab_id") in ids and inside(os.path.realpath(p.get("cwd") or "/"), wt)}), None


def tab_facts(r):
    """(facts, error) for a tab worker, read from its pane and tab only: the space it runs in is someone else's."""
    pane, err = herdr_call("pane", "get", r["pane"])
    if err and err != "pane_not_found":
        return None, err
    info = (pane or {}).get("pane") or {}
    tab = {}
    if info.get("tab_id"):
        t, err = herdr_call("tab", "get", info["tab_id"])
        if err and err != "tab_not_found":
            return None, err
        tab = (t or {}).get("tab") or {}
        if tab.get("label") != r["name"]:
            # worker-pane.py labels the worker's tab with its name. Another label means the recorded pane's
            # tab is not the worker's any more (ids reused after a herdr restart, or the user took it over).
            tab = {}
    facts = {"tab": info.get("tab_id") if tab else None, "tab_open": bool(tab),
             "agent_status": tab.get("agent_status"), "focused": tab.get("focused", False)}
    sess = info.get("agent_session")
    if tab and sess and sess.get("value"):
        facts.update(session_fields(sess))
    ids, err = companion_tabs(r)
    if err:
        return None, err
    facts["companions"] = []
    for tid in ids:
        t, err = herdr_call("tab", "get", tid)
        if err and err != "tab_not_found":
            return None, err
        t = (t or {}).get("tab") or {}
        if t:
            facts["companions"].append({"tab": tid, "label": t.get("label"), "agent_status": t.get("agent_status"),
                                        "focused": t.get("focused", False)})
    return facts, None


def workspace_facts(r):
    ws, err = herdr_call("workspace", "get", r["workspace"])
    if err and err != "workspace_not_found":
        return None, err
    wsinfo = (ws or {}).get("workspace") or {}
    facts = {"workspace_open": bool(wsinfo), "agent_status": wsinfo.get("agent_status"),
             "focused": wsinfo.get("focused", False)}
    if wsinfo:
        sess = current_session(r["pane"])
        if sess and sess.get("value"):
            facts.update(session_fields(sess))
    return facts, None


def plural(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


def resolves(root, ref):
    return git(root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")[0] == 0


def count(root, *revs):
    rc, out = git(root, "rev-list", "--count", *revs)
    return int(out) if rc == 0 and out.isdigit() else None


def lines(root, *args):
    rc, out = git(root, *args)
    return out.splitlines() if rc == 0 and out else ([] if rc == 0 else None)


def work_state(r):
    """Where the run's work stands against the branch it came from. Informational only: it never blocks cleanup,
    because the branch and its commits stay and a cleaned worker can be resumed."""
    root, branch, base = r["root"], r["branch"], r["base"]
    w = {"state": "unknown", "into": None, "commits": None, "pushed": False}
    if not os.path.isdir(root):
        return {**w, "text": "unknown: repository not found"}
    if not resolves(root, f"refs/heads/{branch}"):
        return {**w, "text": "unknown: branch not found"}
    if git(root, "rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{branch}")[0] == 0:
        w["pushed"] = count(root, f"origin/{branch}..{branch}") == 0
    own = count(root, f"{base}..{branch}") if resolves(root, base) else None
    fb = r.get("from_branch")
    targets = [t for t in (fb, f"origin/{fb}") if fb and resolves(root, t)]
    w["commits"] = count(root, f"{targets[0]}..{branch}") if targets else own
    if own == 0:
        return {**w, "state": "no_commits", "commits": 0, "text": "no commits"}
    for t in targets:
        if git(root, "merge-base", "--is-ancestor", branch, t)[0] == 0:
            return {**w, "state": "merged", "into": t, "text": f"merged into {t}"}
    for t in targets:
        # `git cherry` lists the commits t lacks, skipping merges: "-" when an equivalent patch is in t (a
        # cherry-pick, a rebase merge, a one-commit squash). No line at all is not "by patch": nothing to compare.
        out = lines(root, "cherry", t, branch)
        if out and all(line.startswith("-") for line in out):
            return {**w, "state": "same_patches", "into": t, "text": f"in {t} by patch (cherry-pick or rebase)"}
    # Every file the branch changed since it started is identical in t (a squash merge). The set comes from the
    # recorded base, not the merge-base: after t was merged back into the branch that would be t itself. A base
    # made stale that way only adds files, which can make this miss a match, never claim a false one.
    changed = set(lines(root, "diff", "--no-renames", "--name-only", base, branch) or []) \
        if own is not None else set()
    if changed:
        for t in targets:
            differ = lines(root, "diff", "--no-renames", "--name-only", t, branch)
            if differ is not None and not changed & set(differ):
                return {**w, "state": "same_content", "into": t, "text": f"in {t} by content (squash merge)"}
    if w["pushed"]:
        return {**w, "state": "pushed", "text": "pushed, not merged"}
    if w["commits"] is None:
        return {**w, "text": "unknown: commits could not be counted"}
    return {**w, "state": "not_merged", "text": f"not merged ({plural(w['commits'], 'commit')})"}


WORK_STATES = ("no_commits", "merged", "same_patches", "same_content", "pushed", "not_merged", "unknown")

# The order the cleanup list shows workers in: done first, then working, then idle, then anything else (blocked,
# unknown, no agent running). Within one status the registry order stays (the sort is stable).
STATUS_ORDER = ("done", "working", "idle")


def status_rank(entry):
    s = entry.get("agent_status")
    return STATUS_ORDER.index(s) if s in STATUS_ORDER else len(STATUS_ORDER)


def last_activity(r, work):
    """The branch's last commit (committer date), or when the run started if it has no commits of its own."""
    if work["state"] not in ("no_commits", "unknown"):
        rc, out = git(r["root"], "log", "-1", "--format=%cI", r["branch"])
        if rc == 0 and out:
            return out
    return r.get("created_at")


def summary(r):
    """The run's one-line task summary: recorded by `add --summary`, or for an older run the title of its brief,
    `# [<name>] <summary>`. None when neither is there."""
    if r.get("summary"):
        return r["summary"]
    try:
        with open(r.get("brief") or "", encoding="utf-8") as f:
            first = f.readline().strip()
    except (OSError, UnicodeDecodeError):
        return None
    head = f"# [{r['name']}] "
    if not first.startswith(head):
        return None
    return first[len(head):].strip() or None


# Directories and files a tool makes again from tracked files or a lock file: dependencies, bytecode, tool caches,
# OS litter. They are counted apart, so that what only the worker made (notes, ledgers, .env) is not buried under
# thousands of cache files. Build outputs (build/, dist/, target/) are not here: the names are generic, and what is
# in them may have taken long to make or not be reproducible.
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


def ignored_listing(wt):
    """(paths, caches, files) git ignores in the worktree, or None when git cannot tell. `paths` are git's entries (a
    directory once, ending in /), `caches` the entries under a cache name (CACHES), which are not walked, and `files`
    every other ignored file (relative paths; a symlink is a file and is never followed)."""
    rc, out = run(["git", "-C", wt, "status", "--porcelain", "-z", "--ignored=matching", "--untracked-files=normal"])
    if rc != 0:
        return None
    paths, caches, files = [], [], []
    for item in out.split("\0"):
        if not item.startswith("!! "):
            continue
        rel = item[3:]
        if any(is_cache(part) for part in rel.rstrip("/").split("/")):
            caches.append(rel)
            continue
        paths.append(rel)
        if not rel.endswith("/"):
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
    """What git ignores in the worktree and removing it deletes: {files, bytes, paths, caches, text}, or None when
    git cannot tell (ignored_listing). Never a blocker: the user decides knowing it. Untracked files that are not
    ignored are already an "uncommitted change" blocker."""
    listing = ignored_listing(wt)
    if listing is None:
        return None
    paths, caches, files = listing
    size = sum(lsize(os.path.join(wt, f)) for f in files)
    shown = ", ".join(paths[:3]) + (", …" if len(paths) > 3 else "")
    text = f"{plural(len(files), 'ignored file')} ({size_text(size)}): {shown}" if files else None
    return {"files": len(files), "bytes": size, "paths": paths, "caches": caches, "text": text}


def agents_in(wt, judged, agents):
    """Blockers for agents working in the worktree that the run's own checks did not judge: another session's
    worker, or one the user started there by hand. Removing the worktree takes away the directory they work in."""
    top = os.path.realpath(wt)
    blockers = []
    for a in agents:
        if a.get("agent_status") not in ("working", "blocked") or a.get("pane_id") in judged \
                or a.get("tab_id") in judged or a.get("workspace_id") in judged:
            continue
        if not any(inside(os.path.realpath(a.get(k) or "/"), top) for k in ("cwd", "foreground_cwd")):
            continue
        name = a.get("name")
        if not name and a.get("tab_id"):
            t, _ = herdr_call("tab", "get", a["tab_id"])
            name = ((t or {}).get("tab") or {}).get("label")
        blockers.append(f"{name or 'pane ' + a.get('pane_id', '?')} is {a['agent_status']} in its worktree")
    return blockers


AGENTS = {}


def all_agents():
    """(herdr's agent list, error), asked once per scan."""
    if "list" not in AGENTS:
        res, err = herdr_call("agent", "list")
        AGENTS["list"] = ((res or {}).get("agents") or [], err)
    return AGENTS["list"]


def classify(r):
    """Return (facts, blockers). Nothing about where the work stands blocks: only what would lose work or cut off
    a live worker does, and an unknown herdr status, which is never read as "closed"."""
    blockers, facts = [], {"placement": placement(r), "agent_status": None, "focused": False}
    tab = facts["placement"] == "tab"
    found, err = tab_facts(r) if tab else workspace_facts(r)
    if err:
        blockers.append(f"herdr could not be queried ({err})")
    else:
        facts.update(found)
        if facts["agent_status"] in ("working", "blocked"):
            blockers.append(facts["agent_status"])
        if facts["focused"]:
            blockers.append(f"user is viewing its {'tab' if tab else 'workspace'}")
        for c in facts.get("companions") or []:
            if c["agent_status"] in ("working", "blocked"):
                blockers.append(f"{c['label']} is {c['agent_status']}")
            if c["focused"]:
                blockers.append(f"user is viewing {c['label']}")

    wt, root = r["worktree"], r["root"]
    facts["worktree_exists"] = os.path.isdir(wt)
    facts["remove_command"] = None
    facts["ignored"] = None
    if not err:
        # What the run's own checks already judged: its own pane while its workspace is open, or its own tab and a
        # plan's reviewer tab. Any other agent in the worktree is not in runs.json, and nothing else would stop the
        # cleanup from pulling the directory out from under it, even one in the worker's own workspace.
        if tab:
            judged = {c["tab"] for c in facts["companions"]} | ({facts["tab"]} if facts["tab_open"] else set())
        else:
            judged = {r["pane"]} if facts["workspace_open"] else set()
        agents, aerr = all_agents()
        if aerr:
            err = aerr
            blockers.append(f"herdr could not be queried ({aerr})")
        else:
            blockers += agents_in(wt, judged, agents)
    if not facts["worktree_exists"]:
        # removed outside this skill: nothing left to delete, only the record to mark
        return facts, blockers
    rc, dirty = git(wt, "status", "--porcelain", "--untracked-files=all")
    if rc != 0:
        blockers.append("git status failed")
    else:
        if dirty:
            blockers.append(plural(len(dirty.splitlines()), "uncommitted change"))
        # A commit made on a detached HEAD is on no branch: it would go with the worktree.
        n = count(wt, "HEAD", "--not", "--branches", "--tags", "--remotes")
        if n is None:
            blockers.append("could not read the worktree's HEAD")
        elif n:
            blockers.append(f"{plural(n, 'commit')} on no branch (detached HEAD)")
        facts["ignored"] = ignored_files(wt)
    if err:
        return facts, blockers
    # The user may have closed the workspace by hand; the worktree then has no workspace to remove it with.
    # A tab worker's worktree was never opened in herdr: git removes it (refusing uncommitted changes), and only
    # then is its own tab closed, never the space it runs in.
    if tab:
        closing = ([facts["tab"]] if facts["tab_open"] else []) + [c["tab"] for c in facts["companions"]]
        facts["remove_command"] = f'git -C {root} worktree remove {wt}' + "".join(
            f" && herdr tab close {t}" for t in closing)
    else:
        facts["remove_command"] = (f'herdr worktree remove --workspace {r["workspace"]}' if facts["workspace_open"]
                                   else f'git -C {root} worktree remove {wt}')
    return facts, blockers


def cmd_scan(a):
    # Each run under its repository (repo_of), so a record that names a linked worktree joins its main checkout's.
    open_runs = [dict(r, root=repo_of(r["root"])) for r in load() if r["state"] == "open"]
    if a.all:
        roots = list(dict.fromkeys(r["root"] for r in open_runs))
    else:
        roots = [norm_root(a.root)]
    out = {"workers": [], "open_elsewhere": sum(r["root"] not in roots for r in open_runs),
           "untracked_worktrees": []}
    for root in roots:
        if a.fetch and os.path.isdir(root):
            git(root, "fetch", "--quiet", "--all", "--prune")
        tracked = set()
        for r in open_runs:
            if r["root"] != root:
                continue
            tracked.add(os.path.realpath(r["worktree"]))
            facts, blockers = classify(r)
            work = work_state(r)
            out["workers"].append({
                "name": r["name"], "branch": r["branch"], "root": root, "summary": summary(r),
                "worktree": r["worktree"], "workspace": r["workspace"], **facts,
                "created_at": r.get("created_at"), "last_activity": last_activity(r, work), "work": work,
                "cleanable": not blockers, "blockers": blockers,
                "agent": facts.get("agent") or r.get("agent"),
                "session_id": facts.get("session_id") or r.get("session_id")})
        wl = (herdr_json("worktree", "list", "--cwd", root) if os.path.isdir(root) else None) or {}
        for w in wl.get("worktrees", []):
            if w.get("is_linked_worktree") and os.path.realpath(w.get("path") or "/") not in tracked:
                out["untracked_worktrees"].append({"root": root, "path": w.get("path"), "branch": w.get("branch"),
                                                   "workspace": w.get("open_workspace_id")})
    out["workers"].sort(key=status_rank)
    print(json.dumps(out, ensure_ascii=False, indent=2))


def trash_dir():
    """Where backups of overwritten files go: the user's trash, so they are found and emptied like any deleted file."""
    if sys.platform == "darwin":
        return os.path.expanduser("~/.Trash")
    base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(base, "Trash", "files")


def backup_dir(name):
    """A new folder in the trash, <name>-copyback-<time>, for the main checkout's files a copy overwrites."""
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    base = os.path.join(trash_dir(), f"{name}-copyback-{stamp}")
    os.makedirs(trash_dir(), exist_ok=True)
    for n in range(1, 100):
        path = base if n == 1 else f"{base}-{n}"
        try:
            os.mkdir(path)
            return path
        except FileExistsError:
            continue
    raise OSError(f"cannot make a backup folder like {base}")


def same_file(a, b):
    """Byte for byte the same (a symlink: the same target)."""
    if os.path.islink(a) or os.path.islink(b):
        return os.path.islink(a) and os.path.islink(b) and os.readlink(a) == os.readlink(b)
    return os.path.isfile(b) and filecmp.cmp(a, b, shallow=False)


def blocked_by_type(dest, into):
    """True when dest cannot take a file: it is a directory, or a parent on the way is not one."""
    if os.path.isdir(dest) and not os.path.islink(dest):
        return True
    d = os.path.dirname(dest)
    while d != into and not os.path.lexists(d):
        d = os.path.dirname(d)
    return not os.path.isdir(d)


def copy_plan(r, into):
    """What copying the run's ignored files (caches left out) into the same paths under `into` would do, per file:
    add (not there), same (identical, nothing to do), overwrite (different and not newer than the worker's),
    newer_in_main (different and newer: ask first), tracked_in_main or not_ignored_in_main (copying would leave an
    uncommitted change there: ask first), conflict (a directory, or a file where a directory is needed)."""
    wt = r["worktree"]
    if not os.path.isdir(wt):
        die(f"the worktree of {r['name']} is gone: {wt}")
    listing = ignored_listing(wt)
    if listing is None:
        die(f"git cannot list the ignored files of {wt}")
    _, caches, files = listing
    ignored = set()
    if files:
        p = subprocess.run(["git", "-C", into, "check-ignore", "-z", "--stdin"], input="\0".join(files) + "\0",
                           capture_output=True, text=True, timeout=60)
        if p.returncode not in (0, 1):
            die(f"git check-ignore failed in {into}: {p.stderr.strip()}")
        ignored = set(filter(None, p.stdout.split("\0")))
    plan = []
    for f in files:
        src, dest = os.path.join(wt, f), os.path.join(into, f)
        if f not in ignored:
            # check-ignore never reports a tracked file as ignored; tell the two apart for the question
            tracked = git(into, "ls-files", "--error-unmatch", "--", f)[0] == 0
            action = "tracked_in_main" if tracked else "not_ignored_in_main"
        elif blocked_by_type(dest, into):
            action = "conflict"
        elif not os.path.lexists(dest):
            action = "add"
        elif same_file(src, dest):
            action = "same"
        elif os.lstat(dest).st_mtime > os.lstat(src).st_mtime:
            action = "newer_in_main"
        else:
            action = "overwrite"
        plan.append({"path": f, "bytes": lsize(src), "action": action})
    return {"name": r["name"], "worktree": wt, "into": into, "files": plan, "caches": caches}


ASK_FIRST = ("newer_in_main", "tracked_in_main", "not_ignored_in_main")


def cmd_copy_ignored(a):
    """Copy a run's ignored files into the same paths in the main checkout, before cleanup deletes them (--plan shows
    what would happen; --apply does it, also for the --approve'd paths the plan said to ask about). Nothing in the
    main checkout is deleted; an overwritten file is kept in a backup folder in the trash. Every copied file is
    compared byte for byte; any failure makes `ok` false and the exit code 1, and the worktree must then stay."""
    root = norm_root(a.root)
    r = find(load(), root, a.name, "open")
    if not r:
        die(f"no open run named {a.name}")
    plan = copy_plan(r, root)
    if a.plan:
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        return
    approved = set(a.approve or [])
    out = {"ok": True, "name": r["name"], "into": root, "copied": [], "bytes": 0, "overwritten": [],
           "backup_dir": None, "skipped": [], "failed": []}
    for f in plan["files"]:
        path, action = f["path"], f["action"]
        if action == "same":
            continue
        if action == "conflict":
            # it cannot be copied, and the worktree must not take it away unseen
            out["ok"] = False
            out["failed"].append({"path": path, "error": "conflict: a directory, or a file where a directory is needed"})
            continue
        if action in ASK_FIRST and path not in approved:
            out["skipped"].append({"path": path, "reason": action})
            continue
        src, dest = os.path.join(r["worktree"], path), os.path.join(root, path)
        try:
            if os.path.lexists(dest):
                if not out["backup_dir"]:
                    out["backup_dir"] = backup_dir(r["name"])
                backup = os.path.join(out["backup_dir"], path)
                os.makedirs(os.path.dirname(backup), exist_ok=True)
                shutil.copy2(dest, backup, follow_symlinks=False)
                if not same_file(dest, backup):
                    raise OSError("the backup does not match the file it keeps")
                out["overwritten"].append({"path": path, "backup": backup})
            # Copied beside the target and checked there, then put in place in one step: a failure leaves the main
            # checkout's file as it was.
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            tmp = os.path.join(os.path.dirname(dest), f".{os.path.basename(dest)}.copyback-{os.getpid()}")
            try:
                shutil.copy2(src, tmp, follow_symlinks=False)
                if not same_file(src, tmp):
                    raise OSError("the copy does not match the worker's file")
                os.replace(tmp, dest)
            finally:
                if os.path.lexists(tmp):
                    os.remove(tmp)
            if not same_file(src, dest):
                raise OSError("the copy does not match the worker's file")
        except OSError as e:
            out["ok"] = False
            out["failed"].append({"path": path, "error": str(e)})
            continue
        out["copied"].append({"path": path, "bytes": f["bytes"]})
        out["bytes"] += f["bytes"]
    print(json.dumps(out, ensure_ascii=False, indent=2))
    if not out["ok"]:
        sys.exit(1)


def cmd_mark_cleaned(a):
    runs = load()
    r = find(runs, norm_root(a.root), a.name, "open")
    if not r:
        die(f"no open run named {a.name}")
    if a.session_id:
        r["session_id"] = a.session_id
    if a.agent:
        r["agent"] = a.agent
    r["state"], r["cleaned_at"] = "cleaned", now()
    if r.get("agy_trusted"):   # start.py added the worktree to agy's trusted workspaces; take exactly that out
        try:
            agy_trust.remove(r["worktree"])
            r["agy_trusted"] = False
        except (agy_trust.AgyTrustError, OSError) as e:
            print(f"warning: {r['worktree']} stays in agy's trusted workspaces: {e}", file=sys.stderr)
    save(runs)
    print(json.dumps(r, ensure_ascii=False, indent=2))


def cmd_mark_open(a):
    runs = load()
    r = find(runs, norm_root(a.root), a.name, "cleaned")
    if not r:
        die(f"no cleaned run named {a.name}")
    r.update(state="open", workspace=a.workspace, pane=a.pane, cleaned_at=None, placement=a.placement or placement(r))
    # The resumed (or freshly started) agent may report a different agent or session; keep the clues current.
    sess = current_session(a.pane)
    if sess and sess.get("value"):
        r.update(session_fields(sess))
    save(runs)
    print(json.dumps(r, ensure_ascii=False))


def cmd_relocate(a):
    """An open run whose workspace or tab was closed and given back (place.py reopen) lives in a new place."""
    runs = load()
    r = find(runs, norm_root(a.root), a.name, "open")
    if not r:
        die(f"no open run named {a.name}")
    r.update(workspace=a.workspace, pane=a.pane, placement=a.placement or placement(r))
    r.update({k: getattr(a, k) for k in ("agent", "model", "effort") if getattr(a, k, None)})
    sess = current_session(a.pane)
    if sess and sess.get("value"):
        r.update(session_fields(sess))
    save(runs)
    print(json.dumps(r, ensure_ascii=False))


def cmd_show(a):
    root = norm_root(a.root)
    runs = [r for r in load() if (a.name is None or r["name"] == a.name) and repo_of(r["root"]) == root]
    print(json.dumps(runs, ensure_ascii=False, indent=2))


def cmd_root(a):
    """SKILL.md step 0: the repository (its main checkout) and the checkout the session works in."""
    root = norm_root(a.path)
    rc, checkout = git(a.path, "rev-parse", "--show-toplevel")
    if rc != 0:
        die(f"not inside a checkout: {a.path}")
    print(json.dumps({"root": root, "checkout": checkout}, ensure_ascii=False))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("root"); s.add_argument("--path", required=True)
    s = sub.add_parser("add")
    for k in ("name", "root", "branch", "base", "from-branch", "worktree", "workspace", "pane"):
        s.add_argument(f"--{k}", required=True)
    s.add_argument("--placement", choices=PLACEMENTS, required=True)   # place.py's output; no default to fall back on
    s.add_argument("--brief")
    s.add_argument("--summary")   # the one-line task summary of SKILL.md step 3 (the brief's title)
    s.add_argument("--agent"); s.add_argument("--model"); s.add_argument("--effort")   # what start.py started
    s.add_argument("--agy-trusted", action="store_true")   # start.py added the worktree to agy's trusted workspaces
    s = sub.add_parser("scan")
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument("--root")
    g.add_argument("--all", action="store_true")
    s.add_argument("--fetch", action="store_true")
    s = sub.add_parser("mark-cleaned"); s.add_argument("--root", required=True); s.add_argument("--name", required=True)
    s.add_argument("--session-id"); s.add_argument("--agent")
    for cmd in ("mark-open", "relocate"):
        s = sub.add_parser(cmd); s.add_argument("--root", required=True); s.add_argument("--name", required=True)
        s.add_argument("--workspace", required=True); s.add_argument("--pane", required=True)
        s.add_argument("--placement", choices=PLACEMENTS)
    s.add_argument("--agent"); s.add_argument("--model"); s.add_argument("--effort")   # relocate: start.py --replace
    s = sub.add_parser("show"); s.add_argument("--root", required=True); s.add_argument("--name")
    s = sub.add_parser("copy-ignored"); s.add_argument("--root", required=True); s.add_argument("--name", required=True)
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument("--plan", action="store_true")
    g.add_argument("--apply", action="store_true")
    s.add_argument("--approve", action="append", metavar="PATH")   # a path the plan said to ask about, approved
    a = p.parse_args()
    if a.cmd in ("add", "mark-cleaned", "mark-open", "relocate"):
        # read, change and write runs.json under one lock: workers started at the same time (start.py) must not
        # overwrite each other's records
        os.makedirs(data_dir(), exist_ok=True)
        lock = open(registry_path() + ".lock", "a")
        fcntl.flock(lock, fcntl.LOCK_EX)
    {"root": cmd_root, "add": cmd_add, "scan": cmd_scan, "mark-cleaned": cmd_mark_cleaned,
     "mark-open": cmd_mark_open, "relocate": cmd_relocate, "show": cmd_show,
     "copy-ignored": cmd_copy_ignored}[a.cmd](a)


if __name__ == "__main__":
    main()
