# A worker without a worktree

Coding work in a repository always gets a worktree (SKILL.md steps 1–3). Some work still has to be visible in the sidebar but must not, or need not, have a worktree: the user or the repository's rules forbid a worktree or branch for it, or it changes no repository at all (an evaluation, or a research or review session that writes its findings to a work folder). Start it as a worker without a worktree, working in a directory `DIR` that is outside git or ignored by it. It changes no file git tracks and never commits.

```bash
python3 "<skill directory>/scripts/start.py" --name <name> --summary '<one-line task summary>' --brief "<brief path>" --dir "<DIR>"
```

- `start.py --dir` (SKILL.md, "Commands") starts it as a tab, never a workspace, in the space `start.py` gives the repository `DIR` is in (this session's space when `DIR` is outside git), with `HERDR_PW_WORKER=<name>` so the hooks treat it as a worker. Never start such a session with a bare `herdr tab create`: without that variable it is taken for an orchestrator.
- The brief: SKILL.md step 2 without the template's commit or branch steps. `runs.py` does not list it, so find its worker folder again as the newest `$BRIEFS/<name>-<stamp>/` folder. `start.py` finalizes it for a working directory, so its closing paragraph says not to commit.
- The hooks check a worker's writes against its home, the checkout its directory is in. When `DIR` is outside git there is no home to compare with, so nothing stops its writes anywhere: its brief must say where it writes. When `DIR` is a git-ignored folder in a checkout, the hooks treat that checkout as its home; when that checkout is a worktree another worker's brief names, only `DIR` is its own, and its writes elsewhere in that worktree are denied.
- Its name must differ from every running worker's: `send.py` and `wait.py` find a worker by name.
- Its brief names no worktree, so cleanup never lists it; once its tab is gone, `start.py --replace` starts a fresh session for it in `DIR`. Follow it as every worker this orchestrator started: step 4's wait without names covers it (SKILL.md steps 4 and 5). More work for it is delivered as to any worker (`references/deliver.md`).
- When the user asks to clean it up, close its tab: `herdr tab close "$(herdr agent get <name> | jq -r .result.agent.tab_id)"`.

## A target folder's owner

Coding work in a folder outside git (SKILL.md step 0, `runs.py root` exit 3) runs as the owner of that **target folder**, started with `--dir "<target folder>"`. Everything above holds for it, and:

- **One owner per target folder.** Two target folders overlap when one is the other or lies inside it, and overlapping folders count as one. Every write lands in that folder, so its tasks go to its one owner, one after another, in place of parallel workers, worktrees and branches. A plan's next task, or a separate task, starts in a fresh owner session (`start.py --replace`, SKILL.md, "Workers"). `start.py --dir` refuses a second owner while any orchestrator's worker record names an overlapping target folder whose agent herdr still runs, and names the owner already there. When this orchestrator started that owner, more work for the folder goes to it (`references/deliver.md`). When the refusal ends in `, started by another session`, hand that worker nothing, since its reports go to the session that started it: tell the user that another session holds the folder, so the work cannot be done here, and stop.
- **No branch, so no commits**: its task report gives none (SKILL.md step 5), and a restart brief names none.
- **Read-only workers**, only on request, as beside any owner (SKILL.md step 6): `start.py --tab-of <name>` places one in the target folder, the owner's recorded `home`, and records it as a read-only worker. Its brief ends with the read-only closing paragraph (no commit, write only in the owner's worker folder), and that paragraph, not its directory, sets where it writes.
- **Where each writes**: the hooks set no limit here (above), so a read-only worker's brief, like the owner's, says where it may write.
- **Closing**: when the user asks, close the owner's tab as above, and each of its read-only workers' tabs the same way.
- **Config**: there is no repository layer; `config.py show` without `--root` gives the built-in and user layers.
