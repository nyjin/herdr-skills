# herdr-parallel-worktree: trim by usage, one way to start, send and wait, workers that report back — design

- Date: 2026-12-06
- Base: `9a1ce3a`
- Scope: `skills/herdr-parallel-worktree/` (SKILL.md, references, assets, scripts, hooks, tests), `README.md`, `README.ko.md`; outside the repository, the maintainer's own files under `DATA_DIR` (listed in section 5.12)

## 1. Why

The skill's goal has not changed: inside herdr, every task the main session hands to another agent becomes a worker the user can watch in the sidebar, with its own worktree and its own agent. The rules around it stay too: the repository's conventions come first, nothing is asked before workers start, a worker's dialog is never answered for it, nothing is pushed, only the workers the user picks are cleaned up, nothing costs anything outside herdr, and hooks judge actions, not wording.

What changed is the evidence. Between 2026-10-01 and 2026-12-06 the skill started 173 workers (`runs.json`), wrote 318 first briefs and 256 follow-ups, and ran 34 dispatch plans. Reading the 8,282 session transcripts of that period (sessions inside this repository, which develop the skill, left out) shows three things:

1. Several hooks and documented paths were never used, or fired only on false positives (section 3.1).
2. The text and the scripts drifted apart in places no test pins (section 3.2).
3. In practice the skill's steps 1–3 and its waiting were replaced by hand-made wrappers: `launch_worker.sh` appears in 125 commands and recorded 65 workers, `wait_done.sh` appears in 71 commands. The wrappers diverged from the skill (section 3.3).

This design trims what is unused, fixes the drift, and replaces the long step-by-step prose with scripts the orchestrator calls, so there is one way to start a worker, one way to send it work and one way to wait for it. Workers also gain the ability to report back by hook instead of being watched by screen scraping.

## 2. Decisions (the user's, 2026-12-06)

