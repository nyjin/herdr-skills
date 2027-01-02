# herdr-skills

**English** | [한국어](README.ko.md)

Agent Skills for [herdr](https://herdr.dev), the agent multiplexer that runs in your terminal. Each skill installs on its own.

## Skills

<!-- skills:start -->
| Skill | Description |
|---|---|
| [`herdr-parallel-worktree`](skills/herdr-parallel-worktree/SKILL.md) | Hands coding work inside herdr to workers you can see. Each task gets its own git worktree and agent; you watch its progress in the sidebar and can step in. Work in a folder outside git goes to a worker in that folder, without a worktree. |
<!-- skills:end -->

## herdr-parallel-worktree

### What it does

When you give a coding task to a Claude session inside herdr, the session does not do it itself: it hands it to a worker. Each task gets one worker, with its own git worktree and branch, running an agent in a herdr tab. Unlike a hidden subagent, a worker shows up in the herdr sidebar with its status (working, idle, …). You can watch it work and step into its tab at any time.

- A single ticket and several independent tasks are handed off the same way. Several tasks run at the same time.
- Work in a folder outside git also goes to a worker, in that folder, without a worktree or branch. That one worker takes the folder's tasks one after another, and read-only workers can open beside it.
- A worker runs `claude` by default, or `codex` or `agy` (Antigravity CLI) when you ask.
- Only that worker writes in its worktree. Ask for a read-only worker to review or test, and it opens in a tab beside it, in the same worktree. What read-only workers do and which model each worker runs are yours to set, in your request or your standing instructions.
- A worker reports when it finishes its task or needs a decision: it declares a result or a question, and the sidebar shows which. Reports travel through herdr, not through files of the skill's own. The main session sums up the reports for you and asks you only the questions no evidence settles.
- Merges, pushes and pull requests happen only when you ask.

### Requirements

- [herdr](https://herdr.dev/tui/) (terminal app): the skill works only inside a herdr session (`HERDR_ENV=1`).
- `git`: for worktrees, branches, cleanup and reopening. Git 2.38 or later is needed only for the parallel-branch conflict check.
- `uv`: runs the skill's scripts and installs Python 3.15 if needed.
- `jq`: for commands the orchestrator types to change config.
- `claude` (Claude Code), `codex`, `agy` (Antigravity CLI): each needed only for workers using that agent.
- Node (`npx`): only for the cost report, which runs [ccusage](https://github.com/ryoppippi/ccusage).

See the [tools reference](skills/herdr-parallel-worktree/references/tools.md) for installation commands.

herdr's agent integrations (recommended): `herdr integration install claude`, `herdr integration install codex`, `herdr integration install antigravity-cli`, for each agent you use. They tell herdr each worker's agent session; without one the skill finds the session another way. When a worker's agent has no integration, or an outdated one, the report after its start gives the command. codex asks you to trust the integration's new hook entry once in `/hooks`.

### Install

```bash
curl -fsSL https://raw.githubusercontent.com/nyjin/herdr-skills/main/install.sh | bash -s -- herdr-parallel-worktree
```

`install.sh` uses `gh skill` (GitHub CLI 2.90.0 or later) when it is there, and `npx skills` otherwise. `--all` installs every skill; `--scope project` installs into the current repository's `.claude/skills` instead of `~/.claude/skills`.

You can also use the tools directly:

```bash
gh skill install nyjin/herdr-skills herdr-parallel-worktree --agent claude-code --scope user
npx skills add nyjin/herdr-skills -s herdr-parallel-worktree -a claude-code -g
```

Always pass `--agent claude-code --scope user` to `gh skill install`; without them it installs for GitHub Copilot, at project scope. `gh skill install` gets the latest release and `npx skills add` the default branch. To pin a release, add `--pin <tag>`.

If you installed the old Claude Code plugin (`herdr-skills@herdr-skills`), remove it first with `/plugin uninstall herdr-skills@herdr-skills` and `/plugin marketplace remove herdr-skills`, then install as above.

### Turning the hooks on and off

The hooks make sure the skill is used when it should be. They act only inside herdr.
- At turn end, Claude reminds the orchestrator to resume waiting for active workers or unread reports when no background `wait.py` runs. If the hooks are already on, tell Claude "turn on the herdr hooks" again after updating the skill.

- When the main session, in the repository's main checkout, first hands a task to a subagent, they stop that dispatch once and point it to the skill, so the task runs as a worker. A dispatch from a linked worktree is not stopped. They also stop a worktree-isolated subagent and a `git worktree add` that creates a branch. `EnterWorktree`, which moves this session itself into a worktree, is not stopped.
- When the main session first runs an agent headless from Bash (`claude -p`, `codex exec`, `agy -p`), they stop it once per session and point it to the skill, so the work runs as a worker. A tool that wraps an agent CLI under another name is not stopped, nor is any run inside a worker.
- When a worker or subagent tries to edit another worker's worktree, they stop it. That work comes back to the main session as a `HERDR-HANDOFF` block that names the worktree's owner, and the main session routes it by that owner.

The hooks only act once registered in `~/.claude/settings.json`, so they are off after installing. Tell Claude:

| Request | What it does |
|---|---|
| "turn on the herdr hooks" | Registers the hooks and turns them on. Backs the file up before editing it |
| "turn off the herdr hooks" | Keeps them registered and stops them acting |
| "remove the herdr hooks" | Removes the registration, from the codex and agy hook files too |
| "show the herdr hooks status" | Shows whether they are registered and on |
| "register the herdr hooks for codex" (or agy) | Registers the report hooks and the same guards for codex or agy workers; without the report hooks, a codex or agy worker is not started. codex asks you to trust them once in `/hooks` |

A worker's end-of-turn report works whatever the hook switch says.

### Usage

Ask the Claude session inside herdr as you normally would:

- "Hand this bug fix to a worker. I'll look at it myself before the PR."
- "Run tasks A, B and C in parallel."
- "Run this task on codex."
- "When it's done, start a review worker beside it to review it."
- "Tell the `<name>` worker to fix this too."
- "Have the `<name>` worker wrap up what it's doing." / "Have it carry on."
- "Clean up the workers." / "Reopen `<name>`."
- "What did the `<name>` worker cost?"

A worker opens as a workspace named after its task, under the repository's herdr space. If there is no such space, it opens as a tab in the current space.

After workers start, at the end of a task or plan, and whenever you ask, you get the list of workers that can be cleaned up now, those without a worktree included. For each it shows the status, what the worker was for, whether its work is finished, and, when it has a worktree, its branch, its last activity, where its work stands, and the git-ignored files that go with it. Only the ones you pick are cleaned up; for a worker without a worktree that closes its tab and leaves its files in place. Branches stay, and reopening a cleaned worker by name starts a fresh session on its branch; the old conversation is not continued.

Ask what a worker cost and it counts every agent session that ran in that worktree, with tokens and cost (USD) per session and per model.

### Configuration

The skill runs on its defaults with nothing set. To change something, tell Claude ("run codex workers on `<model>`", "in this repository, run `npm ci` when a worker starts") or edit the files yourself. Settings and data live outside the skill folder, so they survive reinstalling and updating.

```text
${HERDR_SKILLS_DATA_HOME:-~/.local/share/herdr-skills}/herdr-parallel-worktree/
```

| File | Applies to |
|---|---|
| `config.json` | every repository |
| `repos/<key>/config.json` | one repository. `<key>` is the repository's main checkout path with every character outside `[A-Za-z0-9]` replaced by `-`. The first time you start a worker in a repository, you are told where this file is |

| Key | Default | What it sets |
|---|---|---|
| `agents` | claude `--permission-mode auto`, codex `--approve-for-me`, agy none | Arguments, model and effort per agent. The default arguments skip no safety check |
| `defaultAgent` | `claude` | The agent a worker runs when you name none |
| `hooks` | `on` | Whether the hooks act. Only in the every-repository file |
| `events` | none | Commands to run or prompts to send at a worker's moments (`pre-start`, `post-start`, `pre-cleanup`) |

The full schema is [`references/config.schema.json`](skills/herdr-parallel-worktree/references/config.schema.json).

Worker briefs collect in `briefs/` in the same folder. The cleanup list and reopening find workers through these briefs, so do not delete them.

### Updating and uninstalling

Before updating, let running workers finish their work, or close them, and start new workers after the update. A worker started before the update, a replacement session included, keeps the old instructions and cannot report through herdr, so its results and questions never reach the main session.

Update with `gh skill update`. If you installed with `npx skills`, run the install command again. If the hooks are already on, tell Claude "turn on the herdr hooks" again after updating. This registers new hooks and removes obsolete ones.

Uninstall in this order. The registered hooks point at scripts in the skill folder, so remove the hooks first.

1. Tell Claude "remove the herdr hooks".
2. Delete the skill folder: `~/.claude/skills/herdr-parallel-worktree` if you installed at user scope.
3. To remove settings and briefs too, delete the data folder above.

### More

- [`SKILL.md`](skills/herdr-parallel-worktree/SKILL.md): everything the skill does
- [`references/`](skills/herdr-parallel-worktree/references/): hooks (`hooks.md`), cleanup (`cleanup.md`), reopening (`reopen.md`), sending work to a running worker (`deliver.md`), another skill's per-task dispatch (`dispatch.md`), writing briefs (`brief-filling.md`)

## herdr plugins

Plugins for herdr itself, installed with `herdr plugin install`. None live in this repository now: [peek](https://github.com/nyjin/herdr-peek) moved to its own repository.

<!-- herdr-plugins:start -->
| Plugin | Description |
|---|---|
<!-- herdr-plugins:end -->

## License

[MIT](LICENSE)
