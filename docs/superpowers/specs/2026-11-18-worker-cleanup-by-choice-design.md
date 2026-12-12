# Worker cleanup by choice: the user picks which workers to clean up — design

- Date: 2026-11-18
- Base: `21522a9`
- Scope: `herdr-parallel-worktree`: `scripts/runs.py` (`scan`, `add`), `SKILL.md` (description, steps 0, 3, 4 and 6, Never), `references/cleanup.md`, `README.md`, `README.ko.md`, `tests/test_runs.py`, `tests/test_skill_text.py`

## 1. What the problem was

Until now the skill decided which workers were finished. `runs.py scan` offered a run as a cleanup candidate only when its work was merged into the branch it came from, pushed with nothing unpushed, or empty, and the orchestrator ran that scan only for the repository a new worker started in.

No moment marks a worker as finished, though. After a worker commits, the user may review and have it commit again, or keep it open to look at its history for a while. So the candidates were the wrong set, and the rest piled up: on 2026-11-18 six workers had stayed open for up to 37 days. Four were never merged, one was merged in a repository where no new worker started, and one was cherry-picked, so it did not show as merged.

User decisions (2026-11-18):

1. The skill stops deciding which workers may go. It lists the open workers with the facts needed to decide, and the user picks. Only the picked workers are cleaned up, as before: the worktree is removed, the branch is kept, and the resume clues are reported.
2. The list appears at two moments only: in the report after new workers start, and when the user asks to clean up. Nothing is cleaned up at any other time.
3. The list covers the current repository: the repository the orchestrator session works in, named by its main checkout, also when the session works in a linked worktree of it (SKILL.md step 0's `ROOT` when the user named no other repository). When the session is not inside a git repository (or in one with no main checkout, such as a bare one), or the user asks for every repository's workers, it covers every repository. There is no repository column. One line under the table gives the number of open workers in other repositories, only when there are any, and says that asking to clean up all workers shows them. This keeps leftovers elsewhere from being forgotten without adding a column (an assumption the user can drop).
4. Each row shows what the worker is for: the one-line task summary the orchestrator wrote when it started it. Nothing is interpreted.
5. The table lists only workers that can be cleaned up now, so it needs no cleanable column. The others are named in one line under the table, each with its reason. A worker with uncommitted changes cannot be cleaned up until they are committed, and hiding it would let it pile up unnoticed again.
6. The table's heading is just "Cleanable workers", written in the user's language like the rest of the report. The cleanup report afterwards already says that branches stay and how to resume.
7. The list after new workers start leaves out the workers that run started, from the table and from the "Left out" line: they were started a moment ago and are not candidates for anything. A cleanup the user asks for later lists every worker.
8. The status is the leftmost column, before the number used to pick, and the rows are sorted by status: `done`, then `working`, then `idle`, then any other (`blocked`, unknown, no agent running); within one status the order stays. The "Left out" line follows the same order. `runs.py scan` sorts, so the flow shows its order (follow-up 6).

## 2. `runs.py scan`

```
runs.py scan (--root ROOT | --all) [--fetch]
```

- `--root ROOT`: the open runs of that repository. `ROOT` may be any checkout of a git repository, the main checkout or a linked worktree: every `--root` of `runs.py` is normalized to the main checkout (`scripts/hooks/owners.py` `main_checkout_of`, shared with the hooks), and `add` records that. A bare repository, or one whose main checkout git does not name (a `--separate-git-dir` repository seen from a linked worktree), exits 1.
- A record written before roots were main checkouts may name a linked worktree. While that worktree exists, `scan`, `show` and the name lookups count it as its main checkout's run; a recorded root that no longer exists stays as it is. The registry is read that way, never rewritten.
- `--all`: the open runs of every repository in the registry. A recorded root that is no longer a repository does not stop the scan: its runs are reported with `work.state: unknown`.
- `--fetch` fetches each repository once, before its runs are judged.

Output (JSON):

| Key | Content |
|---|---|
| `workers` | every open run of the scanned repositories, sorted by `agent_status` (`done`, `working`, `idle`, then any other), registry order within one status; each entry below |
| `open_elsewhere` | with `--root`: the number of open runs in other repositories; `0` with `--all` |
| `untracked_worktrees` | linked worktrees of the scanned repositories that the registry does not record, each with its `root`; shown, never removed |

Each entry keeps `root`, the repository's main checkout (the recorded root when that directory is gone), for the commands that need it (`remove_command`, `mark-cleaned --root`); the list does not show it.

| Field | Content |
|---|---|
| `name`, `branch`, `root` | the run |
| `summary` | the run's one-line task summary (section 3), or `null` |
| `agent_status`, `focused` | herdr's view of the worker: its workspace, or its tab for a tab worker |
| `last_activity` | the branch's last commit date (committer date), or `created_at` when the branch has no commits of its own |
| `work` | `{state, into, commits, pushed, text}`: where its work stands (below) |
| `cleanable`, `blockers` | whether it can be cleaned up now, and what blocks it |
| `worktree_exists` | `false` when the worktree directory is gone and only the record is left |
| `ignored` | `{files, bytes, paths, caches, text}`: what git ignores in the worktree and cleaning up deletes with it (below); `null` when the worktree is gone or git cannot tell |
| `remove_command`, `agent`, `session_id` (removed 2026-12-12: `sessions.py` finds the session, trim design 5.18) | as before; `remove_command` is `null` when there is nothing to remove or herdr could not be queried |
| `placement`, `workspace`, `workspace_open` or `tab`, `tab_open`, `companions` | as before |

### Where the work stands

Judged against the branch it came from (`from_branch`, then `origin/<from_branch>`), in this order; the first that holds wins:

| `work.state` | `work.text` (target `main`) | Test |
|---|---|---|
| `no_commits` | `no commits` | `base..branch` is empty |
| `merged` | `merged into main` | the branch is an ancestor of the target |
| `same_patches` | `in main by patch (cherry-pick or rebase)` | `git cherry <target> <branch>` prints at least one line and every line starts with `-` |
| `same_content` | `in main by content (squash merge)` | the branch changed at least one file since `base`, and every such file is identical in the target (`git diff --no-renames --name-only`) |
| `pushed` | `pushed, not merged` | `origin/<branch>` exists and holds every commit |
| `not_merged` | `not merged (3 commits)` | otherwise; the count is `<target>..<branch>` (`base..branch` when no target resolves) |
| `unknown` | `unknown: branch not found` / `unknown: repository not found` | the branch or the repository is gone |

`work.into` names the target that matched, `work.commits` the count above, and `work.pushed` whether `origin/<branch>` holds every commit (also for the merged states).

Measured on git 2.52.0 before choosing the tests:

- `git cherry` without a limit compares exactly the commits the target lacks and skips merge commits. A cherry-pick of every commit, a rebase merge and a one-commit squash all print only `-` lines. An empty output means nothing is missing by ancestry, which `merged` already covers; it is never read as "by patch".
- A squash of two or more commits prints `+` lines (no single commit matches the squashed patch), so it needs the content test.
- After a cherry-pick, merging the target back into the branch makes `git cherry` print `+` for the picked commits: their copies are on the branch side now. The content test still catches it because its file set is taken from the recorded `base`, not from the merge-base, which would be the target itself and leave nothing to compare. A file set taken from `base` can only be too large (files the target changed and the branch merged in), which makes the test miss, never claim, a match.
- A branch whose commits change no file (empty commits) is not claimed to be "in main by content": it shows as `not_merged`.

Where the work stands never blocks cleanup. The branch and its commits stay, and a cleaned worker can be resumed (`references/resume.md`); the state is there for the user to decide.

### What blocks cleanup

| Blocker | Why |
|---|---|
| `working`, `blocked` | the worker would be cut off mid-task or while it waits for the user |
| `<plan>-rev is working` / `blocked` | the same for a dispatch plan's reviewer tab beside a tab worker |
| `user is viewing its workspace` / `its tab` / `<plan>-rev` | the screen the user is reading would vanish |
| `3 uncommitted changes` | removing the worktree would lose them; git and herdr refuse anyway |
| `git status failed`, `could not read the worktree's HEAD` | its changes cannot be checked |
| `2 commits on no branch (detached HEAD)` | those commits live only in the worktree's HEAD and would be lost with it |
| `herdr could not be queried (<code>)` | the worker's status is unknown; a failure is never read as "closed" |
| `<name> is working` / `blocked in its worktree` | an agent the registry does not know works with its directory inside the worktree (added 2026-12-01, below) |

The detached-HEAD blocker is an addition to the brief's list. Dropping "not merged" as a blocker rests on "the branch and its commits stay"; a commit made on a detached HEAD in the worktree is on no branch, so removing the worktree would lose it. One `git rev-list --count HEAD --not --branches --tags --remotes` checks it.

Added 2026-12-01, after a cleanup removed a worktree where another orchestrator session's writer tab, absent from `runs.json`, had been working for three minutes. The scan asks `herdr agent list` once and blocks a run when an agent there is `working` or `blocked` and its `cwd` or `foreground_cwd` lies inside the worktree. Agents the run's own checks already judge are not counted again: its own pane while its workspace is open, or its own tab and its plan's reviewer tab. Another agent inside the worker's own workspace is still named on its own, not left to the workspace's combined status. An agent in the recorded pane whose tab no longer carries the worker's name is someone else's and counts. The blocker names it by its herdr agent name, else its tab's label, else its pane. A failing agent list is `herdr could not be queried`. Idle agents do not block: nothing is cut off mid-task.

### What goes with the worktree

Added 2026-12-01, after a cleanup deleted a worker's ignored `.superpowers/` folder (its progress ledger and notes) with its worktree. It never blocks: the user decides knowing it. `git status --porcelain -z --ignored=matching --untracked-files=normal` lists the ignored entries, a fully ignored directory once. An entry with a cache name in its path is listed in `caches` and not walked; the others are walked (symlinks not followed, cache-named directories inside pruned) for `files` and `bytes`. The list shows `text` in a line under the table and in the worker's option, and ends with one line: they are deleted with the worktree (the copy question was removed 2026-12-12).

Copying them (added 2026-12-01, user decision: a warning alone is not enough, asking for a copy must work; removed 2026-12-12 by decision 19 of the 2026-12-06 trim design, which keeps only the listing). After the pick, each picked worker with ignored files gets one question: copy, then clean up (recommended); clean up without copying; keep it this time. `runs.py copy-ignored --plan` sorts each non-cache ignored file by what copying it to the same relative path in the main checkout would do: `add`, `same`, `overwrite` (different, not newer there), `newer_in_main`, `tracked_in_main` (git tracks the path there), `not_ignored_in_main` (the main checkout does not ignore it), `conflict` (a directory in the way). The three middle cases would lose newer work or leave an uncommitted change in the main checkout, so they are copied only when the user approves them (`--apply --approve <path>`). The same relative path, not the repository root, because that is where the user has been putting them by hand. Nothing in the main checkout is deleted; an overwritten file is first copied to `<trash>/<name>-copyback-<time>/<path>` (`~/.Trash` on macOS, the XDG trash elsewhere), where it is found and emptied like any deleted file. Each file is copied beside its target, compared byte for byte, and put in place with one rename, so a failure leaves the main checkout's file as it was; the result is compared again. A `conflict` cannot be copied, so `--apply` counts it as a failure rather than letting the worktree take it away unseen. Any failure exits 1 with `ok: false`, and the worktree stays. Files the user did not approve are deleted with the worktree, and the question says so. Untracked files that are not ignored are not copied: they block cleanup as uncommitted changes.

The cache names are those a tool makes again from tracked files or a lock file: `.venv`, `venv`, `node_modules`, `__pycache__`, `.pytest_cache`, `.mypy_cache`, `.ruff_cache`, `.tox`, `.nox`, `.cache`, `.gradle`, `.next`, `.turbo`, `.parcel-cache`, `.eggs`, `.DS_Store`, `*.pyc`, `*.pyo`, `*.egg-info`. Counted, they would bury the worker's own files under thousands of entries. Build outputs (`build/`, `dist/`, `target/`) are counted: the names are generic, and their contents may be slow or impossible to make again. Untracked files that are not ignored stay an `uncommitted change` blocker; git refuses to remove a worktree that has them.

A run whose worktree is already gone has no worktree checks and `remove_command: null`: cleaning it up only marks the record. The herdr blockers apply to it as to any other run. This changes the old `stale` handling, which skipped them: a worker still working where its worktree was deleted is not one to mark cleaned behind its back.

## 3. The task summary

- `runs.py add --summary TEXT` keeps the one-line summary in the record. SKILL.md step 3 passes the same text as `SUMMARY` there, which is also the brief's title (`# [<name>] <summary>`).
- A run recorded before this change has no `summary`. `scan` then reads the title line of the run's brief (the record's `brief`) and takes what follows `# [<name>] `. A missing or unreadable brief, or a first line of another shape, gives `null`.
- The table cuts a long summary to about 50 characters and ends it with `…`; an empty cell means no summary.

