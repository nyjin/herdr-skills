# Reopening a worker

Use when the user asks to bring back a worker — "reopen proj-101", "bring back proj-101", "continue the payments worker" (in any language). The `resume` event (`send.py --event resume`) is something else: it tells a running worker to carry on. It works for workers that were cleaned up (`references/cleanup.md`) and for open workers whose agent has exited.

This document gives clues and a way of working, not a per-agent recipe. `sessions.py` names the session and the agent's own resume command for claude, codex and agy; confirm the command on the installed version, and check that it actually worked.

## 1. Gather the clues

```bash
python3 "<skill directory>/scripts/runs.py" show --root "$ROOT" --name <name>
```

- No match: list the runs (`show` without `--name`) and ask which one.
- `state: open` and its place still exists: nothing to recreate. Its place is its workspace for `placement: workspace` (`herdr workspace get <workspace>` finds it), its tab for `placement: tab` (`herdr pane get <pane>` finds the pane). Tell the user where it is in the sidebar; if the agent exited there, go to step 3 with the recorded pane.
- `state: open` but its place is gone (`workspace_not_found`, or `pane_not_found` for a tab), and the worktree directory is still there: it was closed and the worktree kept. Do not recreate anything. Give it a place again by step 1's rule of SKILL.md, go to step 3, and record the new place with `runs.py relocate` (not `mark-open`, which is for cleaned runs):

  ```bash
  OUT="$(python3 "<skill directory>/scripts/place.py" reopen --root "$ROOT" --name <name> --worktree <worktree>)"
  W="$(printf '%s' "$OUT" | jq -r .workspace)"
  PLACEMENT="$(printf '%s' "$OUT" | jq -r .placement)"
  SINCE="$(printf '%s' "$OUT" | jq -r .since)"
  ROOT_TAB="$(printf '%s' "$OUT" | jq -r '.root_tab // empty')"
  ROOT_PANE="$(printf '%s' "$OUT" | jq -r '.root_pane // empty')"
  # after step 3:
  python3 "<skill directory>/scripts/runs.py" relocate --root "$ROOT" --name <name> --workspace "$W" --pane "$P" --placement "$PLACEMENT"
  ```

The record holds facts, not instructions:

| Field | What it tells you |
|---|---|
| `agent` | the agent `start.py` started (`claude`, `codex`, `agy`) — also the `--kind` for `herdr agent start`; for a record without it, the `sessions.py` entry's `agent` |
| `worktree` | the exact path the agent ran in. The agents store their sessions per working directory, so recreate this path exactly |
| `branch` | what to check out there |

The skill records no session (a `session_id` in a record is stale: ignore it). Find it with:

```bash
python3 "<skill directory>/scripts/sessions.py" --name <name>
```

