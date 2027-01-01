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
from __future__ import annotations

import argparse
import os
import re
import sys
from dataclasses import dataclass

from hpw import commands, paths
from hpw.state.owners import BRIEF_MODES


@dataclass(frozen=True)
class Options:
    role: str | None = None
    worktree: str | None = None
    branch: str | None = None
    repository: str | None = None
    summary: str | None = None
    name: str | None = None
    workdir: str | None = None
    outside: list[tuple[str, str]] | None = None
    agent: str | None = None
    mode: str | None = None
    read_only: bool = False


# Recognize old generated paragraphs only to remove them when refreshing an existing brief.
QUESTION = ("If you need a decision before you can go on, end your turn with a `## Question` heading that says what "
            "you need, instead of asking in this pane. ")
ONE = "End with one of these two headings, never both. "
EXACT = ONE + "The heading is a line that reads exactly `## Result` or `## Question`. "
LAST = "Do not push or open a pull request."   # start.py waits for this sentence on the worker's screen
TAIL = (
    "When the work is done, commit any changes you made to this branch, and end your final response "
    "with a `## Result` heading that covers the change summary, test results and open issues. "
    + QUESTION + EXACT + LAST
)
NO_BRANCH_TAIL = (
    "When the work is done, end your final response with a `## Result` heading that covers what you did, "
    "test results and open issues. You have no branch of your own: do not commit, and change no file git tracks. "
    + QUESTION + EXACT + LAST
)
READ_ONLY_TAIL = (
    "When the work is done, end your final response with a `## Result` heading that covers what you did, "
    "test results and open issues. You are a read-only worker: do not commit, and write only in the owner's worker "
    "folder your brief gives. " + QUESTION + EXACT + LAST
)
SUBAGENTS = ("Use subagents for your own task as you need (searches, helpers), but start none to review, verify or "
             "evaluate your work unless a step of this brief asks for that review.")
# every closing paragraph a rerun replaces, including earlier versions of the heading instructions
LEGACY_TAILS = tuple(t.replace(q, "").replace(e, "") for t in (TAIL, NO_BRANCH_TAIL, READ_ONLY_TAIL)
                     for q in ("", QUESTION) for e in ("", ONE, EXACT))
DECLARE = os.path.join(os.path.realpath(paths.SCRIPTS), "declare.py")
REPORT = (f'When you finish the task, run `{commands.declare(DECLARE, "result")}` as your last command, then end '
          'the turn with your result, including the change summary, test results and open issues. '
          f'If you need a decision to proceed, run `{commands.declare(DECLARE, "question")}` as your last command, '
          'then end the turn with your question. '
          'Declare only one kind per turn. ' + LAST)
TAIL = "Commit any changes you made to this branch when the work is done. " + REPORT
NO_BRANCH_TAIL = "You have no branch of your own: do not commit, and change no file git tracks. " + REPORT
READ_ONLY_TAIL = ("You are a read-only worker: do not commit, and write only in the owner's worker folder "
                  "your brief gives. " + REPORT)
TAILS = (*LEGACY_TAILS, TAIL, NO_BRANCH_TAIL, READ_ONLY_TAIL)
ROLE = "## Worker role"
OLD_RULES = ("Write only in the worktree or directory your brief gives you and the outside paths it lists. "
         "Return work elsewhere as a HERDR-HANDOFF block in `## Result`. Send nothing to the orchestrator's pane. "
         "Do not start workers or create worktrees.")
RULES = OLD_RULES.replace("in `## Result`", "in your result reply")
CODEX = ('In your own linked worktree, the sandbox keeps `.git` read-only, so when `git add` or `git commit` '
         'is blocked, request escalated permission (`sandbox_permissions="require_escalated"`) for that command '
         'and complete the commit yourself.')
WORKDIR_LINE = "- Working directory: "
FENCE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")


def fence_update(line, in_fence, fence_mark):
    """Close a fence only with a run of the same character at least as long."""
    match = FENCE.match(line)
    if not match:
        return None
    mark = match.group(1)
    if not in_fence:
        return True, mark
    closes = mark[0] == fence_mark[0] and len(mark) >= len(fence_mark)
    return not closes, fence_mark


