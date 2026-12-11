# Resuming a worker

Use when the user asks to bring back a worker — "resume proj-101", "reopen proj-101", "continue the payments worker" (in any language). It works for workers that were cleaned up (`references/cleanup.md`) and for open workers whose agent has exited.

This document gives clues and a way of working, not a per-agent recipe. Agents and their options change faster than any table could be kept current, so work out how to resume the agent in front of you, confirm it on the installed version, and check that it actually worked.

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

The record holds facts herdr reported, not instructions:

| Field | What it tells you |
|---|---|
| `agent` | which agent herdr detected in the pane (e.g. `claude`, `codex`) — also the `--kind` for `herdr agent start` |
| `session_id`, `session_source` | the native session reference the agent's herdr integration reported. herdr itself uses this same reference to resume agents after a server restart |
| `worktree` | the exact path the agent ran in. Many agents store or look up sessions per working directory, so recreate this path exactly |
| `branch` | what to check out there |

If you can tell where this agent keeps its sessions (its documentation or `--help` usually says), check that the reference still exists before recreating anything; if it does not, say the conversation cannot come back and ask whether to start a fresh session there instead.

If `session_id` is missing, the agent's herdr integration did not report one (not installed, or too old). The conversation may still be recoverable through the agent's own "continue the latest session in this directory" option, if it has one.

## 2. Recreate the worktree at the same path

Check first: the branch still exists (`git -C "$ROOT" rev-parse --verify --quiet <branch>`), and nothing occupies the recorded path. If the branch is gone, the worktree cannot come back; report and stop. Never overwrite an occupied path.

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

## 3. Work out how to resume this agent

Find the agent's native way to resume a session by its reference, starting from the most authoritative source:

1. **herdr's own restore behaviour.** herdr resumes agents after a server restart with each agent's native resume command; its session-state documentation (https://herdr.dev/docs/session-state/, or `herdr --skill`) describes how. What herdr does is the best hint, because it uses the same session reference you have.
2. **The installed agent.** `<agent> --help` (and subcommand help) shows what this version actually supports. Confirm the option exists here before relying on it; documentation may describe a newer or older version.
3. **The agent's documentation**, when the first two leave it unclear.

Then start it in a tab of its own. Reopening or recreating the worktree as a workspace fires herdr's plugins again, and they may start programs in the workspace's panes, so the worker gets its tab exactly as in SKILL.md step 3: the new workspace's first tab when the plugin log shows no plugin reacted, else a new tab:

```bash
PANE="$(python3 "<skill directory>/scripts/worker-pane.py" --workspace "$W" --worktree <worktree> --name <name> --since "$SINCE" --root-tab "$ROOT_TAB" --root-pane "$ROOT_PANE")"
P="$(printf '%s' "$PANE" | jq -r .pane)"
```

Handle its output as SKILL.md step 3 handles `start.py`'s (`settled`, `reused_root_tab`); `shell_ready: false` means the shell did not reach its prompt: report what `herdr pane read "$P" --source visible --lines 20` shows and stop. When its place still exists and only the agent exited, use the recorded pane instead: it is the worker's own, and still carries `HERDR_PW_WORKER`. Start there only once its shell is at the prompt (`herdr pane process-info --pane "$P" | jq '.result.process_info | .foreground_process_group_id == .shell_pid'` prints `true`); otherwise report what `herdr pane read "$P" --source visible --lines 20` shows and stop.

```bash
ARGV=(); while IFS= read -r a; do ARGV+=("$a"); done < <(python3 "<skill directory>/scripts/agents.py" argv --agent <agent> --model <model> --effort <effort> --worker <name> --pane "$P" | jq -r '.[]')
herdr agent start <name> --kind <agent> --pane "$P" --timeout 20000 -- "${ARGV[@]}" <resume arguments you found>
```

`agents.py argv` builds the agent's configured arguments, model and effort, the same way `start.py` does: pass the record's `model` and `effort` (leave them out for an older record without them), so it resumes as it ran. It adds no `--add-dir` for any agent (the reason is in its docstring): a resumed worker reads follow-up files in the briefs folder without it. `--worker` and `--pane` arm the resumed worker's turn-end reports: a claude worker gets its report hooks through `--settings`, and its `agents.json` entry gets the new pane and a fresh start marker window, so `wait.py` (SKILL.md step 4) hears from it as from a new worker. The tab's `HERDR_PW_WORKER` marks the resumed agent as worker `<name>`, exactly as for a new worker.

Handle the result as `start.py` does: `idle`, `done` or `working` is running. `timeout` means the turn is still going: read `herdr pane get "$P" | jq -r .result.pane.agent_status`, and for `working`, `idle`, `done`, `blocked` or `unknown` name it with `herdr agent rename "$P" <name>`. `agent_pane_busy`: wait a second and run the same `agent start` again, up to three times. `blocked` or `agent_not_ready`: a dialog is open; never answer it with your own choice (SKILL.md step 3, exit 2). herdr may also report a dialog as `idle` (a folder trust question): read `herdr pane read "$P" --source visible --lines 40` before sending it anything, and handle a question on it the same way.

If there is a follow-up instruction ("resume proj-101 and fix the failing test", or a handoff for this worker), resume without it first, then send it with `references/deliver.md` steps 2, 4 and 5; a resumed worker follows it with its earlier conversation intact (tested).

## 4. Verify, record and report

Check that the conversation really came back: `herdr agent read <name> --source recent-unwrapped --lines 60` should show the earlier turns. If the agent started fresh instead, say so plainly — the worktree and branch are back, but the history is not — and offer to continue as a new session there.

```bash
python3 "<skill directory>/scripts/runs.py" mark-open --root "$ROOT" --name <name> --workspace "$W" --pane "$P" --placement "$PLACEMENT"
```

`mark-open` re-reads the agent and session reference from the pane, so a fresh session started in place of the old one replaces the stale clues.

Tell the user where `<name>` is back in the sidebar (its workspace and the space it is under, or its tab in this session's space), and which command resumed it, so they can reuse it themselves. Continue with SKILL.md steps 4 and 5 if a follow-up instruction was given.
