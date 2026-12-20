# Delivering work to an existing worker

Use this when a `HERDR-HANDOFF` block names a worker as its `owner:` (SKILL.md step 0, "Receiving a handoff"), or when the user asks to give more work to a worker they already have ("give this to proj-101 too"). The work goes to that worker, in its own worktree; never start a second worker for it, except for a new plan, which gets an owner of its own (SKILL.md step 1). First decide whether it goes into the worker's running session or into a fresh one (below).

More work for a running worker is work that starts: deliver it without asking first, with any assumption written into it, unless the user's request or instructions say to ask first (SKILL.md, "Deciding and stopping"): the handoff or the user's request already says what goes where. Afterwards, report the worker's name, the goal, the steps and the assumptions you delivered, so the user can correct it through that worker.

## Same session or a fresh one

- **Continuation**: more of the task the worker has, the owner's fixes for findings on its current work, a read-only worker's follow-up look at those fixes, an answer to its `## Question`, a handoff block for its work, or another skill's message to an agent it dispatched (`references/dispatch.md`). Steps 1 to 5 below send it into the same session; a read-only worker is a tab in its owner's worktree, so skip steps 1 and 3 for it.
- **Separate task**: it stands on its own and does not build on the worker's current task or its conversation (findings on earlier work after the owner has moved on, a read-only worker's next job), or the user or the request says it is new or unrelated. A running conversation carries every earlier task and biases the new one, so it starts in a fresh session in the same worktree, under the same name.

When unsure, continue in the same session.

For a separate task, find the worker with step 1. Replace it only when the entry is `state: open` with `pane` set (its tab is there); otherwise bring it back with step 3 first. A worker without a worktree (step 1 gives `[]` and `herdr agent get` finds it) is replaced the same way while its tab is there. Then check; these are the only questions on this path, otherwise deliver without asking:

- `herdr agent get <name>` (`.result.agent.agent_status`): never while it is `working` or `blocked`, nor while its `agents.json` entry has `background: true` (its own background task runs: replacing it would kill the task). Wait for its report (SKILL.md step 4); for `blocked`, tell the user what it is waiting for, as in step 4 below. `idle` or `done` after its last report, or an exited agent, can be replaced.
- `herdr pane get <pane>` shows `focused: true`: the user is looking at its tab, and the replace closes it. Ask the user first.
- `git -C <worktree> status --porcelain` lists changes: the fresh session finds them without their story. Name them in the new brief, or ask the user whether they go first.

`start.py --replace` checks the first two itself: while the agent is `working` or `blocked`, its entry has `background: true` or its tab is `focused`, it exits 1 and says why, with the old tab left open. Add `--force-replace` only once the user agreed to replace it anyway.

Note the worktree's `HEAD` (`git -C <worktree> rev-parse HEAD`): `start.py --replace` prints `base: null`, and that commit is the new task's `<base>` in SKILL.md step 5. Write the new task as a brief (SKILL.md step 2) and start it in place of the old session:

```bash
python3 "<skill directory>/scripts/start.py" --replace --name <name> --summary '<one line: the new task>' --brief "<brief>"
```

Pass `--agent`, `--model`, `--effort`, `--role` and `--outside` as for a new worker (SKILL.md step 3). Left out, the agent, model and effort are the config's defaults, not what the worker ran before: to keep them, pass the `agent`, `model` and `effort` of its `agents.json` entry. `start.py` finalizes the brief; handle its exit codes as SKILL.md step 3 says, then continue with SKILL.md steps 4 and 5. It opens a new tab in the worker's recorded workspace and worktree, closes the old tab once the new one is open, and starts the agent on the brief; the branch, the worktree and the name stay. Tell the user that `<name>` started a fresh session for the new task, and that the earlier conversation stays on disk under the `session` id its `agents.json` entry had before the replace (give it: a later reopen brings back the newest session, the fresh one).

Known limits:

- `--replace` needs the worker's entry in `DATA_DIR/agents.json` (a worker without one exits 1 with `no tab named <name> is recorded`). Then send the task into its running session with steps 1 to 5, and say so to the user.
- Replacing a claude or codex worker with agy shows agy's folder-trust dialog (exit 2; the user answers it, SKILL.md step 3): only `--root` adds a worktree to agy's trusted workspaces.