## 4. The flow

- **When**: right before the report after new workers start (SKILL.md step 4), and when the user asks to clean up. Not in step 0 any more (the statuses it showed were stale by the time of the report), not after results come in, and not to free a name.
- **Scan**: `scan --root "<working directory>"` for the current repository, guarded by `runs.py root --path` on the same directory and falling back to `scan --all` in one command when that fails (outside git, or a repository with no main checkout); `scan --all` when the session has no current repository or the user asks for every repository.
- **Show**: under the heading "Cleanable workers", one numbered table of the `cleanable` entries in the scan's order: status, `#`, name, what it is for (`summary`), branch, last activity, where its work stands. Under it, only when there are any: one line naming the others with their reasons (`Left out: cli-run-impl (working), proj-7 (3 uncommitted changes)`), the line with `open_elsewhere`, and the untracked worktrees. With nothing cleanable, one line says so instead of the table, followed by the left-out line, and nothing is asked. The list after starting workers leaves out every worker this run started, from the table, the left-out line and the `open_elsewhere` count: they were started a moment ago and are not candidates for anything (user decision, follow-up 5). The scan still reports them; the orchestrator knows their `root` and `name` and filters them, as it filters the left-out ones. A cleanup the user asks for lists every worker.
- **Ask**: with one to four cleanable workers, one multiple-choice question that allows several answers, one option per worker, plus "None" while there is room (with four, the question says that answering "none" keeps them all); with more, ask for the numbers. "None" is always a valid answer, and the orchestrator never suggests which to pick.
- **Clean up**: numbers map to the entries of the table that was shown, by `root` and `name` (a name can repeat across repositories). Scan again right before removing, clean up each picked worker that is still cleanable (its `remove_command`, then `mark-cleaned --root <its root>`), and report the ones that no longer are with their blockers. A run whose worktree is gone is only marked.
- **Report**: as before, with the resume clues per cleaned worker; the "why it was cleanable" column becomes "where its work stood".

