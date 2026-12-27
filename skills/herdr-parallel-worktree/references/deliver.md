# Delivering work to an existing worker

Use this when a `HERDR-HANDOFF` block names a worker as its `owner:`, when the user asks to give more work to a worker they already have ("give this to proj-101 too"), or when a read-only worker's report goes to the owner or its next look to itself (SKILL.md, "Workers"). The work goes to that worker, in its own worktree or directory (for a target folder outside git, `references/without-worktree.md`); never start a second worker for it, except for a new plan, which gets an owner of its own (SKILL.md step 1). First decide whether it goes into the worker's running session or into a fresh one (below).

More work for a running worker is work that starts (SKILL.md, "Deciding and stopping"). Afterwards, report yourself the worker's name, the goal, the steps and the assumptions you delivered, so the user can correct it through that worker: with the wait running (SKILL.md step 4; start it only if none runs), as the turn's last message (SKILL.md, "Deciding and stopping").

## Same session or a fresh one

The session rule is in SKILL.md, "Workers". Beyond it:

- **Continuation**: more of the task the worker has, and also an answer to its report `question`, a handoff block for its work, and another skill's message to an agent it dispatched. Steps 1 to 5 below send it into the same session; a read-only worker is a tab in its owner's worktree, so skip steps 1 and 3 for it.
- **Separate task**: it stands on its own and does not build on the worker's current task or its conversation, or the user or the request says it is new or unrelated. It starts in a fresh session in the same worktree, under the same name.

When unsure, continue in the same session.

For a separate task, find the worker with step 1. Replace it only when the entry is `state: open` with `pane` set (its tab is there); otherwise go to step 3. A worker without a worktree (step 1 gives `[]` and `herdr agent get` finds it) is replaced the same way, also once its tab is gone: `start.py --replace` places it again. For a worker with a worktree, run `git -C <worktree> status --porcelain` first: changes it lists reach the fresh session without their story. Name them in the new brief, or ask the user whether they go first.

For a worker with a branch, note the worktree's `HEAD` (`git -C <worktree> rev-parse HEAD`): it is the new task's `<base>` in SKILL.md step 5. A target folder's owner has no base to note: check its next report by its `reply`, the `file` it names and the files in the worker folder. Write the new task as a brief (SKILL.md step 2) and start it in place of the old session:

```bash
python3 "<skill directory>/scripts/start.py" --replace --name <name> --summary '<one line: the new task>' --brief "<brief>"
```

Result and errors: `start.py --replace` (SKILL.md, "Commands"); then continue with SKILL.md steps 4 and 5.

- Pass `--agent`, `--model`, `--effort`, `--role` and `--outside` as for a new worker (SKILL.md step 3). Left out, the agent, model and effort are the config's defaults, not what the worker ran before: to keep them, pass the `agent`, `model` and `effort` of its `agents.json` entry.
- `--force-replace` only once the user agreed to replace it anyway.

## Inline or a file

What drives the cost is the receiver's context at that moment, not the text's size. The content enters the worker's context either way; a pointer to a file adds a turn that re-reads the whole context. For a worker mid-task (median context about 280k tokens) that turn costs about 28k input-token equivalents, 20 to 30 times a median follow-up (about 2.7 KB). So:

- Instructions a working worker must act on now go inline (`--text`). Several lines or more than about 800 characters arrive as pasted content, which the agents follow like a typed message.
- A file (`--file`) fits when the receiver's context is still small (`receiver_context_tokens` from the last send), when it may need only part of the material (references), or when the text must survive for later (reopening, audit).

## 1. Find the worker

```bash
python3 "<skill directory>/scripts/runs.py" show --root "$ROOT" --name <name>
```

`ROOT` is the repository the worker belongs to (for a handoff, the block's `repo:`); any checkout of it will do. A target folder's owner has no repository: skip this command and take it as `[]` below. Result and errors: `runs.py show` (SKILL.md, "Commands"). `[]`: if `herdr agent get <name>` finds a worker without a worktree that this skill started, it has none by design: skip step 3. If it finds no agent, it may be a worker without a worktree whose tab is closed: write the work as a brief and start a fresh session for it with `start.py --replace --name <name>` ("For a separate task" above), which places it again. If that fails with `no tab named <name> is recorded`, no record exists: tell the user that `<name>` is not a worker this skill started, and handle the block as `owner: none` only if they agree.

## 2. Write the follow-up

The follow-up holds the block's `goal`, its `steps`, and its `done:` (what was already changed, and where, so the worker does not redo or fight it), or the user's request. Send it inline or as a file as "Inline or a file" says. For a file:

```bash
BRIEFS="${HERDR_SKILLS_DATA_HOME:-$HOME/.local/share/herdr-skills}/herdr-parallel-worktree/briefs"
echo "$BRIEFS/<name>-followup-$(date +%Y%m%d-%H%M%S).md"
```

It prints the follow-up's path, `<follow-up>` below. Write it like a brief (SKILL.md step 2), with its title written out, since `send.py` fills nothing, and send it in step 4. A path outside its worktree that the worker may now write in goes into the follow-up's text, with why.

Workers started by this skill can read `BRIEFS` without asking (claude in auto mode or bypassing, codex and agy as they are).

## 3. Make sure its agent is running there

Its `runs.py show` entry is `state: open` and `herdr agent get <name>` shows the agent: it is running; go to step 4. Anything else (the session ended, its tab was closed, `state: cleaned`): its session no longer runs, so the work, findings on its current work included, goes into the fresh session a reopen starts. Reopen the worker with `references/reopen.md`, with the work's goal, steps and `done:` in its brief, instead of sending it.

## 4. Send it

```bash
python3 "<skill directory>/scripts/send.py" --name <name> --file "<follow-up>"
python3 "<skill directory>/scripts/send.py" --name <name> --text '<the follow-up>'
```

Result and errors: `send.py --text`, `send.py --file` (SKILL.md, "Commands").

## 5. Check that it was taken up

`sent: true`: tell the user, in one line in that last message, that `<name>` has the follow-up. Its next report says what it made of it (SKILL.md step 5).
