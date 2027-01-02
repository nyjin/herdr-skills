# Reopening a worker

Use when the user asks to bring back a worker — "reopen proj-101", "bring back proj-101", "continue the payments worker" (in any language) — for a worker that was cleaned up and for one whose worktree remains but whose session no longer runs: its agent exited, or its tab or workspace was closed (SKILL.md, "States": worker state none).

Reopening starts a fresh session on the worker's branch; it does not resume the old conversation (the cleanup report gives the user the agent's resume command for that). The work's record is its branch, its briefs and its worker folder.

## 1. Find the worker

```bash
uv run --quiet --script "<skill directory>/scripts/workers.py" show --root "$ROOT" --name <name>
```

Result and errors: `workers.py show` (SKILL.md, "Commands"). Act on the entry:

- `<name>` is in an entry's `names` but is not its `name`: it is a tab started beside that worker (`start.py --tab-of`, such as its read-only worker `<that name>-rev`). Do not reopen it with this procedure, which would give it the worker's place and its worktree to write in. While the worker runs, give the tab a fresh session with `start.py --replace --name <name> --summary '<its summary>' --brief "<a new brief>"` while a brief names it. If no brief names it and the tab is closed, start it with `--tab-of <that name>` in place of `--replace`.
- `[]`: no worktree of that name is open, and none was cleaned with its branch kept in this repository. List the workers (`show` without `--name`) and ask which one. A worker without a worktree (`start.py --dir`), and a tab beside one, have none.
- `state: open`, `pane` set: its tab is still there (in its workspace for `placement: workspace`, or a tab for `placement: tab`). Tell the user where it is in the sidebar; if its agent exited there, note its worktree's `HEAD` (`git -C <worktree> rev-parse HEAD`, the new task's base), write its brief (step 2) and start a fresh session in its place with `start.py --replace --name <name> --summary '<one line>' --brief "<brief>"`, passing its `agent`, `model` and `effort`.
- `state: open`, `pane: null`: its tab or workspace was closed and the worktree kept, so its session no longer runs. Start a fresh session for it as for an exited agent above: `start.py --replace` places it again.
- `state: cleaned`: the worktree directory is gone and the branch is still in `ROOT`. Steps 2 and 3 start it again.

## 2. Write its brief

Write a new brief (SKILL.md step 2) under its name. Its references name its latest brief (`brief`) and its worker folder, which that brief names; its goal and steps are the work it is reopened for, or, with none given, to carry on from where that brief and the branch leave off. The worker folder stays the one it was first started with.

## 3. Start it on its branch

```bash
uv run --quiet --script "<skill directory>/scripts/start.py" --name <name> --summary '<one-line task summary>' --brief "<brief path>" --root "$CHECKOUT" --branch <branch> --existing --path "<worktree>" --outside "<worker folder>" "worker folder" --agent <agent> --model <model> --effort <effort>
```

Result and errors: `start.py` (SKILL.md, "Commands").

- `<branch>` and `<worktree>` are the entry's: the worktree comes back at the same path. `base` in its output is the branch's tip at the start, the base for SKILL.md step 5.
- Pass the entry's `agent`, `model` and `effort` unless the user names others; leave out what is `null`, and the config's apply.
- Its `pre-start` and `post-start` steps run as for any new worker: give the Bash call a timeout that covers them (SKILL.md step 3).

Then, as SKILL.md step 4 does, start the wait and report it as for a new worker, saying it is a fresh session on its branch.
