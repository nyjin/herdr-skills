# Running another skill's per-task dispatch as workers

Inside herdr, each agent another skill hands a task to runs as a worker the user can watch, not as a hidden subagent. That skill's steps stay its own, its reviews and limits included: follow them as written, with workers where it says subagents, and keep its ledger (progress file, task list) yourself, where that skill keeps it. Start each worker as SKILL.md, "Deciding and stopping" says, then start the wait and report as SKILL.md step 4 does, the report as the turn's last message, and carry on with that skill's steps as reports come in.

## 1. When this applies

- **A hook stopped your first per-task `Agent` dispatch** in this session and saved it to `$BRIEFS/dispatch-<session prefix>-<time>.md`: `subagent_type`, `model` and `description` lines, and the prompt under `## Prompt`. Start the worker from it (sections 2 and 3), then carry on with the user's request where you were. Pass the draft to that worker's `start.py` as `--draft <path>`: it deletes the draft once the brief is finalized, so drafts do not accumulate in `$BRIEFS`.
- **Any other skill, inside herdr, tells you to dispatch, resume or message an agent for a task**: an implementer, a reviewer, a fixer, a final reviewer.

The hook stops only the first dispatch of a session. Every later one (the next task, each review, each fix) is yours to route here; nothing reminds you. Subagents that only search or answer a question stay subagents: the hook lets exactly `Explore`, `Plan`, `claude-code-guide` and `web-fetch` through, so send those again unchanged.

## 2. Workers and sessions

Each dispatch maps onto the template (SKILL.md, "Workers"). An agent that writes is the owner `<name>`; an agent that only reads (a reviewer) is a read-only worker beside it, `<name>-<suffix>`. A dispatch of a new agent is new work, a fresh session; a message to, or resume of, an agent the skill dispatched continues that agent's session.

| The other skill says | You do |
|---|---|
| dispatch the first agent that writes | start the owner (SKILL.md steps 1–3); a sequential plan runs in its one worktree and branch, and when the skill asks for an isolated worktree for the plan, this is it. Independent tasks dispatched in parallel each get their own owner; outside git they go to the target folder's one owner, one after another (`without-worktree.md`) |
| dispatch another agent that writes (the next task's implementer, a fresh implementer, a fixer) | a fresh owner session, `start.py --replace --name <name>` (`deliver.md`, "Same session or a fresh one") |
| dispatch an agent that only reads | the first time, start a read-only worker (SKILL.md step 6); later, a fresh session of it with `--replace` |
| send findings back, resume or message an agent it dispatched | a follow-up into that worker's session (`deliver.md` steps 2, 4 and 5) |

Agent, model and effort come as SKILL.md step 1 says: what the dispatch names (the draft's `model` line, or the model its dispatch gave you) is used when the user's request or instructions name none.

## 3. Briefs and files

- **Instructions**: the dispatch's prompt becomes the brief by its content, not its form, whoever wrote it (another skill, or you in a dispatch the hook stopped). When its content lets the worker do the task in its place, it goes as it stands, with no template: write it as SKILL.md step 2 allows, under the title `# [<worker name>] <the dispatch's description>`. Before the worker starts, correct any line that contradicts its place and what it may do there:
  - work outside its worktree or directory and the outside paths its brief lists (the hooks stop a worker that writes in the main checkout or in a worktree that is not its own);
  - forbidding what its place requires (an owner commits on its branch);
  - asking what its place forbids (a read-only worker writing or committing in the owner's worktree, a reviewer subagent the user did not ask for);
  - contradicting the closing lines `start.py` adds (for example, declaring both kinds, or ending with a report heading in place of the declaration).

  Add what the task lacks, such as a file the task asks the worker to write (a report, a verdict), placed in the owner's worker folder (SKILL.md step 2; the owner's first brief is the one it is named after). When a reader's prompt asks for its verdict only as the final reply, add one line naming a file there for it. Anything every worker must read that is not committed at the base (a spec written after it, for example) goes there too. The hook's saved draft stays as written: corrections go into the brief only.
- **Environment**: `start.py` finalizes each brief with the worker's worktree and branch, `--role` and `--outside "<worker folder>" "worker folder"`, as SKILL.md step 3 says.

## 4. Waiting

Wait for every worker of the dispatch with `wait.py` without names in the background (SKILL.md step 4), which covers every worker this orchestrator started, and act on each report by its row in SKILL.md, "States":

- Report `result`: read its `reply` and the `file` it names, and check them against the files in the worker folder and, for a worker with a branch, `git -C "<home>" log`. A target folder's owner has no history: check its `reply`, the `file` it names and the files in the worker folder. Trust the files: no verdict file means no verdict yet, so wait again.
- You decide every next step by that skill's steps and record it in its ledger. The workers count nothing.
- Never send anything to the orchestrator's pane (yours), and never tell a worker to: herdr submits the line together with whatever the user has half-typed there.
