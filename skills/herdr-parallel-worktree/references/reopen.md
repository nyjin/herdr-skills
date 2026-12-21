# Reopening a worker

Use when the user asks to bring back a worker — "reopen proj-101", "bring back proj-101", "continue the payments worker" (in any language). The `resume` event (`send.py --event resume`) is something else: it tells a running worker to carry on. It works for workers that were cleaned up (`references/cleanup.md`) and for open workers whose agent has exited.

This document gives clues and a way of working, not a per-agent recipe. `sessions.py` names the session and the agent's own resume command for claude, codex and agy; confirm the command on the installed version, and check that it actually worked.

## 1. Gather the clues

```bash
python3 "<skill directory>/scripts/runs.py" show --root "$ROOT" --name <name>
```

`runs.py show`: lists the workers of `ROOT`'s repository that a brief gives that name (without `--name`, all of them), open ones first, the newest first; it records nothing (`runs.py --help`).
- When: here, to find the worker to reopen; `references/deliver.md` step 1, to find the worker to deliver to.
- Result: one entry per worktree a brief of that name named: `name`, `names`, `state` (`open` or `cleaned`), `pane`, `placement`, `worktree`, `branch`, `created_at`, `agent`, `model` and `effort`. With several, when it is not clear which one the user means, show them with their `branch`, `worktree` and `created_at` and ask. Act on the entry as below.
- Errors:
  - 1, herdr could not be asked where an open worker is: report what stderr says and stop.

When `<name>` is in an entry's `names` but is not its `name`, it is a tab started beside that worker (`start.py --tab-of`, such as its read-only worker `<that name>-rev`): do not reopen it with this procedure, which would give it the worker's place and its worktree to write in. While the worker runs, bring the tab back with `start.py --replace --name <name> --summary '<its summary>' --brief "<a new brief>"` (`references/deliver.md`, "Same session or a fresh one") if its `agents.json` entry is there, else the same with `--tab-of <that name>` in place of `--replace`.

- `[]`: no worktree of that name is open, and none was cleaned with its branch kept in this repository. List the workers (`show` without `--name`) and ask which one. A worker without a worktree (`start.py --dir`), and a tab beside one, have none.
- `state: open`, `pane` set: its tab is still there (in its workspace for `placement: workspace`, or a tab for `placement: tab`). Tell the user where it is in the sidebar; if the agent exited there, go to step 3 with that `pane`.
- `state: open`, `pane: null`: its tab was closed and the worktree kept. Do not recreate anything. Give it a place again by SKILL.md step 1's rule and go to step 3:

  ```bash
  python3 "<skill directory>/scripts/place.py" reopen --root "$ROOT" --name <name> --worktree <worktree>
  ```

  `place.py reopen`: gives the existing worktree its place again by SKILL.md step 1's rule (`place.py --help`).
  - When: an open worker whose tab was closed (here, and `references/deliver.md` step 3), or a recreated worktree whose reopen stopped at `pre-start` (step 2).
  - Result: `workspace`, `since`, `root_tab` and `root_pane` for step 3 (`root_tab` and `root_pane` are `null` unless herdr just made the workspace). Shell variables do not survive between Bash calls, so remember these values and put them directly into later commands.
  - Errors:
    - 1: report the reason on stderr and stop.

- `state: cleaned`: the worktree directory is gone and the branch is still in `ROOT`. Step 2 recreates it.

If an entry's `worktree` lies inside another repository (a checkout of a repository other than `ROOT`, or herdr's worktree folder for one), stop and ask the user: recreating it there would put `ROOT`'s branch in that repository's place and resume another repository's conversation.

The entry holds facts, not instructions:

| Field | What it tells you |
|---|---|
| `agent` | the agent herdr reports running there, else the one whose session store has a session for the worktree (`claude`, `codex`, `agy`) — also the `--kind` for `herdr agent start`; `null` when none has: the `sessions.py` entry's `agent` |
| `model`, `effort` | what its last session ran with, from claude's and codex's stores; `null` for agy and when the store does not say: `agents.py argv` then uses the config's |
| `worktree` | the exact path the agent ran in. The agents store their sessions per working directory, so recreate this path exactly |
| `branch` | what to check out there |

