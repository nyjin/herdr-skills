# Running another skill's per-task dispatch as workers

Inside herdr, each agent another skill hands a task to runs as a worker the user can watch, not as a hidden subagent. That skill's steps stay its own, its reviews and limits included: follow them as written, with workers where it says subagents, and keep its ledger (progress file, task list) yourself, where that skill keeps it. Start each worker without asking the user first, then tell them in a few lines what you started (where it landed, the tab, branch, worktree and brief path) and carry on.

## 1. When this applies

- **A hook stopped your first per-task `Agent` dispatch** in this session and saved it to `$BRIEFS/dispatch-<session prefix>-<time>.md`: `subagent_type`, `model` and `description` lines, and the prompt under `## Prompt`. Start the worker from it (sections 2 and 3), then carry on with the user's request where you were. Pass the draft to that worker's `start.py` as `--draft <path>`: it deletes the draft once the brief is finalized, so drafts do not accumulate in `$BRIEFS`.
- **Any other skill, inside herdr, tells you to dispatch, resume or message an agent for a task**: an implementer, a reviewer, a fixer, a final reviewer.

The hook stops only the first dispatch of a session. Every later one (the next task, each review, each fix) is yours to route here; nothing reminds you. Subagents that only search or answer a question stay subagents: the hook lets exactly `Explore`, `Plan`, `claude-code-guide` and `web-fetch` through, so send those again unchanged.

## 2. Workers and sessions

Each dispatch maps onto the template (SKILL.md, "Workers"). An agent that writes is the owner `<name>`; an agent that only reads (a reviewer) is a read-only worker beside it, `<name>-<suffix>`. A dispatch of a new agent is new work, a fresh session; a message to, or resume of, an agent the skill dispatched continues that agent's session.

| The other skill says | You do |
|---|---|
| dispatch the first agent that writes | start the owner (SKILL.md steps 1–3); a sequential plan runs in its one worktree and branch, and when the skill asks for an isolated worktree for the plan, this is it. Independent tasks dispatched in parallel each get their own owner |
| dispatch another agent that writes (the next task's implementer, a fresh implementer, a fixer) | a fresh owner session, `start.py --replace --name <name>` (`deliver.md`, "Same session or a fresh one") |
| dispatch an agent that only reads | the first time, start a read-only worker (SKILL.md step 6); later, a fresh session of it with `--replace` |
| send findings back, resume or message an agent it dispatched | a follow-up into that worker's session (`deliver.md` steps 2, 4 and 5) |

Agent, model and effort come as SKILL.md step 1 says: what the dispatch names (the draft's `model` line, or the model its dispatch gave you) is used when the user's request or instructions name none.

## 3. Briefs and files

- **Instructions**: the dispatch's prompt, verbatim: the draft's `## Prompt` text, or the prompt the other skill gave you. Write it with the Write tool under the title `# [<worker name>] <the dispatch's description>`. No template: the prompt already is the instructions.
- **Paths**: change or add only report and verdict paths, pointing them into the owner's worker folder (SKILL.md step 2; the owner's first brief is the one it is named after): the hooks stop a worker that writes in the main checkout or in a worktree that is not its own. When a reader's prompt asks for its verdict only as the final reply, add one line naming a file there for it. Anything every worker must read that is not committed at the base (a spec written after it, for example) goes there too.
- **Environment**: `start.py` finalizes each brief with the worker's worktree and branch, `--role` and `--outside "<worker folder>" "worker folder"`. When the task writes in another repository, add `--outside <absolute path> "<why>"` for each such path. On failure it starts nothing and names the lines to fix. A follow-up is finalized with `finalize-brief.py` (`deliver.md` step 2).

## 4. Waiting

Wait for every worker of the dispatch in the background, one wait for all of them, and act on each report as SKILL.md step 4 says:

```bash
python3 "<skill directory>/scripts/wait.py" --name <name> --name <name>-<suffix> --timeout-ms 1800000
```

- `done`: read the report's `result` file and check it against the files it names in the worker folder and `git -C "<home>" log`. Trust the files: no verdict file means no verdict yet, so wait again.
- You decide every next step by that skill's steps and record it in its ledger. The workers count nothing.
- Never send anything to the orchestrator's pane (yours), and never tell a worker to: herdr submits the line together with whatever the user has half-typed there.