def strip_line(line, in_comment):
    """Keep text outside comments and carry an open comment to the next line."""
    buf, rest = "", line
    while rest:
        if in_comment:
            _, end, rest = rest.partition("-->")
            in_comment = not end
        else:
            text, start, rest = rest.partition("<!--")
            buf += text
            in_comment = bool(start)
    return buf, in_comment


def kept_line(line, buf):
    """Drop comment-only lines and trim space left by removed comments."""
    if buf == line:
        return line.rstrip()
    buf = buf.strip() if line.lstrip().startswith("<!--") else buf.rstrip()
    return buf or None


def strip_comments(text):
    """Remove <!-- ... --> outside code blocks, including multi-line comments."""
    out, in_fence, fence_mark, in_comment = [], False, "", False
    for line in text.splitlines():
        if not in_comment:
            update = fence_update(line, in_fence, fence_mark)
            if update is not None:
                in_fence, fence_mark = update
            if update is not None or in_fence:
                out.append(line)
                continue
        buf, in_comment = strip_line(line, in_comment)
        kept = kept_line(line, buf)
        if kept is not None:
            out.append(kept)
    if in_comment:
        raise ValueError("unclosed HTML comment")
    return "\n".join(out)


def check(text):
    problems = []
    for n, line in enumerate(text.splitlines(), 1):
        if re.search(r"\{\{[^}]*\}\}", line):
            problems.append(f"line {n}: unfilled placeholder: {line.strip()}")
        if "[NEEDS CLARIFICATION" in line:
            problems.append(f"line {n}: unresolved clarification: {line.strip()}")
    # empty section: a heading followed directly by a same-or-higher heading or end of file
    lines = text.splitlines()
    heads = [(i, len(m.group(1))) for i, line in enumerate(lines) if (m := re.match(r"^(#{2,6})\s", line))]
    for idx, (i, level) in enumerate(heads):
        j = len(lines)
        for k, lv in heads[idx + 1:]:
            if lv <= level:
                j = k
                break
        if not any(line.strip() for line in lines[i + 1:j]):
            problems.append(f"line {i + 1}: empty section: {lines[i].strip()} (fill or delete it)")
    return problems


def section_end(lines, start):
    """Index of the next level-1 or level-2 heading, or the end of the brief."""
    return next((k for k in range(start + 1, len(lines)) if re.match(r"^#{1,2}\s", lines[k])), len(lines))


def drop_section(lines, title):
    """Remove the level-2 section `title` (up to the next heading of level 1-2)."""
    while title in lines:
        i = lines.index(title)
        del lines[i:section_end(lines, i)]
    return lines


def section(lines, title):
    """The lines of the level-2 section `title` (without its heading), or []."""
    if title not in lines:
        return []
    i = lines.index(title)
    return lines[i + 1:section_end(lines, i)]


def worktree_lines(args):
    """The checkout and its repository, when known."""
    line = f"- Worktree: `{args.worktree}`" + (f" (branch `{args.branch}`)" if args.branch else "")
    return [line] + ([f"- Repository: `{args.repository}`"] if args.repository else [])


def worker_lines(args):
    if not args.name:
        return []
    lines = [f"- Worker: `{args.name}`"]
    if args.agent:
        mode = "tab-of" if args.read_only else "dir" if args.workdir else "worktree"
        lines.extend([f"- Mode: `{BRIEF_MODES[mode]}`", f"- Agent: `{args.agent}`"])
    return lines


def environment_block(args, kept_workdir=None):
    out = ["## Environment", ""]
    if args.role:
        out.append(f"- Role: {args.role}")
    if args.workdir:
        out.append(f"{WORKDIR_LINE}`{args.workdir}` (no worktree or branch of its own)")
    elif kept_workdir and not (args.worktree or args.branch):
        out.append(kept_workdir)              # a rerun with other options: still a worker without a worktree
    elif args.worktree:
        out += worktree_lines(args)
    elif args.branch:
        out.append(f"- Branch: `{args.branch}`")
    if args.workdir or args.worktree:
        out += worker_lines(args)
    for p, reason in args.outside or []:
        out.append(f"- Outside path: `{p}` \u2014 {reason}")
    return out if len(out) > 2 else []