The skill records no session. Find it with:

```bash
python3 "<skill directory>/scripts/sessions.py" --name <name>
```

`sessions.py`: finds a worker's state and newest session, from herdr and the agents' own session stores; it writes nothing (`sessions.py --help`).
- When: here, before reopening; `references/cleanup.md` section 3, before a worktree is removed.
- Result: an entry with `status` `working` or `blocked` is still running, so there is nothing to reopen. Otherwise the entry has `session` (`id`, `source`: `herdr` or `store`, `updated_at`) and `resume`, the agent's own command that resumes the session.
  - The store's newest session is someone else's when another session ran later in the same worktree (a tab sharing it, or one the user opened); say so if the user may have done that.
  - If the entry's `dir` is not the `show` entry's `worktree`, it is a worker of the same name elsewhere: run `sessions.py --dir <worktree>` instead.
  - Several entries (the agent is unknown and more than one store has a session for the worktree): take the one whose `agent` is the `show` entry's; when that is `null`, show them with their `updated_at` and ask the user.
  - `[]` or `session: null`: no session was found for the worktree; say the conversation cannot come back and ask whether to start a fresh session there instead.
- Errors:
  - 1, bad arguments: report what stderr says.

## 2. Recreate the worktree at the same path

Check first: the branch still exists (`git -C "$ROOT" rev-parse --verify --quiet <branch>`), and nothing occupies the path. If the branch is gone, the worktree cannot come back; report and stop. Never overwrite an occupied path. One exception: when an earlier reopen stopped at `pre-start` (below), the path holds this branch's worktree (`git -C <worktree> symbolic-ref --short HEAD` prints `<branch>`). Then `show` already lists it as `open`: give it its place with `place.py reopen` as in step 1, and go on to `pre-start` below.

```bash
python3 "<skill directory>/scripts/place.py" worktree --root "$ROOT" --name <name> --branch <branch> --existing --path <worktree>
```

`place.py worktree --existing`: recreates the worktree on the existing branch and gives it its place by SKILL.md step 1's rule, which may place it differently from before: under a space herdr now shows for the repository, or as a tab in this session's space when it shows none (`place.py --help`).
- When: a cleaned worker, once the checks above pass.
- Result: `placement`, and the values for step 3 as `place.py reopen` gives them (step 1).
- Errors:
  - 1 (an occupied path, a missing branch, a failed git or herdr call): nothing was overwritten; report the reason on stderr and stop.

The worktree is new again, so run the repository's `pre-start` steps in it (SKILL.md, Configuration), as a start does, before the agent comes back:

```bash
python3 "<skill directory>/scripts/send.py" --name <name> --event pre-start --dir <worktree> --agent <agent>
```

`send.py --event pre-start`: runs the repository's `pre-start` steps in the recreated worktree (`send.py --help`).
- When: only for a recreated worktree; a worker that was only closed (its worktree still there) does not run it, and a reopen never fires `post-start`: the session comes back with its context. A command such as `npm ci` may take minutes: give the Bash call a timeout that covers it.
- Result: every step ran: go on to step 3.
- Errors:
  - any non-zero: the reopen stops here. Report the failed step and its `error` (or, with no JSON on stdout, what stderr says, such as an invalid config), and that the recreated worktree and its place are left in place; asking to reopen again once it is fixed picks up from here.

## 3. Start the agent on its session

The resume arguments are `sessions.py`'s `resume` without the agent's name (`--resume <id>` for claude, `resume <id>` for codex, `--conversation <id>` for agy). Confirm the option exists on the installed version (`<agent> --help`, and subcommand help) before relying on it; if it does not, herdr's session-state documentation (https://herdr.dev/docs/session-state/, or `herdr --skill`) and the agent's own documentation say how this version resumes a session.

Then give it a tab of its own:

```bash
python3 "<skill directory>/scripts/worker-pane.py" --workspace <workspace> --worktree <worktree> --home <worktree> --name <name> --since <since> --root-tab <root_tab> --root-pane <root_pane>
```

