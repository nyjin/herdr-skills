# Cleaning up workers

Every run leaves a worktree behind, with its workspace or, for a worker placed as a tab (SKILL.md step 1), its tab, and they pile up. Nothing marks a worker as finished: after it commits, the user may review and have it commit again, or keep it open to look at its history. So this skill never decides which workers may go. It lists the workers that can be cleaned up now, with the facts needed to decide, and the user picks. This document covers when to list them, how to ask, how to clean up the picked ones, and how to report so that every cleaned worker can be reopened later (`references/reopen.md`).

Cleaning up removes the worktree and closes its workspace, or a tab worker's own tab, never the space that tab is in. The branch, its commits, the brief and the agent's own session history all stay, which is what makes reopening possible. Files git ignores in the worktree do not: the worker's notes, ledgers or `.env` go with it, so the list shows them (`ignored`, below) before the user picks.

## When

Only at these two moments:

- **After new workers start**: at the end of the report (SKILL.md step 4).
- **When the user asks**: "clean up the workers", "tidy up the old worktrees", "clean up every repository's workers" (in any language).

Never at any other time: not when a worker finishes, not with its results (step 5), not to free a name. Never clean up without the user's go-ahead: only the workers the user picked go, and never suggest which ones to pick.

## 1. Scan

Scan the current repository: the repository this session works in, named by its main checkout, also when the session works in a linked worktree of it (step 0's `ROOT` when the user named no other repository). `runs.py` takes any checkout of a repository as `--root` and scans the workers of that repository, named by its main checkout, so the working directory itself will do.

When the working directory is not inside a git repository, or in one with no main checkout (a bare repository), there is no current repository, and the scan covers every repository:

```bash
if python3 "<skill directory>/scripts/runs.py" root --path "<this session's working directory>" >/dev/null 2>&1; then
  python3 "<skill directory>/scripts/runs.py" scan --root "<this session's working directory>"
else
  python3 "<skill directory>/scripts/runs.py" scan --all
fi
```

When the user asks for every repository's workers, run the `--all` scan whatever the current repository.

Add `--fetch` when the user wants merge and push status checked against the remote; without it, remote-tracking refs may be stale.

It only looks at worktrees a brief names: a linked worktree that a brief in `$BRIEFS` names by its `- Worktree:` line, while the branch on that line is still checked out there (SKILL.md, Configuration). herdr cannot tell which worktrees this skill created, and removing a worktree the user made by hand could destroy their work, so anything else is never removed.

`workers` holds every worker worktree of the scanned repositories, sorted by `agent_status`: `done`, then `working`, then `idle`, then any other (`blocked`, unknown, no agent running), oldest first within one status. The ones this run just started are included; the list after starting workers leaves those out (section 2). `open_elsewhere` is the number of worker worktrees in other repositories (`0` with `--all`). Each `workers` entry has:

| Field | Meaning |
|---|---|
| `name`, `branch` | the worker and its branch. `name` is `null` when no brief naming the worktree has a name (no `- Worker:` line, no `# [<name>]` title) |
| `names` | every name a brief gives the worktree: the worker and the tabs started beside it (`start.py --tab-of`) |
| `summary` | what it was started to do: the brief's title after `# [<name>]`; `null` when it has none |
| `agent_status` | herdr's status for the worker (`idle`, `done`, `working`, `blocked`); `null` when no agent is there or its place is closed |
| `placement`, `focused` | where herdr has it: `workspace` (the worktree is open as a workspace), `tab` (tabs labelled with its `names`) or `null` (neither); and whether the user is viewing it (a blocker, below) |
| `last_activity` | the branch's last commit, or when the worker started (`created_at`) if the branch has no commits |
| `work` | where its work stands against the branch it came from (below); `work.text` is the wording for the table |
| `cleanable`, `blockers` | whether it can be cleaned up now, and if not, what blocks it |
| `ignored` | what git ignores in the worktree, which cleaning up deletes with it: `files` and `bytes` counted, `paths` (git's entries, a directory once, ending in `/`), `caches` (entries under a cache name, not counted) and `text`, the wording for the list (`null` when there are no files); `null` when git cannot tell |
| `root`, `worktree`, `remove_command`, `agent` | for steps 3 and 4; not shown in the table. `root` is the worker's repository (its main checkout); pass it back as `--root`. `agent` is the agent herdr reports there, else the one `agents.json` recorded for the worker; `null` when neither knows |

`work.state` is the first of these that holds, checked against `from_branch` and then `origin/<from_branch>` (the matching one is `work.into`). `from_branch` and the base the branch started from come from the branch's reflog (`branch: Created from <start point>`): the start point when it names a local branch, else the default branch (`origin/HEAD`, else `main` or `master`), whose merge-base with the branch is the base when the reflog has no such entry (git expires reflog entries, after 90 days by default, so an old worker started from another branch is then checked against the default branch):

| `work.state` | `work.text` | Meaning |
|---|---|---|
| `no_commits` | no commits | the branch has no commits since the worker started |
| `merged` | merged into main | the branch is an ancestor of main |
| `same_patches` | in main by patch (cherry-pick or rebase) | main lacks the commits, but `git cherry` finds an equivalent patch for every one of them |
| `same_content` | in main by content (squash merge) | every file the branch changed is identical in main |
| `pushed` | pushed, not merged | `origin/<branch>` holds every commit; a pull request may still be under review |
| `not_merged` | not merged (3 commits) | none of the above; the count is what main lacks |
| `unknown` | unknown: commits could not be counted | git could not count the branch's commits (the texts for a branch or repository not found do not occur for a listed worker) |

Where the work stands never blocks cleanup: the branch and its commits stay, and a cleaned worker can be reopened. It is there for the user to decide. A worker is `cleanable` unless one of these `blockers` holds:

| Blocker | Why |
|---|---|
| `working`, `blocked`; `<plan>-rev is working` (a dispatch plan's reviewer tab beside a tab worker) | never cut off a worker mid-task or while it waits for the user |
| `<name> is working in its worktree` | an agent the worker's own checks do not judge (another session's worker, one started by hand) is working or blocked with its directory inside the worktree; removing it pulls that directory away. Found in herdr's agent list by `cwd`; agents the worker's own checks already judge (its workspace, or its tabs) are not counted again. Named by its agent name, else its tab's label, else its pane |
| `user is viewing its workspace`, `its tab` or `<plan>-rev` | the screen they are reading should not vanish |
| `3 uncommitted changes` | removing the worktree would lose them; git and herdr refuse anyway |
| `git status failed` | its changes cannot be checked |
| `herdr could not be queried (<code>)` | its status is unknown; a failure is never read as "closed" |

Ignored files never block: the user decides knowing they go. Caches a tool makes again (`.venv`, `venv`, `node_modules`, `__pycache__`, `.pytest_cache`, `.mypy_cache`, `.ruff_cache`, `.tox`, `.nox`, `.cache`, `.gradle`, `.next`, `.turbo`, `.parcel-cache`, `.eggs`, `.DS_Store`, `*.pyc`, `*.pyo`, `*.egg-info`) are listed apart and not counted, so the worker's own files are not buried under them. Build outputs (`build/`, `dist/`, `target/`) are counted: the names are generic, and their contents may be slow or impossible to make again. Untracked files that are not ignored are uncommitted changes and block.

A worker whose worktree is already gone is cleaned: the scan does not list it, and it can be reopened while its branch exists (`references/reopen.md`). A worktree checked out on another branch than its brief names, or on no branch (a detached `HEAD`, a rebase in progress), is not a worker either.

`untracked_worktrees` lists the scanned repositories' other linked worktrees, as `{root, path, branch}`: made by hand or by `EnterWorktree`, named by no brief in `$BRIEFS`, or checked out on another branch than their brief names. Only show them; never remove them.

## 2. Show and ask

Run the scan right before showing it, not earlier: `focused` and the worker status change as the user moves around the sidebar.

**After starting workers**, leave out every worker this run started (match its `worktree` to the `home` `start.py` printed): from the table, from the "Left out" line and from the `open_elsewhere` count. They were started a moment ago and are not candidates for anything. A cleanup the user asks for lists every worker.

Under the heading **Cleanable workers**, in the user's language like the rest of the report, show one numbered table of the `cleanable` entries, in the scan's order (by status), with the status as the leftmost column and the number to pick by next to it:

| Status | # | Name | For | Branch | Last activity | Work |
|---|---|---|---|---|---|---|
| done | 1 | `proj-98` | Fix the flaky payments test | `fix/flaky-payments` | 2026-11-02 (16 days ago) | in main by content (squash merge) |
| idle | 2 | `proj-101` | Implement PROJ-101 | `feature/PROJ-101` | 2026-10-12 (37 days ago) | not merged (3 commits) |

- **For** is `summary`, cut to about 50 characters and ended with `…` when longer; empty when there is none.
- **Work** is `work.text`. **Last activity** is a date and how long ago.

Under the table, only when there are any:

- For each cleanable worker with ignored files, one line with its number, name and `ignored.text`: `Deleted with it: 2 proj-101: 3 ignored files (18.4 KB): .superpowers/, .env, notes.md`.
- One line naming the workers left out (not `cleanable`), in the same order, each with its blockers: `Left out: cli-run-impl (working), proj-7 (3 uncommitted changes)`. They stay visible this way: a worker with uncommitted changes cannot be cleaned up until they are committed, and hiding it would let it pile up unnoticed again.
- With `--root`, one line with `open_elsewhere`: "N open workers in other repositories; ask to clean up all workers to see them."
- The untracked worktrees, one line each, as not this skill's to remove.
- When any listed worker has ignored files, a last line: those files are deleted with the worktree.

When nothing is cleanable, say so in one line instead of the table, add the lines above, and ask nothing.

Then let the user pick:

- **One to four cleanable workers**: one multiple-choice question that allows several answers, one option per worker, plus "None" while there is room. A worker's option description says what goes with it when it has ignored files ("3 ignored files (18.4 KB) are deleted with it: .superpowers/, .env, notes.md"). With four there is none, so the question says that answering "none" keeps them all.
- **More than four**: ask for the numbers ("1 4 7", or "none").

"None" is always a valid answer. A worker that is not in the table cannot be picked; if the user names one, say what blocks it.

## 3. Clean up each picked worker

Map the numbers or options to the entries of the table that was shown, by `root` and `worktree` (a name can be `null`, and `start.py` refuses only a name a running agent has, so an old worker's name can repeat across repositories), then scan again (the same `--root` or `--all`) right before removing anything. Clean up each picked worker that is still `cleanable` in the new scan (the entry with the same `root` and `worktree`); for one that no longer is, report its blockers and leave it.

First find its session for the report (section 4), while herdr still knows the worker: after the removal only the agent's store is left, and its newest session for the worktree may be another tab's (a dispatch plan's `<plan>-rev` works in its `<plan>-impl`'s worktree). Keep the entry for section 4; if its `dir` is not the scan entry's `worktree` (a worker of the same name in another repository), use `--dir <worktree>` instead. With several entries, take the one whose `agent` is the scan entry's `agent`; when the scan has none, list them with their `updated_at` in the report:

```bash
python3 "<skill directory>/scripts/sessions.py" --name <name>
```

Then run the `pre-cleanup` event's steps: the steps the user and the repository set for this moment (SKILL.md, Configuration), such as stopping containers the worker started. Run it even when no steps are set; it then does nothing:

```bash
python3 "<skill directory>/scripts/send.py" --name <name> --event pre-cleanup --dir "<worktree from scan>"
```

Its `run` steps run in the worktree; a `prompt` step goes to the worker only while its agent runs there, and is otherwise `skipped` (say so in the report). Exit 1 means a step failed (`failed`, and its `error`), or, with nothing on stdout, that no step ran (an invalid config, a prompt step holding a `{{key}}`: cleanup passes no params; report what stderr says), exit 3 that the worker refused a prompt step (a dialog or `blocked`; never answer it yourself): either way keep the worktree and report the step and why with the worker in section 4's last line. Exit 0: run the entry's `remove_command`, then take the worktree out of agy's trusted workspaces when it is there (`start.py` adds an agy worker's worktree; nothing changes when it is not there):

```bash
<remove_command from scan>
python3 "<skill directory>/scripts/agy_trust.py" remove "<worktree from scan>"
```

`remove_command` is `herdr worktree remove --workspace <id>` while the workspace is open. If the user already closed the workspace, the worktree has no workspace to remove it with, so it is `git -C <root> worktree remove <path>`. For a tab worker (`placement: tab`) it is `git -C <root> worktree remove <path> && herdr tab close <tab>`: herdr never opened that worktree, and only the worker's own tabs close, after the worktree is gone. A tab counts as the worker's only while it carries one of `names`, the label `worker-pane.py` gave it, and has a pane in the worktree; a tab with another label (ids reused after a herdr restart, or a tab the user took over) is neither judged nor closed. A dispatch plan's `<plan>-impl` placed as a tab has its reviewer tab `<plan>-rev` beside it in the same worktree (`references/dispatch.md`): the scan judges that tab too (the worker is left out while it is working, blocked or being viewed) and its `remove_command` closes it as well. Paths and ids in it are shell-quoted. All of them refuse to delete uncommitted changes.

A worker with `name: null` cannot be reached by name: skip `sessions.py` and `pre-cleanup` for it, say so in the report, and run its `remove_command` and the agy line as for any other.

Nothing is marked: once the worktree directory is gone, the worker counts as cleaned, and the branch keeps it reopenable. If the removal fails (for example, a change appeared since the scan), do not retry with `--force`; report it and leave the worker as it is.

## 4. Report

Report every cleaned worker with the clues needed to bring it back, in a table. Its session and the agent's command that resumes the session are the `sessions.py` entry from step 3 (the skill keeps none):


| Name | For | Branch | Work | Agent | Session ID | To reopen |
|---|---|---|---|---|---|---|
| `proj-101` | Implement PROJ-101 | `feature/PROJ-101` | not merged (3 commits) | `claude` | `40e7b47d-…` | ask "reopen proj-101" |

Below the table, say that the branches stay, and how to reopen by hand as well: recreate the worktree at the same path, open a tab there, then start the agent with its native resume option. Asking "reopen <name>" does the same, also runs the repository's `pre-start` steps in the recreated worktree, and puts the worker back under its repository's space.

```bash
git -C <root> worktree add <worktree> <branch>
<resume from sessions.py>   # in a tab whose cwd is <worktree>
```

Write the concrete command into the report rather than a placeholder. If `sessions.py` found no session (`session: null`), say that the worktree can be recreated from the branch but the conversation may not be restorable.

Then name any picked worker that was not cleaned up, with the reason (blockers in the new scan, a failed `pre-cleanup` step, a failed removal).
