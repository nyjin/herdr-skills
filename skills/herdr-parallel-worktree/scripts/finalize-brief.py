#!/usr/bin/env python3
"""Finalize a filled worker brief.

Usage: finalize-brief.py BRIEF [--role TEXT] [--worktree PATH] [--branch NAME] [--repository PATH] [--name NAME] [--summary TEXT]
                         [--workdir PATH] [--outside PATH REASON]... [--agent claude|codex|agy]
                         [--read-only] [--mode MODE]

Strips HTML comments outside code blocks (the filling guidance in assets/brief-template.md) and writes the
sections its options give.
Rejects remaining {{...}} placeholders, [NEEDS CLARIFICATION markers and empty sections, naming the lines to fix.
Every closing includes write limits, HERDR-HANDOFF, pane and nesting rules.
Codex worktree owners get git escalation guidance.
Ends the brief with the instruction on subagents (no review, verification or
evaluation subagents unless the brief asks for that review), and one closing paragraph: commit work on the branch,
declare a result or question with declare.py as the last command before the final message, and do not push or open a pull request.
For --workdir the closing paragraph forbids commits and changes to git-tracked files; for --read-only it forbids commits
and limits writes to the owner's worker folder.

--mode worktree|tab-of|dir selects the closing paragraph directly, without rewriting the Environment section.
It is used for follow-ups by send.py.

Exit 0: rewrites the file, prints its path on stdout.
Exit 1: stderr explains the failure; validation failures leave the file unchanged.
Exit 2: invalid CLI arguments.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import finalize_brief  # noqa: E402

READ_ONLY_TAIL = finalize_brief.READ_ONLY_TAIL  # Also imported by the live read-only checks.


def parse_args():
    ap = argparse.ArgumentParser(prog="finalize-brief.py", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("brief", metavar="BRIEF", help="the filled brief file (rewritten in place)")
    ap.add_argument("--role", help="the worker's role, written to the Environment section")
    ap.add_argument("--worktree", metavar="PATH", help="the worker's worktree path")
    ap.add_argument("--branch", metavar="NAME", help="the worker's branch, written after the worktree path")
    ap.add_argument("--repository", metavar="PATH",
                    help="the main checkout of the worktree's repository, written below the worktree path")
    ap.add_argument("--summary", help="fills {{summary}} in the title")
    ap.add_argument("--name", metavar="NAME", help="fills {{name}} in the title and records the worker below the worktree path")
    ap.add_argument("--workdir", metavar="PATH",
                    help="for a worker without a worktree: the directory it works in; the closing paragraph then "
                         "tells it not to commit (kept on later runs)")
    ap.add_argument("--outside", nargs=2, action="append", metavar=("PATH", "REASON"),
                    help="an absolute path outside the worktree the worker may use, and why (repeatable)")
    ap.add_argument("--agent", choices=("claude", "codex", "agy"),
                    help="codex worktree owners get commit permission instructions")
    ap.add_argument("--read-only", action="store_true",
                    help="for a read-only worker beside an owner: the closing paragraph tells it not to commit and "
                         "to write only in the owner's folder (pass it again on later runs)")
    ap.add_argument("--mode", choices=("worktree", "tab-of", "dir"), help="select the closing paragraph")
    return ap.parse_args()


def main():
    args = vars(parse_args())
    path = args.pop("brief")
    try:
        finalize_brief.finalize_file(path, finalize_brief.Options(**args))
    except finalize_brief.BriefError as e:
        print(e, file=sys.stderr)
        return 1
    print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
