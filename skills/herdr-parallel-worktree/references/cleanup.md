# Cleaning up workers

Every worker with a worktree leaves it behind, with its workspace or, for a worker placed as a tab, its tab; a worker without a worktree of its own (started with `--dir` or `--tab-of`) leaves its tab. Finished work does not mean the worker may go: after it commits, the user may review and have it commit again, or keep it open to look at its history. So this skill never decides which workers may go. It lists the workers that can be cleaned up now, with the facts needed to decide, and the user picks.

Cleaning up removes the worktree and closes its workspace, or a tab worker's own tabs (a read-only worker's such as `<name>-rev` beside it included), never the space that tab is in. For a worker without a worktree of its own it only closes the tab: its files stay where they are. The branch, its commits and the briefs stay, which is what makes reopening possible; the agent's own session history stays too, for the user to resume by hand (section 4). Files git ignores in the worktree do not: the worker's notes, ledgers or `.env` go with it, so the list shows them before the user picks.

## When

Only at these three moments:

- **After new workers start**: at the end of the report (SKILL.md step 4).
- **At the end of a task or plan**: at the end of its report (SKILL.md step 5).
- **When the user asks**: "clean up the workers", "tidy up the old worktrees", "clean up every repository's workers" (in any language).

Never at any other time: not with a report in the middle of a task or plan, not to free a name. Never clean up without the user's go-ahead: only the workers the user picked go, and never suggest which ones to pick.

## 1. Scan

