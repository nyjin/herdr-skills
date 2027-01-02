---
name: herdr-parallel-worktree
license: MIT
description: >-
  Runs coding work inside herdr (HERDR_ENV=1) as visible workers: each task, even a single ticket, gets its own git worktree, branch and agent (claude, codex or agy) in the herdr sidebar, where the user can watch and step in, and read-only workers (a review, tests) can run beside it on request; work in a folder outside git runs as a worker in that folder, without a worktree. Use it to hand work to another agent (claude, codex or agy) or a task to its own worktree or branch, run several tasks or alternative fixes in parallel, take over another skill's per-task subagent dispatch or a HERDR-HANDOFF block, or send more work to, pause, reopen, clean up or report the cost of a worker; it also manages its hooks. Not for quick edits in this session, explanations, or work outside herdr.
---

# herdr parallel worktree

Inside herdr, the main Claude session (this one) is the **orchestrator**: every task it hands off, one or many, becomes a herdr **worker**, with a worktree (outside git, in its folder) and an agent (`claude` by default, or `codex` or `agy`) in a tab of its own under its repository's space in the sidebar, or outside git this session's space (step 3). The sidebar shows its status, so the user can switch between tasks and watch them directly. Do not hand a task to the built-in `Agent` subagent: its work is invisible to the user. Inside a worker, subagents are fine for its own task, never to review its work: a second look comes from a read-only worker the user can see (Workers). When another skill tells this session to dispatch a subagent per ticket or task and `HERDR_ENV=1`, that dispatch runs as workers instead, with that skill's own steps: follow `references/dispatch.md`.

Talk to the user in their language. Briefs may also be written in the user's language.

This skill assumes the official `herdr` skill for CLI basics (read sources, status meanings, error codes); if it is not loaded, read `herdr --skill`. Every run needs `herdr` (the terminal app), `git`, `uv` and the agent of each worker it starts; for any missing tool, those included, open `references/tools.md`.

## Workers

The skill knows two kinds of session, the orchestrator and workers, and no roles beyond them.

- **Owner**: the worker started with a worktree (`start.py --root`, step 3), or in a **target folder**, a folder outside git (`start.py --dir`, `references/without-worktree.md`), or the fresh session that replaces either (`--replace`). With a worktree it carries out a **worktree task**, committing to its branch; in a target folder it has no branch.
- **Read-only worker**: a worker started beside the owner, in the same worktree or target folder (`start.py --tab-of`, step 6). It reads the worktree and git, or the target folder, and writes only in the owner's worker folder.

**Only the owner writes in its worktree.** The same holds in a target folder. A read-only worker writes nothing there by any means: no file edit, no shell write, no commit. To change the agent that writes, replace the owner's session (`--replace`); never start a writing agent with `--tab-of`. The hooks stop only file-edit tools (claude `Write` and `Edit`, codex `apply_patch`), not shell writes, and nothing outside git, so the rule holds for every write through the briefs and through you. A linked worktree that no brief names (no brief's `- Worktree:` line names its path) has no owner and counts as yours: your own subagents may write there, as in the main checkout.

- **Names**: the owner is `<name>`; a read-only worker is `<name>-<suffix>` for its purpose (`<name>-rev` for a review), numbered when two serve the same purpose (`<name>-rev2`).
- **Sessions**: new work starts a fresh session in a new tab under the same name, which closes the old one (`start.py --replace`): a plan's next task, a read-only worker's new job, a fresh owner session the user's instructions ask for. Continuing work stays in its session (`send.py`): the owner's fixes for findings on its current work, and a read-only worker's follow-up look at those fixes. Findings on earlier work that arrive after the owner has moved on are new work: a fresh owner session.
- **Worker folder**: every owner, and every worker without a worktree, has one, named after the brief it was first started with (step 2) and kept when it is reopened. It holds your decision file for that work (Deciding and stopping) and, for an owner, what its read-only workers write. A read-only worker has no folder of its own. A worker folder is never a target folder.
- **Worker records**: for a running worker, read its pane with `herdr agent get <name>`. Its tokens give the name (`hpw_name`), mode, agent, effort and model (`hpw_launch`), caller pane (`hpw_orchestrator`) and wait position (`hpw_cursor`). After the agent exits, `--replace` reads the mode from the latest finalized brief naming that worker, even if the tab has closed. `--tab-of` needs an open tab and reads the brief only when the agent has exited. If the command reports a missing or invalid `- Mode:` line under `## Environment`, confirm the worker's original role, add the matching mode (`owner`, `read-only` or `dir`) to the brief named in the error and retry. Briefs live in `DATA_DIR/briefs`, where `DATA_DIR` is `${HERDR_SKILLS_DATA_HOME:-~/.local/share/herdr-skills}/herdr-parallel-worktree/`.

## Deciding and stopping

**Before work starts** (before a worker starts, and before more work goes to a running one): decide open points yourself from evidence or a reasonable default, write each into the brief as an assumption, and report it after the start (step 4). The user chose visible workers and can correct them in the sidebar a moment later. Only when the user's request or standing instructions say to ask open questions first, ask a question that changes what gets built and that no evidence settles before starting the work it affects, and start the other work without waiting.

