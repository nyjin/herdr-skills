#!/usr/bin/env python3
"""Registry of the worktree workers herdr-parallel-worktree started (DATA_DIR/runs.json): cleanup and resume.

Usage:
  runs.py root --path P                   {"root": the main checkout of P's repository, "checkout": P's checkout}
  runs.py add --name N --root ROOT --branch B --base SHA --from-branch FB --worktree WT --workspace W --pane P
              --placement workspace|tab [--brief PATH] [--summary TEXT] [--agent A] [--model M] [--effort E]
              [--agy-trusted]             record a worker (start.py)
  runs.py scan (--root ROOT | --all) [--fetch]
                                          {workers, open_elsewhere, untracked_worktrees, unreadable}: each open
                                          run with its work state, ignored files and what blocks cleanup, by
                                          status; unreadable: [{name, root, worktree, missing}], records lacking a field
  runs.py mark-cleaned --root ROOT --name N
                                          also untrusts the worktree in agy when start.py trusted it
  runs.py mark-open --root ROOT --name N --workspace W --pane P [--placement workspace|tab]
                                          (mark-open, relocate: exit 1 when neither --placement nor the
                                          record gives a placement)
  runs.py relocate --root ROOT --name N --workspace W --pane P [--placement workspace|tab] [--agent A]
                   [--model M] [--effort E]
                                          an open run in a new place (start.py --replace)
  runs.py show --root ROOT [--name N]     the records (JSON)

--root may be any checkout of the repository; runs are kept under its main checkout (owners.main_checkout_of),
and a repository without one (bare) exits 1. `placement`: "workspace" (the worktree's own workspace) or "tab" (a
tab in `workspace`, judged and closed by its tab alone, with a plan's `<plan>-rev` tab).

Output is JSON on stdout; errors go to stderr with exit code 1.
DATA_DIR is ${HERDR_SKILLS_DATA_HOME:-~/.local/share/herdr-skills}/herdr-parallel-worktree.
"""
import argparse
import datetime
import fcntl
import json
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "hooks"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import agy_trust  # noqa: E402
import herdr_cli  # noqa: E402
import owners  # noqa: E402
import tabs  # noqa: E402


def registry_path():
    return os.path.join(tabs.data_dir(), "runs.json")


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
        os.makedirs(tabs.data_dir(), exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=tabs.data_dir(), prefix=".runs-", suffix=".json")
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


def named(given):
    """The recorded roots `--root given` names, the closest first: `given` itself (so a root `scan --all` lists works
    when passed back), then its main checkout."""
    return [given, os.path.realpath(given), norm_root(given)]


def find(runs, roots, name, state=None):
    """The latest record of `name` under the first of `roots` that has one."""
    for root in roots:
        hits = [r for r in runs
                if r.get("name") == name and (state is None or r.get("state") == state) and r.get("root") == root]
        if hits:
            return hits[-1]
    return None


SCANNED = ("name", "root", "branch", "base", "worktree", "workspace", "pane", "placement")


def lacking(r, fields=SCANNED):
    return [k for k in fields if not r.get(k)]


def open_runs():
    """(open records with every SCANNED field, [{name, root, worktree, missing}] for the others: reported, never
    guessed)."""
    runs, unreadable = [], []
    for r in load():
        if r.get("state") != "open":
            continue
        missing = lacking(r)
        if missing:
            unreadable.append({"name": r.get("name"), "root": r.get("root"), "worktree": r.get("worktree"),
                               "missing": missing})
        else:
            runs.append(r)
    return runs, unreadable


def in_scope(unreadable, roots, every):
    """The unreadable records a scan of `roots` (or of every repository) reports; one without a root always."""
    return [u for u in unreadable if every or u["root"] in roots or not u["root"]]


def recorded_worktrees(*records):
    """The resolved worktrees of open records, readable or not: never listed as untracked."""
    return {os.path.realpath(r["worktree"]) for rs in records for r in rs if r.get("worktree")}


def placement_of(r, given):
    """--placement, else the record's; exits 1 naming the record when neither is there."""
    if not (given or r.get("placement")):
        die(f"the record of {r['name']} has no placement: pass --placement")
    return given or r["placement"]


def cmd_add(a):
    runs = load()
    root = norm_root(a.root)
    if find(runs, named(a.root), a.name, "open"):
        die(f"an open run named {a.name} already exists for {root}")
    runs.append({
        "name": a.name, "root": root, "branch": a.branch, "base": a.base, "from_branch": a.from_branch,
        "worktree": a.worktree, "workspace": a.workspace, "pane": a.pane, "placement": a.placement,
        "brief": a.brief, "summary": a.summary, "agent": a.agent,
        "model": a.model, "effort": a.effort, "agy_trusted": a.agy_trusted, "state": "open",
        "created_at": now(),
        "cleaned_at": None,
    })
    save(runs)
    print(json.dumps(runs[-1], ensure_ascii=False))


