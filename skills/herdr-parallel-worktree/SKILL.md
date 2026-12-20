---
name: herdr-parallel-worktree
license: MIT
description: >-
  Lets one Claude session hand coding work inside herdr (HERDR_ENV=1) to visible workers: each task gets its own git worktree and its own claude in the herdr sidebar, where the user can watch and step in, and read-only workers can run beside it when the user asks for them (a review, tests). Use it when a task, even a single ticket, should run in its own worktree or branch that the user can watch or step into (for example to review before the PR), when several tasks or alternative fixes should run at the same time, when another skill dispatches a subagent per task, when a subagent or hook hands back a HERDR-HANDOFF block, or to give an existing worker more work (in its session, or a separate task in a fresh one), start a read-only worker beside it, pause it, reopen it, clean it up or report what it cost; it also manages its hooks. Not for quick edits done in this session, explanations, or anything outside herdr.
---

# herdr parallel worktree

Inside herdr, the main Claude session (this one) is the **orchestrator**: every task it hands off, one or many, becomes a herdr **worker**. For each, it creates a worktree and starts a worker there (`claude` by default, or `codex` or `agy`), in a tab of its own. The worker lands under its repository's space in the sidebar: as a workspace named after the task, under this session's space or the one herdr already shows for that repository, or, when herdr shows none (or only one bound to another repository), as a tab in this session's space (step 1). Either way the sidebar shows its status (working, idle, …), so the user can switch between tasks and watch them directly. Do not hand a task to the built-in `Agent` subagent: its work is invisible to the user. **Read-only workers** run beside a worker, in its worktree, when the user's request or standing instructions ask for them (Workers, below). Inside a worker, subagents are fine for its own task, never to review its work: a second look comes from a read-only worker the user can see. When another skill tells this session to dispatch a subagent per ticket or task and `HERDR_ENV=1`, that dispatch runs as workers instead, with that skill's own steps: follow `references/dispatch.md`.

**First, before anything else — even a clarifying question:** if `HERDR_PW_WORKER` is set, this session is a herdr worker, and workers never start workers or create worktrees (`start.py` refuses): say so and stop. Work anywhere but your own worktree (or the working directory your brief gives you) and the outside paths your brief lists goes in your `## Result` as a `HERDR-HANDOFF` block with its `owner:` line.

Talk to the user in their language. Briefs may also be written in the user's language.

Requires `herdr`, `git`, `jq`, `python3` (for the scripts) and the worker's agent (`claude`, or `codex` or `agy` when asked). If one is missing, say which and stop.

This skill assumes the official `herdr` skill for CLI basics (read sources, status meanings, error codes); if it is not loaded, read `herdr --skill`. What follows covers only this workflow and the herdr/Claude Code behaviours it has to work around, which the `herdr` skill does not cover.

## Workers

The skill knows two kinds of session, the orchestrator and workers, and no roles beyond them.

- **Owner**: the worker started with a worktree (`start.py --root`, step 3), or the fresh session that replaces it (`--replace`). It carries out a **worktree task**, committing to its branch.
- **Read-only worker**: a worker started beside the owner, in the same worktree (`start.py --tab-of`, step 6). It reads the worktree and git, and writes only in the owner's folder.

**Only the owner writes in its worktree.** A read-only worker writes nothing there by any means: no file edit, no shell write, no commit. To change the agent that writes, replace the owner's session (`--replace`); never start a writing agent with `--tab-of`. The hooks stop only file-edit tools (claude `Write` and `Edit`, codex `apply_patch`), not shell writes, so the rule holds for every write through the briefs and through you. A linked worktree that no brief names (no brief's `- Worktree:` line names its path) has no owner and counts as yours: your own subagents may write there, as in the main checkout.

- **Names**: the owner is `<name>`; a read-only worker is `<name>-<suffix>` for its purpose (`<name>-rev` for a review), numbered when two serve the same purpose (`<name>-rev2`).
- **Sessions**: new work starts a fresh session in the same tab (`start.py --replace`): a plan's next task, a read-only worker's new job, a fresh owner session the user's instructions ask for. Continuing work stays in its session (`send.py`): the owner's fixes for findings on its current work, and a read-only worker's follow-up look at those fixes. Findings on earlier work that arrive after the owner has moved on are new work: a fresh owner session.
- **Worker folder**: every owner, and every worker without a worktree (below), has one, named after the brief it was first started with (step 2) and kept when it is reopened. It holds your decision file for that work (Deciding and stopping) and, for a worktree task, what its read-only workers write. A read-only worker has no folder of its own.

## Configuration — `config.json` in three layers

One schema (`references/config.schema.json`), read from three layers and merged in this order; `start.py`'s `--agent`, `--model`, `--effort` and `--arg` still win over every layer, for that worker only:

| Layer | File | Holds |
|---|---|---|
| built-in | the skill's `assets/config.json` | the defaults below and the built-in event steps |
| user | `DATA_DIR/config.json` | what the user changes; may be absent |
| repository | `DATA_DIR/repos/<key>/config.json` | what differs for one repository, and `initialized`. `<key>` is the repository's main checkout path with every character outside `[A-Za-z0-9]` replaced by `-` |

