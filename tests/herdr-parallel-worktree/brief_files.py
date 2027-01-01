"""Briefs as finalize-brief.py leaves them, for tests that need the skill's record of a worker: the brief's
`- Worktree:`, `- Repository:` and `- Worker:` lines in `## Environment` (scripts/hpw/state/owners.py reads them)."""
import os


def briefs_dir(data_home):
    return os.path.join(data_home, "herdr-parallel-worktree", "briefs")


def environment(name, where, opts):
    """The Environment lines: a --dir worker's directory, else the worktree and branch `where` names, the
    Repository line when `repository` names one, and the Worker line unless `worker_line=False`."""
    if opts.get("workdir"):
        return [f"- Working directory: `{opts['workdir']}` (no worktree or branch of its own)"]
    worktree, branch = (list(where) + [None, None])[:2]
    if not worktree:
        return []
    line = f"- Worktree: `{worktree}`" + (f" (branch `{branch}`)" if branch else "")
    repo = [f"- Repository: `{opts['repository']}`"] if opts.get("repository") else []
    return [line] + repo + ([f"- Worker: `{name}`"] if opts.get("worker_line", True) else [])


def write_brief(data_home, name, *where, **opts):
    """Write a finalized brief naming `where` (worktree, branch); returns its path. Options: `summary`;
    `worker_line=False` leaves out `- Worker:` (the title names the worker), `title=False` the `# [name]` title;
    `repository` writes the main checkout the worktree belongs to (a brief from before that line has none);
    `workdir` writes a --dir worker's line instead of `Worktree:`; `folder` writes it elsewhere than the briefs
    folder, `file` names it; `mtime` (seconds) orders briefs."""
    folder = opts.get("folder") or briefs_dir(data_home)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, opts.get("file") or f"{name}-20261215-000000.md")
    env = environment(name, where, opts)
    if "mode" in opts:
        from hpw.state import owners
        env.append(f"- Mode: `{owners.BRIEF_MODES[opts['mode']]}`")
    if "agent" in opts:
        env.append(f"- Agent: `{opts['agent']}`")
    head = [f"# [{name}] {opts.get('summary', 'Do the task')}", ""] if opts.get("title", True) else ["# A task", ""]
    text = head + (["## Environment", ""] + env + [""] if env else []) + ["## Goal", "", "The goal.", ""]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(text))
    if opts.get("mtime") is not None:
        os.utime(path, (opts["mtime"], opts["mtime"]))
    return path