PLACEMENTS = ("workspace", "tab")


def inside(path, top):
    return path == top or path.startswith(top.rstrip(os.sep) + os.sep)


def companion_tabs(r):
    """([tab ids], error): the `<plan>-rev` tabs beside a recorded `<plan>-impl` with a pane in its worktree."""
    if not r["name"].endswith("-impl"):
        return [], None
    want = r["name"][:-len("-impl")] + "-rev"
    listed, err = herdr_cli.call("tab", "list", "--workspace", r["workspace"])
    if err:
        return None, err
    panes, err = herdr_cli.call("pane", "list", "--workspace", r["workspace"])
    if err:
        return None, err
    ids = {t.get("tab_id") for t in (listed or {}).get("tabs") or [] if t.get("label") == want}
    wt = os.path.realpath(r["worktree"])
    return sorted({p["tab_id"] for p in (panes or {}).get("panes") or []
                   if p.get("tab_id") in ids and inside(os.path.realpath(p.get("cwd") or "/"), wt)}), None


def tab_facts(r):
    """(facts, error) for a tab worker, from its pane and tab only: the space it runs in is someone else's."""
    pane, err = herdr_cli.call("pane", "get", r["pane"])
    if err and err != "pane_not_found":
        return None, err
    info = (pane or {}).get("pane") or {}
    tab = {}
    if info.get("tab_id"):
        t, err = herdr_cli.call("tab", "get", info["tab_id"])
        if err and err != "tab_not_found":
            return None, err
        tab = (t or {}).get("tab") or {}
        if tab.get("label") != r["name"]:
            # another label: the tab is not the worker's (ids reused after a herdr restart, or taken over)
            tab = {}
    facts = {"tab": info.get("tab_id") if tab else None, "tab_open": bool(tab),
             "agent_status": tab.get("agent_status"), "focused": tab.get("focused", False)}
    facts["companions"], err = companions(r)
    if err:
        return None, err
    return facts, None


def companions(r):
    """([{tab, label, agent_status, focused}] of the open companion tabs, error)."""
    ids, err = companion_tabs(r)
    if err:
        return None, err
    found = []
    for tid in ids:
        t, err = herdr_cli.call("tab", "get", tid)
        if err and err != "tab_not_found":
            return None, err
        t = (t or {}).get("tab") or {}
        if t:
            found.append({"tab": tid, "label": t.get("label"), "agent_status": t.get("agent_status"),
                          "focused": t.get("focused", False)})
    return found, None


def workspace_facts(r):
    ws, err = herdr_cli.call("workspace", "get", r["workspace"])
    if err and err != "workspace_not_found":
        return None, err
    wsinfo = (ws or {}).get("workspace") or {}
    facts = {"workspace_open": bool(wsinfo), "agent_status": wsinfo.get("agent_status"),
             "focused": wsinfo.get("focused", False)}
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
    """Where the run's work stands against the branch it came from; never a blocker (the branch stays)."""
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
    found = landed(r, own is not None, targets)
    if found:
        state, into, text = found
        return {**w, "state": state, "into": into, "text": text}
    if w["pushed"]:
        return {**w, "state": "pushed", "text": "pushed, not merged"}
    if w["commits"] is None:
        return {**w, "text": "unknown: commits could not be counted"}
    return {**w, "state": "not_merged", "text": f"not merged ({plural(w['commits'], 'commit')})"}


def landed(r, has_base, targets):
    """(state, target, text) when one of the targets already holds the branch's work, else None."""
    root, branch = r["root"], r["branch"]
    for t in targets:
        if git(root, "merge-base", "--is-ancestor", branch, t)[0] == 0:
            return "merged", t, f"merged into {t}"
    for t in targets:
        # "-" marks a commit whose patch t has; no line at all compares nothing
        out = lines(root, "cherry", t, branch)
        if out and all(line.startswith("-") for line in out):
            return "same_patches", t, f"in {t} by patch (cherry-pick or rebase)"
    # A squash merge: the files changed since the recorded base (not the merge-base, which t may have moved) match t.
    changed = set(lines(root, "diff", "--no-renames", "--name-only", r["base"], branch) or []) if has_base else set()
    for t in targets if changed else ():
        differ = lines(root, "diff", "--no-renames", "--name-only", t, branch)
        if differ is not None and not changed & set(differ):
            return "same_content", t, f"in {t} by content (squash merge)"
    return None


WORK_STATES = ("no_commits", "merged", "same_patches", "same_content", "pushed", "not_merged", "unknown")

# The cleanup list's order; any other status comes last, and the stable sort keeps registry order within one.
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