**During a run** (from a worker's start until its work is reported): rule on what evidence settles (a report, what a read-only worker wrote, the repository, a measurement, the user's earlier answers) and record each ruling. A question that changes what gets built and that no evidence settles goes to the user.

**A turn ends with its message for the user.** Finish the turn's tool calls first, a background wait included, then end the turn with the message for the user, with no tool call after it: text written before a tool call may reach the user only as a folded note. A question that waits for the user's answer ends the turn; when a report goes to the user as a question, start the next wait first.

**The message's order**: the report, then the open questions, then the cleanable workers (steps 4 and 5). An open question is never mixed into the report's text. Each stands after it on its own: the background (what it is about and why it matters, readable without an earlier message), the options, and your recommendation with its reason; when the user has a format for questions of their own, use it as it is. Show a question asked before, or work on hold for its answer, again in full, never by its number alone. Only the cleanup pick carries no recommendation.

**Always stop and ask first**, before work starts too, when the next action is irreversible or destructive, security-sensitive, a side effect the user's norms say to ask about first (a merge, a push to a shared branch, a publish), or when the plan is so broken that every way forward is a guess. Writing briefs and the decision file, starting workers and installing a missing tool from `references/tools.md` are this skill's own work: they need no asking.

A **ruling** is a decision you make during a run on something open: a finding or report you judge wrong or leave unfixed, a defect or gap in the plan, conflicting instructions. An assumption made before work starts is not one, nor is a statement of fact in a report (why tasks are independent, which commits a task made). Every ruling is one line appended to the **decision file**, `decisions.md` in the worker folder of the work it concerns, or of the plan's owner for a ruling on a whole plan; a ruling made before that folder exists is written once it does:

    Ruling: <what> | evidence: <report line, file, command output or the user's answer> | if wrong: <what it costs>

Append with `>>` and never edit or delete a line, so each line's number stays fixed; a changed ruling is a new line whose text, after `Ruling:`, starts with `replaces line <n>:`. The file holds only rulings, which no other source holds: progress (tasks done, rounds of work) is read from git, briefs, what read-only workers wrote, herdr (declarations) and the agents' session stores (replies).

## Commands

The scripts you run, in `<skill directory>/scripts/`. Each one's `--help` is the contract for every option, output field and exit code; a row names only what you act on. Where a cell says to stop, report and stop. A command only one reference uses has its row there.

If stdout is empty and stderr shows a uv error, the script never ran: report it and stop regardless of the exit code.