It asks herdr first: an agent herdr reports `working` or `blocked` is still running, so there is nothing to reopen. Otherwise its entry has `session` (`id`, and `source`: `herdr` when herdr reported it, `store` when it is the newest session for the worktree in the agent's own store) and `resume`, the agent's own command that resumes the session. The store's newest session is someone else's when another session ran later in the same worktree (a tab sharing it, or one the user opened); say so if the user may have done that. If the entry's `dir` is not the record's `worktree`, it is a worker of the same name in another repository: run `sessions.py --dir <worktree>` instead. Several entries come when the agent is unknown (a record without `agent`) and more than one store has a session for the worktree: take the one whose `agent` is the record's; when the record has none, show them with their `updated_at` and ask the user. `[]` or `session: null`: no session was found for the worktree; say the conversation cannot come back and ask whether to start a fresh session there instead.

## 2. Recreate the worktree at the same path

Check first: the branch still exists (`git -C "$ROOT" rev-parse --verify --quiet <branch>`), and nothing occupies the recorded path. If the branch is gone, the worktree cannot come back; report and stop. Never overwrite an occupied path. One exception: when an earlier reopen stopped at `pre-start` (below), the path holds this branch's worktree (`git -C <worktree> symbolic-ref --short HEAD` prints `<branch>`). Then it is already recreated: give it its place with `place.py reopen` as in step 1, and go on to `pre-start` below.

It goes back by SKILL.md step 1's rule, which may place it differently from before: under a space herdr now shows for the repository, or as a tab in this session's space when it shows none.

```bash
OUT="$(python3 "<skill directory>/scripts/place.py" worktree --root "$ROOT" --name <name> --branch <branch> --existing --path <worktree>)"
W="$(printf '%s' "$OUT" | jq -r .workspace)"
PLACEMENT="$(printf '%s' "$OUT" | jq -r .placement)"
SINCE="$(printf '%s' "$OUT" | jq -r .since)"
ROOT_TAB="$(printf '%s' "$OUT" | jq -r '.root_tab // empty')"
ROOT_PANE="$(printf '%s' "$OUT" | jq -r '.root_pane // empty')"
```

`--existing` checks out the branch instead of creating it. `ROOT_TAB` and `ROOT_PANE` are the first tab and pane of a workspace herdr just made; `place.py` leaves them out for a tab placement and for a workspace that was already open, whose first tab may be the user's.

The worktree is new again, so run the repository's `pre-start` steps in it (SKILL.md, Configuration), as a start does, before the agent comes back:

```bash
python3 "<skill directory>/scripts/send.py" --name <name> --event pre-start --dir <worktree> --agent <agent>
```

A command such as `npm ci` may take minutes: give the Bash call a timeout that covers it. Any non-zero exit stops the reopen here: report the failed step and its `error` (or, with no JSON on stdout, what stderr says, such as an invalid config), and that the recreated worktree and its place are left in place; asking to reopen again once it is fixed picks up from here. Only a recreated worktree runs `pre-start`; a worker that was only closed (its worktree still there) does not, and a reopen never fires `post-start`: the session comes back with its context.

## 3. Start the agent on its session

The resume arguments are `sessions.py`'s `resume` without the agent's name (`--resume <id>` for claude, `resume <id>` for codex, `--conversation <id>` for agy). Confirm the option exists on the installed version (`<agent> --help`, and subcommand help) before relying on it; if it does not, herdr's session-state documentation (https://herdr.dev/docs/session-state/, or `herdr --skill`) and the agent's own documentation say how this version resumes a session.

Then start it in a tab of its own. Reopening or recreating the worktree as a workspace fires herdr's plugins again, and they may start programs in the workspace's panes, so the worker gets its tab exactly as in SKILL.md step 3: the new workspace's first tab when the plugin log shows no plugin reacted, else a new tab:

```bash
PANE="$(python3 "<skill directory>/scripts/worker-pane.py" --workspace "$W" --worktree <worktree> --name <name> --since "$SINCE" --root-tab "$ROOT_TAB" --root-pane "$ROOT_PANE")"
P="$(printf '%s' "$PANE" | jq -r .pane)"
```

Handle its output as SKILL.md step 3 handles `start.py`'s (`settled`, `reused_root_tab`); `shell_ready: false` means the shell did not reach its prompt: report what `herdr pane read "$P" --source visible --lines 20` shows and stop. When its place still exists and only the agent exited, use the recorded pane instead: it is the worker's own, and still carries `HERDR_PW_WORKER`. Start there only once its shell is at the prompt (`herdr pane process-info --pane "$P" | jq '.result.process_info | .foreground_process_group_id == .shell_pid'` prints `true`); otherwise report what `herdr pane read "$P" --source visible --lines 20` shows and stop.

```bash
ARGV=(); while IFS= read -r a; do ARGV+=("$a"); done < <(python3 "<skill directory>/scripts/agents.py" argv --agent <agent> --model <model> --effort <effort> --root "$ROOT" --worker <name> --pane "$P" | jq -r '.[]')
herdr agent start <name> --kind <agent> --pane "$P" --timeout 20000 -- "${ARGV[@]}" <resume arguments you found>
```

`agents.py argv` builds the agent's configured arguments, model and effort from the repository's merged config (`--root`), the same way `start.py` does: pass the record's `model` and `effort` (leave out what the record lacks), so it comes back as it ran. It adds no `--add-dir` for any agent (the reason is in its docstring): a reopened worker reads follow-up files in the briefs folder without it. `--worker` and `--pane` arm the reopened worker's turn-end reports: a claude worker gets its report hooks through `--settings`, and its `agents.json` entry gets the new pane and a fresh start marker window, so `wait.py` (SKILL.md step 4) hears from it as from a new worker. The tab's `HERDR_PW_WORKER` marks the reopened agent as worker `<name>`, exactly as for a new worker.

Handle the result as `start.py` does: `idle`, `done` or `working` is running. `timeout` means the turn is still going: read `herdr pane get "$P" | jq -r .result.pane.agent_status`, and for `working`, `idle`, `done`, `blocked` or `unknown` name it with `herdr agent rename "$P" <name>`. `agent_pane_busy`: wait a second and run the same `agent start` again, up to three times. `blocked` or `agent_not_ready`: a dialog is open; never answer it with your own choice (SKILL.md step 3, exit 2). herdr may also report a dialog as `idle` (a folder trust question): read `herdr pane read "$P" --source visible --lines 40` before sending it anything, and handle a question on it the same way.

If there is a follow-up instruction ("reopen proj-101 and fix the failing test", or a handoff for this worker), reopen it without the instruction first, then send it with `references/deliver.md` steps 2, 4 and 5; a reopened worker follows it with its earlier conversation intact.

## 4. Verify, record and report

Check that the conversation really came back: `herdr agent read <name> --source recent-unwrapped --lines 60` should show the earlier turns. If the agent started fresh instead, say so plainly — the worktree and branch are back, but the history is not — and offer to continue as a new session there.

```bash
python3 "<skill directory>/scripts/runs.py" mark-open --root "$ROOT" --name <name> --workspace "$W" --pane "$P" --placement "$PLACEMENT"
```

Tell the user where `<name>` is back in the sidebar (its workspace and the space it is under, or its tab in this session's space), and which command brought its session back, so they can reuse it themselves. Continue with SKILL.md steps 4 and 5 if a follow-up instruction was given.