def ignored_listing(wt):
    """(git's ignored entries, those under a CACHES name (not walked), every other ignored file), relative paths;
    None when git cannot tell. A symlink is a file and is never followed."""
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
    """{files, bytes, paths, caches, text} of what git ignores in the worktree, or None; never a blocker."""
    listing = ignored_listing(wt)
    if listing is None:
        return None
    paths, caches, files = listing
    size = sum(lsize(os.path.join(wt, f)) for f in files)
    shown = ", ".join(paths[:3]) + (", …" if len(paths) > 3 else "")
    text = f"{plural(len(files), 'ignored file')} ({size_text(size)}): {shown}" if files else None
    return {"files": len(files), "bytes": size, "paths": paths, "caches": caches, "text": text}


def agents_in(wt, judged, agents):
    """Blockers for agents working in the worktree that the run's own checks did not judge."""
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
            t, _ = herdr_cli.call("tab", "get", a["tab_id"])
            name = ((t or {}).get("tab") or {}).get("label")
        blockers.append(f"{name or 'pane ' + a.get('pane_id', '?')} is {a['agent_status']} in its worktree")
    return blockers


AGENTS = {}


def all_agents():
    """(herdr's agent list, error), asked once per scan."""
    if "list" not in AGENTS:
        res, err = herdr_cli.call("agent", "list")
        AGENTS["list"] = ((res or {}).get("agents") or [], err)
    return AGENTS["list"]


LIVE = ("working", "blocked")


def herdr_blockers(facts, tab):
    """Blockers in herdr's view of the worker and its companion tabs."""
    blockers = [facts["agent_status"]] if facts["agent_status"] in LIVE else []
    if facts["focused"]:
        blockers.append(f"user is viewing its {'tab' if tab else 'workspace'}")
    for c in facts.get("companions") or []:
        if c["agent_status"] in LIVE:
            blockers.append(f"{c['label']} is {c['agent_status']}")
        if c["focused"]:
            blockers.append(f"user is viewing {c['label']}")
    return blockers


def judged(r, facts):
    """The tab or pane ids whose agents the worker's own checks already judged."""
    if facts["placement"] == "tab":
        return {c["tab"] for c in facts["companions"]} | ({facts["tab"]} if facts["tab_open"] else set())
    return {r["pane"]} if facts["workspace_open"] else set()


def herdr_view(r, facts):
    """(blockers, error) from herdr: the worker, its companions and any other agent in its worktree.
    Adds the worker's herdr facts to facts."""
    tab = facts["placement"] == "tab"
    found, err = tab_facts(r) if tab else workspace_facts(r)
    if err:
        return [f"herdr could not be queried ({err})"], err
    facts.update(found)
    blockers = herdr_blockers(facts, tab)
    agents, err = all_agents()
    if err:
        return blockers + [f"herdr could not be queried ({err})"], err
    # any agent in the worktree that the checks above did not judge blocks too
    return blockers + agents_in(r["worktree"], judged(r, facts), agents), None


def git_blockers(wt):
    """(blockers, ignored files or None) from the worktree's git state."""
    rc, dirty = git(wt, "status", "--porcelain", "--untracked-files=all")
    if rc != 0:
        return ["git status failed"], None
    blockers = [plural(len(dirty.splitlines()), "uncommitted change")] if dirty else []
    n = count(wt, "HEAD", "--not", "--branches", "--tags", "--remotes")
    if n is None:
        blockers.append("could not read the worktree's HEAD")
    elif n:
        blockers.append(f"{plural(n, 'commit')} on no branch (detached HEAD)")
    return blockers, ignored_files(wt)


def remove_command(r, facts):
    # git removes a worktree herdr has no open workspace for; a tab worker's own tabs close after it
    wt, root = r["worktree"], r["root"]
    if facts["placement"] == "tab":
        closing = ([facts["tab"]] if facts["tab_open"] else []) + [c["tab"] for c in facts["companions"]]
        return f'git -C {root} worktree remove {wt}' + "".join(f" && herdr tab close {t}" for t in closing)
    if facts["workspace_open"]:
        return f'herdr worktree remove --workspace {r["workspace"]}'
    return f'git -C {root} worktree remove {wt}'


def classify(r):
    """(facts, blockers): what would lose work or cut off a live agent; an unknown herdr status blocks too."""
    facts = {"placement": r["placement"], "agent_status": None, "focused": False}
    blockers, err = herdr_view(r, facts)
    facts.update(worktree_exists=os.path.isdir(r["worktree"]), remove_command=None, ignored=None)
    if not facts["worktree_exists"]:
        # removed outside this skill: only the record is left to mark
        return facts, blockers
    found, facts["ignored"] = git_blockers(r["worktree"])
    blockers += found
    if not err:
        facts["remove_command"] = remove_command(r, facts)
    return facts, blockers