`DATA_DIR` is `${HERDR_SKILLS_DATA_HOME:-~/.local/share/herdr-skills}/herdr-parallel-worktree/`. It does not depend on how the skill was installed, so settings survive skill updates, and per-repository settings live there too, never in the repository.

| Key | Default | Purpose |
|----|----|------|
| `agents` | claude `["--permission-mode", "auto"]`, codex `["--approve-for-me"]`, agy `[]` | Per agent (`claude`, `codex`, `agy`): `args` passed to it, and optional `model` and `effort`. Without `model` or `effort` the agent uses its own default. Merged key by key; a later layer's `model` or `effort` wins, and its `args` replace the earlier list as a whole |
| `defaultAgent` | `"claude"` | The agent a worker runs when you name none; the later layer wins |
| `hooks` | `"on"` | `"on"` or `"off"`: whether the routing hooks act (see Hooks below). User layer only |
| `events` | `pause`: `wrap-up`; `resume`: `check-progress` | Steps run at a worker's moments (below). Appended in layer order; a step with the `name` of an earlier layer's step replaces it in place, and `{"name": …, "skip": true}` removes it. Within one layer's event a name is used once, a skip's included |
| `initialized` | `false` | Repository layer only: the one-time notice about that repository's file was shown (step 4) |

Events, each an ordered list of steps: a command (`{"run": "npm ci"}`, `sh -c` in the worker's worktree or directory, with `HERDR_PW_WORKER`, `HERDR_PW_BRANCH`, `HERDR_PW_ROOT` (the main checkout) and `HERDR_PW_AGENT` set; a non-zero exit fails it) or something sent to the worker (`{"prompt": "…"}`, or `{"prompt_file": "finish.md"}`, read from that layer's folder). A skill is invoked by writing its call, e.g. `/<skill name>` (claude, agy) or `$<skill name>` (codex). `{{key}}` in a `pause` or `resume` prompt is filled from `send.py --param key=value`; one left over fails before anything is sent. `start.py` and cleanup pass no params, so a `post-start` or `pre-cleanup` prompt holds none (with one, that step fails and cleanup keeps the worktree). Steps run one at a time, in order; a prompt's turn is waited for before the next step. Only a new worker (`start.py --root` or `--dir`) fires `post-start`; `pre-start` fires for a new worker and when reopening a cleaned worker recreates its worktree, never for a tab beside a running one or a fresh session in place of one (`--tab-of`, `--replace`).

| Event | Fired by | When | Steps | A failing step |
|---|---|---|---|---|
| `pre-start` | `start.py`; reopening a cleaned worker, once its worktree is recreated (`send.py --event pre-start`, `references/reopen.md`) | the worktree exists, the agent is not started | `run` | the agent is not started (exit 1); the reopen stops |
| `post-start` | `start.py` | the agent runs, before its task | `run`, `prompt` | the task is not sent (exit 4) |
| `pause` | `send.py --event pause --param reason=…` | on demand | `run`, `prompt` | reported (exit 1) |
| `resume` | `send.py --event resume` | on demand | `run`, `prompt` | reported (exit 1) |
| `pre-cleanup` | `send.py --event pre-cleanup` (`references/cleanup.md` section 3) | before the worktree is removed | `run`; `prompt` only while the worker's agent runs, else skipped | the worktree is kept |

The built-in `wrap-up` (`pause`) tells the worker to finish the task in progress, start nothing new, commit if it owns a worktree, and end with a `## Result` that says where to pick up (`reason`); `check-progress` (`resume`) tells it to check where the run stands and carry on.

Every key is optional. The skill runs on the defaults without asking anything, so it works the same however it was installed or driven; the user changes settings only when they want to. The worker brief template is the skill's `assets/brief-template.md`; how to fill it is in `references/brief-filling.md`. What a user wants in every brief goes into their request.

