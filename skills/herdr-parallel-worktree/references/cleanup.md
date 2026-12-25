# Cleaning up workers

Every run leaves a worktree behind, with its workspace or, for a worker placed as a tab, its tab. Nothing marks a worker as finished: after it commits, the user may review and have it commit again, or keep it open to look at its history. So this skill never decides which workers may go. It lists the workers that can be cleaned up now, with the facts needed to decide, and the user picks.

Cleaning up removes the worktree and closes its workspace, or a tab worker's own tabs (a read-only worker's such as `<name>-rev` beside it included), never the space that tab is in. The branch, its commits and the briefs stay, which is what makes reopening possible; the agent's own session history stays too, for the user to resume by hand (section 4). Files git ignores in the worktree do not: the worker's notes, ledgers or `.env` go with it, so the list shows them before the user picks.

## When

Only at these two moments:

- **After new workers start**: at the end of the report (SKILL.md step 4).
- **When the user asks**: "clean up the workers", "tidy up the old worktrees", "clean up every repository's workers" (in any language).

Never at any other time: not when a worker finishes, not with its results (SKILL.md step 5), not to free a name. Never clean up without the user's go-ahead: only the workers the user picked go, and never suggest which ones to pick.

## 1. Scan

Scan the current repository: the repository this session works in, named by its main checkout, also when the session works in a linked worktree of it (SKILL.md step 0's `ROOT` when the user named no other repository); the working directory itself will do as `--root`. When `runs.py root` fails for it, there is no current repository, and the scan covers every repository:

```bash
if python3 "<skill directory>/scripts/runs.py" root --path "<this session's working directory>" >/dev/null 2>&1; then
  python3 "<skill directory>/scripts/runs.py" scan --root "<this session's working directory>"
else
  python3 "<skill directory>/scripts/runs.py" scan --all
fi
```

Result and errors: `runs.py scan` (Commands, below); its fields: `runs.py --help`. `--all` when the user asks for every repository's workers, whatever the current repository; `--fetch` when the user wants merge and push status checked against the remote. It lists only worktrees a brief names: herdr cannot tell which worktrees this skill created, and removing a worktree the user made by hand could destroy their work, so anything else is never removed.

Where the work stands (`work`) never blocks cleanup: the branch and its commits stay, and a cleaned worker can be reopened. It is there for the user to decide. A worker is `cleanable` unless its `blockers` say why not (worker states `working` and `blocked`, condition "being viewed": SKILL.md, "States"; uncommitted changes; a status that could not be read). Ignored files never block: the user decides knowing they go.

## 2. Show and ask

Run the scan right before showing it, not earlier: `focused` and the worker status change as the user moves around the sidebar.

**After starting workers**, leave out every worker this run started (match its `worktree` to the `home` `start.py` printed): from the table, from the "Left out" line and from the `open_elsewhere` count. They were started a moment ago and are not candidates for anything. A cleanup the user asks for lists every worker.

Under the heading **Cleanable workers**, in the user's language like the rest of the report, show one numbered table of the `cleanable` entries, in the scan's order (by status), with the status as the leftmost column and the number to pick by next to it:

| Status | # | Name | For | Branch | Last activity | Work |
|---|---|---|---|---|---|---|
| done | 1 | `proj-98` | Fix the flaky payments test | `fix/flaky-payments` | 2026-11-02 (16 days ago) | in main by content (squash merge) |
| idle | 2 | `proj-101` | Implement PROJ-101 | `feature/PROJ-101` | 2026-10-12 (37 days ago) | not merged (3 commits) |

- **Status** is `agent_status`. **For** is `summary`, cut to about 50 characters and ended with `…` when longer; empty when there is none.
- **Work** is `work.text`. **Last activity** is `last_activity`, a date and how long ago.

Under the table, only when there are any:

- For each cleanable worker with ignored files, one line with its number, name and `ignored.text`: `Deleted with it: 2 proj-101: 2 ignored files (18.4 KB): .env, notes.md`.
- One line naming the workers left out (not `cleanable`), in the same order, each with its blockers: `Left out: cli-run (working), proj-7 (3 uncommitted changes)`. They stay visible this way: a worker with uncommitted changes cannot be cleaned up until they are committed, and hiding it would let it pile up unnoticed again.
- With `--root`, one line with `open_elsewhere`: "N open workers in other repositories; ask to clean up all workers to see them."
- The `untracked_worktrees`, one line each, as not this skill's to remove: only show them, never remove them.
- When any listed worker has ignored files, a last line: those files are deleted with the worktree.

When nothing is cleanable, say so in one line instead of the table, add the lines above, and ask nothing.

Then let the user pick:

- **One to four cleanable workers**: one multiple-choice question that allows several answers, one option per worker, plus "None" while there is room. A worker's option description says what goes with it when it has ignored files ("2 ignored files (18.4 KB) are deleted with it: .env, notes.md"). With four there is none, so the question says that answering "none" keeps them all.
- **More than four**: ask for the numbers ("1 4 7", or "none").

"None" is always a valid answer. A worker that is not in the table cannot be picked; if the user names one, say what blocks it.

## 3. Clean up each picked worker

Map the numbers or options to the entries of the table that was shown, by `root` and `worktree` (a name can be `null`, passed as `--name ""` so `runs.py clean` matches by worktree and branch only, and an old worker's name can repeat across repositories), and clean up each picked worker, one at a time:

```bash
python3 "<skill directory>/scripts/runs.py" clean --root "<root from scan>" --worktree "<worktree from scan>" --name "<name from scan>" --branch "<branch from scan>"
```

Result and errors: `runs.py clean` (Commands, below). Its `pre-cleanup` steps (the ones the user and the repository set for this moment, such as stopping containers the worker started) may run a command such as `docker compose down`, or wait for a prompt's turn: give the Bash call a timeout that covers them.

## 4. Report

Report every cleaned worker with the clues needed to bring it back, in a table. `Agent`, `Session ID` and the resume command come from `runs.py clean`'s result (the skill keeps none):

| Name | For | Branch | Work | Agent | Session ID | To reopen |
|---|---|---|---|---|---|---|
| `proj-101` | Implement PROJ-101 | `feature/PROJ-101` | not merged (3 commits) | `claude` | `40e7b47d-…` | ask "reopen proj-101" |

Below the table, say that the branches stay. Asking "reopen <name>" starts a fresh session on its branch, in a recreated worktree. To go back to the old conversation instead, the user can do it by hand: recreate the worktree at the same path, then run the agent's resume command in a tab whose cwd is that worktree:

```bash
git -C <root> worktree add <worktree> <branch>
<resume>   # in a tab whose cwd is <worktree>
```

Write the concrete commands into the report rather than placeholders. When `session` or `resume` is `null`, say that the worktree can be recreated from the branch but the conversation may not be restorable.

Then name any picked worker that was not cleaned up, with the reason from `failures` (a blocker found on the recheck, a failed `pre-cleanup` step, a failed removal), and any cleaned one whose later action failed.

## Commands

The commands only this procedure uses, in the shape of SKILL.md, "Commands". Their contract is `runs.py --help` (its scan and clean parts).

| Command | Does | Used in | Result (exit 0) | Errors |
|---|---|---|---|---|
| `runs.py scan` | lists the worker worktrees of one repository (`--root`, any checkout of it) or of every repository (`--all`): where each one's work stands, what git ignores in it and what blocks its cleanup | sections 1 and 2 | `workers`, `open_elsewhere`, `untracked_worktrees` (section 2) | 1: report what stderr says and stop |
| `runs.py clean` | cleans up one picked worker: runs its `pre-cleanup` steps, then removes its worktree with its workspace or tabs (its read-only workers' included), and takes the worktree out of agy's trusted workspaces; returns its reopen clues | section 3, once per picked worker | it is removed: `agent`, `session` and `resume` for the report (section 4; each may be `null`); name a step whose `result` is `skipped` (a prompt step whose agent no longer runs there) | 1, the worker at that worktree is no longer the picked one (another name or branch): found before any step, nothing was done: tell the user, and scan again (section 1) before cleaning anything there; found after its steps ran (the owner changed during them), the JSON result on stdout lists the steps that ran and the failure, and the worktree stays: tell the user what ran, and scan again. 1, the worktree is kept: report the stage and error from `failures` and leave the worker as it is; with nothing on stdout (an invalid repository or worktree), report what stderr says. 3, the worktree is removed but a later action failed (`failures`): report it; the worker counts as cleaned and `agent`, `session` and `resume` still go into the report |
