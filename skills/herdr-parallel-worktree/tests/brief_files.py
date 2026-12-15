"""Briefs as finalize-brief.py leaves them, for tests that need the skill's record of a worker: the brief's
`- Worktree:` and `- Worker:` lines in `## Environment` (scripts/hooks/owners.py reads them)."""
import os


def briefs_dir(data_home):
    return os.path.join(data_home, "herdr-parallel-worktree", "briefs")


def write_brief(data_home, name, worktree=None, branch=None, summary="Do the task", worker_line=True, title=True,
                file=None, folder=None, workdir=None, mtime=None):
    """Write a finalized brief; returns its path. `worker_line=False` leaves out `- Worker:` (the title names the
    worker), `title=False` the `# [name]` title; `workdir` writes a --dir worker's line instead of `Worktree:`;
    `folder` writes it elsewhere than the briefs folder; `mtime` (seconds) orders briefs."""
    folder = folder or briefs_dir(data_home)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, file or f"{name}-20261215-000000.md")
    env = []
    if workdir:
        env.append(f"- Working directory: `{workdir}` (no worktree or branch of its own)")
    elif worktree:
        env.append(f"- Worktree: `{worktree}`" + (f" (branch `{branch}`)" if branch else ""))
        if worker_line:
            env.append(f"- Worker: `{name}`")
    head = [f"# [{name}] {summary}", ""] if title else ["# A task", ""]
    text = head + (["## Environment", ""] + env + [""] if env else []) + ["## Goal", "", "The goal.", ""]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(text))
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path
