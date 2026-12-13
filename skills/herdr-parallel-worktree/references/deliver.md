# Delivering work to an existing worker

Use this when a `HERDR-HANDOFF` block names a worker as its `owner:` (SKILL.md step 0, "Receiving a handoff"), or when the user asks to give more work to a worker they already have ("give this to proj-101 too"). The work goes to that worker, in its own worktree; never start a second worker for it.

Deliver without asking first, like starting a worker (SKILL.md step 0): the handoff or the user's request already says what goes where. Afterwards, report the worker's name, the goal and the steps you delivered, so the user can correct it through that worker.

## 1. Find the worker

```bash
python3 "<skill directory>/scripts/runs.py" show --root "$ROOT" --name <name>
```

`ROOT` is the repository the worker belongs to (its record's `root`; for a handoff, the block's `repo:`). Any checkout of it will do: `runs.py` names a repository by its main checkout and finds its workers from a linked worktree too. No record: if `herdr agent get <name>` finds a worker without a worktree that this skill started (SKILL.md, "A worker without a worktree"), it has none by design: skip step 3, and finalize the follow-up with `--workdir` in step 2. Otherwise tell the user that `<name>` is not a worker this skill started, and handle the block as `owner: none` only if they agree.

## 2. Write the follow-up

The follow-up holds the block's `goal`, its `steps`, and its `done:` (what was already changed, and where, so the worker does not redo or fight it), or the user's request. Send it inline when the worker should act on it now; write it as a file when its context is still small, it may need only part of it, or it must be kept (SKILL.md, "Sending work to a running worker", has the numbers). For a file:

```bash
BRIEFS="${HERDR_SKILLS_DATA_HOME:-$HOME/.local/share/herdr-skills}/herdr-parallel-worktree/briefs"
FOLLOWUP="$BRIEFS/<name>-followup-$(date +%Y%m%d-%H%M%S).md"
```

Write `$FOLLOWUP` with the Write tool, then finalize it like a brief: `python3 "<skill directory>/scripts/finalize-brief.py" "$FOLLOWUP"`, adding `--workdir "<its directory>"` for a worker without a worktree. Workers started by this skill can read `BRIEFS` without asking (claude in auto mode or bypassing, codex and agy as they are). For a worker whose reports are not live (`hooks_live: false` in `start.py`'s output, or `false` in its `DATA_DIR/agents.json` entry), add `--result-path "<its result_path>"`, so this turn's `## Result` or `## Question` also reaches the file `wait.py` watches.

## 3. Make sure its agent is running there

Check the record against herdr, in this order:

| What you find | What to do |
|---|---|
| `state: open`, `herdr agent get <name>` shows the agent | Running. Go to step 4. |
| `state: open`, its place exists (its workspace, or for `placement: tab` its pane: `references/reopen.md` step 1), but no agent in the pane | The session ended. Reopen it in that pane: `references/reopen.md` step 3, with the recorded `pane`. |
| `state: open`, its place is gone (`workspace_not_found`, or `pane_not_found` for a tab), and the worktree directory still exists | It was closed and the worktree kept. Give it a place again, reopen it, and record where it is now (below). |
| `state: cleaned`, or the worktree directory is gone | Follow `references/reopen.md` from step 1; it recreates the worktree and records the run as open again. |

Giving a closed worker whose worktree is still there its place again, by SKILL.md step 1's rule:

```bash
OUT="$(python3 "<skill directory>/scripts/place.py" reopen --root "$ROOT" --name <name> --worktree <worktree>)"
W="$(printf '%s' "$OUT" | jq -r .workspace)"
PLACEMENT="$(printf '%s' "$OUT" | jq -r .placement)"
SINCE="$(printf '%s' "$OUT" | jq -r .since)"
ROOT_TAB="$(printf '%s' "$OUT" | jq -r '.root_tab // empty')"
ROOT_PANE="$(printf '%s' "$OUT" | jq -r '.root_pane // empty')"
```

Then reopen it with `references/reopen.md` step 3, which gives the worker a tab of its own (`P`), and record the new place:

```bash
python3 "<skill directory>/scripts/runs.py" relocate --root "$ROOT" --name <name> --workspace "$W" --pane "$P" --placement "$PLACEMENT"
```

A reopened worker keeps its conversation: in testing it remembered what it had done before and followed the follow-up.

## 4. Send it

```bash
python3 "<skill directory>/scripts/send.py" --name <name> --file "$FOLLOWUP"
python3 "<skill directory>/scripts/send.py" --name <name> --text '<the follow-up>'
```

`--file` sends one line pointing to the file, which arrives as a plain user message. `send.py` waits while the worker is `working` (up to `--wait-ms`, ten minutes by default, then sends anyway: a line sent to a working worker joins its running turn without interrupting it). It sends nothing while the worker is `blocked` or a dialog shows on its screen (exit 3, `reason`): a dialog is open. **Never answer it with your own choice.** Tell the user what the worker is waiting for (an answer they give you may be relayed exactly with `herdr pane send-keys`), and send after the dialog is handled.

## 5. Check that it was taken up

`sent: true` in `send.py`'s output means herdr delivered it. Tell the user, in one line, that `<name>` has the follow-up, and continue with SKILL.md steps 4 and 5 for that worker: its next report says what it made of it.
