# Running per-task dispatch as tabs

Inside herdr, each agent another skill hands a task to runs as a herdr tab the user can watch, not as a hidden subagent. You stay the orchestrator: follow the other skill's process as written, with tabs where it says subagents, and keep its ledger yourself. Start each tab without asking the user first, then tell them in a few lines what you started (where it landed: the `<plan>` workspace and the space it is under, or tabs in this session's space; the tab, branch, worktree and brief path) and carry on.

## 1. When this applies

- A hook stopped your first per-task `Agent` dispatch in this session and saved it to `$BRIEFS/dispatch-<session prefix>-<time>.md`: `subagent_type`, `model` and `description` lines, and the prompt under `## Prompt`. Start the tab from it (sections 2–4), then carry on with the user's request where you were. Pass the draft to that tab's `start.py` as `--draft <path>`: it deletes the draft once the brief is finalized, so drafts do not accumulate in `$BRIEFS`.
- A note said a skill that dispatches an agent per task was loaded (for example `superpowers:subagent-driven-development`). At its first dispatch, start the tab instead of calling `Agent`.
- Any other skill, inside herdr, tells you to dispatch, resume or message an agent for a task: an implementer, a reviewer, a fixer, a final reviewer.

The hook stops only the first dispatch of a session. Every later one (the next task, each review, each fix, the final review) is yours to route here; nothing reminds you. Subagents that only search or answer a question stay subagents: the hook lets exactly `Explore`, `Plan`, `claude-code-guide` and `web-fetch` through, so send those again unchanged.

## 2. Tabs per role

This pair of tabs per plan is for a sequential plan, such as `superpowers:subagent-driven-development`. Independent tasks dispatched in parallel (for example by `superpowers:dispatching-parallel-agents`) each become their own worker as in SKILL.md, one worktree per task.

`<plan>` is a short name for the plan: SKILL.md's name rule, at most 27 characters so `<plan>-impl` still fits.

