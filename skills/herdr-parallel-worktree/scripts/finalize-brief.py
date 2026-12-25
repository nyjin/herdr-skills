#!/usr/bin/env python3
"""Finalize a filled worker brief.

Usage: finalize-brief.py BRIEF [--role TEXT] [--worktree PATH] [--branch NAME] [--repository PATH] [--name NAME]
                         [--workdir PATH] [--outside PATH REASON]... [--agent claude|codex|agy]
                         [--result-path PATH] [--read-only] [--mode MODE]

Strips HTML comments outside code blocks (the filling guidance in assets/brief-template.md) and writes the
sections its options give.
Rejects remaining {{...}} placeholders, [NEEDS CLARIFICATION markers and empty sections, naming the lines to fix.
Every closing includes write limits, HERDR-HANDOFF, pane and nesting rules.
Codex worktree owners get git escalation guidance.
Ends the brief with the optional result-file line, the instruction on subagents (no review, verification or
evaluation subagents unless the brief asks for that review), and one closing paragraph: commit work on the branch,
report under a line reading exactly ## Result or ## Question, and do not push or open a pull request. For --workdir
the closing paragraph forbids commits and changes to git-tracked files; for --read-only it forbids commits and
limits writes to the owner's worker folder. In all modes --result-path also permits that single report file.

--mode worktree|tab-of|dir selects the closing paragraph directly, without rewriting the Environment section.
It is used for follow-ups by send.py.

Exit 0: rewrites the file, prints its path on stdout.
Exit 1: stderr explains the failure; validation failures leave the file unchanged.
Exit 2: invalid CLI arguments.
"""
import argparse
import os
import re
import sys

QUESTION = ("If you need a decision before you can go on, end your turn with a `## Question` heading that says what "
            "you need, instead of asking in this pane. ")
EXACT = "The heading is a line that reads exactly `## Result` or `## Question`. "   # report.py matches no variant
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
# A report file is an exception to both the shared limits and the read-only closing.
READ_ONLY_RESULT_TAIL = READ_ONLY_TAIL.replace("folder your brief gives.", "folder your brief gives and the "
                                               "single result file named above.")
SUBAGENTS = ("Use subagents for your own task as you need (searches, helpers), but start none to review, verify or "
             "evaluate your work unless a step of this brief asks for that review.")
# every closing paragraph a rerun replaces, those without QUESTION or EXACT included
TAILS = tuple(t.replace(q, "").replace(e, "") for t in (TAIL, NO_BRANCH_TAIL, READ_ONLY_TAIL, READ_ONLY_RESULT_TAIL)
              for q in ("", QUESTION) for e in ("", EXACT))
RESULT_LINE = "Also write your `## Result` or `## Question` section, as it stands, to "
ROLE = "## Worker role"
RULES = ("Write only in the worktree or directory your brief gives you and the outside paths it lists. "
         "Return work elsewhere as a HERDR-HANDOFF block in `## Result`. Send nothing to the orchestrator's pane. "
         "Do not start workers or create worktrees.")
RESULT_RULES = RULES.replace("outside paths it lists.", "outside paths it lists, plus the one result file named above.")
CODEX = ('In your own linked worktree, the sandbox keeps `.git` read-only, so when `git add` or `git commit` '
         'is blocked, request escalated permission (`sandbox_permissions="require_escalated"`) for that command '
         'and complete the commit yourself.')
WORKDIR_LINE = "- Working directory: "
FENCE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")


def strip_comments(text):
    """Remove <!-- ... --> outside code blocks, including multi-line comments."""
    out, in_fence, fence_mark, in_comment = [], False, "", False
    for line in text.splitlines():
        if not in_comment:
            m = FENCE.match(line)
            if m:
                mark = m.group(1)
                if not in_fence:
                    in_fence, fence_mark = True, mark
                elif mark[0] == fence_mark[0] and len(mark) >= len(fence_mark):
                    in_fence = False
                out.append(line)
                continue
            if in_fence:
                out.append(line)
                continue
        buf, rest = "", line
        while rest:
            if in_comment:
                end = rest.find("-->")
                if end < 0:
                    rest = ""
                else:
                    rest, in_comment = rest[end + 3:], False
            else:
                start = rest.find("<!--")
                if start < 0:
                    buf, rest = buf + rest, ""
                else:
                    buf, rest, in_comment = buf + rest[:start], rest[start + 4:], True
        if buf != line:
            # drop comment-only lines; trim whitespace left where a comment was
            buf = buf.strip() if line.lstrip().startswith("<!--") else buf.rstrip()
            if buf:
                out.append(buf)
        else:
            out.append(line.rstrip())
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
    lines = [l for l in text.splitlines()]
    heads = [(i, len(m.group(1))) for i, l in enumerate(lines) if (m := re.match(r"^(#{2,6})\s", l))]
    for idx, (i, level) in enumerate(heads):
        j = len(lines)
        for k, lv in heads[idx + 1:]:
            if lv <= level:
                j = k
                break
        if not any(l.strip() for l in lines[i + 1:j]):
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
    """The worktree line, with --repository the repository line and with --name the worker line: the skill's record
    of whose worktree it is, in which repository (scripts/hooks/owners.py reads them back)."""
    line = f"- Worktree: `{args.worktree}`" + (f" (branch `{args.branch}`)" if args.branch else "")
    return ([line] + ([f"- Repository: `{args.repository}`"] if args.repository else [])
            + ([f"- Worker: `{args.name}`"] if args.name else []))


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
    for p, reason in args.outside or []:
        out.append(f"- Outside path: `{p}` \u2014 {reason}")
    return out if len(out) > 2 else []