1. Clean up everything not in use today.
2. Whose use decides: keep the default install path working for other users (the skill is published); move what this user does not use out of SKILL.md into reference files.
3. Remove the hooks that never caught anything real (Bash change detection, the `/skill` prompt note); fix the false positives (read-only detached checkouts, `web-fetch`, the handoff note); keep the write guard.
4. Fold the hand-made wrappers into the skill as scripts, and shorten steps 1–3 to calls of those scripts.
5. Rarely used paths (EnterWorktree sidebar registration, resume, template changes, `dispatchSkills`) leave SKILL.md; delete them when not needed.
6. Remove unused phrases from briefs too.
7. Worker model, effort and agent: the orchestrator passes them, because it knows the task. Defaults per agent are configurable (arguments, model, effort); a value the orchestrator passes replaces the default.
8. Permission defaults must not bypass safety: claude `--permission-mode auto`, codex `--approve-for-me`. Add `agy` (Antigravity CLI) with matching options.
9. The maintainer's own config keeps bypassing: claude `--dangerously-skip-permissions`, codex `--yolo`, agy its matching option (`--dangerously-skip-permissions`).
10. Workers report to the orchestrator by hook when a turn ends: finished, a question, or stopped without finishing. Questions go to the orchestrator, not left in the worker's pane. Where a hook is not possible, the brief's instructions do it instead.
11. Codex hooks that need trusting once are fine. agy hooks go in agy's user-level `hooks.json`, registered once (not a file in each worktree).
12. The orchestrator can give a worker a predefined command with parameters (for example "wrap up"), the instructions kept in a predefined file.
13. Whether to send instructions inline or as a file path is decided by measured cost (content size, the receiver's context); the guidance states the direction and the numbers, not a rigid threshold.
14. (2026-12-07) codex and agy workers get the same guards as claude workers, by their own hooks (5.14), designed on minimal measurements.
15. (2026-12-12) agy's folder trust: the start script adds the worktree it has just made to agy's `trustedWorkspaces` before starting an agy worker there, and cleanup takes that entry out again. The maintainer's agy model is Gemini 4 Neon (medium).
16. (2026-12-12) The guards become two rules, each with one short message written at the level a model needs, because they fire rarely; the other-repository check goes (5.15).
17. (2026-12-12) Remove the handoff note after an `Agent`/`Task` call: with `Agent` launched asynchronously it never fires, and the block's own first line already says what to do (5.16).
18. (2026-12-12) `start.py` refuses to run inside a worker (5.16).
19. (2026-12-12) Remove what decision 2 kept for other users and nobody here uses: `runs.py copy-ignored` (the scan still lists the ignored files a worktree takes with it), the brief template lookup and changes (only the skill's `assets/brief-template.md`), the `dispatchSkills` and legacy `workerArgs` config keys (an old config holding one fails with the unknown-key error naming it), and `agents.py argv --first-line` (5.17).
20. (2026-12-12) The skill keeps no session state: find a worker's session when it is needed (Q28), and remove the code that records sessions in `runs.json` (Q31). "This is a herdr skill: ask herdr's status first, and run the final check (looking in the agent's session store) only when the worker is idle or done. Keep it minimal." Old settings are not carried over (Q32): old `runs.json` session fields get no migration; they are ignored (5.18).

## 3. Evidence

### 3.1 Use, outside this repository's own sessions

| Part | Use | Last |
|---|---|---|
| `worker-pane.py` | 191 calls / 11 sessions | 12-06 |
| `place.py` worktree / where / reopen | 46 / 47 / 2 | 12-06 |
| `finalize-brief.py` (`--outside` 115, `--workdir` 44, `--then` 12 briefs) | 354 calls / 15 sessions | 12-06 |
| `runs.py` add / scan / mark-cleaned / show / relocate / root / mark-open / copy-ignored | 74 / 131 / 108 / 22 / 47 / 10 / 4 / 0 | — |
| `herdr agent prompt` (follow-ups) | 571 / 12 sessions; 256 follow-up briefs against 318 first briefs | 12-06 |
| `dispatch.md` tabs per plan | 34 plan folders; re-review hop 12 times | 12-01 |
| `resume.md` | read in 2 sessions | 11-30 |
| `copy-ignored` (added 12-01), first-tab reuse (added 12-06) | too new to judge | — |
| Brief template changes, `dispatchSkills` | never: no user or repository template exists; the key was never set | — |

| Hook | Fired | What it caught |
|---|---|---|
| SessionStart role | main 77 sessions, workers 256 | core |
| First dispatch stop | 8 | 3 `web-fetch`, 4 analysis or review, 1 writer |
| Handoff note after every `Agent` call | 515 injections / 15 sessions | subagents returned 13 handoff blocks in all, the last on 11-21 |
| Subagent stop (`deny_sub`) | 18 | 10 an eval harness, 5 read-only `--detach` checkouts the main session may make, 1 a write into a worker's worktree, 2 development or scanner noise |
| Bash change detection (`observe.py`) | 2 | both on read-only commands (`cat`, `sed`): no true positive |
| Write guard (worker write, not-your-worktree, undeclared repository) | 0 | — |
| Main `git worktree add` / isolated `Agent` / worker creating a worktree | 1 / 0 / 0 | — |
| EnterWorktree sidebar registration | 2 (10-25, 11-02) | — |
| UserPromptSubmit `/skill` note | 0 | the 5 dispatch-skill notes all came from the `Skill` tool path |

Brief phrases (318 first, 256 follow-up briefs): `{{branch}}` and `{{base}}` placeholders 0; the template's default steps 0; the embedded-instruction removal 0 (9 `-ref.md` files). Used: title `# [name]` 565, Goal 189, Rules 144, Steps 111, References 80, Environment lines, the closing paragraph, Review requests 13, On completion 12, `Assumption:` 11.

### 3.2 Drift no test pins

1. SKILL.md step 5 routes handoffs "asking the user once for all of them"; step 0 starts handed-off work "without a question first", and Never forbids asking before workers start (a leftover of the 2026-10-04 design's single confirmation).
2. `references/dispatch.md` §7 says the fresh-implementer swap "has not been run live"; it ran about 43 times in three repositories from 11-15 (closing the old tab first; the document now opens the new one first, which the first-tab reuse needs).
3. `references/dispatch.md` §1 says research subagents stay subagents; the code exempts only `Explore`, `Plan` and `claude-code-guide`, so `web-fetch` was stopped 3 times.
4. SKILL.md "step 3 exports it" and `route.py`'s docstring ("exported", "pointed at EnterWorktree") describe an older design.
5. Three `dispatch-*.md` drafts remain although the guide says to delete them.

Documents against script arguments do not drift: `test_*_calls_in_docs_exist` pins them, and the hooks registered in `~/.claude/settings.json` match `manage.py`.

### 3.3 Practice against the skill

- `launch_worker.sh` (kb-skills, 11-08 to 12-06) replaced steps 1–3. It skipped `place.py` and fell back to `herdr worktree create --cwd`, which Never forbids; copied the brief into the worktree; passed no `--summary` (65 records without one); hard-coded `--from-branch master` and `--placement workspace`; did not reuse the first tab; and chose model and effort per stage from `stage-models.json` (launches by stage: review 10, collect 7, code 6, design 2, final 2, judge 2), with Codex for one stage.
- `wait_done.sh`, `wait_followup.sh`, `watch_rebuild.sh` and `watch_weekly.sh` exist because `herdr agent wait` returns `idle` while a worker's background shell still runs or after a usage limit stopped it. They read Claude Code's screen (`Result`, `✻ … done`, `still running`) and the user's own status line (`Weekly NN%`), and send `wrap up` and `continue` lines.
- Worker dialogs were answered with `pane send-keys` twice, both right after the user approved in so many words; the skill has no words for relaying the user's answer.

### 3.4 Measured for this design

| What | Result |
|---|---|
| Follow-up brief size (256 files) | p10 1,160 B, p50 2,704 B, p90 4,718 B (about 300–1,500 tokens) |
| The extra turn a worker spends reading a pointed-to file (80 follow-ups) | it re-reads the whole context: p10 81,667, p50 280,595, p90 605,161 tokens, plus about 130 output tokens |
| `herdr agent prompt` with one line | 150, 400 and 800 characters arrive as a plain user message; 1,600 arrives wrapped in `<pasted_content>` |
| `herdr agent prompt` with several lines | 219 B (5 lines) and 3.7 KB (27 lines) arrive wrapped in `<pasted_content>` |
| A message that is nothing but pasted content | Claude haiku followed it 3 of 3 times (5 lines, 27 lines, 3 KB one line). The old finding ("sometimes refused") was on an older Claude Code |
| `claude` (2.1.337) | `--permission-mode` accepts `auto`; `--settings` takes a settings file for this session; `--model`, `--effort` |
| `codex` 0.173.0 | `--approve-for-me` routes approvals to automatic review in the workspace-write sandbox; `-m`; `-c model_reasoning_effort=…`; `hooks` feature stable and on; hooks need persisted trust (`--dangerously-bypass-hook-trust` is marked dangerous) |
| `agy` 1.5.25 | `--model`, `--effort` (low to max), `--mode` (`accept-edits`, `auto`, `plan`), `--dangerously-skip-permissions`, `-i` (initial prompt, interactive); `--settings` rejects hooks (`unknown setting "hooks"`); `--mode auto` printed "not available for this account; continuing in the default mode" |
| agy hooks | read from `~/.gemini/config/hooks.json` and `<workspace>/.agents/hooks.json` (named groups of events). In a probe, `SessionStart`, `PostInvocation` and `Stop` fired; `Stop` input has `terminationReason`, `error`, `fullyIdle`, `transcriptPath`; the transcript JSONL holds the final reply (`PLANNER_RESPONSE`, `content`); `HERDR_PW_WORKER` from the environment reaches the hook process; arguments on the hook command work |
| agy guards (probe, 2026-12-07) | `PreToolUse` input `toolCall: {name, args, id}`: `write_file {Path, Content, Overwrite}`, `edit_file {Path, Target, Replacement}`, `run_command {CommandLine}`; every hook input also carries `lastUserInput` (the whole prompt), so a check must read the tool's arguments only. `{"decision": "deny", "reason": …}` on exit 0 blocked exactly that call and the model saw "tool call denied by pre-tool hook: <reason>". `SessionStart` output reached the model in none of three forms (`additional_context`, `hookSpecificOutput.additionalContext`, plain text) |
| codex hooks (docs, and a probe on 2026-12-07 with `-c` hooks and `--dangerously-bypass-hook-trust` for that one run) | read from `~/.codex/hooks.json` (a standalone file; also `[hooks]` in `config.toml`, and trusted project `.codex/hooks.json`); the same JSON shapes as Claude Code. `PreToolUse` input: `tool_name` `Bash` with `tool_input.command`, or `apply_patch` with the patch text in `tool_input.command` (`*** Add File: allowed.txt`, paths relative to `cwd`); matcher `Edit`/`Write` also match `apply_patch`. `hookSpecificOutput.permissionDecision: "deny"` blocked exactly that call, and the model saw the reason. `SessionStart` `hookSpecificOutput.additionalContext` reached the model. `Stop` input has `last_assistant_message`, `session_id`, `transcript_path`. `Interrupt` exists. `HERDR_PW_WORKER` reaches the hook. Trust is recorded against the hash of the hook definition and given once in `/hooks`; a changed definition needs trust again |
| claude probe (2026-12-07, haiku, `-p`) | `--permission-mode auto` ran without a warning or prompt. PostToolUse `Agent` input: `tool_response` is an object holding both the reply (`handbackReport.text`) and the prompt that was sent (`prompt`) |
| codex under `--yolo` (probe, 2026-12-07) | `PreToolUse` deny still blocked both an `apply_patch` write and a shell write (`printf b > blocked.txt`) |
| herdr and codex records | of 9 `runs.json` records without an agent, one is a codex worker (`hko-s14-codex`), with no session reference either |
| herdr | `agent start --kind` accepts `claude`, `codex`, `agy` |
| Gemini 4 tiers | Carbon for deep, long work; Neon in between; Hydrogen for fast everyday work; Argon retired 2026-11-30 |

What this says about delivery: a pointed-to file's content enters the worker's context either way, and the pointer adds a turn that re-reads the whole context. For a worker in the middle of its task (median context 280k tokens, read from cache at about a tenth of the input price) that turn costs about 28k input-token equivalents, 20–30 times the median follow-up itself. The orchestrator spends the same output tokens whether it writes the content into a file or into the message.

## 4. Approaches

| Question | Considered | Picked, and why |
|---|---|---|
| How a worker reports back | (a) a hook writes an event file and the orchestrator waits on it in the background; (b) a hook sends a line into the orchestrator's pane; (c) herdr's agent status alone | (a). (b) is ruled out: herdr submits the line together with whatever the user has half-typed in that pane (tested). (c) cannot tell finished from a question from stopped |
| Where agy's hook lives | user-level `hooks.json` once; a `.agents/hooks.json` written into each worktree | user-level (decision 11). A per-worktree file can be committed, collides with a repository's own file, waits on agy's folder trust in interactive mode, and has nowhere to go for a worker without a worktree |
| Inline or file | always a file (today); by measured cost | by measured cost (decision 13, section 3.4) |
| Model and effort | a stage table in the skill; values from the orchestrator over per-agent defaults | the latter (decision 7). Which model suits which kind of work is the user's rule (their CLAUDE.md), not the skill's |
| The wrappers | keep them personal; fix them to follow the skill; fold them into the skill | fold in (decision 4): 125 commands through the wrapper (65 recorded workers) show the prose was too long to follow by hand |

## 5. Design

### 5.1 Remove

- **Bash change detection**: `scripts/hooks/observe.py`, the `post-tool-use-bash` and `post-tool-use-failure` paths in `route.py`, their `manage.py` entries (PostToolUse `Bash`, PostToolUseFailure `Bash`), `tests/test_observe.py` and the parts of `test_route.py`, `live_hooks.py` and `hook_cost.py` that cover them.
- **The `/skill` prompt note**: the UserPromptSubmit entry, `route.py`'s `user-prompt-submit` path and `slash_skill`. The `Skill`-tool note stays (it fired 5 times).
- **EnterWorktree and ExitWorktree sidebar registration**: `register`, `note_entered`, the `EnterWorktree|ExitWorktree` part of the PostToolUse matcher, their tests, and the sentences about it in SKILL.md, `DENY_MAIN_BASH` ("and the sidebar shows it") and the READMEs. `EnterWorktree` itself keeps working as Claude Code makes it.
- **Brief phrases**: the `{{branch}}` and `{{base}}` placeholders (template comment, `brief-filling.md` table) and the template's default steps.
- **`dispatch.md` §7**: the fresh-implementer bullet. The two other "not verified" bullets move to this document (section 6); skill text carries no test status.
- An old install's registered entries for removed hooks keep calling `route.py` with arguments it no longer knows; `route.py` exits 0 on unknown arguments, so they cost a python start until the user runs `manage.py on`, which replaces them. Check that `strip_ours` removes them.

### 5.2 Move out of SKILL.md

- The Hooks section's account of how each hook works goes to `references/hooks.md`. SKILL.md keeps what the orchestrator does when a hook sends it here, that installing hooks was the user's choice, and the `manage.py` commands.
- Configuration details (the first-run notice, `dispatchSkills`, template lookup and changes) go to `references/config.schema.json` descriptions and `references/brief-filling.md`. `dispatchSkills` keeps working: a config that sets it must not turn invalid (decision 2). (Decision 19 removes `dispatchSkills` and template lookup and changes, 5.17.)
- Resume becomes a one-line pointer to `references/resume.md`.
- The four copies of the `--add-dir` explanation become code in the start script (5.7) and one sentence in `references/hooks.md` or the script's docstring.
- Never keeps one line per rule; the explanations stay in the step that applies them.
- Kept although rarely used, as the default path for others or too new to judge (template changes and `copy-ignored` removed later, decision 19): template changes, `copy-ignored`, first-tab reuse, the embedded-instruction check on pasted text, the three worktree-creation guards and the write guard.

### 5.3 Hook fixes

- A detached `git worktree add` (a checkout for reading) passes for subagents and workers as it already does for the main session: reuse `makes_branch` for every caller.
- `READ_ONLY_AGENTS` gains `web-fetch`. `dispatch.md` §1 names exactly the exempt types, and a test pins that list to the constant.
- The handoff note after an `Agent` call is added only when the subagent's reply in `tool_response` (measured: `handbackReport.text`) contains `HERDR-HANDOFF`. Not the whole object: it also holds the prompt that was sent, which may mention the block. A background subagent's reply arrives later, outside PostToolUse; its block's own first line already tells the main session to load this skill, so nothing is lost. (Phase 4 removes the note, 5.16.)

### 5.4 Drift fixes (section 3.2)

1. Step 5 routes handoffs exactly as step 0: by `owner:`, without asking; only `main-checkout` is put to the user, in the report. `test_no_pause` covers step 5.
2. The `dispatch.md` §7 change of 5.1.
3. The `web-fetch` fix of 5.3, with the pinned list.
4. "exports" becomes "puts into the tab's environment"; `route.py`'s docstring is rewritten with the removals. A test pins the hook events named in SKILL.md, `references/hooks.md` and the READMEs to `manage.py hook_entries()`.
5. The start script deletes the dispatch draft it was given once the brief is in place (`--draft`), so the rule is kept by code; the three leftover drafts are deleted with the personal files (5.12).
6. Never gains: a dialog answer the user gives may be relayed exactly (`herdr pane send-keys`); an answer of the orchestrator's own choosing never.

### 5.5 Config

```json
{
  "agents": {
    "claude": {"args": ["--permission-mode", "auto"]},
    "codex":  {"args": ["--approve-for-me"]},
    "agy":    {"args": []}
  },
  "defaultAgent": "claude",
  "hooks": "on"
}
```

- Built-in defaults are exactly these. `model` and `effort` are optional per agent; without them the agent starts on its own default. Model names are not built in: they change (Gemini 4 Argon retired on 2026-11-30 while another tool still defaults to it).
- agy's default is no mode option: `--mode auto` is agy's default where the account has it, and elsewhere it only prints a warning (measured).
- A value the orchestrator passes (`--agent`, `--model`, `--effort`) replaces the default for that worker; `--arg` (repeatable) replaces that agent's `args` for this run only.
- `workerArgs` (the old key) is read as `agents.claude.args` when that is absent, so existing configs keep working. `dispatchSkills` and `hooks` are unchanged. (Decision 19 removes `workerArgs` and `dispatchSkills`, 5.17.)
- The first run writes the built-in defaults above, so the user sees what to edit, and the first-run notice says so in a few lines (details in the reference).
- The maintainer's own config, applied after phase 2 (5.12):

  ```json
  {
    "agents": {
      "claude": {"args": ["--dangerously-skip-permissions"], "model": "opus", "effort": "medium"},
      "codex":  {"args": ["--yolo"], "model": "gpt-6.2-sol", "effort": "high"},
      "agy":    {"args": ["--dangerously-skip-permissions"], "model": "gemini-4-neon", "effort": "medium"}
    },
    "defaultAgent": "claude",
    "hooks": "on"
  }
  ```

How each agent is started:

| Agent | herdr `--kind` | Model | Effort | First line | `--add-dir` |
|---|---|---|---|---|---|
| claude | `claude` | `--model M` | `--effort E` | positional | never (live check C4, 2026-12-12: claude asks to trust a folder it has never trusted, and herdr reports that dialog as `idle`; in auto mode it reads the brief without it) |
| codex | `codex` | `-m M` | `-c model_reasoning_effort=E` | positional | never (section 6) |
| agy | `agy` | `--model M` | `--effort E` | `-i LINE` | never: it becomes agy's first workspace (section 6) |

### 5.6 What a worker writes

The closing paragraph (`finalize-brief.py`) keeps its last sentence, which the start script waits for, and changes to: when the work is done, commit and end the final response with a `## Result` heading (change summary, test results, open issues); when a decision is needed before going on, end the turn with a `## Question` heading instead of asking in the pane; do not push or open a pull request. The no-branch variant (`--workdir`) changes the same way. A codex worker gets the worker role from its own `SessionStart` hook, as a claude worker does (5.14). agy's `SessionStart` cannot add context (measured), so `finalize-brief.py --agent agy` writes the worker role paragraph (`route.py`'s `role_worker`) and the `HERDR-HANDOFF` block format into an agy worker's brief. `brief-filling.md`'s "make the worker's first step to ask the user in its own pane" becomes "the worker ends its turn with `## Question`".

### 5.7 The start script

`scripts/start.py` starts every tab the skill opens, so each one gets the same command building and report hooks. Its modes:

- a new worker with a worktree (steps 1–3);
- a worker without a worktree (`--dir`), which is not recorded in `runs.json`, as today;
- another tab in an existing worker's worktree (`--tab-of <worker>`, for a dispatch plan's `<plan>-rev`): no placement, no first-tab reuse, no `runs.py add`;
- a tab that replaces one under the same name (`--replace`, for a fresh `<plan>-impl`): the new tab first, then the old one closed, then `runs.py relocate`.

For an agy worker in a worktree it has just made, it adds that path to `trustedWorkspaces` in `~/.gemini/antigravity-cli/settings.json` (decision 15: agy asks for every new path, section 6) and records that it did, so `runs.py mark-cleaned` removes exactly that entry. Paths it did not add are never touched.

Every tab it opens is also recorded in a small registry of its own, `DATA_DIR/agents.json` (name, agent, model, effort, pane, session reference, whether report hooks are attached, the result path). `send.py` and `wait.py` read it. `runs.json` keeps its meaning: worktree workers, for cleanup and resume.

In the worktree mode it does:

- Placement: `place.py worktree` (or `place.py where --dir` for a worker without a worktree), never `--cwd`.
- The brief: takes the filled brief and finalizes it once the worktree path is known (`--role`, `--outside`, `--then` passed through; `--workdir` for a worker without a worktree), then deletes `--draft` if given.
- The tab: `worker-pane.py` with the first-tab reuse.
- The screen: prints the brief in the tab and waits for its last line, as today.
- The agent: builds the command from config defaults and the orchestrator's values (5.5), with no `--add-dir` for any agent, attaches the report hooks (5.8), and runs `herdr agent start` with the one-line instruction.
- After start: assigns the name on `timeout`, retries `agent_pane_busy` up to three times, and on `blocked` or `agent_not_ready` returns the screen excerpt and exits with a distinct code: it never answers a dialog.
- Records the worker with `runs.py add`: `--summary` is required, `--from-branch` is worked out from the source checkout when not given, and the agent kind, model and effort are recorded.
- Prints one JSON object with everything the report after start needs (placement and why, tab, plugins that reacted, branch, base, worktree, brief, agent, model, effort, status).

Resume keeps its own reference but builds the agent command through the same code (`agents.py argv`, which also arms a resumed worker's reports), so its arguments are decided in one place.

### 5.8 Worker reports

- `scripts/hooks/report.py --agent claude|codex|agy` runs when a worker's turn ends. It does nothing unless `HERDR_PW_WORKER` is set. It finds the turn's last reply (claude: the hook input or `transcript_path`; codex: its hook input, section 6; agy: `transcriptPath`, the last `PLANNER_RESPONSE`), and classifies it: a `## Result` heading means `done`, `## Question` means `question`, neither means `stopped` (with agy's `terminationReason` and `error`, or what the agent reports). It writes the reply to `DATA_DIR/results/<name>-<time>.md` and an event `DATA_DIR/events/<name>-<time>.json`: name, agent, kind, time, result path, a short excerpt, session reference.
- Turns that end without `Stop`: in Claude Code 2.1.337 `StopFailure` fires instead of `Stop` when an API error ends the turn (`rate_limit`, `overloaded`, `authentication_failed`, …), and `Interrupt` when the turn is interrupted. `StopFailure` also goes to `report.py` and becomes `stopped` with its reason; an interrupted turn wakes nobody (the user did it). The codex and agy equivalents are measured in phase 2 (agy's `Stop` already carries `terminationReason` and `error`).
- The user's own conversation in a worker's tab ends turns without `## Result` or `## Question`. A `stopped` that ends while the user is viewing that worker's tab (herdr's `focused`) is recorded but does not wake the orchestrator.
- On `stopped`, the orchestrator tells the user in one line what stopped it and keeps waiting. It sends `continue` only when the user says so or it is already settled (for example a usage limit the user said to wait out); waiting for a limit to reset stays in the personal `watch_*` scripts.
- Only the worker's own agent reports. A claude worker may start agy or codex as a subprocess (the antigravity and codex plugins do), and the subprocess inherits `HERDR_PW_WORKER`. So `report.py` records only when its `--agent` matches the agent recorded for that worker and, once herdr has reported the worker's session reference, the hook input's session matches it (before that, it passes: the first report must not be lost). A nested `claude -p` never reports: the hooks reach the worker's claude through its own `--settings`. Whether codex's and agy's hook input carries a session reference is measured in phase 2.
- A turn that ends while the worker's own background work still runs must not wake the orchestrator as `stopped` when the worker will wake itself: a turn without `## Result` or `## Question` and with running background tasks is not reported (section 6). A turn with either heading is reported whatever still runs: a server the worker left running would never wake it (final review of phase 3).
- Attaching the hooks:
  - claude: the start script passes `--settings <file>` with a `Stop` hook to `report.py` and a `PreToolUse` hook on `AskUserQuestion` that denies it with "write `## Question` and end your turn". The user's global settings are not touched.
  - codex: entries in `~/.codex/hooks.json` (a standalone file; `config.toml` is not touched), trusted once in `/hooks`. Trust follows the hook definition's hash, so the registered command must stay the same across skill updates: it names the installed skill directory and `route.py`/`report.py` with fixed arguments, never a version.
  - agy: one named group `herdr-parallel-worktree` in `~/.gemini/config/hooks.json`.
  - codex and agy entries are added by a `manage.py` command of their own, per agent (backup first, the user told before it edits that file, as for `~/.claude/settings.json`), run once when that agent is first used as a worker; `remove` takes the skill's entries out of all three files. They cost nothing outside a worker.
  - The config's `hooks` switch keeps its meaning, the routing hooks; report hooks do not depend on it, because `wait.py` needs them.
- Registered is not live: codex skips an untrusted or changed hook without failing, and any agent may skip a hook it cannot run. So every agent's `SessionStart` hook (claude through `--settings`, codex and agy through their registered entries; agy's fired in the probe although it adds no context) writes a start marker with the session reference into `agents.json`. The start script waits a few seconds for it. The marker also gives the session reference herdr may not report (codex, section 3.4).
- Where the marker does not arrive (hooks not registered, not trusted, or skipped), the start script still starts the worker, finalizes the brief with one more line telling the worker to write its `## Result` or `## Question` section to the result path itself, sends that line as a follow-up if the brief was already finalized without it, and the report after start says which reports and guards are missing and how to register or trust them. The worker is not refused: nothing is asked before workers start (decision of 2026-10-13), and the user sees the gap at once.
- Approval dialogs are not hooked per agent: herdr's `blocked` status already covers every agent. The wait script reports it; the orchestrator tells the user and never answers.
- The orchestrator answers a worker's question when the answer is already settled (by the user, the brief, the repository); otherwise it asks the user, then delivers the answer (5.10).

### 5.9 The wait script

`scripts/wait.py --name <worker> … [--timeout MS]` waits until a new event arrives for any named worker, a named worker turns `blocked`, or its agent is gone, then prints that one event as JSON and exits. The orchestrator runs it in the background (Claude Code's Bash `run_in_background`), so it is notified when it ends and stays free for the user meanwhile; one wait covers all of a run's workers. Events are marked as seen so the next wait does not return them again. For a worker whose agent has no hooks, the wait watches the result path the brief names. It replaces `herdr agent wait` in steps 4 and 5, `dispatch.md` §6, `deliver.md` §4, `wait_done.sh` and `wait_followup.sh`. Step 5 reads the result file instead of the screen.

### 5.10 Sending work and commands

`scripts/send.py --name <worker> (--text TEXT | --file PATH | --command NAME [--param KEY=VALUE]…)`:

- waits while the worker is `working` (a line sent to a working worker queues, tested), refuses while it is `blocked` and says so;
- `--text` sends the text as given; `--file` sends `[<name>] Follow-up: read <path> and follow it.`;
- `--command` loads `<NAME>.md` from `$CHECKOUT/.claude/herdr-commands/`, then `DATA_DIR/commands/`, then the skill's `assets/commands/`, fills `{{key}}` from `--param`, and sends the result inline;
- reports what it sent, its size, and the receiver's last known context size when it can read it (claude and agy transcripts carry token counts), so the orchestrator chooses on numbers.

The skill ships two commands, the ones in use: `wrap-up` (finish the task in progress, start nothing new, commit, update the ledger, stop with a partial `## Result` that says where to resume; parameter `reason`) and `continue` (check the run's state and carry on from where it stopped).

The guidance (SKILL.md, short; `deliver.md`) states the direction with the numbers of section 3.4, not a threshold:

- What drives the cost is the receiver's context at that moment, not the file size: a pointer adds a turn that re-reads the whole context (median 280k tokens for a worker mid-task), while the content enters the context either way.
- So instructions a working worker must act on now go inline. Text over about 800–1,600 characters, or on several lines, arrives as pasted content; it was followed, but check it with the worker models in phase 2 before relying on it.
- A file fits when the receiver's context is still small (the first brief, which is also printed for the user and kept on record), when the worker may need only part of the material (references), and when the text must survive for later (resume, audit).

### 5.11 SKILL.md after

Steps 0 (preconditions, `ROOT` and `CHECKOUT`, uncommitted changes, conventions, receiving a handoff, no questions before start), 1 (decide name, branch, path, agent, model, effort, write the brief), 2 (`start.py`), 3 (the report after start, with the cleanable list), 4 (`wait.py` in the background), 5 (read the result file, route handoffs), 6 (cleanup and resume pointers), a worker without a worktree (the same `start.py` with `--dir`), and Never. Delivery and commands point to `send.py`. The description stays within its current meaning; the token budget it already has is not raised.

### 5.12 The maintainer's files, after phase 2

With the user's go-ahead, once phase 2 is installed (the maintainer's install is a symlink to this checkout):

- Delete `DATA_DIR/orchestrator/launch_worker.sh`, `wait_done.sh`, `wait_followup.sh`, `stage-models.json`, their five `.bak` files, and the three leftover `briefs/dispatch-*.md` drafts.
- Change `watch_weekly.sh` and `watch_rebuild.sh` to send `wrap-up` and `continue` through `send.py` (they stay personal: they read the user's own status line). `wait_full_suite_slot.sh` stays as it is (kb-skills only).
- Rewrite `config.json` to 5.5's personal config, and register the codex and agy report hooks.
- The data folder (decision of 2026-12-12): `briefs/` holds 1.1 GB in 640 entries and `reports/` 1.4 GB in 63 (the kb-skills orchestrator's own result copies, which `results/` replaces). Show the cleaned workers' brief folders and `reports/` with their sizes, and delete only what the user picks: they hold kb-skills work products. Move `orchestrator/duckdb-standin/` (a kb-skills duckdb shim) out to kb-skills. The skill gets no automatic pruning: no use showed a need for it.

### 5.13 Compatibility and release

Phase 1 removes behaviour (three hooks): its commit is `feat!` with a `BREAKING CHANGE` footer, so CI publishes v1.0.0. Phase 2 is `feat`. Old configs keep working (`workerArgs`, `dispatchSkills`; both removed in phase 4, 5.17), and old hook registrations exit quietly until `manage.py on` refreshes them.

### 5.14 Guards for codex and agy workers

A codex or agy worker is held to the same rules as a claude worker: it creates no worktree and starts no worker, and it writes nowhere another session works (another worker's worktree, a main checkout other than its own) (phase 4 removes the other-repository check, 5.15). The rules stay in `route.py` and `owners.py`; what is new is reading each agent's hook input and answering in its format.

| | claude | codex | agy |
|---|---|---|---|
| Where the hooks are registered | `~/.claude/settings.json` (`manage.py on`, as today) | `~/.codex/hooks.json` (the per-agent `manage.py` command of 5.8) | `~/.gemini/config/hooks.json`, group `herdr-parallel-worktree` (the same command) |
| Shell command | `Bash` `tool_input.command` | `Bash` `tool_input.command` | `run_command` `toolCall.args.CommandLine` |
| File writes | `Write`/`Edit`/`MultiEdit`/`NotebookEdit` path | `apply_patch`: the paths in `*** Add File:`, `*** Update File:`, `*** Delete File:` and `*** Move to:` lines, relative to `cwd` | `write_file`, `edit_file` `toolCall.args.Path` |
| Deny | `hookSpecificOutput.permissionDecision: "deny"` | the same | `{"decision": "deny", "reason": …}`, exit 0 |
| Worker role at start | `SessionStart` context | `SessionStart` `hookSpecificOutput.additionalContext` | the brief (5.6): its `SessionStart` adds no context |
| Turn end (5.8) | `Stop`, `StopFailure` | `Stop` (`last_assistant_message`) | `Stop` (`transcriptPath`, `terminationReason`, `error`) |

- `route.py` takes `--agent codex|agy` and turns that agent's input into the event shape it already judges (a shell command, or the paths a write touches), then writes the denial in that agent's format. The deny texts are claude's, `HERDR-HANDOFF` block included (shortened in 5.15): both agents showed the reason to the model.
- Only the worker rules are ported: every call in a codex or agy worker is the worker's (codex reports a subagent's calls under the parent session). The main-session and subagent rules stay claude-only: the orchestrator is a claude session.
- These hooks act only when `HERDR_PW_WORKER` is set, and, like the report hook, only for the worker's own agent (5.8), so an agy run started from inside a claude worker is not judged as that worker. Errors give no output: agy fails open on hook errors, and codex continues the call when a hook fails.
- The shell rule needs no new parsing (`git worktree add` in command position, as today). The `apply_patch` paths are new parsing and get tests with recorded inputs.
- Like Claude Code's, these hooks are a guardrail, not a sandbox (codex's own documentation says the same of its tool hooks).

### 5.15 Guards in two rules (phase 4)

The guards fire rarely (section 3.1: the first-dispatch stop 8 times, the subagent stop 18, the main session's `git worktree add` once, the rest never), so they stay, merged into two rules with one short message each, written for the model that reads it.

- **A. The main session hands task work to a worker.** Its first task dispatch from a main checkout (saved as a draft; once per session; read-only agent types pass), a `git worktree add` that makes a branch, and an `Agent` or `Task` with worktree isolation get one message; the dispatch stop adds the draft's path. `EnterWorktree` and detached checkouts pass.
- **B. A worker or subagent stays in its own worktree.** Creating a worktree that makes a branch, and writing where the owner is not itself (another worker's worktree, a worktree it shares as a tab under another name included; a linked worktree nobody owns; the main checkout, which a main-session subagent may still write), get one message naming what was stopped and its owner, then the `HERDR-HANDOFF` block: a worker puts it in its `## Result`, a subagent at the end of its reply. codex and agy workers get the same rule (5.14).
- **Removed: the other-repository check.** It never fired, and it alone reread the worker's briefs. A worker's write into another repository is no longer checked; its role text still says not to. `finalize-brief.py --outside` still writes `- Outside path:` lines for the worker to read; paths outside git stay free.
- A message says what was stopped, whose it is and what to do next, with "do not retry another way" and "do not ask to bypass this" as a clause each. The handoff block keeps its fields; its preamble is one line.
- Unchanged: which calls are judged and how, the role texts, the report hooks.
- Tests assert decisions and what the model or the main session relies on, not wording; one test pins the length limits: each guard text before the block at most 400 characters with a 100-character path in it, and the block template at most 330 (a write denial's block adds its `repo:` path and owner). `live_hooks.py`, run by hand, checks that a model still acts on the short messages.
- `feat!`, since a check is removed. v2.0.0 carries this branch's removals (5.15–5.17); presets (section 11), being an addition, would ship later as a minor release.

### 5.16 No handoff note; start.py refuses inside a worker (phase 4)

- **Removed: the note after an `Agent`/`Task` call** (5.3). Measured 2026-12-12: Claude Code 2.1.346 launches `Agent` asynchronously in `-p` runs (`tool_response` is `{"isAsync": true, "status": "async_launched"}`, no reply), so the note never fires there, and the block's own first line already tells the main session what to do. `route.py`'s PostToolUse answers only `Skill`; `manage.py` registers PostToolUse for `Skill` only. An old install's `Agent`/`Task` entry still reaches `route.py post-tool-use` and gets no output until `manage.py on` replaces it. `feat!`.
- **`start.py` refuses to run inside a worker.** With `HERDR_PW_WORKER` set it exits non-zero before anything is made, with one line telling the worker to put a `HERDR-HANDOFF` block in its `## Result`. Evidence: `live_skill.py` S2 (`HERDR_PW_WORKER=w1`, sonnet) went on to run the start scripts, and `route.py` guards only `git worktree add`. SKILL.md's worker check keeps a sentence or two and drops its bash snippet. `fix`.
- `live_skill.py`'s detectors look for the calls the skill now documents (`start.py`, `send.py`, and resume's `place.py`, `worker-pane.py` and `herdr agent start`), not phase 1's alone (drift from phase 2).

### 5.17 Removing what nobody here uses (phase 4)

Decision 2 kept these for other users; decision 19 removes them, with their tests and every text that describes them.

- `runs.py copy-ignored`, with its plan, backup and copy helpers. The scan's `ignored` listing stays: the cleanup list still says which ignored files go with each worktree. `cleanup.md` loses the copy question and its section.
- The brief template lookup and changes: only the skill's `assets/brief-template.md` is used. The repository template (`$CHECKOUT/.claude/herdr-brief-template.md`), the user template (`$DATA_DIR/brief-template.md`), `brief-filling.md`'s sections on picking and changing the template, the start report's `Template:` line and the first-run notice's template sentence go. Placeholders other than the default template's need no handling.
- The `dispatchSkills` config key: `route.py` uses its built-in list.
- The legacy `workerArgs` config key.
- `agents.py argv --first-line`.
- An old `config.json` that still holds `dispatchSkills` or `workerArgs` fails with the existing unknown-key error, which names the key; the user deletes it. `feat!`.

### 5.18 Finding a worker's session on demand (decision 20)

`scripts/sessions.py (--name N | --dir PATH)` is read-only and prints one JSON list, one entry per agent it judged:

1. **herdr first.** `--name`: `herdr agent get N`. `--dir`: `herdr agent list`, every agent whose `cwd` is that directory (real paths compared). From herdr it takes `agent`, `agent_status`, `agent_session` and `cwd`. herdr unavailable or no such agent: no herdr entry.
2. **Busy:** `working` or `blocked` gives `{name, agent, status, dir}`; no store is read.
3. **Final check:** any other status, or no herdr agent (its tab is closed or it was cleaned up), finds the session: herdr's `agent_session.value` when herdr has one (`source: "herdr"`; claude reports it, codex reports none, measured on 16 agents on 2026-12-12; agy unknown), otherwise the newest session for the directory in that agent's store (`source: "store"`). The directory is herdr's `cwd`, else, for `--name`, the worker's record (`agents.json` `home`, else the latest `runs.json` record's `worktree`). The agent is herdr's, else the record's; when still unknown (`--dir` with no herdr agent, or an older record without `agent`), all three stores are read and each one with a session gives an entry.
4. **Entry:** `{name, agent, status (herdr's, or null), dir, session: null | {id, source, updated_at}, resume: <command> | null}`.
5. Exit 0 when it ran, found or not; 1 on bad arguments.

The stores, measured 2026-12-12:

| Agent | Store | Resume |
|---|---|---|
| claude | `$CLAUDE_CONFIG_DIR` (else `~/.claude`)`/projects/<dir with every character outside [A-Za-z0-9] replaced by "-">/<id>.jsonl`, newest by mtime (205 of 205 folders follow the rule) | `claude --resume <id>` |
| codex | `$CODEX_HOME` (else `~/.codex`)`/sessions/**/rollout-*.jsonl` whose first line is `{"type": "session_meta", "payload": {"id", "cwd", ...}}` with `cwd` equal to the directory, newest by mtime | `codex resume <id>` |
| agy | `~/.gemini/antigravity-cli/conversations/<id>.db` (SQLite, opened read-only), newest by mtime: the first whose `trajectory_metadata_blob` `data` holds the directory's path (as given or resolved) not followed by another path character, so `/x/a` is not `/x/ab`. agy records the workspace there from the first turn (5 of 5 conversations checked; one started with `--add-dir` records that directory first, and `start.py` never passes it). Not `history.jsonl`: it lists typed inputs only, so it misses the first instruction `start.py` passes with `-i` and returned an earlier run's conversation (measured on main 08f8b15, 2026-12-12) | `agy --conversation <id>` |

Known limit: when another session ran later in the same directory (a tab sharing the worktree, or one the user opened), the store's newest session is that one. The script's help says so.

From the review (2026-12-12): `cleanup.md` runs `sessions.py` before removing a worktree, while herdr still reports the worker's own session; afterwards only the store is left, and a dispatch plan's `<plan>-rev` shares its `<plan>-impl`'s worktree. `--name` always gives at least one entry for a worker its records know (several when its agent is unknown and more than one store has a session) (`session: null` when none is found) and `[]` for a name nothing knows. Names are not unique across repositories: when an entry's `dir` is not the record's `worktree`, `resume.md` and `cleanup.md` use `--dir <worktree>`.

Removed with it: `runs.py` no longer reads or records sessions (`add`, `scan`, `mark-open`, `relocate`, `mark-cleaned`), `mark-cleaned` loses `--session-id` and `--agent`, and the scan loses `session_id` and `session_source`; its `agent` is the one `start.py` recorded. `agents.json`'s `session` stays: the report hooks use it to tell the worker's own session. `references/resume.md` and `cleanup.md` find the session with `sessions.py --name`. An old record's session fields stay in the file, unread. `feat!`.

## 6. Measured in phase 2 (2026-12-12)

Each point was checked once, with throwaway tabs started through `herdr agent start` (claude 2.1.345, codex 0.173.0, agy 1.5.29) and probe hooks guarded by `HERDR_PW_WORKER`; every probe file, hook entry and trust entry they added was removed afterwards.

| Point | Result | What the build does with it |
|---|---|---|
| claude `Stop` input | `last_assistant_message` (the reply), `background_tasks` (each with `status`), `session_id`, `permission_mode`, `context_window` | `report.py` reads the reply from the input; `send.py` can read the receiver's context from `context_window` |
| A claude turn that ends while its own background work runs | `Stop` fires with `background_tasks: [{"status": "running", …}]`; when the work ends, a new turn ends with `background_tasks: []` | a turn end with running background tasks and no `## Result` or `## Question` is not reported (5.8) |
| claude hooks from `--settings` | they run beside the user's hooks: the global `SessionStart` role still reached the session | 5.8 as designed |
| claude `--permission-mode auto` with `--add-dir "$BRIEFS"` | no trust question; the briefs folder was not on the trust list before | superseded by the live check C4 of 2026-12-12 (plan, Task B0): in a throwaway data folder claude asked to trust the added folder, and herdr showed the dialog as `idle`. No `--add-dir` for any agent; `start.py` and `send.py` read the screen for dialogs |
| A line sent to a working claude tab | delivered and folded into the running turn (one reply covered both) | `send.py` and `dispatch.md`: a hop to a working tab joins its current turn, it is not a turn of its own |
| A line sent to a `blocked` tab | rejected with `agent_blocked` before anything is sent (`herdr agent prompt --help`) | `send.py` refuses and says so (5.10) |
| Pasted follow-up (3.7 KB, 27 lines) | followed by opus, codex and agy; each said it looked pasted | the delivery guidance of 5.10 holds for all three agents |
| codex start | the positional prompt arrives; a folder trust question appears once per repository ("Trusting will apply to the repository root"), answered by the user | report the question; nothing for the skill to do after the first time |
| codex hooks | user-level `~/.codex/hooks.json` entries need trust once in `/hooks` (stored in `~/.codex/config.toml` `[hooks.state]` by file, event and definition hash); trusting after start does not reach a session already running; trust held after the hook script's content changed while the registered command stayed the same | register a fixed command (5.8); the report after start says to open `/hooks` once |
| codex worker records | herdr reports the agent as `codex` but no session reference | the start marker supplies it (`session_id` in every hook input) |
| codex `--approve-for-me` | the worker read a brief outside its workspace without asking; hooks wrote outside the workspace (they run outside the sandbox) | no `--add-dir` needed for codex |
| Nested runs | `codex exec` and `agy -p` started with a worker's environment fire the user-level hooks under the worker's name; their session references differ from the worker's (codex ids share a time prefix, so compare whole ids) | the own-agent and own-session check of 5.8 is required; only the marker written while the start script waits is taken as the worker's session |
| agy start | `-i LINE` delivers the first instruction; interactive mode runs in auto mode on this account (the `-p` warning does not apply) | |
| agy model flags | `--model gemini-4-carbon --effort low` and `--model gemini-4-carbon-low` both run | pass `--model M --effort E`, as for claude |
| agy hooks | the user-level group fires interactively and in `agy -p`; `SessionStart` input has `conversationId`; file tools are `write_file` (`Append` for appends) and `edit_file`; renames, deletes and new directories go through `run_command` | 5.14's table holds; the shell rule covers the rest |
| agy `--add-dir` | the added folder becomes agy's first workspace: hook `cwd` and `workspacePaths[0]` name it, not the worktree. Without `--add-dir`, agy in auto mode read a brief outside its workspace without asking | no `--add-dir` for agy; the guards find an agy worker's home from its record, not from `cwd` |
| agy folder trust | every new worktree path asks "Do you trust the contents of this project?", also under a trusted repository and also with `--dangerously-skip-permissions`; the user answers it | open (section 11) |
| claude, codex, agy `Stop` after an API error or usage limit | not triggered (cannot be produced on demand); claude has `StopFailure` | `wait.py` also ends when herdr shows the worker idle with no report for a while, as `stopped` without a reply |

New findings for phase 2 to fix:

- A command that holds a quoted string spanning lines anywhere (for example `python3 -c "…"` over several lines) is split into lines before parsing, the quotes no longer balance, and `route.py` takes any `git worktree add` in it for a branch checkout, denying a detached one. Parse the whole command, not line by line.
- The six minor items phase 1 deferred: the handoff note matches the word alone; `HEAD`, `main~1` and `other^0` count as branches; the deny texts do not say that `--detach` passes; the READMEs do not say `on` drops removed entries; the test named `test_sub_bash_is_judged_after_it_runs_not_before`; unused helpers in `live_hooks.py`.

## 7. Tests

Keep tests that pin behaviour that must keep holding; one-time checks are done without code. Remove the tests of removed hooks. Add: the start script's command building per agent (defaults, overrides, legacy `workerArgs` until 5.17, never `--add-dir`); `report.py`'s classification from recorded claude, codex and agy hook inputs; `route.py`'s codex and agy input handling from the recorded probe inputs (`apply_patch` paths, `write_file`, `edit_file`, `run_command`) and its deny output per agent; `wait.py` and `send.py` against `fake_herdr.py`; config validation of the new keys; and the pins named in 5.3 and 5.4. Existing doc-to-script pins extend to the new scripts' options.

## 8. Phases

Each phase is one herdr worker in `.worktrees/<name>`, one after the other: both rewrite SKILL.md.

1. **Trim** (5.1–5.4, the README changes that follow): small and mechanical, behaviour-removing, `feat!`. Two items wait for phase 2 because they need the start script: 5.4 #5 (the start script deletes the draft; until then `dispatch.md` keeps "delete the draft") and moving the `--add-dir` explanation into code (5.2). 5.6 also waits: workers must not start ending turns with `## Question` before the orchestrator has a way to receive it. Nothing is left to measure first: the `Agent` reply field 5.3 relies on was measured (section 3.4).
2. **Agents and the start and send scripts** (5.5, 5.7, 5.10, decision 15): config, `agents.py`, `tabs.py`, `start.py`, `send.py`, the commands, `runs.py`'s agent fields and agy trust cleanup, SKILL.md steps 1–3 and delivery, `deliver.md`, `dispatch.md`, `resume.md`, READMEs. `feat`.
3. **Reports, waiting and guards** (5.6, 5.8, 5.9, 5.14, section 6's findings): the closing paragraph and `## Question`, `report.py`, the start marker and claude's `--settings`, `wait.py`, per-agent hook registration, `route.py` for codex and agy, the parsing fix and phase 1's deferred minors, SKILL.md steps 4–5. `feat`.
4. **Guards in two rules, no handoff note, start.py refuses inside a worker, and removing what nobody here uses** (5.15–5.17): route.py, owners.py, manage.py, start.py, references/hooks.md, SKILL.md, READMEs, live_hooks.py, live_skill.py, runs.py, agents.py, cleanup.md, brief-filling.md, config.schema.json. feat! and fix.

Then 5.12 with the user.

## 9. Left to the builder

File and function names beyond those given; the event and result file formats beyond the fields named; exit codes; how events are marked as seen; how much of `deliver.md` survives `send.py`; wording of SKILL.md, the references and the commands, within the meaning given here.

## 10. Calls Claude made (not the user's decisions)

- agy's built-in default has no mode option (5.5).
- No model names are built in; only the maintainer's config names them.
- The three worktree-creation guards stay, with the write guard.
- First-tab reuse and the embedded-instruction check stay. `copy-ignored`, template changes, `dispatchSkills`, `workerArgs` and `agents.py argv --first-line` stayed until decision 19 removed them.
- No stage table in the skill; `wait_full_suite_slot.sh` stays personal; `watch_*` stay personal and call `send.py`.
- Approval waits are detected by herdr's `blocked` status, not per-agent hooks.
- The orchestrator answers questions already settled and asks the user the rest.
- `--arg` replaces an agent's configured arguments for one run.
- Phase 1 releases as v1.0.0.
- When report hooks or guards are not live, the worker still starts and the report names the gap.
- For the guards: only worker rules are ported to codex and agy; a codex worker's role comes from its `SessionStart` hook and an agy worker's from its brief; 5.14 may become a third phase if phase 2 grows too large.
- After the builder check: `start.py` opens every tab (four modes) and keeps `agents.json` beside `runs.json`; `StopFailure` reports `stopped`, an interrupt reports nothing; a `stopped` the user is watching does not wake the orchestrator; on `stopped` the orchestrator tells the user and waits; only the worker's own agent and session report; codex and agy report hooks are registered per agent by their own `manage.py` command and do not follow the `hooks` switch; 5.6 and the two start-script items move to phase 2.

## 11. Open

Presets (named agent, model, effort and args bundles in the user's config, start.py --preset), asked for by the kb-skills orchestrator on 2026-12-12: left open, more information needed before deciding. Being an addition, it would ship later as a minor release.
