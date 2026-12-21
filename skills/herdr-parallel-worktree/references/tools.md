# Tools

The tools the skill or its scripts call at run time. When one is missing, install it with its command (the page gives other platforms' commands) or work without it: only what uses it waits. Installing from this table is this skill's own work (SKILL.md, "Deciding and stopping"); your agent's own permission checks still apply. Workers do not install tools.

| Tool | Used by | Cannot run without it | Install (official page) |
|---|---|---|---|
| `herdr` (the terminal app) | every step | anything in this skill | command below (https://herdr.dev/tui/) |
| `git` | worktrees, branches, cleanup, reopening; 2.38 or later for the parallel-branch conflict check | worktree tasks, cleanup and reopening; with an older git, only that conflict check | the system's package manager (https://git-scm.com/downloads) |
| `python3` | every script in `scripts/` | the scripts | the system's package manager (https://www.python.org/downloads/) |
| `jq` | commands you type: config changes, closing a worker without a worktree | those commands | the system's package manager, e.g. `brew install jq` or `sudo apt install jq` (https://jqlang.org/download/) |
| `claude` | workers on claude | claude workers | command below (https://code.claude.com/docs/en/setup) |
| `codex` | workers on codex | codex workers | command below (https://github.com/openai/codex) |
| `agy` (Antigravity CLI) | workers on agy | agy workers | command below (https://antigravity.google/docs/getting-started?tab=cli) |
| `npx` (Node) | `cost.py` | the cost report | the system's package manager (https://nodejs.org/en/download) |

```bash
curl -fsSL https://herdr.dev/install.sh | sh                   # herdr
curl -fsSL https://claude.ai/install.sh | bash                 # claude
curl -fsSL https://chatgpt.com/codex/install.sh | sh           # codex
curl -fsSL https://antigravity.google/cli/install.sh | bash    # agy
```