| Command | Does | Used in | Result (exit 0) | Errors |
|---|---|---|---|---|
| `workers.py root` | names the repository a path is in | step 0; `references/cleanup.md` section 1 | `root` gives `ROOT`, `checkout` gives `CHECKOUT` (step 0) | 3, the path is in no git repository: `target_folder` gives the target folder, and the run goes on (step 0). 1 (a repository with no main checkout, such as a bare one): report what stderr says and stop. In cleanup, either means scanning every repository |
| `config.py show` | prints the merged config | step 0; changing a setting (`references/configuration.md`) | the merged config; `files` names each layer's file (`files.repository` for the repository's) | 1, an invalid layer (its file and key): say which file is invalid and why, and stop. Do not fall back to the defaults: the user wrote that file on purpose, and workers with other permissions or steps than intended are worse than stopping |
| `start.py` | starts a worker in a tab of its own, on a one-line instruction pointing to its brief, which it finalizes: an owner (`--root`; with `--existing`, on a branch that exists, as when reopening a cleaned worker), a read-only worker (`--tab-of`), a worker without a worktree (`--dir`), a target folder's owner included | step 3; step 6; `references/reopen.md`; `references/without-worktree.md` | `home` (the worktree or directory) and `base`: for steps 5 and 6. `brief_steps`, `assumptions`, `uncommitted` (a new worktree only) and `gitignore_missing`: step 4's report. `status` `idle` or `done`: the first turn already ended; check it in step 4. `steps`: each `pre-start` and `post-start` step's `result`. `notice_config`: step 4's tip. `integration` (the worker's agent has no current herdr integration: `status` `missing` or `outdated`, and the `install` command): step 4's report. `hooks_live`, read from the worker's herdr pane: `false` (no start marker within 20 seconds of a launch without a dialog): step 4's report, with the fix report `stopped` (`report hooks are not live`) gives; if the marker arrives later, that session carries on. `null`: a dialog ended the wait first. | below the table |
| `start.py --replace` | starts a fresh session in a new tab of a worker's worktree or directory, under the same name (and branch), and closes the old tab. If a start failed after creating a worktree or tab, follow the message on stderr before retrying. | Workers, Sessions; `references/deliver.md`; `references/reopen.md`; report `gone` for a read-only worker | as `start.py`, but `base` is `null`: for a worker with a branch, the new task's base is the `HEAD` you noted before; a target folder's owner has none. Tell the user `<name>` started a fresh session and give the old session's id (`agent_session` in `herdr agent get <name>`, read before the replace) | as `start.py`, and: 1 while worker state `working` or `blocked`, condition "being viewed" or "own background task": it says why and leaves the old tab open; act as that row says. 1 while its pane holds a declaration or a hook-reported stop that `wait.py` has yet to return (closing the tab would drop it): take it with `wait.py` and act on its report first; `--force-replace` only once the user agreed. 1 with `no tab named <name> is recorded`: a running agent lacks launch tokens or neither a pane nor a finalized brief identifies the worker. Tell the user which worker you could not replace. 1 otherwise: tell the user whether the old tab was already closed (its session then no longer runs). 2 after replacing a claude or codex worker with agy: agy's folder trust question (only `--root` adds a worktree to agy's trusted workspaces) |
| `wait.py` | waits for the next report and prints it, each report once, a turn's report once the turn-end hook has marked the turn (`--grace-ms` only for a turn whose mark never comes), of every running worker this orchestrator started | step 4 | with `--plain`, one line each for `kind` and, when the report has them, `name`, `reason` (with a declaration, a stop the hook also reported that turn), `file` (a task output it names) and `replaces`; then the text: a declaration's `reply` (the final message of the declaring turn; on `reply: none`, ask the worker with `send.py --text` to repeat its result or question, and do not read its screen) or an approval's `screen`. Act on it by its row in States, Reports | 1 if a lock cannot be opened. Check the path on stderr and retry with a writable `TMPDIR`. 2, invalid arguments: fix the call |
| `send.py --text`, `send.py --file` | sends work to a running worker: the text, or one line pointing to the file, which it first finalizes for the worker's mode (owner, read-only worker, worker without a worktree) | an answer to report `question`; a change of course; the user's request to stop at a clean point or to carry on; more work for a worker, more of its task into the same session and a separate task into a fresh one (`start.py --replace`): `references/deliver.md` | `sent: true`: herdr delivered it. `receiver_context_tokens`: its last known context, for choosing inline or a file (`references/deliver.md`) | 3, nothing sent (worker state `blocked`, or condition "a dialog": `reason`, `dialog`): act as that row says, and send once it is handled. 1, nothing sent (herdr does not know the worker, a missing file, a file that does not finalize: stderr names the lines to fix): fix what stderr names and send again, or report it |
| `workers.py scan` | lists the worker worktrees of one repository (`--root`, any checkout of it) or of every repository (`--all`), with where each one's work stands, what git ignores in it and what blocks its cleanup, and this orchestrator's running workers without a worktree of their own; with `--name`, only the entries of that worker | step 4 (`--name`); `references/cleanup.md` sections 1 and 2 | `workers` and `tab_workers`; without `--name` also `open_elsewhere` and `untracked_worktrees`. One worker's state: `agent_status`, `blockers` and, in `workers`, `last_activity` and `work`; both lists empty: no entry has that name. `tab_workers` is `null` when herdr cannot say which agents run (`tab_workers_error`): those workers are unknown | 1: report what stderr says and stop |
| `workers.py show` | lists the workers of `ROOT`'s repository that a brief gives that name (without `--name`, all), open ones first, the newest first; records nothing | `references/reopen.md` step 1; `references/deliver.md` step 1 | entries with `state` (`open`, `cleaned`), `pane`, `worktree`, `branch`, `brief`, `agent`, `model`, `effort`. Take the first; with several, when it is not clear which one the user means, show them with their `branch`, `worktree` and `created_at` and ask. An entry whose `worktree` lies inside another repository (a checkout of a repository other than `ROOT`, or herdr's worktree folder for one): stop and ask the user | 1, herdr could not be asked where an open worker is: report what stderr says and stop |
| `cost.py` | reports every agent session that ran in a worker's directory (`--name`, or `--dir <directory>`), a cleaned worker's too while the agents keep its logs, with tokens and USD per session and model, as ccusage prices them | step 7, only when the user asks | with `--table`, the total in USD, with the ccusage version and price table behind it; name the unpriced models beside any total (their breakdowns count what ccusage reports, usually 0). An owner and its read-only workers share a directory and its total: the subtotal per worker name is what one of them cost | 1 (no `npx`, ccusage failed or changed its listing shape, an unknown worker): report what stderr says |
| `hooks.py` with on, off, remove or status | turns the hooks on (replacing the skill's earlier entries) or off (the rules and the orchestrator's note; workers' reports stay on), removes them, or reports their state: claude's, and codex's and agy's for those installed | `references/hooks.md`; `start.py` exit 1 or report `stopped` (`report hooks are not live`); the `hooks` setting (`references/configuration.md`) | tell the user what changed or, for `status`, the switch (`mode`) and each agent's registration (`registered_in_settings`, `codex`, `agy`); `codex_trust`: how to trust codex's hooks, for the user | 1: report the message on stderr |

`start.py` errors (what an exit tells the user is the turn's last message, Deciding and stopping):

- 1: for a codex or agy worker whose report hooks are not registered, tell the user the fix (`hooks.py on`; when a report event is not a list, correct the key the message names in that file first) and start the worker once it is done. Otherwise the agent did not start (a call inside a worker, which it refuses; a failing `pre-start` step too, or a brief that does not finalize: it names the lines to fix and starts nothing): report the reason and stop; before retrying, follow the message on stderr. Tell the user what remains and leave cleanup to them. When herdr refuses an untrusted repository, relay herdr's reason: the user trusts the repository before a new start. A taken name gets another name; cleaning up its holder is the user's pick. `--dir` refuses a target folder that overlaps one whose owner still runs, any orchestrator's, and names that owner: the work goes to it (`references/deliver.md`). When the message ends in `, started by another session`, hand that worker nothing: tell the user that another session holds the folder, so the work cannot be done here, and stop. `--tab-of` refuses beside a worker without a worktree inside a repository.
- 2, worker condition "a dialog": it is started, so do not start it again; once the dialog closes it carries on, and step 4's wait covers it. Its output carries step 4's facts as on exit 0. With `post-start` steps, `task_sent: false`: read their `result` in `steps`. A step `sent with the start`: only that first prompt went out, and the others are not run later. All `not run`: no step ran. Say so, expect report `stopped` once the dialog closes, then send `task_line` with `send.py --text`.
- 4, started but the task not sent (`failed_step`): tell the user the step and its error; once it is fixed, or the user says to go on, send `task_line` with `send.py --text`.

## States

Cite a row by its part: "worker state `blocked`", "report `result`".

**Worker states**: what herdr reports for a worker's agent, and the conditions the commands also check.

| Worker state | What the commands do | What you do |
|---|---|---|
| `working` | `send.py` waits up to `--wait-ms`, then sends: the line joins its running turn. `start.py --replace` refuses. Cleanup leaves it out | wait for its report |
| `blocked` | `wait.py` returns report `approval`, once per change of state. `send.py` refuses (exit 3). `start.py --replace` refuses. Cleanup leaves it out | as report `approval` |
| `idle`, `done` | `send.py` sends at once. `start.py --replace` replaces it, unless its pane holds a report `wait.py` has yet to return. Cleanup may list it. `wait.py` returns its declaration, or report `stopped` when its turn ends without one | act on its last report |
| none: no agent runs in its place (its tab closed or its agent exited) | `wait.py` returns report `gone` once if the agent exits while its pane stays open. A closed tab gives no `gone` report. `send.py` exits 1. `start.py --replace` starts a fresh session for it, placed again if its tab or workspace is closed | a worker with its own worktree comes back with `references/reopen.md`; a read-only worker gets a fresh session with `start.py --replace` (or `--tab-of` again); a worker without a worktree gets a fresh session with `start.py --replace` |
| condition "being viewed": the user views its workspace or tab (`focused: true`) | `start.py --replace` refuses: the replace would close the tab. Cleanup leaves it out. `wait.py` returns no `no report` or `report hooks are not live` for it; a hook-reported stop still comes | ask the user before replacing; `--force-replace` only once they agreed |
| condition "own background task": its turn-end hook reports its own background task still running | `start.py --replace` refuses: replacing it would kill the task. `wait.py` returns no `no report` for it; a declaration or a hook-reported stop still comes, and the worker wakes itself when the task ends | wait for its report |
| condition "a dialog" on its screen | `start.py` exits 2 and `send.py` exits 3, answering nothing; while it is open, `wait.py` holds back a `stopped` it would give without the turn-end hook's mark, and gives it once the dialog closes; herdr shows it `blocked`, or, for a folder trust question, may show it `idle` | never answer it with your own choice: tell the user what the screen shows and let them handle it in the worker's tab; an answer the user gives you may be relayed exactly with `herdr pane send-keys`. Common ones: a folder trust question (claude: "Is this a project you trust?"; codex: once per repository; agy: for a path it does not trust yet), and the warning shown once to users running `--dangerously-skip-permissions` for the first time |

**Reports**: the `kind` of what `wait.py` returns. Whatever a report tells the user is the turn's last message, after the next wait has started (Deciding and stopping). `timeout` is the one exception: the wait has ended, so no wait starts before asking whether to keep waiting, and that question ends the turn.

| Report | Meaning | What you do |
|---|---|---|
| `result` | the worker declared its result: `reply` is that turn's final message, `file` a task output it names; `replaces` counts the older declarations not yet returned that this one replaced | step 5 |
| `question` | the worker declared a question: `reply` holds it; `replaces` as for `result` | answer it yourself when the answer is already settled (by the user, the brief or the repository); otherwise ask the user. Then send the answer with `send.py --text` |
| `approval` | herdr shows it waiting for an approval or a dialog (`screen`) | as condition "a dialog" says; tell the user "`<name>` is waiting for approval of …" in its tab |
| `stopped` | no declaration came. `reason`: a stop the worker's turn-end hook reported (an API error, a usage limit, agy's termination reason), `no report` when its turn ended without a declaration, or `report hooks are not live` in its place, once per such turn, when neither the worker's start marker nor a turn mark came (`references/hooks.md`); for a hook-reported stop, `replaces` as for `result` | tell the user in one line what stopped it and keep waiting. Have it carry on (`send.py --text`) only when the user says so or it is already settled. For a codex worker's `no report`, name an untrusted `Stop` entry as one possible cause. For `report hooks are not live`, tell the user the fix instead (codex: trust the entries in `/hooks`; codex and agy: `hooks.py on` if they are missing; claude: they did not run). If the marker arrives later, that session carries on; otherwise, once it is fixed, start the worker again with `start.py --replace`. For a worker with a branch of its own, the new brief's task names the commits on that branch since the earlier session started (`git log` from its `base`, or the `HEAD` noted before its replace), so it carries on from there |
| `gone` | the agent exited and its pane stayed open. A pending report comes first | for a worker you just cleaned up or whose tab you just closed, only start the next wait; otherwise tell the user, then as worker state none |
| `timeout` | `--timeout-ms` passed | report progress and ask the user whether to keep waiting |

## 0. Preconditions

```bash
test "${HERDR_ENV:-}" = 1 && uv run --quiet --script "<skill directory>/scripts/workers.py" root --path "<target path>"
```

Once, before anything else of the run; unless the user names a repository or folder, `<target path>` is this session's working directory. `HERDR_ENV` is not `1`: say that this is not inside herdr, and stop. Exit 3: `<target path>` is in no git repository, and `target_folder` is the **target folder** (Workers). The run goes on with one owner there (`start.py --dir`): follow `references/without-worktree.md`; `ROOT`, `CHECKOUT`, the uncommitted-changes check and the conventions below do not apply there. Check the config with `config.py show` without `--root`, which has no repository layer. Otherwise check the config:

```bash
uv run --quiet --script "<skill directory>/scripts/config.py" show --root "$CHECKOUT"
```

**Decide the target repository (`ROOT`) and the source checkout (`CHECKOUT`) once, here:**

- `ROOT` is its `root`: the repository's main checkout, also when this session works in a linked worktree of it. It names the repository: every `workers.py --root`, the cleanup list's current repository, and a relative worktree convention, which resolves against it.
- `CHECKOUT` is its `checkout`: the checkout `<target path>` is in, the main checkout itself or the linked worktree this session works in. A new worker starts from it (`start.py --root "$CHECKOUT"`): its `HEAD`, its branch (where the work merges back) and its uncommitted changes.

From then on, run every git command as `git -C "$ROOT"` or, for `HEAD`, the branch and uncommitted changes, `git -C "$CHECKOUT"`, instead of relying on the current directory: a `cd` or a cwd reset in between could otherwise create worktrees from the wrong repository. Shell variables do not survive between Bash calls, so remember `ROOT`, `CHECKOUT` and every value a command prints that a later one needs (a brief path, a worktree, a base), and put the values directly into later commands.

**Check for uncommitted changes.** Worktrees are created from the base commit, so uncommitted files do not exist in a worker's worktree. If a task targets such a file, the worker cannot find its work or works from the wrong baseline.

```bash
git -C "$CHECKOUT" status --porcelain --untracked-files=all
git -C "$CHECKOUT" cat-file -e "HEAD:<path the task touches>" 2>/dev/null || echo "not in HEAD"
```

If a path the task touches is missing from HEAD or modified (` M`, `??`), start from `HEAD` anyway. Say in the brief that this path has changes in the source checkout the worker cannot see, so the worker declares a question if it needs them, and put it in the report (step 4): to include them, the user commits and you deliver a follow-up (`references/deliver.md`). The orchestrator never commits or stashes on the user's behalf. Changes unrelated to the tasks need no mention.

**A `HERDR-HANDOFF` block**: a subagent stopped by a hook ends its reply with one, and a worker puts one in the reply of its `result` declaration:

    HERDR-HANDOFF
    To the main session: …
    name: <task name>
    repo: <absolute repo path>
    owner: <worker name | main-checkout | none>
    goal: <one line>
    branch: <branch, or ->
    steps:
    - <step>
    done: <what is done, or nothing>

Route each block by its `owner:` line. Handed-off work starts like any other task of this run.

- **`owner: <worker name>`**: the work belongs in that worker's worktree. Do not start a new worker for it: deliver it to that worker with `references/deliver.md`.
- **`owner: main-checkout`**: something changed (or was about to change) in the user's own checkout. Tell the user plainly what and where (`done:` and `steps:`) in the report, after any workers of this run have started, and ask what they want. Do not apply, revert, commit or move it yourself, and do not start a worker for it on your own: the user's checkout is theirs to decide about. Continuing the work in a worker is a fine choice to offer, as long as the user picks it; it needs the change committed first, because a worker starts from `HEAD` and would not see an uncommitted change.
- **`owner: none`** (or no `owner:` line): a new task for this run: `repo` is its `<target path>` for `ROOT` (above), `name` and `branch` are suggestions that the repository's conventions override, and `goal` and `steps` go into the brief.

If `done:` lists changes already made somewhere, they are uncommitted changes there: in the source checkout, handle them with the uncommitted-changes check above; in a worker's worktree, mention them when you deliver.

**The repository's conventions come first; herdr only builds what they describe.** Where worktrees live, how branches are named and what they are based on belong to the repository, not to the development tool. Look for the repository's own answer before falling back to any default:

- Where worktrees go: a location stated in the repository's docs (`CLAUDE.md`, `AGENTS.md`, `CONTRIBUTING.md`, README), a worktree directory already listed in `.gitignore` (e.g. `.worktrees/`), or where existing worktrees already live (`git -C "$ROOT" worktree list`).
- How branches are named: the same docs, and the pattern of existing branches (`git -C "$ROOT" branch -a`).

If the user named a path, use it. If the repository has a worktree convention, pass the resulting path to `start.py` with `--path` (step 3). Only when the repository shows no worktree convention at all, leave `--path` out: the worktree then goes to herdr's default path (`~/.herdr/worktrees/<repo>/<branch>`, a `/` in the branch as `-` for a tab placement). Do not edit `.gitignore` yourself when git does not ignore the worktree's path: step 4 reports it.

## 1. Decide each worker

- **Tasks per worker**: tasks that share files or state, or whose problems may share a cause, go to one worker, as one task or as a plan of dependent tasks; the plan is the user's document, this skill does not write it. A plan gets an owner of its own (one worktree, one branch, its tasks' commits stacking on it), so two plans never share a worker folder. Only tasks with none of these run as parallel workers: judge before the first `start.py` why each is independent (no shared files or state, unrelated causes), and state it once, in step 4's report, as a statement, not a question. Outside git, the tasks of one target folder go to its one owner, one after another (`references/without-worktree.md`).
- **Name**: `[a-z][a-z0-9_-]{0,31}`, short enough that `<name>-<suffix>` still fits when read-only workers join it, not one a running herdr agent has, in any repository (`start.py` refuses it, as it refuses with `--root` a name whose brief names a worktree that still exists). Used as the worker name and as the label of its workspace or tab in the sidebar (e.g. `proj-101`)
- **Branch**: follow the repository's branch convention (e.g. `feature/PROJ-101`)
- **Base**: defaults to `CHECKOUT`'s current `HEAD` (`--base HEAD`); the user may name another commit
- **Worktree path**: follow the repository's convention (step 0); relative conventions resolve against ROOT
- **Agent, model, effort**, for each worker: from the user's request or standing instructions first, then what a dispatching skill names for its dispatch (`references/dispatch.md`); otherwise leave them out and the config's defaults apply (`defaultAgent`, and each agent's `model` and `effort`). Do not pick a model yourself. When you pass `--model`, pass `--agent` too: without it, the config's `defaultAgent` would start on that model. A codex or agy worker gets the worktree and write guards from that agent's hook file (`references/hooks.md`). A value you pass replaces the default for that worker only, and `--arg=VALUE` (repeatable) replaces that agent's configured arguments for that worker

A tab worker's worktree (`placement: tab`) is not listed as a workspace: do not open it from herdr's worktree view while the worker runs there, or herdr makes a workspace for the same checkout.

## 2. Write the brief

```bash
BRIEFS="${HERDR_SKILLS_DATA_HOME:-$HOME/.local/share/herdr-skills}/herdr-parallel-worktree/briefs"
mkdir -p "$BRIEFS" && echo "$BRIEFS/<name>-$(date +%Y%m%d-%H%M%S).md"
```

For a new owner or worker without a worktree (not a read-only worker, which uses its owner's), that path without `.md` is its **worker folder** (Workers): create it with `mkdir -p`. Every later brief of that worker names it (`--outside`, step 3), so after a replace, a reopen or a lost context, read it from the brief `workers.py show --root "$ROOT" --name <name>` gives.

Read `references/brief-filling.md` and `assets/brief-template.md`, and write the brief at that path, following the template's guidance comments and the filling rules. Use the Write tool or any way in which the shell does not interpret the text (a quoted heredoc such as `<<'EOF'`, a script that writes it). Two ways are not used: text the shell expands (an unquoted heredoc, text inside double quotes), because backticks run and `$` is replaced; and copying or editing a finished brief, because what is missed stays from the earlier work. For briefs that share most of their text, see `references/brief-filling.md`, "Shared steps". The worker must be able to finish from the brief alone. Keep briefs in `$BRIEFS`, outside the worktree: the worker may commit a brief inside it, and `workers.py` derives the workers from the briefs, git and herdr, so a worktree whose brief is gone or kept elsewhere is listed as untracked and never cleaned up. `start.py` ends every brief, a read-only worker's or a dispatch's too, with the worker rules (write only in its worktree or directory and the outside paths the brief lists; return work elsewhere as a `HERDR-HANDOFF` block in the reply of a `result` declaration; send nothing to the orchestrator's pane; start no workers or worktrees; end each turn that finishes its task or needs a decision by declaring a result or a question (`declare.py`), never both; for a codex owner, request escalated permission when the sandbox blocks `git add` or `git commit`) and a line telling the worker to start no subagent to review, verify or evaluate its work unless a step of the brief asks for that review.

## 3. Start the worker

```bash
uv run --quiet --script "<skill directory>/scripts/start.py" --name <name> --summary '<one-line task summary>' --brief "<brief path>" --root "$CHECKOUT" --branch <branch> --base HEAD --path "<path from the convention>" --outside "<worker folder>" "worker folder" --agent <agent> --model <model> --effort <effort>
```

Result and errors: `start.py` (Commands).

- Leave out `--path`, `--agent`, `--model` and `--effort` when step 1 left them to the defaults.
- `--outside "<worker folder>" "worker folder"` lets the worker write in its folder (step 2) and names it in its brief; when the task writes in another repository, add `--outside <absolute path> "<why>"` for each such path.
- Quote the summary with single quotes, so backticks and `$` in it stay text.
- With `pre-start` or `post-start` steps (`references/configuration.md`) it lasts as long as they do (a command such as `npm ci`, and each prompt's turn): give the Bash call a timeout that covers them, up to its maximum, or run it in the background and read its output when it ends. Without steps workers start working at once, so starting them one by one still runs them concurrently.

## 4. Wait and watch

Once all workers are started, start the wait first:

```bash
uv run --quiet --script "<skill directory>/scripts/wait.py" --plain --timeout-ms 1800000
```

Run it without names, for a single worker too (a named wait misses the other workers' reports), with the Bash tool's `run_in_background`, after starting workers and after handling each report, while any of this orchestrator's workers runs: you are notified when it ends and stay free for the user meanwhile. Act on its report by its row in States, Reports. Wait for a worker in no other way: no `sleep` before reading its state or its screen, no loop or script over herdr that watches it or ends the wait.

Then report in one message, the turn's last (Deciding and stopping). Report only what a command cannot tell or what the user must decide now:

- Always, per task: the brief's steps (`brief_steps` from step 3), summarized, or its task in one line when it has no steps; its assumptions (`assumptions`).
- When they apply: uncommitted changes in the source checkout that a new worktree's worker cannot see (`uncommitted`), or that they are unknown when it is `null`, with `uncommitted_error`; a worker whose report hooks are not live (`hooks_live: false`); a worker's agent whose herdr integration is missing or outdated (`integration`): the agent, its `status` and the `install` command, and for codex that its new hook entry is trusted once in `/hooks`; a `main-checkout` handoff a subagent returned; the read-only workers planned and what asks for them (step 6); why tasks started in parallel are independent (step 1); a new worktree whose path git does not ignore (`gitignore_missing`), or that this is unknown when `gitignore_error` is set, with that reason.
- When a start's output has `notice_config`, one line in the user's language, never a question: "Tip: this repository can run steps when a worker starts and before it is cleaned up (for example `npm ci`, `docker compose down`, or a skill). Add them under `events` in `<notice_config>`. This is shown once for this repository." `start.py` has already marked the repository, so it does not come again.
- Last, when there are any, **Cleanable workers** (the heading in the user's language): `references/cleanup.md` sections 1 and 2. The workers the user picks are cleaned up in a later turn (its sections 3 and 4) while the wait runs.

To look at one worker between reports, whatever repository it is in:

```bash
uv run --quiet --script "<skill directory>/scripts/workers.py" scan --all --name <name>
```

To a running worker you send an answer, a change of course, or the user's request to stop at a clean point or to carry on (more work for it, and whether text goes inline or as a file: `references/deliver.md`). A follow-up file is written like a brief (step 2), in the briefs folder at the path that reference gives, never in the worker's worktree or target folder:

```bash
uv run --quiet --script "<skill directory>/scripts/send.py" --name <name> --text '<instructions>'
uv run --quiet --script "<skill directory>/scripts/send.py" --name <name> --file "<path>"
```

## 5. Collect results

```bash
git -C "<home>" log --oneline "<base>"..HEAD
git -C "<home>" diff --stat "<base>"
```

Read the report's `reply`, the worker's final message, and the `file` it names, if any. For a worker with a branch, `<home>` and `<base>` are the worktree and base commit from step 3's output.

When a task finishes, report it in a table row: `name | branch | commits | change summary | tests | open issues`, with a branch and commits only where the worker has a branch. A plan's next task then starts in a fresh owner session (Workers, `references/deliver.md`).

**Branches that ran in parallel**: before reporting them ready, follow `references/parallel-branches.md`.

**End of a task or plan.** List every line of its decision file, each ruling with its evidence and what it costs if wrong, as they stand: no summary in their place. The message ends with **Cleanable workers**: `references/cleanup.md` sections 1 and 2.

If a `result` reply contains `HERDR-HANDOFF` blocks, route them exactly as in step 0, by `owner:`. Only `owner: main-checkout` goes to the user, in this report.

## 6. Read-only workers

Start a read-only worker only when the user's request or standing instructions ask for one, or another skill's dispatch does (`references/dispatch.md`). They say what it does (a review, a final review, tests, anything else), when it starts, how often, and with which agent, model and effort (step 1); when they do not say when, start it after the owner's report `result` (a report `question` is answered first). Review steps, round limits and verdict formats are theirs too: follow them as given and add none. A review the user asked the owner to run itself is a step of the owner's brief, and no read-only worker runs it. A target folder's owner may have them too; a worker without a worktree inside a repository gets none.

```bash
uv run --quiet --script "<skill directory>/scripts/start.py" --tab-of <name> --name <name>-<suffix> --summary '<what it does>' --brief "<brief>" --role "read-only worker beside <name>" --outside "<worker folder>" "worker folder" --agent <agent> --model <model> --effort <effort>
```

It runs as another tab in `<name>`'s worktree or target folder, and `start.py` ends its brief with a read-only closing paragraph (no commit, write only in the owner's worker folder). Its brief (step 2) says what to look at (for an owner with a branch, the commit range, from step 3's `base` or the `HEAD` noted before a replace; the owner's brief as the goal), which checks to run, and the file to write in the worker folder. Step 4's wait without names covers it.

What it reports goes to the owner, and its next look or job to itself, by the session rule (Workers) through `references/deliver.md`. Never fix what it reports yourself or hand it to another worker; a finding you judge wrong or leave unfixed is a ruling (Deciding and stopping).

## 7. Clean up and reopen

The default is to **leave everything in place**: the user decides on push, PR and merge after reviewing each worker's worktree.

- **Cleaning up** workers, at the end of the report after new workers start (step 4) or of a task or plan (step 5), or when the user asks: `references/cleanup.md`.
- **Reopening** a worker by name ("reopen proj-101", "bring back proj-101"), in a fresh session on its branch: `references/reopen.md`.
- **Merging** a worker's branch, one or several, only when the user asks: `references/parallel-branches.md`.
- **What a worker cost**, only when the user asks:

```bash
uv run --quiet --script "<skill directory>/scripts/cost.py" --table --name <name>
```

Cleanup keeps branches. Delete a branch only when the user asks, after merging.

## Hooks

At turn end Claude names workers with unread reports or a working or blocked agent when no background `wait.py` runs. Resume step 4 unless you just asked whether to keep waiting or the user said to stop waiting.

Installing the hooks was the user's decision: inside herdr, work handed to another agent runs as a visible worker. So when a hook routes something here or to `references/dispatch.md`, carry on with it; do not ask whether to bypass it, and do not suggest `! <command>` or turning the hooks off. A worktree for this session is `EnterWorktree`. Talk about turning the hooks off only when the user asks about the hooks themselves.

## References

Open each when its situation comes up:

- `references/tools.md`: a tool the run needs is missing.
- `references/configuration.md`: the user asks to change a setting, or you need the config's layers, keys or events.
- `references/brief-filling.md`: writing a brief (step 2).
- `references/deliver.md`: more work for an existing worker (a handoff that names it, the user's request, a read-only worker's report, a fresh session for a separate task).
- `references/dispatch.md`: another skill dispatches an agent per task, or a hook stopped your first dispatch.
- `references/parallel-branches.md`: branches that ran in parallel, before reporting them ready, and a conflict fix the user asks for; a merge the user asks for, of one branch too.
- `references/without-worktree.md`: a target folder outside git (step 0), or work that must be visible in the sidebar but must not, or need not, have a worktree.
- `references/cleanup.md`: the cleanable list (steps 4 and 5), or a cleanup the user asks for.
- `references/reopen.md`: the user asks to reopen a worker, or one must come back (worker state none).
- `references/hooks.md`: the user asks about the hooks or to turn them on, off or remove them; a hook's answer is unclear; a codex or agy worker's hooks.

## Never

- Close panes, tabs or workspaces this skill did not create, except a fresh worktree workspace's idle root pane, which `start.py` may take over
- `herdr workspace close --group`: it also closes the source workspace
- Close the space a tab worker runs in
- Let herdr make a new top-level space for a worker with `--cwd`; `start.py` places every worker
- `herdr server stop`, or killing herdr processes
- Answer a worker's dialog with your own choice; an answer the user gives may be relayed exactly with `herdr pane send-keys`
- Substitute an `Agent` subagent for a worker
- Type into a pane this skill did not create, the workspace's root pane included
- Send the first instructions any way but the brief `start.py` points to (step 3)
- Have workers push or open pull requests
- Wait for a worker any way but `wait.py` without names: no `sleep`, loop or watching script
- Write a brief or follow-up file as text the shell expands, or by copying or editing a finished brief
- Put a follow-up file in the worker's worktree or target folder
- Read a worker's screen for its result: report `result` carries its `reply`
- Start workers or create worktrees from inside a worker (`HERDR_PW_WORKER` set)
- Ask the user anything before work starts but what Deciding and stopping sends to them; the rest goes in the report after the start (step 4)
- Fix what a read-only worker reports yourself, or hand it to anyone but the owner
- Start a writing agent with `--tab-of`, or a read-only worker that neither the user's request or instructions nor a dispatching skill asked for
- Suggest `!` or turning the hooks off to get around them, or ask whether to
- Start a new worker for work whose handoff names an existing worker as `owner:`; deliver it to that worker
- Clean up a worker the user did not pick, suggest which to pick, or bring cleanup up anywhere but the end of the report after workers start (step 4), the end report of a task or plan (step 5) and the user's own request
