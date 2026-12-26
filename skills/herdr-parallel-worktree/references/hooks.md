# Hooks

Read this when the user asks about the hooks or to turn them on, off or remove them, when a hook's answer is unclear, or for a codex or agy worker's hooks. What the orchestrator does when a hook sends it somewhere is in SKILL.md ("Hooks").

The hooks act only inside herdr (`HERDR_ENV=1`). Every entry runs one script, `scripts/hooks/entry.py`, with its agent and event; it decides by agent and by who is calling (below). Each registration place has one entry per event, an entry being one matcher group with one command:

- claude's user settings (`~/.claude/settings.json`, registered by `scripts/hooks/manage.py`): `PreToolUse` (rules A and B) and `UserPromptSubmit` (the orchestrator's note).
- each claude worker's own settings, attached by `start.py`: `SessionStart` (the start marker), `Stop` and `StopFailure` (turn-end facts), and `PreToolUse` on Claude Code's question tool (Turn-end facts).
- codex's and agy's hook files (registered by `manage.py`): `SessionStart` (the start marker), `Stop` (turn-end facts) and `PreToolUse` (rule B). These files apply to every session of that agent; the entries act in workers only (codex and agy workers).

## Who is calling

The caller decides the answer. A subagent's tool calls carry an `agent_id`; a herdr worker started by this skill has `HERDR_PW_WORKER=<name>` in its environment (`start.py` puts it into the tab's environment). Everything else is the main session.

## What each hook does

- **Rule A: the main session hands task work to a worker** (PreToolUse). Its first task dispatch from a main checkout (`Agent`/`Task`), a `git worktree add` that checks out or creates a branch, and an `Agent`/`Task` with worktree isolation are denied with one short message: start the work as a worker with this skill; it is the user's choice, so do not ask to bypass it. The dispatch stop also saves the dispatch (description, model and prompt) to `$BRIEFS/dispatch-<session prefix>-<time>.md` (the first 8 characters of the session id), names that path and the dispatch guide, and says to carry on. It happens once per session: searches and questions pass, a dispatch whose draft cannot be saved passes (the session stays unmarked, so the stop moves to the next dispatch), and once a draft is saved every later dispatch passes: routing those is the session's own job. `EnterWorktree` passes: it is for when the user asks for this session itself to move into a worktree, and Claude Code makes it the way it always does (`.claude/worktrees/<name>` on branch `worktree-<name>`, a `/` in the name becoming `+`, with `.worktreeinclude` and its own cleanup). A detached `git worktree add` (`--detach`, or a commit that is not a branch) is a checkout for reading and passes too. The hooks judge tool calls and command text, not what the skill's own scripts run.
- **Rule B: a worker or subagent stays in its own worktree** (PreToolUse). Creating a worktree with a branch (a `git worktree add` that checks out or creates one, `EnterWorktree` without `path`, a worktree-isolated `Agent`/`Task`) and writing (`Write`/`Edit`/`MultiEdit`/`NotebookEdit`) where the owner is not itself are denied with one short message: what was stopped, its **owner** (the worker whose brief names that worktree: the one on its current branch, else, when those give no name (another branch, a detached `HEAD`), the newest name among the briefs naming it, which the deny and the block's `owner:` line give; the main checkout; or `none` for a new worktree or a linked worktree whose briefs, if any, give no worker name), "do not retry another way", then a `HERDR-HANDOFF` block to fill in. A worker finishes its own part and puts the block in the reply of its `result` declaration (for a worktree it wanted to create: it works in its own instead, and hands back only work that needs a separate worker); a subagent stops and ends its reply with it. A worker's own worktree is `HERDR_PW_HOME`, which `start.py` sets on the worker's tab; a worker without it (a worker without a worktree, or a tab that does not have it) has at most its session's checkout. Not its own: another worker's worktree, including the one it works in as a tab beside that worker, whose `HERDR_PW_HOME` is empty (so a read-only worker cannot edit files in its owner's worktree); a linked worktree no brief names (a worktree nested inside a main checkout, `.worktrees/<name>`, counts as one) and the main checkout, both of which a subagent of the main session may still write. A subagent of the main session has no `HERDR_PW_HOME` and owns no worktree a brief names: its file edits there are denied even when its working directory is inside that worktree. A worktree any brief names stays protected from it on any branch, a detached `HEAD` (mid-rebase) included. Only file edits are checked (claude `Write`/`Edit`/`MultiEdit`/`NotebookEdit`, codex `apply_patch`, agy `write_file` and `edit_file`), not shell writes. A detached checkout for reading passes, and `EnterWorktree` with `path` only enters an existing worktree and is allowed for everyone. Another repository and paths outside git are not checked: a worker's brief says where it may write. The main session itself is never blocked by this rule.
- **The orchestrator's note**: workers' reports not yet returned, at the user's next prompt (`UserPromptSubmit` for claude).

No hook reads a subagent's reply: a `HERDR-HANDOFF` block's own first line tells the main session to load this skill and route it. The hooks decide from tool calls and their effects, never from prompt wording. Any unexpected error results in no output, so a broken hook never blocks the user's work.

