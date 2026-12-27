# Configuration and events

## Configuration — `config.json` in three layers

One schema (`references/config.schema.json`), read from three layers and merged in this order; `start.py`'s `--agent`, `--model`, `--effort` and `--arg` still win over every layer, for that worker only. `config.py show` (SKILL.md, "Commands") prints the merged config and each layer's file.

| Layer | File | Holds |
|---|---|---|
| built-in | the skill's `assets/config.json` | the defaults below |
| user | `DATA_DIR/config.json` | what the user changes; may be absent |
| repository | `DATA_DIR/repos/<key>/config.json` | what differs for one repository, and `initialized`. `<key>` is the repository's main checkout path with every character outside `[A-Za-z0-9]` replaced by `-`. Outside git there is none (`config.py show` without `--root`) |

`DATA_DIR` (SKILL.md, "Workers") does not depend on how the skill was installed, so settings survive skill updates, and per-repository settings live there too, never in the repository.

| Key | Default | Purpose |
|----|----|------|
| `agents` | claude `["--permission-mode", "auto"]`, codex `["--approve-for-me"]`, agy `[]` | Per agent (`claude`, `codex`, `agy`): `args` passed to it, and optional `model` and `effort`. Without `model` or `effort` the agent uses its own default. Merged key by key; a later layer's `model` or `effort` wins, and its `args` replace the earlier list as a whole |
| `defaultAgent` | `"claude"` | The agent a worker runs when you name none; the later layer wins |
| `hooks` | `"on"` | `"on"` or `"off"`: whether the routing hooks act. User layer only |
| `events` | none | Steps run at a worker's moments (below). Appended in layer order; a step with the `name` of an earlier layer's step replaces it in place, and `{"name": …, "skip": true}` removes it. Within one layer's event a name is used once, a skip's included |
| `initialized` | `false` | Repository layer only: the one-time notice about that repository's file was shown (SKILL.md step 4) |

Every key is optional. The skill runs on the defaults without asking anything; the user changes settings only when they want to. What a user wants in every brief goes into their request, not into the config.

## Events

Each event is an ordered list of steps: a command (`{"run": "npm ci"}`, `sh -c` in the worker's worktree or directory, with `HERDR_PW_WORKER`, `HERDR_PW_BRANCH`, `HERDR_PW_ROOT` (the main checkout) and `HERDR_PW_AGENT` set (outside git, `HERDR_PW_BRANCH` and `HERDR_PW_ROOT` are empty); a non-zero exit fails it) or something sent to the worker (`{"prompt": "…"}`, or `{"prompt_file": "finish.md"}`, read from that layer's folder). A skill is invoked by writing its call, e.g. `/<skill name>` (claude, agy) or `$<skill name>` (codex). Steps run one at a time, in order; a prompt's turn is waited for before the next step.

| Event | Fired by | When | Steps | A failing step |
|---|---|---|---|---|
| `pre-start` | `start.py` (`--root` and `--dir`), a cleaned worker reopened with `--existing` included | the worktree exists, the agent is not started | `run` | the agent is not started (exit 1) |
| `post-start` | `start.py` (`--root` and `--dir`) | the agent runs, before its task | `run`, `prompt` | the task is not sent (exit 4) |
| `pre-cleanup` | cleaning up a picked worker | before the worktree is removed | `run`; `prompt` only while the worker's agent runs, else skipped | the worktree is kept |

A repository's teardown (stopping the containers a worker started, for example) is a `pre-cleanup` step. What one task does once its work is done is the last step of its brief, not an event.

## Changing a setting

When the user asks to change a setting ("run codex workers on `<model>`", "run `npm ci` before workers start in this repository"), confirm the new value and the layer (the user file for every repository, the repository file for one), and write that key with `jq` into the file `files` names, leaving the other keys alone; create the file when it is missing. `hooks` is changed with `manage.py` (SKILL.md, "Commands"). If they want different values **for this run only**, leave the files alone.