def worker(r):
    """The scan's entry for one open run."""
    facts, blockers = classify(r)
    work = work_state(r)
    return {"name": r["name"], "branch": r["branch"], "root": r["root"], "summary": r.get("summary"),
            "worktree": r["worktree"], "workspace": r["workspace"], **facts,
            "created_at": r.get("created_at"), "last_activity": last_activity(r, work), "work": work,
            "cleanable": not blockers, "blockers": blockers, "agent": r.get("agent")}


def scan_root(root, runs, tracked, fetch):
    """(workers, untracked worktrees) of one repository root."""
    if fetch and os.path.isdir(root):
        git(root, "fetch", "--quiet", "--all", "--prune")
    workers = [worker(r) for r in runs if r["root"] == root]
    wl = (herdr_cli.call("worktree", "list", "--cwd", root)[0] if os.path.isdir(root) else None) or {}
    untracked = [{"root": root, "path": w.get("path"), "branch": w.get("branch"),
                  "workspace": w.get("open_workspace_id")}
                 for w in wl.get("worktrees", [])
                 if w.get("is_linked_worktree") and os.path.realpath(w.get("path") or "/") not in tracked]
    return workers, untracked


def cmd_scan(a):
    runs, unreadable = open_runs()
    roots = list(dict.fromkeys(r["root"] for r in runs)) if a.all else [norm_root(a.root)]
    out = {"workers": [], "open_elsewhere": sum(r["root"] not in roots for r in runs), "untracked_worktrees": [],
           "unreadable": in_scope(unreadable, roots, a.all)}
    tracked = recorded_worktrees(runs, unreadable)
    for root in roots:
        workers, untracked = scan_root(root, runs, tracked, a.fetch)
        out["workers"] += workers
        out["untracked_worktrees"] += untracked
    out["workers"].sort(key=status_rank)
    print(json.dumps(out, ensure_ascii=False, indent=2))


def cmd_mark_cleaned(a):
    runs = load()
    r = find(runs, named(a.root), a.name, "open")
    if not r:
        die(f"no open run named {a.name}")
    if r.get("agy_trusted") and not r.get("worktree"):
        die(f"the record of {a.name} has no worktree: its agy trust cannot be taken out")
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
    r = find(runs, named(a.root), a.name, "cleaned")
    if not r:
        die(f"no cleaned run named {a.name}")
    r.update(state="open", workspace=a.workspace, pane=a.pane, cleaned_at=None, placement=placement_of(r, a.placement))
    save(runs)
    print(json.dumps(r, ensure_ascii=False))


def cmd_relocate(a):
    runs = load()
    r = find(runs, named(a.root), a.name, "open")
    if not r:
        die(f"no open run named {a.name}")
    r.update(workspace=a.workspace, pane=a.pane, placement=placement_of(r, a.placement))
    r.update({k: getattr(a, k) for k in ("agent", "model", "effort") if getattr(a, k, None)})
    save(runs)
    print(json.dumps(r, ensure_ascii=False))


def cmd_show(a):
    roots = named(a.root)
    runs = [r for r in load() if (a.name is None or r.get("name") == a.name) and r.get("root") in roots]
    print(json.dumps(runs, ensure_ascii=False, indent=2))


def cmd_root(a):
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
    s.add_argument("--summary")   # the one-line task summary of SKILL.md step 3
    s.add_argument("--agent"); s.add_argument("--model"); s.add_argument("--effort")   # what start.py started
    s.add_argument("--agy-trusted", action="store_true")   # start.py added the worktree to agy's trusted workspaces
    s = sub.add_parser("scan")
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument("--root")
    g.add_argument("--all", action="store_true")
    s.add_argument("--fetch", action="store_true")
    s = sub.add_parser("mark-cleaned"); s.add_argument("--root", required=True); s.add_argument("--name", required=True)
    for cmd in ("mark-open", "relocate"):
        s = sub.add_parser(cmd); s.add_argument("--root", required=True); s.add_argument("--name", required=True)
        s.add_argument("--workspace", required=True); s.add_argument("--pane", required=True)
        s.add_argument("--placement", choices=PLACEMENTS)
    s.add_argument("--agent"); s.add_argument("--model"); s.add_argument("--effort")   # relocate: start.py --replace
    s = sub.add_parser("show"); s.add_argument("--root", required=True); s.add_argument("--name")
    a = p.parse_args()
    if a.cmd in ("add", "mark-cleaned", "mark-open", "relocate"):
        # one lock from read to write: concurrent starts must not lose each other's records
        os.makedirs(tabs.data_dir(), exist_ok=True)
        lock = open(registry_path() + ".lock", "a")
        fcntl.flock(lock, fcntl.LOCK_EX)
    {"root": cmd_root, "add": cmd_add, "scan": cmd_scan, "mark-cleaned": cmd_mark_cleaned,
     "mark-open": cmd_mark_open, "relocate": cmd_relocate, "show": cmd_show}[a.cmd](a)


if __name__ == "__main__":
    main()