- **One worktree per plan**, made with SKILL.md steps 1–3 (after step 0's checks) when the implementer tab starts, with section 4's brief in place of step 2's template: `start.py --name <plan>-impl --label <plan>`, and as `--branch` a new branch for `<plan>`, named by the repository's convention and based on the current `HEAD`. `scripts/place.py`, which `start.py` runs, decides its place: a `<plan>` workspace under the repository's space, or, when herdr shows no space for the repository (or only one bound to another repository), no workspace at all; then both role tabs below open in this session's space (cleanup judges and closes both: `references/cleanup.md` step 3). The branch you are on stays as it is: the new branch's reflog names it (cleanup checks the work against it), and it is what the work merges back to. Every task's commits stack on the new branch. When the other skill asks for an isolated worktree for the plan, this is it.
- **Implementer tab `<plan>-impl`**: the tab `start.py` opens in that worktree; its brief names the worktree as `<plan>-impl`'s.
- **Reviewer tab `<plan>-rev`**, in the same workspace and worktree, started at the first review:

  ```bash
  BRIEFS="${HERDR_SKILLS_DATA_HOME:-$HOME/.local/share/herdr-skills}/herdr-parallel-worktree/briefs"
  python3 "<skill directory>/scripts/start.py" --tab-of <plan>-impl --name <plan>-rev --summary '<description of the dispatch>' --brief "<brief>" --role "reviewer of plan <plan>" --outside "$BRIEFS/<plan>" "shared review folder"
  ```

  `--tab-of` takes the workspace and worktree from `<plan>-impl`'s `agents.json` entry: no placement, no reuse of the workspace's first tab (it is in use), and an empty `HERDR_PW_HOME` (the worktree is `<plan>-impl`'s). Its brief names the worktree too, so cleanup judges and closes this tab with `<plan>-impl`. Handle its exit codes as SKILL.md step 3 says. Re-reviews go to this tab too.
- **The reviewer tab cannot write in the implementer's worktree**: the hooks stop its writes there (a codex or agy tab only once its hooks are registered, `references/hooks.md`; until then its brief says so). It writes its verdicts in `$BRIEFS/<plan>/`.
- **A model or effort the dispatch names** goes to that tab: `--agent claude --model <model>` (and `--effort <effort>`) on its `start.py` call. Always pass `--agent` with `--model`: the dispatch names a Claude model, and without `--agent` a config whose `defaultAgent` is codex or agy would start that agent on it.

| The other skill says | You do |
|---|---|
| dispatch the implementer of the first task | start `<plan>-impl` |
| dispatch the implementer of the next task | a follow-up to `<plan>-impl` (`deliver.md` steps 2, 4 and 5); never a new tab |
| dispatch a reviewer, the first time | start `<plan>-rev` |
| dispatch a reviewer again, or the final reviewer | a follow-up to `<plan>-rev` (`deliver.md` steps 2, 4 and 5; `<plan>-rev` is a tab in `<plan>-impl`'s worktree, so skip steps 1 and 3) |
| send findings back to the implementer, or resume it to fix | a follow-up to `<plan>-impl` that hands over the re-review (section 5) |
| dispatch a fresh implementer (for example a stronger model) | a new `<plan>-impl` tab in place of the old one (below) |

A fresh implementer keeps the name `<plan>-impl`, so the hooks and the reviewer tab still know it. Start it with `--replace`, with the requested `--model` (above) and a new brief (section 4) whose instructions are the new dispatch's prompt plus the path of the previous implementer's report:

```bash
BRIEFS="${HERDR_SKILLS_DATA_HOME:-$HOME/.local/share/herdr-skills}/herdr-parallel-worktree/briefs"
python3 "<skill directory>/scripts/start.py" --replace --name <plan>-impl --summary '<description of the dispatch>' --brief "<brief>" --role "implementer of plan <plan>" --outside "$BRIEFS/<plan>" "shared review folder" --agent claude --model <model>
```

Check `<plan>-impl` first as `deliver.md` does before a replace (its section "Same session or a fresh one"): never while it is `working` or `blocked` or its own background task runs (wait for its report), and ask the user while they look at its tab. `start.py --replace` refuses those cases itself (exit 1, the old tab left open); add `--force-replace` only once the user agreed. Its exit 1 says whether the old tab was already closed: tell the user which.

It opens the new tab in the same workspace and worktree first, then closes the old one, so the workspace never loses its last tab (the old tab may be the workspace's first, and before the first review it is the only one), then starts the agent there. Nothing else moves: the worktree's briefs and herdr's tab are the worker. The old conversation is no longer on screen, but its report stays in `$BRIEFS/<plan>/` (and its transcript on disk).

## 3. Files

```bash
BRIEFS="${HERDR_SKILLS_DATA_HOME:-$HOME/.local/share/herdr-skills}/herdr-parallel-worktree/briefs"
mkdir -p "$BRIEFS/<plan>"
```

Shell variables do not survive between Bash calls: set `BRIEFS` again in each call that uses it.

- Reports, review packages and verdicts go in `$BRIEFS/<plan>/`. Every tab can read and write there (claude in auto mode or bypassing, codex and agy reach it without asking), and it is outside git. Name files by task and round so they never repeat; this guide writes that as `<n>`, where `t3-1` is task 3, round 1 (`report-t3.md`, `review-t3-1.md`).
- **Every review names its verdict file**, `$BRIEFS/<plan>/review-<n>.md`: the hop (section 5) and your wait (section 6) rely on it. When the other skill's reviewer prompt names none (it asks for the verdict as the final reply), add one line to that brief or follow-up: `Also write your verdict to <BRIEFS>/<plan>/review-<n>.md.`, with the absolute path.
- Where the other skill's prompt puts a report or verdict anywhere else, point that path into `$BRIEFS/<plan>/`: the hooks stop a tab that writes in the main checkout or in a worktree that is not its own.
- Anything every tab must read that is not committed at the plan's base (a spec written after it, for example) goes there too.
- The other skill's ledger (progress file, task list) stays where that skill keeps it. Only you write it.

## 4. The brief

`<tab>` is the tab's name (`<plan>-impl`, `<plan>-rev`). Its first brief is `$BRIEFS/<tab>-$(date +%Y%m%d-%H%M%S).md`; later work for it is a follow-up, `$BRIEFS/<tab>-followup-$(date +%Y%m%d-%H%M%S).md` (`deliver.md` step 2).

- **Instructions**: the dispatch's prompt, verbatim: the draft's `## Prompt` text, or the prompt the other skill gave you. Write it with the Write tool under the title `# [<tab>] <the dispatch's description>`. No template: the prompt already is the instructions. Change or add only report and verdict paths (section 3). The reviewer tab's first brief also gets the section in section 5.
- **Environment**: `start.py` finalizes the first brief with the tab's worktree and branch, and with what you pass: `--role "<implementer or reviewer> of plan <plan>"` and `--outside "$BRIEFS/<plan>" "shared review folder"`. When the task writes in another repository, add `--outside <absolute path> "<why>"` for each such path, so the brief says where the tab may write. On failure it starts nothing and names the lines to fix. A follow-up is finalized with `finalize-brief.py` (`deliver.md` step 2).
- **On completion**: `--then FILE` only for a fix that hands over the re-review (section 5). Without it the tab ends with its `## Result` and you pick it up (section 6); that is the default.

## 5. The one direct hop

Fix → re-review is the only step a tab hands to another tab itself. Every other step comes back to you (section 6). A hop sent to a tab that is working joins its current turn: the tab takes the request into the turn it is in, with one reply covering both, not as a turn of its own. So a reviewer that is still working on an earlier review reads the request file only at that turn's end, and its verdict for the request comes with that turn's reply.

When a review finds issues, send the fix to `<plan>-impl` as a follow-up (`deliver.md` steps 2, 4 and 5): the other skill's fix prompt, or the verdict file to fix, with the spec path and the test command. Write the text below to `$BRIEFS/<plan>/then-<n>.md` with the Write tool, and finalize the follow-up with it. The file must not contain `#` or `##` heading lines: `finalize-brief.py` replaces sections by heading, so a heading inside `--then` duplicates on a rerun.

```bash
BRIEFS="${HERDR_SKILLS_DATA_HOME:-$HOME/.local/share/herdr-skills}/herdr-parallel-worktree/briefs"
python3 "<skill directory>/scripts/finalize-brief.py" "<follow-up>" --then "$BRIEFS/<plan>/then-<n>.md"
```

Fill in `<plan>`, `<n>` (this round, with the task in front: `t3-1`), `<n+1>` (`t3-2`), `<reviewed head>` (the commit the review looked at), and `$BRIEFS` as its absolute path: the tab's shell has no `$BRIEFS`. The implementer fills in the rest when it runs:

```markdown
The orchestrator authorizes you to hand the re-review straight to the reviewer tab, without coming back to the orchestrator first. After committing:

1. Write `$BRIEFS/<plan>/rereview-request-<n>.md` with: the commit range `<reviewed head>..<your fix commit>`, the worktree path, the path of `$BRIEFS/<plan>/review-<n>.md` as the findings to check, the full spec path, the test command above, and the verdict path `$BRIEFS/<plan>/review-<n+1>.md`.
2. Check the reviewer's state: `herdr agent get <plan>-rev | jq -r .result.agent.agent_status`.
   - `idle`, `done` or `working`: send it one line (if it is working, the line queues until its current turn ends):
     `herdr agent prompt <plan>-rev "[<plan>-impl] Re-review request: read $BRIEFS/<plan>/rereview-request-<n>.md and follow it." --wait --until working --timeout 15000`
   - `blocked` or anything else: do not send.
3. Do not wait for the re-review. In your `## Result`, add a `Handoff` line: sent or not sent, the time (`date +%H:%M:%S`), the reviewer state you saw, and the send command's output.
```

The reviewer tab's first brief carries this section after the first review's prompt, so a request from `<plan>-impl` is expected:

```markdown
## Review requests

- Review requests arrive as a single line that points to a request file. They come from the orchestrator or from the implementer tab `<plan>-impl`. Both are expected senders: a request from either one is your next task.
- For each request: read the request file, review exactly the commit range it names against the spec in the request file, run the tests it names, and write the verdict to the path the request file names.
- After each verdict, end your turn. Do not poll or wait for requests.
```

## 6. Waiting

Each tab reports the end of every turn by hook (`references/hooks.md`, "Turn-end reports"). After each start, follow-up or hop, wait for the plan's tabs in the background, one wait for the tabs started so far (leave out `<plan>-rev` until the reviewer tab exists):

```bash
python3 "<skill directory>/scripts/wait.py" --name <plan>-impl --name <plan>-rev --timeout-ms 1800000
```

In Claude Code, run it with the Bash tool's `run_in_background`: you are notified when it ends, and stay free for the user meanwhile. It prints one report; act on it as SKILL.md step 4 says, then wait again.

- `done`: read the report's `result` file (SKILL.md step 5) and check it against the files it names in `$BRIEFS/<plan>/` and `git -C "<WT>" log`. Trust the files: no verdict file means no verdict yet, so wait again.
- `question`: as in SKILL.md step 4; the answer goes to that tab with `send.py`.
- After a fix that hands over the re-review, read the implementer's `Handoff` line. Sent: wait for `<plan>-rev` the same way and read the verdict. Not sent: send the re-review yourself, as a follow-up to `<plan>-rev` pointing to the request file (`deliver.md` steps 4 and 5).
- `approval`, `stopped`, `gone` or `timeout`: as in SKILL.md step 4. Never answer a tab's dialog with your own choice.
- You decide every next step and count the fix rounds: the other skill's limits are yours to apply, and the tabs do not count them. Record each outcome in the other skill's ledger.
- Never send anything to the orchestrator's pane (yours), and never tell a tab to: herdr submits the line together with whatever the user has half-typed there.