Scan the current repository: the repository this session works in, named by its main checkout, also when the session works in a linked worktree of it (SKILL.md step 0's `ROOT` when the user named no other repository); the working directory itself will do as `--root`. When `workers.py root` fails for it, there is no current repository, and the scan covers every repository:

```bash
if uv run --quiet --script "<skill directory>/scripts/workers.py" root --path "<this session's working directory>" >/dev/null 2>&1; then
  uv run --quiet --script "<skill directory>/scripts/workers.py" scan --root "<this session's working directory>"
else
  uv run --quiet --script "<skill directory>/scripts/workers.py" scan --all
fi
```

Result and errors: `workers.py scan` (SKILL.md, "Commands"); its fields: `workers.py --help`. `--all` when the user asks for every repository's workers, whatever the current repository; `--fetch` when the user wants merge and push status checked against the remote. `workers` holds only worktrees a brief names: herdr cannot tell which worktrees this skill created, and removing a worktree the user made by hand could destroy their work, so anything else is never removed. A read-only worker is left out of `tab_workers` when both it and its owner are `cleanable`: its tab goes with the owner.

Where the work stands (`work`) never blocks cleanup: the branch and its commits stay, and a cleaned worker can be reopened. It is there for the user to decide. A worker is `cleanable` unless its `blockers` say why not (worker states `working` and `blocked`, condition "being viewed": SKILL.md, "States"; uncommitted changes; a status that could not be read; for a `tab_workers` entry also condition "own background task" and a report `wait.py` has yet to return, which closing the tab would drop). Ignored files never block: the user decides knowing they go.

## 2. Show and ask

Run the scan right before showing it, not earlier: `focused` and the worker status change as the user moves around the sidebar.

**After new workers start**, leave out the workers whose start this same report announces (match a `workers` entry's `worktree` to the `home` its owner's start printed, a `tab_workers` entry by its `name`): from the table, from the "Left out" line and from the `open_elsewhere` count. At the other two moments the list leaves out none.

Under the heading **Cleanable workers**, in the user's language like the rest of the report, show one numbered table of the `cleanable` entries of `workers`, then of `tab_workers`, each in the scan's order, with the status as the leftmost column and the number to pick by next to it:

| Status | # | Name | For | Branch | Last activity | Work | Finished |
|---|---|---|---|---|---|---|---|
| done | 1 | `proj-98` | Fix the flaky payments test | `fix/flaky-payments` | 2026-11-02 (16 days ago) | in main by content (squash merge) | finished |
| idle | 2 | `proj-101` | Implement PROJ-101 | `feature/PROJ-101` | 2026-10-12 (37 days ago) | not merged (3 commits) | not finished: <what is left> |

- **Status** is `agent_status`. **For** is `summary`, cut to about 50 characters and ended with `…` when longer; empty when there is none.
- **Work** is `work.text`. **Last activity** is `last_activity`, a date and how long ago. A `tab_workers` entry has neither, nor a branch (`-`): its Work says where it is, beside its owner (`beside`) or in its `home`.
- **Finished** is yours to fill, since the scan judges only from herdr and git: `finished` (its last declaration is a `result`, whether or not its agent has exited since, and no question, finding or next task of it is open), `not finished: <what is left>`, or `unknown` (another session's worker, or no report seen). A worker that waits for an answer can be in the table.

Under the table, only when there are any:

- For each cleanable worker with ignored files, one line with its number, name and `ignored.text`: `Deleted with it: 2 proj-101: 2 ignored files (18.4 KB): .env, notes.md`.
- One line naming the workers left out (not `cleanable`), in the same order, each with its blockers: `Left out: cli-run (working), proj-7 (3 uncommitted changes)`. They stay visible this way: a worker with uncommitted changes cannot be cleaned up until they are committed, and hiding it would let it pile up unnoticed again.
- When `tab_workers` is `null`, one line saying that the workers without a worktree of their own are unknown, with `tab_workers_error`.
- With `--root`, one line with `open_elsewhere`: "N open workers in other repositories; ask to clean up all workers to see them."
- The `untracked_worktrees`, one line each, as not this skill's to remove: only show them, never remove them.
- When any listed worker has ignored files, a last line: those files are deleted with the worktree.

When nothing is cleanable, say so in one line instead of the table, add the lines above, and ask nothing.

Then let the user pick, in the message's own text: one last line asking which numbers to clean up ("1 4 7", or "none"). Never ask with a question tool after the table: a tool call after the text folds the report (SKILL.md, "Deciding and stopping").

"None" is always a valid answer. A worker that is not in the table cannot be picked; if the user names one, say what blocks it.

## 3. Clean up each picked worker

Map the numbers to the entries of the table that was shown, and clean up each picked worker, one at a time. A `workers` entry goes by its `root` and `worktree` (a name can be `null`, passed as `--name ""` so `workers.py clean` matches by worktree and branch only, and an old worker's name can repeat across repositories):

```bash
uv run --quiet --script "<skill directory>/scripts/workers.py" clean --root "<root from scan>" --worktree "<worktree from scan>" --name "<name from scan>" --branch "<branch from scan>"
```

Result and errors: `workers.py clean` (Commands, below). Its `pre-cleanup` steps (the ones the user and the repository set for this moment, such as stopping containers the worker started) may run a command such as `docker compose down`, or wait for a prompt's turn: give the Bash call a timeout that covers them.

For a `tab_workers` entry, scan that worker alone again right before closing: `uv run --quiet --script "<skill directory>/scripts/workers.py" scan --all --name "<name from scan>"`. Only when the entry is still `cleanable` there, run that scan's `close_command`: it closes the worker's tab and, for a target folder's owner, the tabs of its read-only workers the list left out.

## 4. Report

Report every cleaned worker with a worktree with the clues needed to bring it back, in a table. `Agent`, `Session ID` and the resume command come from `workers.py clean`'s result (the skill keeps none):

| Name | For | Branch | Work | Agent | Session ID | To reopen |
|---|---|---|---|---|---|---|
| `proj-101` | Implement PROJ-101 | `feature/PROJ-101` | not merged (3 commits) | `claude` | `40e7b47d-…` | ask "reopen proj-101" |

Below the table, say that the branches stay. Asking "reopen <name>" starts a fresh session on its branch, in a recreated worktree. To go back to the old conversation instead, the user can do it by hand: recreate the worktree at the same path, then run the agent's resume command in a tab whose cwd is that worktree:

```bash
git -C <root> worktree add <worktree> <branch>
<resume>   # in a tab whose cwd is <worktree>
```

Write the concrete commands into the report rather than placeholders. When `session` or `resume` is `null`, say that the worktree can be recreated from the branch but the conversation may not be restorable.

For a worker without a worktree of its own, say that its tab is closed and where its files are (`home`).

Then name any picked worker that was not cleaned up, with the reason from `failures` (a blocker found on the recheck, a failed `pre-cleanup` step, a failed removal) or, for a `tab_workers` entry, what the repeated scan shows or herdr's error, and any cleaned one whose later action failed.

## Commands

The command only this procedure uses, in the shape of SKILL.md, "Commands". Its contract is `workers.py --help` (its clean part).

| Command | Does | Used in | Result (exit 0) | Errors |
|---|---|---|---|---|
| `workers.py clean` | cleans up one picked worker: runs its `pre-cleanup` steps, then removes its worktree with its workspace or tabs (its read-only workers' included), and takes the worktree out of agy's trusted workspaces; returns its reopen clues | section 3, once per picked `workers` entry | it is removed: `agent`, `session` and `resume` for the report (section 4; each may be `null`); name a step whose `result` is `skipped` (a prompt step whose agent no longer runs there) | 1, the worker at that worktree is no longer the picked one (another name or branch): found before any step, nothing was done: tell the user, and scan again (section 1) before cleaning anything there; found after its steps ran (the owner changed during them), the JSON result on stdout lists the steps that ran and the failure, and the worktree stays: tell the user what ran, and scan again. 1, the worktree is kept: report the stage and error from `failures` and leave the worker as it is; with nothing on stdout (an invalid repository or worktree), report what stderr says. 3, the worktree is removed but a later action failed (`failures`): report it; the worker counts as cleaned and `agent`, `session` and `resume` still go into the report |