The skill keeps no record of its workers beyond their briefs: `scripts/runs.py` derives them when cleanup or reopening needs them. A worker started in a new worktree is a linked worktree that its brief names (`start.py` writes `- Worktree:`, `- Repository:` and `- Worker:` into the brief's `## Environment`) with that branch still checked out; the branch's reflog gives where it started, herdr where it is, and the agents' own session stores which session and model it ran (`scripts/sessions.py`, `references/reopen.md`). So keep briefs in `$BRIEFS` (step 2): a worktree whose brief is gone, or kept elsewhere, is listed as untracked and never cleaned up.

1. **Check** the merged config before starting workers:

   ```bash
   python3 "<skill directory>/scripts/config.py" show --root "$CHECKOUT"
   ```

2. **Invalid layer** (exit 1): say which file is invalid and why, and stop. Do not fall back to the defaults: the user wrote that file on purpose, and running workers with different permissions or steps than they intended is worse than stopping.
3. **Change**: when the user asks to change a setting ("run codex workers on `<model>`", "run `npm ci` before workers start in this repository"), confirm the new value and the layer (the user file for every repository, the repository file for one), and write that key with `jq`, leaving the other keys alone; create the file when it is missing. `config.py show` prints each layer's path under `files` (`files.repository` for the repository file). Use `scripts/hooks/manage.py` for `hooks`. If they want different values **for this run only**, leave the files alone.

## Hooks

The hooks act only inside herdr. They tell each session its role when it starts, stop worktree work that would be invisible (a worktree-isolated `Agent`, a branch worktree from the main session, a subagent or worker creating one), stop the session's first task dispatch once and point it to `references/dispatch.md`, and stop a subagent's or worker's write outside its own worktree. A `HERDR-HANDOFF` block's own first line tells you what to do with it. What each does and why: `references/hooks.md`.

Installing the hooks was the user's decision: inside herdr, work handed to another agent runs as a visible worker. So when a hook routes something here or to `references/dispatch.md`, carry on with it; do not ask whether to bypass it, and do not suggest `! <command>` or turning the hooks off. A worktree for this session is `EnterWorktree`. Talk about turning the hooks off only when the user asks about the hooks themselves. When a subagent or worker reports that it was blocked or returns a `HERDR-HANDOFF` block, handle it by step 0, "Receiving a handoff".

When the user asks to turn the hooks on or off, remove them, or check them ("turn off the herdr hooks", or the same in the user's language), run:

```bash
python3 "<skill directory>/scripts/hooks/manage.py" <on|off|remove|status> --skill-dir "<skill directory>"
```

Before `on` or `remove`, tell the user it edits `~/.claude/settings.json` (and for `remove`, also the codex and agy hook files; a backup is written first). After updating the skill, `on` again picks up changed hook events.

## Deciding and stopping

**Before work starts** (before a worker starts, and before more work goes to a running one): decide open points yourself from evidence or a reasonable default, write each into the brief as an assumption, and report it after the start (step 4). The user chose visible workers and can correct them in the sidebar a moment later. Only when the user's request or standing instructions say to ask open questions first, ask a question that changes what gets built and that no evidence settles before starting the work it affects, and start the other work without waiting.

**During a run** (from a worker's start until its work is reported): rule on what evidence settles (a report, what a read-only worker wrote, the repository, a measurement, the user's earlier answers) and record each ruling. A question that changes what gets built and that no evidence settles goes to the user.

**Always stop and ask first**, before work starts too, when the next action is irreversible or destructive, security-sensitive, a side effect the user's norms say to ask about first (a merge, a push to a shared branch, a publish), or when the plan is so broken that every way forward is a guess. Writing briefs and the decision file and starting workers are this skill's own work: they need no asking.

A **ruling** is a decision you make during a run on something open: a finding or report you judge wrong or leave unfixed, a defect or gap in the plan, conflicting instructions. An assumption made before work starts is not one, nor is a statement of fact in a report (why tasks are independent, which commits a task made). Every ruling is one line appended to the **decision file**, `decisions.md` in the worker folder of the work it concerns, or of the plan's owner for a ruling on a whole plan; a ruling made before that folder exists is written once it does:

    Ruling: <what> | evidence: <report line, file, command output or the user's answer> | if wrong: <what it costs>

Append with `>>` and never edit or delete a line, so each line's number stays fixed; a changed ruling is a new line whose text, after `Ruling:`, starts with `replaces line <n>:`. The file holds only rulings, which no other source holds: progress (tasks done, rounds of work) is read from git, briefs, result files, what read-only workers wrote, herdr and the agents' session stores.

## 0. Preconditions

```bash
test "${HERDR_ENV:-}" = 1 && python3 "<skill directory>/scripts/runs.py" root --path "<target path>"
```

On failure, say that this is not inside herdr, or what `runs.py` reports (not a git repository, or a repository with no main checkout, such as a bare one), and stop. Check the config with `config.py show --root "$CHECKOUT"` once `CHECKOUT` is known (below; Configuration above: exit 1 means stop).

**Decide the target repository (`ROOT`) and the source checkout (`CHECKOUT`) once, here.** Unless the user names a repository, `<target path>` is this session's working directory. The output gives both:

- `ROOT` is its `root`: the repository's main checkout, also when this session works in a linked worktree of it. It names the repository: every `runs.py --root`, the cleanup list's current repository, and a relative worktree convention, which resolves against it.
- `CHECKOUT` is its `checkout`: the checkout `<target path>` is in (`git rev-parse --show-toplevel`), the main checkout itself or the linked worktree this session works in. A new worker starts from it (`start.py --root "$CHECKOUT"`): its `HEAD`, its branch (where the work merges back) and its uncommitted changes.

From then on, run every git command as `git -C "$ROOT"` or, for `HEAD`, the branch and uncommitted changes, `git -C "$CHECKOUT"`, instead of relying on the current directory: a `cd` or a cwd reset in between could otherwise create worktrees from the wrong repository. Shell variables do not survive between Bash calls, so remember `ROOT`, `CHECKOUT` and each worker's brief path, and put the values directly into later commands.

**Check for uncommitted changes.** Worktrees are created from the base commit, so uncommitted files do not exist in a worker's worktree. If a task targets such a file, the worker cannot find its work or works from the wrong baseline.

```bash
git -C "$CHECKOUT" status --porcelain --untracked-files=all
git -C "$CHECKOUT" cat-file -e "HEAD:<path the task touches>" 2>/dev/null || echo "not in HEAD"
```

If a path the task touches is missing from HEAD or modified (` M`, `??`), start from `HEAD` anyway. Say in the brief that this path has changes in the source checkout the worker cannot see, so the worker asks under `## Question` if it needs them, and put it in the report (step 4): to include them, the user commits and you deliver a follow-up (`references/deliver.md`). The orchestrator never commits or stashes on the user's behalf. Changes unrelated to the tasks need no mention.

**Cleanup waits for the report.** Nothing here decides which existing workers may go: the ones that can be cleaned up are listed at the end of the report after the new workers start (step 4), and the user picks.

**Receiving a handoff.** A subagent stopped by a hook ends its reply with a block like this, and a worker puts one in its `## Result`:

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

- **`owner: <worker name>`** — the work belongs in that worker's worktree. Do not start a new worker for it. Follow `references/deliver.md`: it hands the block to that worker, waiting if it is busy and reopening it first if it was cleaned up or its session ended.
- **`owner: main-checkout`** — something changed (or was about to change) in the user's own checkout. Tell the user plainly what and where (`done:` and `steps:`) in the report, after any workers of this run have started, and ask what they want. Do not apply, revert, commit or move it yourself, and do not start a worker for it on your own: the user's checkout is theirs to decide about. Continuing the work in a worker is a fine choice to offer, as long as the user picks it; it needs the change committed first, because a worker starts from `HEAD` and would not see an uncommitted change.
- **`owner: none`** (or no `owner:` line) — a new task for this run: `repo` is its `<target path>` for `ROOT`, `name` and `branch` are suggestions that the repository's conventions (below) override, and `goal` and `steps` go into the brief.

If `done:` lists changes already made somewhere, they are uncommitted changes there: in the source checkout, handle them with the uncommitted-changes check above; in a worker's worktree, mention them when you deliver.

**Do not ask before starting**, except as Deciding and stopping says: decide every task yourself (step 1), start the workers, and put whatever the user should know or decide into the report after they start (step 4).

**The repository's conventions come first; herdr only builds what they describe.** Where worktrees live, how branches are named and what they are based on belong to the repository, not to the development tool. Look for the repository's own answer before falling back to any default:

- Where worktrees go: a location stated in the repository's docs (`CLAUDE.md`, `AGENTS.md`, `CONTRIBUTING.md`, README), a worktree directory already listed in `.gitignore` (e.g. `.worktrees/`), or where existing worktrees already live (`git -C "$ROOT" worktree list`).
- How branches are named: the same docs, and the pattern of existing branches (`git -C "$ROOT" branch -a`).

If the user named a path, use it. If the repository has a worktree convention, pass the resulting path to `start.py` with `--path` (step 3). Only when the repository shows no worktree convention at all, leave `--path` out: the worktree then goes to herdr's default path (`~/.herdr/worktrees/<repo>/<branch>`, a `/` in the branch as `-` for a tab placement). If the convention puts worktrees inside the repository but that directory is not in `.gitignore`, point it out in the report rather than editing `.gitignore` yourself.

More tasks means more concurrent agent sessions, which hit usage limits sooner. With five or more, say so in the report.

## 1. Decide each worker

- **Tasks per worker**: tasks that share files or state, or whose problems may share a cause, go to one worker, as one task or as a plan of dependent tasks; the plan is the user's document, this skill does not write it. A plan gets an owner of its own (one worktree, one branch, its tasks' commits stacking on it), so two plans never share a worker folder. Only tasks with none of these run as parallel workers: before the first `start.py`, say in one line why each is independent (no shared files or state, unrelated causes), as a statement, not a question.
- **Name**: `[a-z][a-z0-9_-]{0,31}`, short enough that `<name>-<suffix>` still fits when read-only workers join it, not one a running herdr agent has, in any repository (`start.py` refuses it, as it refuses with `--root` a name whose brief names a worktree that still exists). Used as the worker name and as the label of its workspace or tab in the sidebar (e.g. `proj-101`)
- **Branch**: follow the repository's branch convention (e.g. `feature/PROJ-101`)
- **Base**: defaults to `CHECKOUT`'s current `HEAD` (`--base HEAD`); the user may name another commit
- **Worktree path**: follow the repository's convention (step 0); relative conventions resolve against ROOT
- **Agent, model, effort**, for each worker: from the user's request or standing instructions first, then what a dispatching skill names for its dispatch (`references/dispatch.md`); otherwise leave them out and the config's defaults apply (`defaultAgent`, and each agent's `model` and `effort`). Do not pick a model yourself. When you pass `--model`, pass `--agent` too: without it, the config's `defaultAgent` would start on that model. A codex or agy worker gets the worktree and write guards only once its hooks are registered (`references/hooks.md`); until then its brief must say where it may write. A codex worker gets its worker role from its hook too, an agy worker always from its brief. A value you pass replaces the default for that worker only, and `--arg=VALUE` (repeatable) replaces that agent's configured arguments for that worker

The worker lands under its repository's space, by one rule (`scripts/place.py`, which `start.py` runs, and `scripts/hooks/spaces.py`):

- **Under this session's space**, when that space is bound to `ROOT`'s main checkout (a space bound to a linked worktree never counts), or is bound to nothing and is the space herdr already knows for the repository: a workspace named after the worker (`placement: workspace`).
- **Under the space herdr already shows for the repository** otherwise, unless that space is bound to another repository: the same, under that space.
- **As a tab in this session's space** otherwise (`placement: tab`): the worktree is made with git, at the convention's path or herdr's default path, and herdr's sidebar does not list it as a workspace. Do not open it from herdr's worktree view while the worker runs there, or herdr makes a workspace for the same checkout.

## 2. Write the brief

```bash
BRIEFS="${HERDR_SKILLS_DATA_HOME:-$HOME/.local/share/herdr-skills}/herdr-parallel-worktree/briefs"
mkdir -p "$BRIEFS" && echo "$BRIEFS/<name>-$(date +%Y%m%d-%H%M%S).md"
```

For a new owner or worker without a worktree (not a read-only worker, which uses its owner's), that path without `.md` is its **worker folder** (Workers, above): create it with `mkdir -p`. Every later brief of that worker names it (`--outside`, step 3), so after a replace, a reopen or a lost context, read it from the brief `runs.py show --root "$ROOT" --name <name>` gives.

Read `references/brief-filling.md` and `assets/brief-template.md`, and write the brief at that path with the Write tool, following the template's guidance comments and the filling rules. The Write tool bypasses the shell, so backticks, `$` and code blocks in markdown arrive intact. Save pasted text to a separate `-ref.md` file and put only its path in the brief. The worker must be able to finish from the brief alone. Keep briefs outside the worktree, or the worker may commit them. `finalize-brief.py` ends every brief, a read-only worker's or a dispatch's too, with a line telling the worker to start no subagent to review, verify or evaluate its work unless a step of the brief asks for that review.

The skill does not prescribe tools or procedures. If the user says to read an issue tracker, that becomes a step; if they say to run a particular review before committing, that becomes a step too, followed as they asked even if it starts subagents, and no read-only worker runs that review.

## 3. Start the worker

```bash
python3 "<skill directory>/scripts/start.py" --name <name> --summary '<one-line task summary>' --brief "<brief path>" --root "$CHECKOUT" --branch <branch> --base HEAD --path "<path from the convention>" --outside "<worker folder>" "worker folder" --agent <agent> --model <model> --effort <effort>
```

Leave out `--path`, `--agent`, `--model` and `--effort` when step 1 left them to the defaults. The `--outside` line for the worker folder (step 2) lets the worker write there and names the folder in its brief. Quote the summary with single quotes, so backticks and `$` in it stay text. When the task writes in another repository, add `--outside <absolute path> "<why>"` for each such path (`references/brief-filling.md` section 3), so the brief tells the worker where it may write. Add `--trust-repository` only when herdr asks for Git trust and the user has checked the repository; never as a retry to get past a failure.

`start.py` does the whole start in one call: it checks the config, the name (its pattern, and that no herdr agent has it) and the brief before anything is made, places the worktree, finalizes the brief (its closing paragraph, catching leftover placeholders and empty sections), gives the worker a tab of its own with `HERDR_PW_WORKER=<name>` (which the hooks use to tell a worker from the orchestrator) after herdr's plugins have laid out the workspace, prints the brief there so the user sees the task, starts the agent with a one-line instruction pointing to the brief, names it, and records it in `agents.json` (the report hooks). A worker in a new worktree also gets `HERDR_PW_HOME=<worktree>` on its tab: the worktree the hooks let it write in. With `pre-start` steps (Configuration), they run in the new worktree (or `--dir`) before the agent starts; with `post-start` steps, the agent starts on the first prompt step (or a line telling it to wait for its task), the steps run, and only then is the brief's line sent. Without steps, workers start working at once, so starting them one by one still runs them concurrently. With steps, `start.py` lasts as long as they do (a command such as `npm ci`, and each prompt's turn): give the Bash call a timeout that covers them, up to its maximum, or run it in the background and read its output when it ends.

- **Exit 0**: started. The JSON output has what the report needs: `placement`, `space`, `why`, `tab`, `branch`, `base`, `home` (the worktree), `brief`, `agent`, `model`, `effort` and `status`. `idle` or `done` means the first turn already finished; check it in step 4. `reused_root_tab: true` means the worker took over the workspace's first tab, which no plugin used; otherwise `reuse_skipped` says why not. `settled: false` means a plugin was still running (`still_running`) or the plugin log could not be read: mention it in the report. `handlers` lists the plugins that laid out the workspace. `hooks_live: false` means the worker's turn-end reports (and, for codex and agy, its guards) are not live: it writes its `## Result` or `## Question` to `result_path` instead. `result_line_sent: false` means even the line asking for that file could not be delivered: send it with `send.py --text` once the worker can take it. Say so in the report, with how to fix it: for codex or agy, `python3 "<skill directory>/scripts/hooks/manage.py" agent-hooks on --agent <agent> --skill-dir "<skill directory>"` (`references/hooks.md`), and for codex trusting the entries once in `/hooks`. `steps` lists each `pre-start` and `post-start` step's `result`. `notice_config` is there when this is the first worker in that repository: the one-time notice of step 4.
- **Exit 2**: a dialog is open on the worker's screen (`dialog` holds it; herdr may report it as `idle`, so `start.py` reads the screen), and **nothing was answered.** Never answer it with your own choice. Tell the user what the screen shows and let them handle it in the worker's tab; an answer the user gives you may be relayed exactly with `herdr pane send-keys`. The worker is started: do not run `start.py` again for it. Once the dialog closes, it carries on with its first instruction, and step 4's wait covers it. With `post-start` steps, `task_sent` is `false`: none of them ran but a first prompt step, which went out with the agent's start (`steps`), and the others are not run later. Say so; once the dialog is closed, the answer to the agent's first line comes to step 4's wait as `stopped` (expected, not a problem), then send `task_line` with `send.py --text`. Common dialogs: a folder trust question (claude: "Is this a project you trust?", for a repository Claude Code does not trust yet; codex: once per repository; agy: for every new path, which `start.py` avoids by trusting the worktree it just made), and the warning shown once to users running `--dangerously-skip-permissions` for the first time.
- **Exit 4**: started and recorded, but the worker has not got its task (`failed_step`): a `post-start` step failed, the task line was refused, or `start.py` was stopped while the steps ran. Tell the user the step and its error; once it is fixed, or if the user says to go on, send `task_line` with `send.py --text`.
- **Exit 1**: the agent did not start (a failing `pre-start` step stops here too, naming the step); report the reason it printed and stop. When it says what was left in place (the worktree and its new branch, the workspace herdr made, a tab), tell the user that these stay until they remove them, and that a start under the same name and branch fails until then; the cleanup list shows the worktree. Do not clean it up on your own. If the name is taken (a herdr agent has it, or a worker whose worktree still exists), pick another name: cleaning up the worker that holds it is the user's pick (`references/cleanup.md`). For `--replace`, it also says whether the old tab was already closed (its session then no longer runs) or not: tell the user which.

## 4. Wait and watch

Once all workers are started, report in one message, then wait for their reports. The report is where the user checks your decisions while the workers already run, so it must stand on its own:

- The target repository (`ROOT`, and `CHECKOUT` when the workers start from a linked worktree of it) and, per task: where it landed in the sidebar (the `<name>` workspace and which space it is under, or a tab in this session's space because herdr shows no space for that repository, or only one bound to another repository: step 1's `why`; a worker without a worktree is always a tab), the `<name>` tab the worker runs in (name the plugins that laid out the workspace, if any, and one still running), branch, base, worktree path (with the convention it came from, or "herdr default"), agent, model and effort, the brief's path and its steps section, so the user can see that every step they asked for made it in. Name the read-only workers each task will get and what asks for them (step 6), and, for tasks started in parallel, why each is independent (step 1).
- What evidence or defaults settled in place of a question, and any task held for a question until the user answers (Deciding and stopping): assumptions written into a brief, uncommitted changes a worker cannot see, a worktree directory missing from `.gitignore`, five or more workers, a `main-checkout` handoff.
- When a start's output has `notice_config`, one line in the user's language, never a question: "Tip: this repository can run steps when a worker starts and before it is cleaned up (for example `npm ci`, `docker compose down`, or a skill). Add them under `events` in `<notice_config>`. This is shown once for this repository." `start.py` has already marked the repository, so it does not come again.
- How to change course: tell you, and you send it to the running worker (Sending work, below); or step into its tab directly.
- Last, **Cleanable workers** (the heading in the user's language): scan right before the report and show the workers of the current repository (the repository this session works in, by its main checkout, also from a linked worktree of it; every repository's when it is in none) that can be cleaned up now, the ones left out with their reasons, and how many are open in other repositories, leaving out every worker this run started, then let the user pick (`references/cleanup.md` sections 1 and 2). Clean up only what they pick (its sections 3 and 4) before waiting on the new workers. This and a user's request are the only times cleanup comes up.

```bash
python3 "<skill directory>/scripts/wait.py" --name <name> --name <other name> --timeout-ms 1800000
```

Run it with the Bash tool's `run_in_background`, one wait for all of the run's workers: you are notified when it ends and stay free for the user meanwhile. Workers report the end of every turn by hook (`references/hooks.md`, "Turn-end reports"); `wait.py` prints the next report as one JSON object, and each report is returned once. Act on its `kind`, then start the next wait:

- `done`: the worker ended its turn with a line that reads exactly `## Result` → step 5.
- `question`: it ended with a line that reads exactly `## Question`; it needs a decision (`excerpt` has the question, `result` the whole reply). Answer it yourself when the answer is already settled (by the user, the brief or the repository); otherwise ask the user. Then send the answer with `send.py` (Sending work, below).
- `approval`: herdr shows it waiting for an approval or a dialog (`screen`). **Never approve on its behalf with your own choice.** Tell the user "`<name>` is waiting for approval of …" in its tab and let them answer; an answer the user gives you may be relayed exactly with `herdr pane send-keys`.
- `stopped`: the turn ended without a `## Result` or `## Question` line (a heading such as `## Result:` or `### Result` does not count). `reason`: an API error, a usage limit, `no report` when the worker went quiet without one, agy's termination reason, or `null` when the turn simply ended without either. Tell the user in one line what stopped it and keep waiting. Send `--event resume` only when the user says so or it is already settled.
- `gone`: its agent exited; tell the user. `references/reopen.md` brings back a worker that has its own worktree; a gone read-only worker gets a fresh session with `start.py --replace` (or `--tab-of` again), and a worker without a worktree cannot come back.
- `timeout`: report progress and ask the user whether to keep waiting.

## 5. Collect results

```bash
git -C "<home>" log --oneline "<base>"..HEAD
git -C "<home>" diff --stat "<base>"
```

Read the report's `result` file: the worker's final reply, with its `## Result`. `<home>` and `<base>` are the worktree and base commit from step 3's output.

When a task finishes, report it in a table row: `name | branch | commits | change summary | tests | open issues`. A plan's next task then starts in a fresh owner session (`references/deliver.md`, "Same session or a fresh one").

**Parallel branches.** Before reporting branches that ran in parallel as ready, check them for conflicts without a checkout, in the order they would be merged (the order the tasks were given, unless the user names another), each against the result of the ones before it (git 2.38 or later; with an older git, report that the check could not run). `<target branch>` is the branch the workers started from, unless the user names another:

```bash
git -C "$ROOT" merge-tree --write-tree <target branch> <first branch>    # prints the merged tree; exit 1: a conflict
git -C "$ROOT" commit-tree <that tree> -p <target branch> -p <first branch> -m check    # the result so far
git -C "$ROOT" merge-tree --write-tree <that commit> <next branch>
```

Neither command moves a branch or touches a checkout. Report a conflict to the user with the branches and files involved; a fix they ask for goes to the worker whose branch comes later in the merge order, which brings its branch up to date with the earlier one as the repository's conventions say (merge or rebase), asking when they say neither. When the user asks you to merge them, merge in that order into `<target branch>` in `CHECKOUT` (ask first when it has uncommitted changes or is not on that branch) and run the repository's checks on the result, before any push; report a failing check with the branches involved and push nothing. You do this yourself: no worker is started to integrate them.

**End of a task or plan.** List every line of its decision file, each ruling with its evidence and what it costs if wrong, as they stand: no summary in their place.

If a `## Result` contains `HERDR-HANDOFF` blocks, route them exactly as in step 0, "Receiving a handoff": by `owner:`. Only `owner: main-checkout` goes to the user, in this report.

## 6. Read-only workers

Start a read-only worker only when the user's request or standing instructions ask for one, or another skill's dispatch does (`references/dispatch.md`). They say what it does (a review, a final review, tests, anything else), when it starts, how often, and with which agent, model and effort (step 1); when they do not say when, start it after the owner's `## Result` (a `## Question` is answered first). Review steps, round limits and verdict formats are theirs too: follow them as given and add none. A worker without a worktree gets none.

```bash
python3 "<skill directory>/scripts/start.py" --tab-of <name> --name <name>-<suffix> --summary '<what it does>' --brief "<brief>" --role "read-only worker beside <name>" --outside "<worker folder>" "worker folder" --agent <agent> --model <model> --effort <effort>
```

`--tab-of` opens it in `<name>`'s workspace and worktree with an empty `HERDR_PW_HOME`, so the hooks stop its file edits there (a codex or agy worker's only once its hooks are registered, `references/hooks.md`). Its brief (step 2) says what to look at (the commit range, from step 3's `base` or the `HEAD` noted before a replace, and the owner's brief as the goal), which checks to run, and the file to write in the worker folder; `start.py` ends it with a read-only closing paragraph (no commit, write only in the owner's folder) in place of the commit one. Handle its exit codes as step 3 says, and add it to the wait (step 4).

What it reports goes to the owner, and its next look or job to itself, by the session rule (Workers) through `references/deliver.md`. Never fix what it reports yourself or hand it to another worker; a finding you judge wrong or leave unfixed is a ruling (Deciding and stopping).

## Sending work to a running worker

```bash
python3 "<skill directory>/scripts/send.py" --name <name> --text '<instructions>'
python3 "<skill directory>/scripts/send.py" --name <name> --file "<path>"
python3 "<skill directory>/scripts/send.py" --name <name> --event pause --param reason='<why>'
```

`send.py` waits while the worker is `working` (a line sent to a working worker joins its running turn), refuses while it is `blocked` or a dialog shows on its screen (exit 3, `reason`; handle the dialog as in step 3), exits 1 with nothing on stdout when it cannot send (herdr does not know the worker, a missing `--file`: report what stderr says), and reports what it sent: `bytes`, `arrives_as` (`plain`, or `pasted` for text with a newline or over 800 characters) and the receiver's last known context size. A handoff for a worker, or more work the user gives it, goes through `references/deliver.md`: more of its task into the same session, a separate task into a fresh one (`start.py --replace`).

Inline or a file is decided by cost, and what drives the cost is the receiver's context at that moment, not the text's size. The content enters the worker's context either way; a pointer to a file adds a turn that re-reads the whole context. For a worker mid-task (median context about 280k tokens) that turn costs about 28k input-token equivalents, 20 to 30 times a median follow-up (about 2.7 KB). So:

- Instructions a working worker must act on now go inline (`--text`). Several lines or more than about 800 characters arrive as pasted content, which the agents follow like a typed message.
- A file (`--file`) fits when the receiver's context is still small (the first brief, which is also kept on record), when it may need only part of the material (references), or when the text must survive for later (reopening, audit).
- `--event <event>` runs that event's steps for the worker (Configuration), from the config of its repository: `pause` (the built-in `wrap-up`; `--param reason=…`) to have it stop at a clean point, `resume` (the built-in `check-progress`) to have it carry on. It prints each step's `result` (`ok`, `skipped`, `failed` with its `error`) and `failed`; exit 1 means a step failed and the later ones did not run: tell the user which and why. Exit 1 with nothing on stdout means it ran no step (a leftover `{{key}}`, an invalid config, a worker herdr does not know): report what stderr says. Exit 3 means a prompt step was refused (`reason`, `dialog` on that step): handle it like a refused `--text`.

## 7. Clean up and reopen

The default is to **leave everything in place**: the user decides on push, PR and merge after reviewing each worker's worktree.

- **Cleaning up** workers — listed at the end of the report after new workers start (step 4), or when the user asks: follow `references/cleanup.md`. Nothing marks a worker as finished, so the skill never decides which may go: it lists the current repository's workers that can be cleaned up now (every repository's when there is no current one or the user asks), with what each is for and where its work stands, names the ones left out (working, blocked, being viewed, uncommitted changes, another agent working in its worktree) with their reasons, says which ignored files would go with each, and removes only the ones the user picks. Before each worktree goes, the `pre-cleanup` steps run; a failing one keeps that worktree. It keeps their branches and reports how to reopen each one.
- **Reopening** a worker by name ("reopen proj-101", "bring back proj-101"): follow `references/reopen.md`.
- **What a worker cost**, only when the user asks: `python3 "<skill directory>/scripts/cost.py" --name <name>` (or `--dir <directory>`) prints every agent session that ran in its directory, a cleaned worker's too while the agents keep its logs, with tokens and USD per session and model, as ccusage prices them (`cost.py --help`). Workers that share a directory (an owner and its read-only workers) share the totals: add up the sessions by `name` for one of them. It prices from ccusage's built-in table and takes missing model prices from the online one (`pricing`). Name the `unpriced` models beside any total: their breakdowns with missing prices count what ccusage reports, usually 0. Each run uses the newest ccusage published at least 7 days before the run, resolved through `npx --before`, for both pricing calls; name that version (`ccusage`) with the totals. It needs Node, and `npx` downloads ccusage as needed. A changed listing shape fails with an error.

Cleanup keeps branches. Delete a branch only when the user asks, after merging.

## A worker without a worktree

Coding work in a repository always gets a worktree (steps 1–3). Some work still has to be visible in the sidebar but must not, or need not, have a worktree: the user or the repository's rules forbid a worktree or branch for it, or it changes no repository at all (an evaluation, or a research or review session that writes its findings to a work folder). Start it as a worker without a worktree, working in a directory `DIR` that is outside git or ignored by it. It changes no file git tracks and never commits.

```bash
python3 "<skill directory>/scripts/start.py" --name <name> --summary '<one-line task summary>' --brief "<brief path>" --dir "<DIR>"
```

- It opens as a tab in the space step 1's rule gives the repository `DIR` is in (this session's space when `DIR` is outside git), even when that rule says `placement: workspace`: no workspace is made for it. It gets `HERDR_PW_WORKER=<name>`, so the hooks treat it as a worker. Never start such a session with a bare `herdr tab create`: without that variable it is taken for an orchestrator.
- The brief: step 2 without the template's commit or branch steps. `runs.py` does not list it, so find its worker folder again as the newest `$BRIEFS/<name>-<stamp>/` folder. `start.py` finalizes it for a working directory, so its closing paragraph says not to commit.
- The hooks check a worker's writes against its home, the checkout its directory is in. When `DIR` is outside git there is no home to compare with, so nothing stops its writes anywhere: its brief must say where it writes. When `DIR` is a git-ignored folder in a checkout, the hooks treat that checkout as its home.
- Its name must differ from every running worker's (`start.py` refuses a name a herdr agent has): `send.py`, `wait.py` and the report hooks find a worker by name.
- Its brief names no worktree, so cleanup never lists it and this skill cannot reopen it once its tab is gone. Follow it by name (steps 4 and 5) and give it more work with `send.py` (`references/deliver.md`, finalizing a follow-up file with `--workdir`). When the user asks to clean it up, close its tab: `herdr tab close "$(herdr agent get <name> | jq -r .result.agent.tab_id)"`.

## Never

- Close panes, tabs or workspaces this skill did not create, except a fresh worktree workspace's idle root pane, which `start.py` may take over
- `herdr workspace close --group`: it also closes the source workspace
- Close the space a tab worker runs in
- Let herdr make a new top-level space for a worker with `--cwd`; `place.py` places every worker
- `herdr server stop`, or killing herdr processes
- Answer a worker's dialog with your own choice; an answer the user gives may be relayed exactly with `herdr pane send-keys`
- Substitute an `Agent` subagent for a worker
- Type into a pane this skill did not create, the workspace's root pane included
- Send the first instructions any way but the brief `start.py` points to (step 3)
- Have workers push or open pull requests
- Read a worker's screen for its result: the result file `wait.py` reports holds it
- Start workers or create worktrees from inside a worker (`HERDR_PW_WORKER` set)
- Ask the user anything before work starts but what Deciding and stopping sends to them; the rest goes in the report after the start (step 4)
- Fix what a read-only worker reports yourself, or hand it to anyone but the owner
- Start a writing agent with `--tab-of`, or a read-only worker that neither the user's request or instructions nor a dispatching skill asked for
- Suggest `!` or turning the hooks off to get around them, or ask whether to
- Start a new worker for work whose handoff names an existing worker as `owner:`; deliver it to that worker
- Clean up a worker the user did not pick, suggest which to pick, or bring cleanup up anywhere but the end of the report after workers start (step 4) and the user's own request