def closing_paragraph(args, lines):
    """The options decide; without them, the brief's Environment does (a rerun of a --workdir brief)."""
    if args.mode:
        return {"worktree": TAIL, "tab-of": READ_ONLY_TAIL, "dir": NO_BRANCH_TAIL}[args.mode]
    if args.read_only:
        return READ_ONLY_TAIL
    if args.workdir:
        return NO_BRANCH_TAIL
    if args.worktree or args.branch:
        return TAIL
    return NO_BRANCH_TAIL if any(line.startswith(WORKDIR_LINE) for line in section(lines, "## Environment")) else TAIL


class BriefError(ValueError):
    """A brief could not be finalized; the message names the path."""


def validate_options(args, path):
    if args.workdir and (args.worktree or args.branch):
        raise BriefError(f"{path}: --workdir is for a worker without a worktree; it does not go with --worktree or --branch")
    if args.repository and not args.worktree:
        raise BriefError(f"{path}: --repository names the repository of a worktree; it goes with --worktree")
    for p, _ in args.outside or []:
        if not os.path.isabs(p):
            raise BriefError(f"{path}: --outside path must be absolute: {p}")


def read_text(path, description):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError as e:
        raise BriefError(f"{path}: cannot read {description}: {e.strerror}") from e


def replace_environment(args, lines):
    kept = next((line for line in section(lines, "## Environment") if line.startswith(WORKDIR_LINE)), None)
    env = environment_block(args, kept)
    if not env:
        return
    drop_section(lines, "## Environment")
    at = next((i + 1 for i, line in enumerate(lines) if line.startswith("# ")), 0)
    lines[at:at] = ([""] if at else []) + env + [""]


def replace_sections(args, lines):
    drop_section(lines, ROLE)
    if not args.mode:
        replace_environment(args, lines)


def brief_content(path, text):
    """Remove earlier closing lines."""
    try:
        body = strip_comments(text)
    except ValueError as e:
        raise BriefError(f"{path}: {e}") from e
    endings = (*TAILS, SUBAGENTS, OLD_RULES, RULES, CODEX)
    lines = [line for line in body.splitlines() if line.strip() not in endings]
    return lines


def closing_lines(args, tail):
    """The final sentence is start.py's completion signal."""
    yield RULES
    if args.agent == "codex" and tail == TAIL:
        yield CODEX
    yield SUBAGENTS
    yield tail


def fill_title(args, lines):
    values = {"{{name}}": args.name, "{{summary}}": args.summary}
    supplied = {key: value for key, value in values.items() if value is not None}
    for i, line in enumerate(lines):
        if not line.strip():
            continue
        if line.startswith("# "):
            lines[i] = re.sub(r"{{name}}|{{summary}}", lambda m: supplied.get(m[0], m[0]), line)
        break


def finalized(text: str, options: Options, path: str) -> str:
    """Return the finished text without touching the file named in errors."""
    validate_options(options, path)
    lines = brief_content(path, text)
    fill_title(options, lines)
    replace_sections(options, lines)
    body = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    problems = check(body)
    if problems:
        raise BriefError(f"{path}: not finalized\n" + "\n".join(f"  - {p}" for p in problems))
    tail = closing_paragraph(options, lines)
    result = "\n\n".join([body, *closing_lines(options, tail)]) + "\n"
    # Preflight must catch encoding errors before the writer truncates the brief.
    try:
        result.encode("utf-8")
    except UnicodeEncodeError as e:
        raise BriefError(f"{path}: cannot encode brief as UTF-8: {e.reason}") from e
    return result


def write_brief(path, body):
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(body)
    except OSError as e:
        raise BriefError(f"{path}: cannot write brief: {e.strerror}") from e


def finalize_file(path: str, options: Options) -> None:
    """Check conflicting options before reading, even when the file is missing."""
    validate_options(options, path)
    text = read_text(path, "brief")
    write_brief(path, finalized(text, options, path))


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
        finalize_file(path, Options(**args))
    except BriefError as e:
        print(e, file=sys.stderr)
        return 1
    print(path)
    return 0