## 1. Find the worker

```bash
python3 "<skill directory>/scripts/runs.py" show --root "$ROOT" --name <name>
```

`ROOT` is the repository the worker belongs to (for a handoff, the block's `repo:`). Any checkout of it will do: `runs.py` names a repository by its main checkout and finds its workers from a linked worktree too. It prints the workers a brief gives that name, open ones first, newest first; take the first. If its `worktree` lies inside another repository (a checkout of a repository other than `ROOT`, or herdr's worktree folder for one), stop and ask the user. Exit 1 means herdr could not be asked where it is: report what stderr says and stop. `[]`: if `herdr agent get <name>` finds a worker without a worktree that this skill started (SKILL.md, "A worker without a worktree"), it has none by design: skip step 3, and finalize the follow-up with `--workdir` in step 2. Otherwise tell the user that `<name>` is not a worker this skill started, and handle the block as `owner: none` only if they agree.

## 2. Write the follow-up

The follow-up holds the block's `goal`, its `steps`, and its `done:` (what was already changed, and where, so the worker does not redo or fight it), or the user's request. Send it inline when the worker should act on it now; write it as a file when its context is still small, it may need only part of it, or it must be kept (SKILL.md, "Sending work to a running worker", has the numbers). For a file:

```bash
BRIEFS="${HERDR_SKILLS_DATA_HOME:-$HOME/.local/share/herdr-skills}/herdr-parallel-worktree/briefs"
echo "$BRIEFS/<name>-followup-$(date +%Y%m%d-%H%M%S).md"
```

It prints the follow-up's path, `<follow-up>` below. Shell variables do not survive between Bash calls, so remember the path and put it directly into later commands. Write `<follow-up>` with the Write tool, then finalize it like a brief: `python3 "<skill directory>/scripts/finalize-brief.py" "<follow-up>"`, adding `--workdir "<its directory>"` for a worker without a worktree, or `--read-only` for a read-only worker. Workers started by this skill can read `BRIEFS` without asking (claude in auto mode or bypassing, codex and agy as they are). Unless its reports are known to be live (`hooks_live: true` in its `DATA_DIR/agents.json` entry; a reopen leaves it `null` until its hooks report, and a dialog-held start too), add `--result-path "<its result_path>"`, so this turn's `## Result` or `## Question` also reaches the file `wait.py` watches.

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
python3 "<skill directory>/scripts/place.py" reopen --root "$ROOT" --name <name> --worktree <worktree>
```

It prints JSON whose `workspace`, `since`, `root_tab` and `root_pane` `references/reopen.md` step 3 needs. Shell variables do not survive between Bash calls, so remember these values and put them directly into later commands. Then reopen it with `references/reopen.md` step 3, which gives the worker a tab of its own. Nothing is recorded: the next `show` finds it there.

A reopened worker keeps its conversation: in testing it remembered what it had done before and followed the follow-up.

## 4. Send it

```bash
python3 "<skill directory>/scripts/send.py" --name <name> --file "<follow-up>"
python3 "<skill directory>/scripts/send.py" --name <name> --text '<the follow-up>'
```

`--file` sends one line pointing to the file, which arrives as a plain user message. `send.py` waits while the worker is `working` (up to `--wait-ms`, ten minutes by default, then sends anyway: a line sent to a working worker joins its running turn without interrupting it). It sends nothing while the worker is `blocked` or a dialog shows on its screen (exit 3, `reason`): a dialog is open. Exit 1 with nothing on stdout means it could not send at all (herdr does not know the worker, a missing `--file`): report what stderr says. **Never answer it with your own choice.** Tell the user what the worker is waiting for (an answer they give you may be relayed exactly with `herdr pane send-keys`), and send after the dialog is handled.

## 5. Check that it was taken up

`sent: true` in `send.py`'s output means herdr delivered it. Tell the user, in one line, that `<name>` has the follow-up, and continue with SKILL.md steps 4 and 5 for that worker: its next report says what it made of it.