## 5. What does not change

- Cleanup still considers only runs recorded in `runs.json`, removes with `remove_command` (which refuses uncommitted changes), keeps branches, briefs and session history, and never closes the space a tab worker runs in.
- `mark-cleaned`, `mark-open`, `relocate` and `show` keep their arguments; `mark-cleaned --root` takes the entry's own root. Their `--root` is normalized to the main checkout like `scan`'s.
- The hooks are untouched.

## 6. Tests

- `tests/test_runs.py`: `--root` lists one repository and counts the others in `open_elsewhere`; `--all` lists every repository and survives a recorded root that is gone; each work state (no commits, merged, merged into `origin/main` only, cherry-pick, a one-commit squash, a two-commit squash, a cherry-pick followed by merging the target back, a later target change that breaks the content match, empty commits, pushed, not merged with its count, a deleted branch); `last_activity`; an unmerged worker is cleanable; each blocker (working, blocked, viewed, uncommitted changes, git status failed, detached-HEAD commits, herdr unavailable, a working reviewer tab, an unrecorded agent working or blocked in the worktree but not one idle, outside it or already judged, a failing agent list); ignored files counted apart from caches without blocking; a copy into the main checkout (removed 2026-12-12) with each `action` (added, older and newer there, tracked there, not ignored there, a cache left out), what `--approve` lets through, the backup of an overwritten file, and a failed copy that exits 1; a run whose worktree is gone, with and without a live blocker; untracked worktrees; the summary from `--summary`, from an older run's brief title, and none when the brief is gone. The existing placement and reviewer-tab tests read `workers` instead of `candidates` and `keep`.
- `tests/test_runs.py`, the repository by its main checkout: `root` names the main checkout and the checkout; `add`, `show`, `scan` and `mark-cleaned` given a linked worktree record and find the main checkout's runs; a record whose root is a linked worktree is matched while that worktree exists (in `--root` and `--all` scans, with no false untracked worktrees) and stays under its recorded root once it is gone; a missing path inside a checkout is not that checkout; a bare repository and a `--separate-git-dir` repository's linked worktree exit 1, while that repository's main checkout names itself.
- `tests/test_skill_text.py`: every `runs.py` call in the docs uses a real subcommand and real options, `references/cleanup.md` scans with both `--root` and `--all`, SKILL.md step 0 takes `ROOT` from `runs.py root` and `BASE`, `FROM_BRANCH` and the uncommitted-changes check from `CHECKOUT`, `references/cleanup.md` names the current repository by its main checkout, the step 3 `add` call passes `--summary`, and `references/cleanup.md` documents every `work.state` the script can report.