## Turn-end facts

The hooks write to the worker's own herdr pane, never to a file another session reads: `SessionStart` puts the start marker there, and `Stop` (and claude's `StopFailure`) the facts only a hook knows, a stop by an error or a usage limit with its reason and the agent's own background task still running. At each turn's end, the turn-end hook first delivers what the worker's shell could not send to herdr, deleting the queued copy once herdr accepted it, then writes its facts, and writes the turn mark last: the turn's declaration, if any, and where its reply sits in the agent's session record. When herdr cannot be reached, it queues its facts and mark too, and a later turn end delivers them in order before its own.

- **claude**: `start.py` passes `--settings DATA_DIR/settings/<name>.json` holding `SessionStart`, `Stop`, `StopFailure` and `PreToolUse` on Claude Code's question tool, which is denied: questions go to the orchestrator, not to a dialog in the worker's pane. These run beside the user's own hooks; `~/.claude/settings.json` is not touched.
- **codex** and **agy**: `SessionStart` and `Stop` entries registered once (below).
- **Only the worker's own agent reports.** A claude worker may run `codex exec` or `agy -p` inside it (plugins do), and those inherit `HERDR_PW_WORKER`; the entry acts only when its `--agent` is the worker's recorded agent and, once the start marker is on the worker's herdr pane, the input's session is the one the marker names.
- **Registered is not live.** Registered: for codex and agy, both the `SessionStart` and `Stop` entries are in that agent's hook file, each naming `entry.py` by an absolute path (a symlink to the same file counts). Live: the worker's start marker is on its herdr pane, whenever it comes; after a launch without a dialog, `start.py` waits 20 seconds for it and prints whether it came (`hooks_live`). codex skips an entry it has not trusted, each entry on its own, and any agent may skip one it cannot run; a worker without the marker whose turn ends unmarked and without a declaration gets report `stopped` (`report hooks are not live`) in place of `no report` (SKILL.md, "States").
- These hooks do not follow the `hooks` switch: `wait.py` needs them.

## codex and agy workers

A codex or agy worker is held to the same worker rules as a claude worker: it creates no worktree and starts no worker, and writes nowhere another session works. `entry.py --agent codex|agy` reads that agent's hook input (codex `Bash` and `apply_patch`, whose `*** Add File:`, `*** Update File:`, `*** Delete File:` and `*** Move to:` lines name the paths; agy `run_command`, `write_file` and `edit_file`), judges it with the same rules, and answers in that agent's format. Only the worker rules apply: the orchestrator is a claude session. agy's hook `cwd` is the first workspace it was given, so an agy worker's home is its `HERDR_PW_HOME`, else its `agents.json` entry's `home`, never `cwd`; the prompt text in its hook input is never read. No hook tells a worker its role: every worker's brief ends with the worker rules, whatever its agent. These hooks are a guardrail, not a sandbox.

A codex owner's brief also tells it, in a linked worktree, to request escalated permission for `git add` or `git commit` when the sandbox blocks access to `.git`.

Their entries live in each agent's user-level file, and `manage.py on` registers them for codex and agy where they are installed (Managing the hooks). Register them when that agent is first used as a worker or `start.py` refuses one without them: tell the user, and run `on` once they agree.

- codex: `~/.codex/hooks.json` (created when missing): `SessionStart` (the start marker), `Stop` (turn-end facts), `PreToolUse` on `Bash|apply_patch` (the guards). codex runs them only once trusted: open `/hooks` in a codex session once and trust them. Trust follows each entry's hash, so the commands name the installed skill directory with fixed arguments and stay the same across skill updates; a session already running does not pick up trust given later.
- agy: the group `herdr-parallel-worktree` in `~/.gemini/config/hooks.json`: `SessionStart` (the start marker), `Stop` (turn-end facts), `PreToolUse` on every tool (the guards).
- agy's folder trust is separate: agy asks "Do you trust the contents of this project?" for every new path. `start.py` adds a worktree it has just made for an agy worker to `trustedWorkspaces` in `~/.gemini/antigravity-cli/settings.json`, and cleanup takes the worktree's path out again.

These entries act in workers only (`HERDR_PW_WORKER` set), so they do nothing outside a worker. Each change keeps every entry the skill does not own and backs the file up first.

## Managing the hooks

The hooks stay unregistered until the user asks for them. When the user asks to turn the hooks on or off, remove them, or check them ("turn off the herdr hooks", or the same in the user's language), run (result and errors: `manage.py`, SKILL.md, "Commands"):

```bash
python3 "<skill directory>/scripts/hooks/manage.py" <on|off|remove|status> --skill-dir "<skill directory>"
```

- Before `on` or `remove`, tell the user it edits `~/.claude/settings.json` and the hook files of codex and agy (for `on`, of those installed); a backup is written first.
- `on` and `off`: the `manage.py` row (SKILL.md, "Commands"). The registered entries are a copy: after updating the skill, run `on` again to pick up changed hook events.
