# A worker without a worktree

Coding work in a repository always gets a worktree (SKILL.md steps 1–3). Some work still has to be visible in the sidebar but must not, or need not, have a worktree: the user or the repository's rules forbid a worktree or branch for it, or it changes no repository at all (an evaluation, or a research or review session that writes its findings to a work folder). Start it as a worker without a worktree, working in a directory `DIR` that is outside git or ignored by it. It changes no file git tracks and never commits.

```bash
python3 "<skill directory>/scripts/start.py" --name <name> --summary '<one-line task summary>' --brief "<brief path>" --dir "<DIR>"
```

- `start.py --dir` (SKILL.md, "Commands") starts it as a tab, never a workspace, in the space `start.py` gives the repository `DIR` is in (this session's space when `DIR` is outside git), with `HERDR_PW_WORKER=<name>` so the hooks treat it as a worker. Never start such a session with a bare `herdr tab create`: without that variable it is taken for an orchestrator.
- The brief: SKILL.md step 2 without the template's commit or branch steps. `runs.py` does not list it, so find its worker folder again as the newest `$BRIEFS/<name>-<stamp>/` folder. `start.py` finalizes it for a working directory, so its closing paragraph says not to commit.
- The hooks check a worker's writes against its home, the checkout its directory is in. When `DIR` is outside git there is no home to compare with, so nothing stops its writes anywhere: its brief must say where it writes. When `DIR` is a git-ignored folder in a checkout, the hooks treat that checkout as its home; when that checkout is a worktree another worker's brief names, only `DIR` is its own, and its writes elsewhere in that worktree are denied.
- Its name must differ from every running worker's: `send.py`, `wait.py` and the report hooks find a worker by name.
- Its brief names no worktree, so cleanup never lists it; once its tab is gone, `start.py --replace` starts a fresh session for it in `DIR`. Follow it as every worker this orchestrator started: step 4's wait without names covers it (SKILL.md steps 4 and 5). More work for it is delivered as to any worker (`references/deliver.md`).
- When the user asks to clean it up, close its tab: `herdr tab close "$(herdr agent get <name> | jq -r .result.agent.tab_id)"`.