`worker-pane.py`: once herdr's plugins have laid out the workspace, opens a shell for the worker in the worktree, marked as worker `<name>` (`worker-pane.py --help`).
- When: a worker whose tab is gone, with the values `place.py` printed; leave out `--root-tab` and `--root-pane` when it gave `null` for them. `--home <worktree>` is the worktree the hooks let it write in. When its tab still exists and only the agent exited, skip it and use its `pane` from step 1 as `<pane>`: it is the worker's own, and still carries `HERDR_PW_WORKER`. Start there only once its shell is at the prompt (`herdr pane process-info --pane <pane> | jq '.result.process_info | .foreground_process_group_id == .shell_pid'` prints `true`); otherwise report what `herdr pane read <pane> --source visible --lines 20` shows and stop.
- Result: `pane` is `<pane>` below; shell variables do not survive between Bash calls, so remember it and put it directly into later commands. `settled: false`: mention it as SKILL.md step 3 says. `shell_ready: false`: the shell did not reach its prompt; report what `herdr pane read <pane> --source visible --lines 20` shows and stop.
- Errors:
  - 1, the tab could not be created: report herdr's error from stderr and stop.

Then start the agent on its session:

```bash
JSON="$(python3 "<skill directory>/scripts/agents.py" argv --agent <agent> --model <model> --effort <effort> --root "$ROOT" --worker <name> --pane <pane>)" || { echo "agents.py argv failed"; exit 1; }
ARGV=(); while IFS= read -r a; do ARGV+=("$a"); done < <(printf '%s' "$JSON" | jq -r '.[]')
herdr agent start <name> --kind <agent> --pane <pane> --timeout 20000 -- "${ARGV[@]}" <resume arguments you found>
```

`agents.py argv`: prints, as a JSON list, the arguments the agent starts with, from the repository's merged config (`--root`); `--worker` and `--pane` arm the reopened worker's turn-end reports (`agents.py --help`).
- When: in the same Bash call as `herdr agent start`. Pass the `show` entry's `model` and `effort` (leave out what is `null`, and the config's apply). Arguments the worker was started with by `start.py --arg` are not kept: it comes back with the config's.
- Result: the arguments after `--`. Once the agent is up, read `hooks_live` in its `DATA_DIR/agents.json` entry; unless it is `true`, send the result-file line (`send.py --name <name> --text "Also write your \`## Result\` or \`## Question\` section, as it stands, to <result_path>."`), so `wait.py` (SKILL.md step 4) hears from it either way. The tab's `HERDR_PW_WORKER` marks the reopened agent as worker `<name>`, exactly as for a new worker.
- Errors:
  - 1, an invalid config: stop, report what it printed on stderr, and start nothing (an agent started without it would lack its configured arguments and report hooks).

Handle the result as `start.py` does: `idle`, `done` or `working` is running. `timeout` means the turn is still going: read `herdr pane get <pane> | jq -r .result.pane.agent_status`, and for `working`, `idle`, `done`, `blocked` or `unknown` name it with `herdr agent rename <pane> <name>`. `agent_pane_busy`: wait a second and run the same `agent start` again, up to three times. `blocked` or `agent_not_ready`: a dialog is open; never answer it with your own choice (SKILL.md step 3, exit 2). herdr may also report a dialog as `idle` (a folder trust question): read `herdr pane read <pane> --source visible --lines 40` before sending it anything, and handle a question on it the same way. An agy worker in a recreated worktree always shows agy's folder trust question: cleanup took the worktree out of agy's trusted workspaces, and a reopen does not add it back.

If there is a follow-up instruction ("reopen proj-101 and fix the failing test", or a handoff for this worker), reopen it without the instruction first, then deliver it as `references/deliver.md` says: a continuation with its steps 2, 4 and 5, which a reopened worker follows with its earlier conversation intact, a separate task with `start.py --replace`.

## 4. Verify and report

Check that the conversation really came back: `herdr agent read <name> --source recent-unwrapped --lines 60` should show the earlier turns. If the agent started fresh instead, say so plainly — the worktree and branch are back, but the history is not — and offer to continue as a new session there. Nothing is recorded: the worktree, its brief and herdr's tab are the worker.

Tell the user where `<name>` is back in the sidebar (its workspace and the space it is under, or its tab in this session's space), and which command brought its session back, so they can reuse it themselves. Continue with SKILL.md steps 4 and 5 if a follow-up instruction was given.
