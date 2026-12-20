# herdr-skills

**English** | [한국어](README.ko.md)

Agent Skills and herdr plugins for [herdr](https://herdr.dev), the agent multiplexer that lives in your terminal. Run parallel coding agents in separate git worktrees and watch every Claude Code worker from the herdr sidebar, instead of invisible subagents. Each one installs on its own: skills with `gh skill` or `npx skills`, herdr plugins with `herdr plugin install`.

## Skills

To install one skill, put its name from the table below in `<skill>`.

<!-- skills:start -->
| Skill | Description |
|---|---|
| [`herdr-parallel-worktree`](skills/herdr-parallel-worktree/SKILL.md) | Hands coding work inside herdr to visible workers, one git worktree and one owner per independent task, so you can watch each from the sidebar and step in. Read-only workers can run beside an owner when requested. A worker runs `claude` by default, or `codex` or `agy` (Antigravity CLI) when you ask; each agent's arguments, model and effort have defaults you can set, and the built-in permission defaults do not bypass safety (claude `--permission-mode auto`, codex `--approve-for-me`, agy none). You can send a running worker more work (a separate task starts it in a fresh session, so the earlier conversation does not bias it), have it wrap up (`pause`) or carry on (`resume`), and set steps that run when a worker starts and before it is cleaned up (for example `npm ci`, `docker compose down`, or a skill), for every repository or for one. Each worker lands under its repository's space (as a workspace named after the task), or as a tab in your current space when herdr shows no space for that repository (or only one bound to another repository), never in a new top-level space. Works for a single ticket you want to review before the PR as well as several tasks in parallel, and leaves the tabs your herdr plugins lay out in place. Workers get a brief built from the skill's template; it runs on sensible defaults, and the first worker in a repository tells you once where that repository's settings go. After starting workers, and whenever you ask, it lists your current repository's workers that can go now under the heading **Cleanable workers**, sorted by status (done, idle, then the rest), each with its status, what it was started for, its branch, last activity and where its work stands, names the ones left out and why, warns about the ignored files that would go with each, and cleans up only the ones you pick; the branches stay, and a cleaned-up worker can be reopened later by name, conversation included. When you ask what a worker cost, it counts every agent session that ran in its worktree, per session and per model, in tokens and USD, with the newest [ccusage](https://github.com/ryoppippi/ccusage) published at least 7 days before the run. |
<!-- skills:end -->

### Install

`install.sh` uses `gh skill` when your GitHub CLI has it (2.90.0+) and falls back to `npx skills` otherwise.

```bash
curl -fsSL https://raw.githubusercontent.com/nyjin/herdr-skills/main/install.sh | bash -s -- herdr-parallel-worktree

# every skill
curl -fsSL https://raw.githubusercontent.com/nyjin/herdr-skills/main/install.sh | bash -s -- --all

# into the current repository's .claude/skills instead of ~/.claude/skills
curl -fsSL https://raw.githubusercontent.com/nyjin/herdr-skills/main/install.sh | bash -s -- --scope project herdr-parallel-worktree
```

Or run either tool directly:

```bash
# GitHub CLI 2.90.0+ (check with `gh --version`; upgrade with `brew upgrade gh`)
gh skill preview nyjin/herdr-skills herdr-parallel-worktree
gh skill install nyjin/herdr-skills herdr-parallel-worktree --agent claude-code --scope user

# npx skills
npx skills add nyjin/herdr-skills -s herdr-parallel-worktree -a claude-code -g
```

Always pass `--agent claude-code --scope user` to `gh skill install`; without them it installs for GitHub Copilot at project scope. `gh skill update` updates installs later.

| Route | Installs |
|---|---|
| `gh skill install` | the latest tagged release, or the default branch if there is none |
| `gh skill install ... --pin <tag>` | a fixed release (excluded from `gh skill update`) |
| `npx skills add` | the default branch |

Earlier versions were also a Claude Code plugin (`herdr-skills@herdr-skills`); that plugin is gone. If you installed it, remove it first with `/plugin uninstall herdr-skills@herdr-skills` and `/plugin marketplace remove herdr-skills`, then install the skill as above and ask Claude to "turn on the herdr hook".

### Requirements

- [herdr](https://herdr.dev): the skills only run inside a herdr session (`HERDR_ENV=1`)
- `claude` (Claude Code), `git`, `jq`, `python3`; `codex` or `agy` only for workers of those agents
- Node (`npx`) only to ask what a worker cost: `npx` downloads the newest ccusage published at least 7 days before the run, as needed

### Hooks

`herdr-parallel-worktree` keeps its skill description short, because every Claude Code session carries it, including sessions outside herdr. Hooks make it reliable instead. They only act inside herdr (`HERDR_ENV=1`):

codex and agy workers get the same guards through their own hook files (`~/.codex/hooks.json`, `~/.gemini/config/hooks.json`), registered once when you ask Claude to "register the herdr hooks for codex" (or agy); codex then asks you to trust them once in `/hooks`. A codex worker gets its role from its hook; an agy worker from its brief, since agy's hooks cannot add one.

- **SessionStart**: each session starts with one short paragraph naming its role: your main session is the orchestrator, which hands off every task, even a single ticket, as a worker you can watch (and treats another skill's "dispatch a subagent per ticket" as a worker); a worker learns its name and that anything outside its worktree goes back as a handoff.
- **Your session's own worktree**: `EnterWorktree` is not blocked, for when you want this session itself to move into a worktree. Claude Code creates it as it always does (`.claude/worktrees/<name>` on branch `worktree-<name>`), and the hooks leave it alone. A detached `git worktree add` (a checkout for reading) passes too; any other `git worktree add` from the main session is denied with the same guidance: work on a task goes to a worker, whose worktree follows the repository's conventions.
- **PreToolUse**: handing work to an agent in its own worktree goes through the skill: the main session's first per-task Agent dispatch is stopped once, with a saved draft and a pointer to the dispatch guide. A worktree-isolated subagent is denied and sent to the skill, and a subagent or worker that tries to create a worktree or edit a protected file is stopped with one short message naming who owns that place: a subagent hands the task back as a `HERDR-HANDOFF` block, and a worker finishes its own part and puts the block in its `## Result`. Entering an existing worktree with `EnterWorktree`, and a detached checkout for reading, are allowed for everyone. Writes into another repository are not checked; the worker's brief says where it may write.
- **Write ownership**: only the owner writes in its worktree. A read-only worker runs beside the owner when requested and the hooks stop its file edits there. The orchestrator's subagents may edit the main checkout and any linked worktree no brief names. A named worktree stays protected even on a detached HEAD. A subagent's `HERDR-HANDOFF` block carries its own routing instructions.
- **Turn-end reports**: every worker reports the end of each turn: finished (a line that reads exactly `## Result`), a question for you or the main session (`## Question`), or stopped without either. The main session waits for these reports in the background instead of reading worker screens, answers questions that are already settled, and asks you the rest. claude workers get these hooks through their own `--settings`, codex and agy workers through the entries above; they do not depend on the hook switch.

Every handoff names an **owner**, and the main session routes it: to the worker that owns that worktree (as a follow-up, reopening that worker if needed), to you when it is your main checkout (it tells you what changed and asks), or to a new worker, started right away and reported afterwards. The hooks judge tool calls and their effects, never the wording of a prompt. Outside herdr they return before python starts; for the plain main session, the hook on every edit stops before doing any work.

The hooks are off until you ask Claude to "turn on the herdr hook", since that registers them in `~/.claude/settings.json` (a backup is written first). The registered entries are a copy, so after updating the skill, ask once more so that new hook events are registered and entries for hooks the update removed are dropped. You can later ask Claude to turn them off, on, or remove them.

### Settings and data

Per-user settings live outside the skill directory, so they survive reinstalls and updates:

```
${HERDR_SKILLS_DATA_HOME:-~/.local/share/herdr-skills}/<skill>/
```

`herdr-parallel-worktree` keeps `config.json` (your settings over the skill's built-in ones: worker defaults per agent, claude, codex and agy: arguments, model and effort; the hook switch; and the steps run at a worker's events; absent until you set something, and you can edit it or ask Claude to change it), `repos/<key>/config.json` (the same settings for one repository, without the hook switch; `<key>` is its main checkout's path with every character outside `[A-Za-z0-9]` as `-`), `briefs/` (generated worker briefs; a brief's `Worktree:` and `Worker:` lines are how the cleanup list and reopening know which worktrees the skill made, and a worker's session is found in its agent's own store when needed), `agents.json` (every tab the skill started: agent, model, effort, pane, whether its reports are live), `results/` and `events/` (the workers' turn-end replies and reports), and `settings/` (each claude worker's report hooks) there.

## herdr plugins

Plugins for herdr itself, installed with `herdr plugin install`, not through Claude Code.

None live here at the moment. [peek](https://github.com/nyjin/herdr-peek), which renders a file or link that a pane points at in the pane beside it, has moved to its own repository; its README explains how to install it.

<!-- herdr-plugins:start -->
| Plugin | Description |
|---|---|
<!-- herdr-plugins:end -->

## Repository layout

| Path | What |
|---|---|
| `skills/<name>/` | one Agent Skill: `SKILL.md`, `references/`, `assets/`, `scripts/` |
| `tests/<skill>/` | a skill's tests, outside the skill folder so an install does not carry them |
| `herdr-plugins/<name>/` | one herdr plugin: `herdr-plugin.toml`, its scripts, `README.md` / `README.ko.md`, and its `tests/` |
| `scripts/check.sh` | every repository check, run the same way locally and in CI |
| `scripts/release.sh` | publishes a skills release from CI when `skills/` changed |
| `install.sh` | installs skills individually |

## Contributing

All text in the repository is English. Korean appears only in the `README.ko.md` files and, where it does a job, in tests (for example patterns that match Korean model replies); `scripts/check.sh language` checks this.

### Adding a skill

1. Create `skills/<name>/SKILL.md`. The frontmatter `name` must equal the directory name and use only lowercase letters, digits and hyphens.
2. Add a row to the Skills table in both `README.md` and `README.ko.md`, between the `skills:start` and `skills:end` markers, in alphabetical order.
3. Commit it as a `feat:`. After merging, CI publishes a release so `gh skill` users get it (see [Checks and releases](#checks-and-releases)).

### Adding a herdr plugin

1. Create `herdr-plugins/<name>/` with its `herdr-plugin.toml` (its version lives there), a `README.md` and a `README.ko.md`.
2. Add a row to the herdr plugins table in both READMEs, between the `herdr-plugins:start` and `herdr-plugins:end` markers, in alphabetical order.

### Checks and releases

CI (`.github/workflows/skills-check.yaml`) runs `scripts/check.sh` on pull requests and pushes to `main`: it validates the skills with `gh skill publish --dry-run`, checks that each `name` matches its directory, checks both READMEs' tables against `skills/` and `herdr-plugins/`, checks the language rule, tests the release decision, and runs the smoke and unit tests.

When the checks pass on a push to `main`, CI publishes a release so `gh skill` users get the change: `scripts/release.sh` runs `gh skill publish --tag v<next>`. The release tag is the skills' version. Only the commits since the last `v<major>.<minor>.<patch>` tag that change `skills/` count, and their [Conventional Commits](https://www.conventionalcommits.org/) types set the bump; the largest wins:

| Commits that change `skills/` | Release |
|---|---|
| a breaking change: `type!:` or a `BREAKING CHANGE:` footer | major |
| `feat` | minor |
| `fix` or `perf` | patch |
| only other types (`docs`, `test`, `refactor`, `chore`, ...) | none |

Commits outside `skills/` never publish a release: a herdr plugin's version lives in its `herdr-plugin.toml`. If `main` moved on before the release job ran, that run publishes nothing and the newer push's run does, since `gh skill publish` tags the branch's tip. `scripts/release.sh --dry-run` prints what the current checkout would publish, without publishing.

## License

[MIT](LICENSE)
