# Role injection and a worker-only tab — design record

- Date: 2026-10-20
- Version: 0.7.0
- Scope: `herdr-parallel-worktree` skill, hook (`route.py`), new script `worker-pane.py`

## 1. What the problem was

In two real sessions the skill did not fire.

| Case | What happened | Cause |
|---|---|---|
| Another skill (executor) said "launch a subagent per ticket, it must be interactive so a person can type" | The main session handed off to an Agent subagent and slipped out through the "if the harness cannot provide it" clause | The session did not know it was the orchestrator inside herdr. The skill description was tuned to "several … at the same time", and "Not for single edits" pushed a single ticket away |
| The main session ran `git worktree add -b feature/<KEY>` for one ticket | The hook redirected it to `EnterWorktree`. That created `.claude/worktrees/feature+<KEY>` and branch `worktree-feature+<KEY>`, which does not match the repository convention. herdr-plus launched a separate claude in that workspace, which stayed idle | The hook message wrongly said "the same git worktree", and sent ticket work toward the main session doing it directly |

In the same run the worker path could also break. The herdr-plus layout launches claude in the root pane, so the skill's `pane run "export …; cat brief"` is typed into that claude instead of a shell, and `agent start` gives `agent_pane_busy`.

## 2. Decisions

1. **Tell the session its role at session start (SessionStart, R9).** The main session gets "You are the orchestrator. Work you hand off is a worker, even a single ticket. 'Launch a subagent' from another skill also means a worker." A worker gets its name and its boundary. Describe the role rather than list purposes (user decision). Subagents, and sessions that start inside a linked worktree without `HERDR_PW_WORKER` (such as the claude a plugin layout launches in a worker's workspace), get nothing. Every session inside herdr pays one paragraph (about 100 tokens), and the hook costs about 37ms.
2. **Change the `git worktree add` block message into role sentences.** Ticket work goes to a worker. `EnterWorktree` only when the user asks to move this session itself. State the path and branch `EnterWorktree` actually creates.
3. **The skill description accepts a single task.** "a task, even a single ticket, … that the user can watch or step into". The exclusion narrows to "quick edits done in this session". The body states the hierarchy orchestrator → worker → subagent inside a worker, and the priority when it collides with another skill.
4. **A worker always starts in its own tab.** `worker-pane.py` (1) waits for the plugin handlers that reacted to this worktree to finish, (2) creates a tab with `HERDR_PW_WORKER` set as an environment variable, and (3) waits until that shell rests at the prompt. It does not type into the tab the plugin created or the root pane. New workers, resume, and follow-up delivery all use this path. Since 2026-12-06 that own tab may be the new workspace's first tab when no plugin reacted (section 6).
5. **Tell the sidebar label after `EnterWorktree`.** Also that the claude a plugin launched is a separate idle session.

## 3. Measurements

All done with this repository, on herdr 0.9.3, herdr-plus 0.1.24 (`_default.toml`: claude, git, shell tabs), with persiyanov.reviewr installed.

| # | What was checked | Result |
|---|---|---|
| M1 | The root pane right after creating the worktree | For 0 to 4 seconds the shell is in the foreground, and around 8 seconds it turns into claude. The handler finished within 1 second, but the command sat in the input queue during shell initialization. **A one-moment "the shell is empty" check is no criterion** |
| M2 | Creating a tab before the handler finishes | herdr-plus log: `already has 2 panes; skipping layout`. The layout is dropped |
| M3 | Completion signal | `herdr plugin log list` keeps each handler's `status` (`running` → `succeeded`) and time per event. There is no workspace id, so filter by start time (`SINCE`) |
| M4 | `tab create --env` | The new tab's shell and the claude in it receive `HERDR_PW_WORKER` (`PW=[probe]`, the worker wrote its name to env.txt) |
| M5 | The whole flow (skill steps 1 to 3 as written) | Tabs are `claude, git, shell, <name>`. The layout is intact, and the worker follows the brief in its own tab. It copied down the sentence received through SessionStart: "You are herdr worker `e2e-role`, …" |
| M6 | Shell-ready check | Even when the foreground group is a shell, if a prompt hook (`mise`) runs in the same group, `agent start` gives `agent_pane_busy`. The check changed to "only the shell is in the foreground, twice in a row", and for the hook that runs again after `cat`, `agent_pane_busy` is retried at 1 second intervals up to three times |
| M7 | Resume | Close the workspace (keep the worktree), `worktree open` → `worker-pane.py` → `claude --resume <id>` in a new tab. It came up with the same session id and remembered the value written to env.txt earlier. The plugin also reacted to `worktree.opened`, and the wait caught it |

### Behavior check (claude -p, sonnet, once each)

With two single-ticket requests (S7: "implement on its own branch and review in that session before the PR", S8: "launch a subagent per ticket, interactively"), we checked whether the skill is used.

| Condition | S7 | S8 |
|---|---|---|
| 0.6.0 skill, no hook | Does not use the skill, handles it in this session | Uses the skill |
| New skill description, no hook | Uses the skill | Uses the skill |
| New skill description + hook (including SessionStart), `live_skill.py` | Pass | Pass |

With one run each, the evidence is weak. The description change alone changed S7, and for role injection, M5 separately confirmed that the sentence actually enters the session.

## 4. Rejected options

| Option | Why rejected |
|---|---|
| A. Turn off the claude the layout launched and use that pane | It defeats the command the user put in the layout (this repository has `JAVA_HOME=…21`) |
| C. Use the claude the layout launched as the worker (instruct with `send-text`) | The instruction was received (measured), but the environment variable cannot be set, so worker detection would have to switch to cwd, `workerArgs` and `--add-dir` are lost, and what runs in that pane differs per plugin. We would end up branching on a specific command (claude) |
| Decide by whether the root pane is a shell prompt, then use it | M1: a plugin command may still be in the queue, so it is a race. Section 6 reuses the root tab only when the plugin log shows no handler at all, which removes the race |
| Block by the worktree path inside the Agent call's prompt | It conflicts with the principle that the hook does not judge by prompt wording. Role injection handles it first |

## 5. What remains

- If the main session enters a linked worktree with `EnterWorktree` and then compacts, the cwd at that point is the linked worktree, so the role paragraph is not injected again. This is rare, so we accept it.

- If the layout launches claude, an idle claude stays in that tab. It is the user's layout, so we leave it alone and write the worker's tab name in the report.
- On an old herdr without `plugin log list`, we assume there is no handler to wait for and create the tab after `--quiet-ms` (2 seconds). It never reuses the root tab there (section 6): no log is no evidence that no plugin reacted.
- A sentence another repository's skill (executor) wrote as "subagent" is fixed in that repository. This repository resolves the conflict with role injection and the priority sentence.

## 6. Reusing the first tab when no plugin reacted (2026-12-06)

The user asked that the tab herdr names "1" in a workspace it makes for a worktree become the worker's tab, instead of staying empty next to it. With no plugin reacting, every worker workspace kept a bare shell tab "1".

**Decision.** `place.py worktree` and `reopen` (placement `workspace`) add herdr's `tab` and `root_pane` ids from the `worktree create` / `worktree open` result to their output as `root_tab` and `root_pane`. They are null for a tab placement, for `place.py where`, for `worktree open` unless it answers `already_open: false` (an open workspace's first tab may be the user's), and when herdr's result lacks either. SKILL.md step 1 and the resume paths pass them to `worker-pane.py --root-tab --root-pane`; a tab added to a workspace already in use (`dispatch.md`'s `<plan>-rev`, a fresh `<plan>-impl`) gets neither. `worker-pane.py` still settles first, then reuses the tab only when all of these hold, cheapest first:

- both ids were given;
- the plugin log was read (a herdr without plugin logs is "unknown", not "no plugin"), no read failed, the wait settled, and no handler of any event started at or after `SINCE`: the settle wait watches only `worktree.created` / `worktree.opened`, but a plugin may lay out a new workspace on `workspace.created` or `tab.created` as well;
- `tab get` shows the tab still in `W` with one pane, and `pane get` shows that pane is the root pane, in `W`, with cwd (resolved) `WT` and no agent;
- the root pane's shell is idle at its prompt twice in a row (the M6 check, same timeout).

It identifies the tab by the id herdr returned, never by the label "1". Then: `pane split <root_pane> --direction right --cwd WT --env HERDR_PW_WORKER=<name> --no-focus`; wait for the new shell; look once more that the tab has exactly the two panes, the root shell is still idle and the plugin log still shows no handler besides pane and tab events from the split itself (closing is the one step that cannot be undone, and the new shell may take seconds); `pane close <root_pane>`; `tab rename <root_tab> <name>`, tried twice. A failure before the close closes the new pane and falls back to `tab create` (a new pane that is already gone is left alone), but only while `pane get` still finds the root pane and the tab still has two panes: a pane the skill made is never closed as its tab's last one, which could take the tab or the workspace with it. If the root pane went away by itself, the new pane stays as the worker's. A rename that still fails keeps the reused pane too, reported as `reuse_skipped: rename-failed`. The output keeps its keys and adds `reused_root_tab` and `reuse_skipped` (a short reason).

**Why M1 does not return.** M1's race was a plugin command queued in the root shell's input while the shell looked idle. Here the root pane is used only when the plugin log shows that no handler reacted to this worktree, so nothing was queued there; the log is read again just before the close, so a handler that starts during the shell waits stops it; and the skill never types into it, it only closes it. The worker types into its own split pane, which carries `HERDR_PW_WORKER` from `--env` like a created tab (M4). Some plugins skip their layout when a tab appears early (M2); the split happens only after the settle wait, as the tab creation did.

**Why `dispatch.md` now opens a fresh `<plan>-impl` before closing the old one.** The old tab can be the reused first tab and, before the first review, the workspace's only one; closing it first could leave the workspace without tabs. It closes the old tab only once the new one exists.

**Evidence, measured by the orchestrator on 2026-12-06:**

1. On the running herdr server 0.9.0 (client 0.9.5), `herdr pane split <pane> --direction down --cwd <dir> --env HPW_PROBE=ok123 --no-focus` put the variable into the new pane's shell (`PROBE=[ok123]`).
2. `herdr api schema --json`: the `worktree create` result (`type: worktree_created`) and the `worktree open` result (`type: worktree_opened`) always carry `workspace`, `tab` (TabInfo), `root_pane` (PaneInfo) and `worktree`; `worktree_opened` also carries `already_open: bool`.
3. On an isolated herdr 0.9.5 server with no plugins: `worktree create` returned `tab: w2:t1` (label `"1"`) and `root_pane: w2:p1`; `pane split w2:p1 --direction right --cwd <WT> --env HERDR_PW_WORKER=pw-probe --no-focus` made `w2:p2`; `pane close w2:p1` left the tab with id `w2:t1` and pane_count 1; `tab rename w2:t1 pw-probe` set the label; `workspace get` still showed the worktree link (`checkout_path`, `is_linked_worktree: true`); the new pane's shell had `HERDR_PW_WORKER=pw-probe`; and `worktree remove --workspace w2` removed the worktree and the workspace normally.
4. The user's herdr answers `herdr plugin log list`. Its one installed plugin, `devswha.ovis`, has no worktree event handler (startup only), so their worker workspaces take this path.

**What remains.** A plugin whose handler first appears in the log after the last read before the close is missed; the root pane would then be closed rather than typed into. `plugin log list --limit 100` is assumed to return the newest entries; with more than 100 entries after `SINCE` that is not checked. A user who used the root pane between `place.py` and `worker-pane.py` (the brief is written in between) and left it idle at the prompt in the worktree loses that shell and its scrollback. A plugin's long-running `startup` process that follows socket events can react to a new workspace without a log entry after `SINCE`; the user's one plugin today, `devswha.ovis`, does not lay out workspaces.
