# Delivering work to an existing worker

Use this when a `HERDR-HANDOFF` block names a worker as its `owner:`, when the user asks to give more work to a worker they already have ("give this to proj-101 too"), or when a read-only worker's report goes to the owner or its next look to itself (SKILL.md, "Workers"). The work goes to that worker, in its own worktree or directory (for a target folder outside git, `references/without-worktree.md`); never start a second worker for it, except for a new plan, which gets an owner of its own (SKILL.md step 1). First decide whether it goes into the worker's running session or into a fresh one (below).

More work for a running worker is work that starts (SKILL.md, "Deciding and stopping"). Afterwards, report yourself the worker's name, the goal, the steps and the assumptions you delivered, so the user can correct it through that worker: with the wait running (SKILL.md step 4; start it only if none runs), as the turn's last message (SKILL.md, "Deciding and stopping").

## Same session or a fresh one

The session rule is in SKILL.md, "Workers". Beyond it:

- **Continuation**: more of the task the worker has, and also an answer to its report `question`, a handoff block for its work, and another skill's message to an agent it dispatched. Steps 1 to 5 below send it into the same session; a read-only worker is a tab in its owner's worktree, so skip steps 1 and 3 for it.
- **Separate task**: it stands on its own and does not build on the worker's current task or its conversation, or the user or the request says it is new or unrelated. It starts in a fresh session in the same worktree, under the same name.

When unsure, continue in the same session.

For a separate task, find the worker with step 1. For a running worker, check the launch tokens before replacing it. A worker without a worktree (its launch mode is `dir`) is replaced the same way, also once its tab is gone: `start.py --replace` places it again. For a worker with a worktree, run `git -C <worktree> status --porcelain` first: changes it lists reach the fresh session without their story. Name them in the new brief, or ask the user whether they go first.

For a worker with a branch, note the worktree's `HEAD` (`git -C <worktree> rev-parse HEAD`): it is the new task's `<base>` in SKILL.md step 5. A target folder's owner has no base to note: check its next report by its `reply`, the `file` it names and the files in the worker folder. Write the new task as a brief (SKILL.md step 2) and start it in place of the old session:

```bash
uv run --quiet --script "<skill directory>/scripts/start.py" --replace --name <name> --summary '<one line: the new task>' --brief "<brief>"
```

Result and errors: `start.py --replace` (SKILL.md, "Commands"); then continue with SKILL.md steps 4 and 5.

- Pass `--agent`, `--model`, `--effort`, `--role` and `--outside` as for a new worker (SKILL.md step 3). Left out, the agent, model and effort are the config's defaults, not what the worker ran before: to keep them, read the pane's `hpw_launch` token with `herdr agent get <name>`. The fields are mode, agent, effort and model, in order. A dash means the option was omitted. After the pane closes, the brief gives the agent and the session store may give its last model and effort.
- `--force-replace` only once the user agreed to replace it anyway.

## Inline or a file

What drives the cost is the receiver's context at that moment, not the text's size. The content enters the worker's context either way; a pointer to a file adds a turn that re-reads the whole context. For a worker mid-task (median context about 280k tokens) that turn costs about 28k input-token equivalents, 20 to 30 times a median follow-up (about 2.7 KB). So:

- Instructions a working worker must act on now go inline (`--text`). Several lines or more than about 800 characters arrive as pasted content, which the agents follow like a typed message.
- A file (`--file`) fits when the receiver's context is still small (`receiver_context_tokens` from the last send), when it may need only part of the material (references), or when the text must survive for later (reopening, audit).

## 1. Find the worker

Run `herdr agent get <name>` first. If it returns the worker, check its `cwd` and `hpw_launch` token. For a continuation go to step 2. For a separate task use the replacement procedure above. An agent without launch tokens can receive `--text` only. If herdr cannot answer, report the error and retry.

Only when herdr reports no such agent, look for the worker's worktree:

```bash
uv run --quiet --script "<skill directory>/scripts/workers.py" show --root "$ROOT" --name <name>
```

`ROOT` is the repository the worker belongs to (for a handoff, the block's `repo:`); any checkout of it will do. A target folder's owner has no repository: skip this command and take it as `[]` below. Result and errors: `workers.py show` (SKILL.md, "Commands"). For a matching worktree, reopen the worker with `references/reopen.md` and put the work in its new brief. For `[]`, try `start.py --replace --name <name>` with the new brief to reopen a directory worker. If it says `no tab named <name> is recorded`, ask which worker should receive the work.

## 2. Write the follow-up

The follow-up holds the block's `goal`, its `steps`, and its `done:` (what was already changed, and where, so the worker does not redo or fight it), or the user's request. Send it inline or as a file as "Inline or a file" says. For a file:

```bash
BRIEFS="${HERDR_SKILLS_DATA_HOME:-$HOME/.local/share/herdr-skills}/herdr-parallel-worktree/briefs"
echo "$BRIEFS/<name>-followup-$(date +%Y%m%d-%H%M%S).md"
```

It prints the follow-up's path, `<follow-up>` below. Write it like a brief (SKILL.md step 2), with its title written out, since `send.py` fills nothing, and send it in step 4. A path outside its worktree that the worker may now write in goes into the follow-up's text, with why.

Workers started by this skill can read `BRIEFS` without asking (claude in auto mode or bypassing, codex and agy as they are).

## 3. Make sure its agent is running there

Check `herdr agent get <name>` again before sending. If the agent still runs in the intended directory, go to step 4. If it has exited, return to step 1.

## 4. Send it

```bash
uv run --quiet --script "<skill directory>/scripts/send.py" --name <name> --file "<follow-up>"
uv run --quiet --script "<skill directory>/scripts/send.py" --name <name> --text '<the follow-up>'
```

Result and errors: `send.py --text`, `send.py --file` (SKILL.md, "Commands").

## 5. Check that it was taken up

`sent: true`: tell the user, in one line in that last message, that `<name>` has the follow-up. Its next report says what it made of it (SKILL.md step 5).
