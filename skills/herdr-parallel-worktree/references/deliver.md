# Delivering work to an existing worker

Use this when a `HERDR-HANDOFF` block names a worker as its `owner:` (SKILL.md step 0, "Receiving a handoff"), or when the user asks to give more work to a worker they already have ("give this to proj-101 too"). The work goes to that worker, in its own worktree; never start a second worker for it.

Deliver without asking first, like starting a worker (SKILL.md step 0): the handoff or the user's request already says what goes where. Afterwards, report the worker's name, the goal and the steps you delivered, so the user can correct it through that worker.

## 1. Find the worker

```bash
python3 "<skill directory>/scripts/runs.py" show --root "$ROOT" --name <name>
```

`ROOT` is the repository the worker belongs to (for a handoff, the block's `repo:`). Any checkout of it will do: `runs.py` names a repository by its main checkout and finds its workers from a linked worktree too. It prints the workers a brief gives that name, open ones first, newest first; take the first. Exit 1 means herdr could not be asked where it is: report what stderr says and stop. `[]`: if `herdr agent get <name>` finds a worker without a worktree that this skill started (SKILL.md, "A worker without a worktree"), it has none by design: skip step 3, and finalize the follow-up with `--workdir` in step 2. Otherwise tell the user that `<name>` is not a worker this skill started, and handle the block as `owner: none` only if they agree.

## 2. Write the follow-up

The follow-up holds the block's `goal`, its `steps`, and its `done:` (what was already changed, and where, so the worker does not redo or fight it), or the user's request. Send it inline when the worker should act on it now; write it as a file when its context is still small, it may need only part of it, or it must be kept (SKILL.md, "Sending work to a running worker", has the numbers). For a file:

```bash
BRIEFS="${HERDR_SKILLS_DATA_HOME:-$HOME/.local/share/herdr-skills}/herdr-parallel-worktree/briefs"
FOLLOWUP="$BRIEFS/<name>-followup-$(date +%Y%m%d-%H%M%S).md"
```

Write `$FOLLOWUP` with the Write tool, then finalize it like a brief: `python3 "<skill directory>/scripts/finalize-brief.py" "$FOLLOWUP"`, adding `--workdir "<its directory>"` for a worker without a worktree. Workers started by this skill can read `BRIEFS` without asking (claude in auto mode or bypassing, codex and agy as they are). Unless its reports are known to be live (`hooks_live: true` in its `DATA_DIR/agents.json` entry; a reopen leaves it `null` until its hooks report, and a dialog-held start too), add `--result-path "<its result_path>"`, so this turn's `## Result` or `## Question` also reaches the file `wait.py` watches.

## 3. Make sure its agent is running there

Check the entry against herdr, in this order:

| What you find | What to do |
|---|---|
| `state: open`, `herdr agent get <name>` shows the agent | Running. Go to step 4. |
| `state: open`, `pane` is set (a tab with its name still has a pane in the worktree), but no agent there | The session ended. Reopen it in that pane: `references/reopen.md` step 3. |
| `state: open`, `pane` is `null` | Its tab was closed and the worktree kept. Give it a place again and reopen it (below). |
| `state: cleaned` (the worktree directory is gone, the branch is kept) | Follow `references/reopen.md` from step 1; it recreates the worktree. |

Giving a closed worker whose worktree is still there its place again, by SKILL.md step 1's rule:

```bash
OUT="$(python3 "<skill directory>/scripts/place.py" reopen --root "$ROOT" --name <name> --worktree <worktree>)"
W="$(printf '%s' "$OUT" | jq -r .workspace)"
PLACEMENT="$(printf '%s' "$OUT" | jq -r .placement)"
SINCE="$(printf '%s' "$OUT" | jq -r .since)"
ROOT_TAB="$(printf '%s' "$OUT" | jq -r '.root_tab // empty')"
ROOT_PANE="$(printf '%s' "$OUT" | jq -r '.root_pane // empty')"
```

Then reopen it with `references/reopen.md` step 3, which gives the worker a tab of its own. Nothing is recorded: the next `show` finds it there.

A reopened worker keeps its conversation: in testing it remembered what it had done before and followed the follow-up.

## 4. Send it

```bash
python3 "<skill directory>/scripts/send.py" --name <name> --file "$FOLLOWUP"
python3 "<skill directory>/scripts/send.py" --name <name> --text '<the follow-up>'
```

`--file` sends one line pointing to the file, which arrives as a plain user message. `send.py` waits while the worker is `working` (up to `--wait-ms`, ten minutes by default, then sends anyway: a line sent to a working worker joins its running turn without interrupting it). It sends nothing while the worker is `blocked` or a dialog shows on its screen (exit 3, `reason`): a dialog is open. Exit 1 with nothing on stdout means it could not send at all (herdr does not know the worker, a missing `--file`): report what stderr says. **Never answer it with your own choice.** Tell the user what the worker is waiting for (an answer they give you may be relayed exactly with `herdr pane send-keys`), and send after the dialog is handled.

## 5. Check that it was taken up

`sent: true` in `send.py`'s output means herdr delivered it. Tell the user, in one line, that `<name>` has the follow-up, and continue with SKILL.md steps 4 and 5 for that worker: its next report says what it made of it.
