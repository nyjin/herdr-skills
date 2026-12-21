#!/usr/bin/env python3
"""Finalize a filled worker brief.

Usage: finalize-brief.py BRIEF [--role TEXT] [--worktree PATH] [--branch NAME] [--repository PATH] [--name NAME]
                         [--workdir PATH] [--outside PATH REASON]... [--then FILE] [--agent claude|codex|agy]
                         [--result-path PATH] [--read-only]

Strips HTML comments outside code blocks and writes the sections its options give (references/brief-filling.md).
Rejects remaining {{...}} placeholders, [NEEDS CLARIFICATION markers and empty sections, naming the lines to fix.
Ends the brief with the optional result-file line, the instruction on subagents (no review, verification or
evaluation subagents unless the brief asks for that review), and one closing paragraph: commit work on the branch,
report under a line reading exactly ## Result or ## Question, and do not push or open a pull request. For --workdir
the closing paragraph forbids commits and changes to git-tracked files; for --read-only it forbids commits and
limits writes to the owner's worker folder.

--then FILE supplies the On completion section before the closing lines. Keep heading lines at levels 1 and 2
out of FILE: a rerun replaces sections by heading.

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
SUBAGENTS = ("Use subagents for your own task as you need (searches, helpers), but start none to review, verify or "
             "evaluate your work unless a step of this brief asks for that review.")
# every closing paragraph a rerun replaces, those without QUESTION or EXACT included
TAILS = tuple(t.replace(q, "").replace(e, "") for t in (TAIL, NO_BRANCH_TAIL, READ_ONLY_TAIL)
              for q in ("", QUESTION) for e in ("", EXACT))
RESULT_LINE = "Also write your `## Result` or `## Question` section, as it stands, to "
ROLE = "## Worker role"
TITLE = re.compile(r"^# \[([^\]]+)\]")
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


def drop_section(lines, title):
    """Remove the level-2 section `title` (up to the next heading of level 1-2)."""
    while title in lines:
        i = lines.index(title)
        j = next((k for k in range(i + 1, len(lines)) if re.match(r"^#{1,2}\s", lines[k])), len(lines))
        del lines[i:j]
    return lines


def section(lines, title):
    """The lines of the level-2 section `title` (without its heading), or []."""
    if title not in lines:
        return []
    i = lines.index(title)
    j = next((k for k in range(i + 1, len(lines)) if re.match(r"^#{1,2}\s", lines[k])), len(lines))
    return lines[i + 1:j]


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
    ap.add_argument("--then", metavar="FILE",
                    help="file whose content becomes the On completion section, placed before the closing paragraph")
    ap.add_argument("--agent", choices=("claude", "codex", "agy"),
                    help="agy: write the Worker role section (agy's SessionStart adds no context); others remove it")
    ap.add_argument("--result-path", metavar="PATH",
                    help="where the worker also writes its ## Result or ## Question section itself")
    ap.add_argument("--read-only", action="store_true",
                    help="for a read-only worker beside an owner: the closing paragraph tells it not to commit and "
                         "to write only in the owner's folder (pass it again on later runs)")
    return ap.parse_args()


def closing_paragraph(args, lines):
    """The options decide; without them, the brief's Environment does (a rerun of a --workdir brief)."""
    if args.read_only:
        return READ_ONLY_TAIL
    if args.workdir or args.worktree or args.branch:
        return NO_BRANCH_TAIL if args.workdir else TAIL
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


def read_completion(path):
    if not path:
        return None
    then = read_text(path, "--then file").rstrip("\n")
    if not then.strip():
        raise BriefError(f"{path}: --then file is empty")
    return then


def worker_role(args, lines):
    if args.agent != "agy":
        return None
    title = next((m.group(1) for l in lines if (m := TITLE.match(l))), None)
    if not title:
        raise BriefError(f'{args.brief}: --agent agy needs the title "# [<name>] ..." to name the worker')
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "hooks"))
    import route
    return [ROLE, "", route.role_worker(title), "",
            "A HERDR-HANDOFF block has this format (end your `## Result` with it, filled in):", "",
            "```text", route.handoff(None), "```"]


def replace_environment(args, lines):
    kept = next((l for l in section(lines, "## Environment") if l.startswith(WORKDIR_LINE)), None)
    env = environment_block(args, kept)
    if not env:
        return
    drop_section(lines, "## Environment")
    at = next((i + 1 for i, l in enumerate(lines) if l.startswith("# ")), 0)
    lines[at:at] = ([""] if at else []) + env + [""]


def insert_role(lines, role):
    if not role:
        return
    at = next((i for i, l in enumerate(lines) if l == "## Environment"), None)
    if at is not None:
        at = next((k for k in range(at + 1, len(lines)) if re.match(r"^#{1,2}\s", lines[k])), len(lines))
    else:
        at = next((i + 1 for i, l in enumerate(lines) if l.startswith("# ")), 0)
    lines[at:at] = [""] + role + [""]


def replace_sections(args, lines, then):
    role = worker_role(args, lines)
    if args.agent:
        drop_section(lines, ROLE)
    replace_environment(args, lines)
    insert_role(lines, role)
    if then is not None:
        drop_section(lines, "## On completion")
        lines += ["", "## On completion", "", then]


def brief_content(args, text):
    """Remove earlier closing lines and keep the result-file line for the new ending."""
    try:
        body = strip_comments(text)
    except ValueError as e:
        raise BriefError(f"{args.brief}: {e}") from e
    body = "\n".join(l for l in body.splitlines() if l.strip() not in TAILS and l.strip() != SUBAGENTS)
    lines = body.splitlines()
    result_line = next((l for l in lines if l.startswith(RESULT_LINE)), None)
    lines = [l for l in lines if not l.startswith(RESULT_LINE)]
    if args.result_path:
        result_line = f"{RESULT_LINE}{args.result_path}."
    return lines, result_line


def finalize_text(args, text, then):
    lines, result_line = brief_content(args, text)
    replace_sections(args, lines, then)
    body = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    problems = check(body)
    if problems:
        raise BriefError(f"{args.brief}: not finalized\n" + "\n".join(f"  - {p}" for p in problems))
    tail = closing_paragraph(args, lines)
    return body + ("\n\n" + result_line if result_line else "") + "\n\n" + SUBAGENTS + "\n\n" + tail + "\n"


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
        then = read_completion(args.then)
        text = read_text(args.brief, "brief")
        write_brief(args.brief, finalize_text(args, text, then))
    except BriefError as e:
        print(e, file=sys.stderr)
        return 1
    print(args.brief)
    return 0


if __name__ == "__main__":
    sys.exit(main())
