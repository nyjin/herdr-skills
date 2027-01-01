#!/usr/bin/env python3
"""Give a worker its own shell in workspace W, after herdr's plugins have laid out that workspace.

Usage:
  worker-pane.py --workspace W --worktree WT --name N --since MS [--home H] [--root-tab T --root-pane P]
                 [--timeout-ms 15000] [--quiet-ms 2000] [--poll-ms 200]

A plugin may fill a new workspace with tabs and start programs in them, the root pane included, so:
1. Wait until every plugin handler of worktree.created/opened since --since has finished and none started for
   --quiet-ms.
2. Reuse the root tab (--root-tab/--root-pane, from place.py) only when the plugin log shows no handler at all and
   the tab holds that one idle shell in WT: split it, check again, close the root pane, rename the tab N.
3. Otherwise create a tab labelled N in W, cwd WT, with HERDR_PW_WORKER=N, HERDR_PW_HOME=H when --home is given
   (empty: no worktree of its own) and HERDR_SKILLS_DATA_HOME when set.
4. Wait until the worker's shell is idle at its prompt.

Prints JSON: {"tab", "pane", "settled", "handlers": [{"plugin", "event", "status"}], "still_running", "log_error",
"shell_ready", "reused_root_tab", "reuse_skipped"}. "reuse_skipped" is null, or why the root tab was not reused:
not-offered, no-plugin-log, log-error, not-settled, plugins-reacted, tab-changed, pane-changed, agent-running,
shell-busy, split-failed, new-shell-not-ready, root-changed, close-failed, or rename-failed when it was reused but
kept its label. A late plugin or shell is reported, not fatal. Exits 1, herdr's error on stderr, only when the tab
cannot be created.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import worker_pane  # noqa: E402


def main():
    args = worker_pane.parser(__doc__).parse_args()
    try:
        result = worker_pane.open_tab(worker_pane.Spec(**vars(args)))
    except worker_pane.PaneError as e:
        print(e, file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