def parse_args():
    ap = argparse.ArgumentParser(prog="finalize-brief.py", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("brief", metavar="BRIEF", help="the filled brief file (rewritten in place)")
    ap.add_argument("--role", help="the worker's role, written to the Environment section")
    ap.add_argument("--worktree", metavar="PATH", help="the worker's worktree path")
    ap.add_argument("--branch", metavar="NAME", help="the worker's branch, written after the worktree path")
    ap.add_argument("--repository", metavar="PATH",
                    help="the main checkout of the worktree's repository, written below the worktree path")
    ap.add_argument("--name", metavar="NAME", help="the worker's name, written below the worktree path")
    ap.add_argument("--workdir", metavar="PATH",
                    help="for a worker without a worktree: the directory it works in; the closing paragraph then "
                         "tells it not to commit (kept on later runs)")
    ap.add_argument("--outside", nargs=2, action="append", metavar=("PATH", "REASON"),
                    help="an absolute path outside the worktree the worker may use, and why (repeatable)")
    ap.add_argument("--agent", choices=("claude", "codex", "agy"),
                    help="codex worktree owners get commit permission instructions")
    ap.add_argument("--result-path", metavar="PATH",
                    help="the one extra file the worker may write for its ## Result or ## Question, even read-only")
    ap.add_argument("--read-only", action="store_true",
                    help="for a read-only worker beside an owner: the closing paragraph tells it not to commit and "
                         "to write only in the owner's folder and any result file (pass it again on later runs)")
    ap.add_argument("--mode", choices=("worktree", "tab-of", "dir"), help="select the closing paragraph")
    return ap.parse_args()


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
    return NO_BRANCH_TAIL if any(l.startswith(WORKDIR_LINE) for l in section(lines, "## Environment")) else TAIL


class BriefError(ValueError):
    """A brief could not be finalized; the message is printed to stderr."""


def validate_options(args):
    path = args.brief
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
    kept = next((l for l in section(lines, "## Environment") if l.startswith(WORKDIR_LINE)), None)
    env = environment_block(args, kept)
    if not env:
        return
    drop_section(lines, "## Environment")
    at = next((i + 1 for i, l in enumerate(lines) if l.startswith("# ")), 0)
    lines[at:at] = ([""] if at else []) + env + [""]


def replace_sections(args, lines):
    drop_section(lines, ROLE)
    if not args.mode:
        replace_environment(args, lines)


def previous_result(body):
    """Recognize a file instruction only as part of the generated closing paragraphs.

    A follow-up can quote the instruction in prose or in a fenced example. In particular,
    a body ending in that sentence acquires a plain RULES paragraph on the first run.
    Only RESULT_RULES is evidence that the earlier run actually granted the exception.
    """
    parts = body.rstrip().rsplit("\n\n", 5)
    if parts[-1] not in TAILS or parts[-2:-1] != [SUBAGENTS]:
        return None
    if parts[-3:-2] == [CODEX]:
        parts.pop(-3)
    if len(parts) < 4 or parts[-3] != RESULT_RULES:
        return None
    line = parts[-4]
    return line if line.startswith(RESULT_LINE) and "\n" not in line else None


def brief_content(args, text):
    """Remove earlier closing lines and keep the result-file line for the new ending."""
    try:
        body = strip_comments(text)
    except ValueError as e:
        raise BriefError(f"{args.brief}: {e}") from e
    result_line = previous_result(body)
    if result_line:
        body = body[:body.rindex(result_line)]
    endings = (*TAILS, SUBAGENTS, RULES, RESULT_RULES, CODEX)
    lines = [l for l in body.splitlines() if l.strip() not in endings]
    if args.result_path:
        result_line = f"{RESULT_LINE}{args.result_path}."
    return lines, result_line


def closing_lines(args, tail, result_line):
    """Place the exception beside its path; the final sentence is start.py's completion signal."""
    # A hookless worker must be able to deliver a question as well as a result.
    # Keep the path on its own line so a later run can replace it independently of
    # mode, without parsing a path out of prose or granting its parent directory.
    if result_line:
        yield result_line
        yield RESULT_RULES
    else:
        yield RULES
    if args.agent == "codex" and tail == TAIL:
        yield CODEX
    yield SUBAGENTS
    yield READ_ONLY_RESULT_TAIL if result_line and tail == READ_ONLY_TAIL else tail


def finalize_text(args, text):
    lines, result_line = brief_content(args, text)
    replace_sections(args, lines)
    body = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    problems = check(body)
    if problems:
        raise BriefError(f"{args.brief}: not finalized\n" + "\n".join(f"  - {p}" for p in problems))
    tail = closing_paragraph(args, lines)
    return "\n\n".join([body, *closing_lines(args, tail, result_line)]) + "\n"


def write_brief(path, body):
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(body)
    except OSError as e:
        raise BriefError(f"{path}: cannot write brief: {e.strerror}") from e


def main():
    args = parse_args()
    try:
        validate_options(args)
        text = read_text(args.brief, "brief")
        write_brief(args.brief, finalize_text(args, text))
    except BriefError as e:
        print(e, file=sys.stderr)
        return 1
    print(args.brief)
    return 0


if __name__ == "__main__":
    sys.exit(main())
