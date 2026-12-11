#!/usr/bin/env python3
"""Claude Code hooks that route worktree work to herdr-parallel-worktree inside herdr.

Usage (from a hooks config):
  route.py pre-tool-use           PreToolUse Bash(worktree add) / EnterWorktree / Agent / Task: worktree creation
                                  (R1-R3). A detached checkout (for reading) goes through for every caller, and so
                                  does the main session's EnterWorktree. The main session's other `git worktree add`
                                  and a worktree-isolated Agent are denied, and the work goes to a worker started with
                                  the skill. A subagent is told to hand the task back as a HERDR-HANDOFF block, a
                                  worker to do it itself. Main session, first task dispatch
                                  (Agent / Task) from a main checkout: saved as a draft and stopped once per session.
  route.py pre-tool-use-write     PreToolUse Write/Edit/MultiEdit/NotebookEdit: deny a subagent's or worker's write
                                  outside its own worktree, naming the target's owner (R4).
  route.py post-tool-use          PostToolUse in the main session. Agent/Task whose reply carries a HERDR-HANDOFF
                                  block: how to handle it (R6).
                                  Skill: a skill that dispatches per task gets a pointer to the dispatch guide.
  route.py session-start          SessionStart: tell the session its role, orchestrator or worker <name> (R9).
  route.py --agent codex|agy <pre-tool-use|session-start>
                                  The same worker rules for a codex or agy worker (design doc, 5.14), registered
                                  by `manage.py agent-hooks`: its hook input is turned into the events above
                                  (normalize), and a denial is written in that agent's format (codex: Claude
                                  Code's; agy: {"decision": "deny", "reason"}). Only for the worker's own agent and
                                  session (DATA_DIR/agents.json), so a codex or agy run started inside another
                                  worker is not judged as that worker. An agy worker's home comes from its record,
                                  never from its cwd (agy's first workspace). codex's session-start gives the
                                  worker role; agy's SessionStart adds no context, so its brief carries the role.

Who called: HERDR_PW_WORKER (put into each worker's tab environment by the skill) marks a herdr worker; `agent_id`
in the hook input marks a subagent. Owners come from DATA_DIR/runs.json (owners.py).

It does nothing — no output, no tokens — outside herdr (HERDR_ENV != 1) or when the user turned the hooks off
("hooks": "off" in DATA_DIR/config.json). Any unexpected error also results in no output, so a broken hook
never blocks the user's work.
"""
import os
import sys

# Arguments whose hooks never concern the plain main session (Write/Edit). For them, a run with neither
# `"agent_id"` in the raw input nor HERDR_PW_WORKER set ends here, before json or git are even imported: these
# hooks fire on every edit inside herdr. Any argument outside ALL_ARGS (an old install's registration of a removed
# hook) returns in main() without output.
NON_MAIN_ARGS = ("pre-tool-use-write",)
ALL_ARGS = ("pre-tool-use", "post-tool-use", "session-start") + NON_MAIN_ARGS
EVENT_OF_ARG = {"pre-tool-use": "PreToolUse", "pre-tool-use-write": "PreToolUse", "post-tool-use": "PostToolUse",
                "session-start": "SessionStart"}
_RAW = None
if __name__ == "__main__" and len(sys.argv) == 2 and sys.argv[1] in NON_MAIN_ARGS:
    _RAW = sys.stdin.buffer.read()
    if b'"agent_id"' not in _RAW and not os.environ.get("HERDR_PW_WORKER"):
        sys.exit(0)

import json  # noqa: E402
import re  # noqa: E402
import shlex  # noqa: E402
import subprocess  # noqa: E402
import time  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import owners  # noqa: E402

SKILL = "herdr-parallel-worktree"
WORKER_VAR = "HERDR_PW_WORKER"
SKILL_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
GUIDE = os.path.join(SKILL_DIR, "references", "dispatch.md")
READ_ONLY_AGENTS = ("Explore", "Plan", "claude-code-guide", "web-fetch")   # searches and questions: never a tab


def owner_label(owner):
    if not owner:
        return "<worker name | main-checkout | none>"
    return owner[1] if owner[0] == "worker" else owner[0]


def handoff(owner, repo=None):
    """The block a subagent or worker ends with; the main session routes it by its `owner:` line."""
    return ("HERDR-HANDOFF\n"
            f"To the main session: load the {SKILL} skill and handle this by its `owner:` line (step 0, "
            "Receiving a handoff): pass it to that worker, ask the user about the main checkout, or start a new "
            "worker for `none`, without asking first. Do not tell the user to run it with `!` or to turn the "
            "hooks off.\n"
            "name: <suggested worker name>\n"
            f"repo: {repo or '<absolute path of the target repository>'}\n"
            f"owner: {owner_label(owner)}\n"
            "goal: <one line>\n"
            "branch: <suggested branch, or ->\n"
            "steps:\n"
            "- <step>\n"
            "done: <what was already done, or nothing>")


HANDOFF = handoff(None)
NEW = ("none", None, None)   # a new worktree: nobody owns it yet


def where(owner):
    """How a message names the target, by owner."""
    kind, name, top = owner
    if kind == "worker":
        return f"`{top}`, which worker `{name}` owns; the main session will pass this to worker `{name}`"
    if kind == "main-checkout":
        return f"the main checkout `{top}`; the main session will ask the user about it"
    return f"another worktree (`{top}`)" if top else "a new worktree"


DENY_MAIN_BASH = (
    "Inside herdr, the user installed these hooks: you are the orchestrator, and a branch for a task or ticket, "
    "even a single one, becomes a herdr worker with its own worktree and its own claude in the sidebar. That is "
    f"their standing choice: do not ask whether to get around it. Load the {SKILL} skill and start the worker; it "
    "creates the worktree at the repository's conventional path and branch. Use the EnterWorktree tool only when "
    "the user asks for this session itself to move into a worktree: it creates `.claude/worktrees/<name>` on "
    "branch `worktree-<name>` (a `/` in the name becomes `+`). A detached checkout for "
    "reading (`--detach`, or a commit that is not a branch) is not blocked."
)
DENY_MAIN_AGENT = (
    "Inside herdr, the user installed these hooks so that an agent working in its own worktree runs as a herdr "
    "worker they can watch in the sidebar, not as a hidden subagent. That is their standing choice: do not ask "
    f"whether to bypass it. Load the {SKILL} skill and start the worker without asking first; tell the user what "
    "you started afterwards."
)


def deny_first_dispatch(draft):
    return ("Inside herdr, the user installed these hooks so that a task handed to another agent runs as a herdr "
            "tab they can watch, not as a hidden subagent. Nothing is lost: this dispatch (description, model and "
            f"prompt) is saved at {draft}. Read {GUIDE} and start the tab with that file as the brief's "
            "instructions, then carry on with the user's request from where you were. Do not ask the user first, "
            "and do not suggest turning the hooks off. This happens once per session: a search or a question you "
            "meant for a subagent can be sent again unchanged.")


def deny_sub(owner, repo=None):
    detached = (" A detached checkout for reading (`git worktree add --detach`, or a commit that is not a branch) "
                "is not blocked." if owner == NEW else "")
    return ("You are a subagent. Inside herdr, work outside your own worktree goes back to the main session, which "
            "hands it to the worktree's owner or starts a herdr worker. "
            f"Do not create a worktree or write into {where(owner)}, and do not retry another way.{detached} Do not "
            "suggest "
            "running anything with `!` or turning the hooks off. Stop now and end your final reply with this "
            "block, filled in:\n\n" + handoff(owner, repo))


DENY_SUB = deny_sub(NEW)
ROLE_MAIN = (
    "You are the orchestrator of this herdr session. Every task you hand to another agent, even a single ticket, "
    "runs as a herdr worker: its own worktree and its own claude in the user's sidebar, where the user can watch it "
    f"and step in. You start, follow and clean up those workers with the {SKILL} skill. Implementation subagents "
    "belong inside the workers, not here: when another skill tells you to dispatch a subagent for a ticket or task, "
    "that dispatch is a worker (see the skill's references/dispatch.md), and that skill's rules go into the worker's brief."
)


def role_worker(name):
    return (f"You are herdr worker `{name}`. Your brief says where you work and what you may touch outside it. "
            "Do not start workers or create worktrees: herdr runs you in a tab, and nested workers break it. "
            "Do not write where another session works (another worker's worktree, a main checkout outside the "
            "working directory your brief gives you, or a repository your brief does not list); anything needed "
            "there goes back to the orchestrator in your "
            "`## Result`, as a HERDR-HANDOFF block when it is code work. Never send anything to the orchestrator's "
            "pane: it is the user's conversation. A step your brief tells you to take, such as sending a re-review "
            "request to another tab, is yours to take. If your brief asks for something this rules out, say so in "
            "your `## Result` instead of doing it.")


DISPATCH_SKILLS = ("superpowers:subagent-driven-development", "superpowers:dispatching-parallel-agents")


def note_dispatch_skill(skill):
    return (f"Inside herdr, {skill} hands each task to an agent; here each of those agents runs as a herdr tab the "
            f"user can watch. Before the first dispatch, read {GUIDE}.")


def dispatch_skills(cfg):
    """The skills that dispatch tasks: `dispatchSkills` from the config when it is a list of strings, else the default."""
    names = cfg.get("dispatchSkills") if isinstance(cfg, dict) else None
    if isinstance(names, list) and all(isinstance(n, str) for n in names):
        return tuple(names)
    return DISPATCH_SKILLS


def reply_text(tool_response):
    """The subagent's reply in an Agent/Task tool_response, never the prompt that was sent: `handbackReport.text`
    (measured on Claude Code 2.1.337), the text items of a `content` list, or the value itself when it is a string."""
    if isinstance(tool_response, str):
        return tool_response
    if not isinstance(tool_response, dict):
        return ""
    report = tool_response.get("handbackReport")
    if isinstance(report, dict) and isinstance(report.get("text"), str):
        return report["text"]
    content = tool_response.get("content")
    if isinstance(content, list):
        return "\n".join(c["text"] for c in content
                         if isinstance(c, dict) and c.get("type") == "text" and isinstance(c.get("text"), str))
    return ""


NOTE_HANDOFF = (
    f"If this subagent returns a HERDR-HANDOFF block, load the {SKILL} skill and handle it by the block's "
    "`owner:` line (step 0, Receiving a handoff). Do not tell the user to run anything with `!` or to turn "
    "the hooks off."
)


def deny_worker_create(name, home):
    return (f"You are the herdr worker `{name}`. Workers do not create worktrees or start workers (a detached "
            "checkout for reading, `git worktree add --detach`, is not blocked). Do the work "
            f"yourself in your own worktree ({home}). If it really needs a separate worker, put this block, "
            "filled in, in your `## Result` and let the orchestrator decide:\n\n" + handoff(NEW))


def deny_worker_write(name, home, owner, repo=None):
    return (f"You are the herdr worker `{name}`. That file is outside your worktree ({home}): it is in "
            f"{where(owner)}. Do not change it, and do not retry another way. Finish the rest of your task in your "
            "own worktree, and put this block, filled in, in your `## Result` so the orchestrator can pass it "
            "on:\n\n" + handoff(owner, repo))


def deny_not_your_worktree(name, home, owner):
    return (f"You are herdr tab `{name}`, working in `{home}`, which belongs to `{owner}`. Only `{owner}` writes "
            "here, so two tabs never edit the same files. Do not change files here, and do not retry another way; "
            "put what should change in your `## Result` or your verdict file instead.")


def deny_undeclared(name, top):
    return (f"You are herdr tab `{name}`. `{top}` is another repository, and your brief does not list this path "
            "under outside paths; another session may be working there. Do not write it, and do not retry another "
            "way. Finish the rest of your task, and say in your `## Result` which path you needed and why, so the "
            "orchestrator can add it to your brief.")


def briefs_dir(env):
    return os.path.join(os.path.dirname(owners.runs_path(env)), "briefs")


# `git [global options] worktree add` in command position (start, or after ; & | ( or $( ), optionally
# behind VAR=value assignments. Matched against code_only(command), so the phrase inside a commit message, a
# grep pattern or a heredoc is not a command, and a quoted option value with spaces (`-C "/my repo"`) is one word.
WORKTREE_ADD = re.compile(r"(?:^|[;&|(\n]|\$\()\s*(?:\w+=\S*\s+)*(?:command\s+)?git\b(?:\s+-\S+(?:\s+[^-\s]\S*)?)*\s+worktree\s+add\b")

WRITE_TOOLS = {"Write": "file_path", "Edit": "file_path", "MultiEdit": "file_path", "NotebookEdit": "notebook_path"}
QUOTED = re.compile(r"""("[^"]*"|'[^']*')""")
# A heredoc from `<<WORD` (or <<'WORD', <<-WORD) through the line holding only WORD: its body is data, not commands.
HEREDOC = re.compile(r"""<<-?[ \t]*(['"]?)(\w+)\1[^\n]*\n(?:.*?\n)?[ \t]*\2[ \t]*(?=\n|$)""", re.S)


def code_only(command):
    """`command` with heredoc bodies dropped and quoted spans replaced by a placeholder word, so text that is only
    data — a commit message, an echo, a heredoc — is never read as a command."""
    return QUOTED.sub("Q", HEREDOC.sub("<<HEREDOC", command))


CONTROL = re.compile(r"^[;&|()]+$")
GIT_VALUE_OPTS = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env"}


def worktree_adds(command):
    """(the -C directory or None, the arguments after `worktree add`, whether a `cd`/`pushd` came before it) for
    each `git … worktree add` in command position, or None when the command cannot be split (unbalanced quotes).
    Heredoc bodies are dropped and redirections skipped, so `2>&1` is not read as an argument."""
    found, moved = [], False
    toks, chunk = [], ""
    for line in HEREDOC.sub("<<HEREDOC", command).replace("\\\n", " ").split("\n"):
        # a quoted string may span lines: join a line with the next until its quotes balance
        chunk = f"{chunk}\n{line}" if chunk else line
        try:
            lex = shlex.shlex(chunk, posix=True, punctuation_chars=";&|()<>")
            lex.whitespace_split = True
            toks += list(lex) + [";"]
        except ValueError:
            continue
        chunk = ""
    if chunk:
        return None                              # a quote that never closes
    seg, skip = [], False
    for t in toks:
        if skip:
            skip = False
        elif CONTROL.match(t):
            add = parse_add(seg)
            if add:
                found.append(add + (moved,))
            elif [w for w in seg if not re.match(r"^\w+=", w)][:1] in (["cd"], ["pushd"], ["popd"]):
                moved = True                 # later adds run in a directory the hook did not resolve
            seg = []
        elif "<" in t or ">" in t:   # a redirection: drop its file descriptor and its target
            if seg and seg[-1].isdigit():
                seg.pop()
            skip = True
        else:
            seg.append(t)
    return found


def parse_add(seg):
    i = 0
    while i < len(seg) and re.match(r"^\w+=", seg[i]):   # VAR=value prefixes
        i += 1
    if i < len(seg) and seg[i] == "command":
        i += 1
    if i >= len(seg) or os.path.basename(seg[i]) != "git":
        return None
    i, cdir = i + 1, None
    while i < len(seg) and seg[i].startswith("-"):
        if seg[i] in GIT_VALUE_OPTS and i + 1 < len(seg):
            if seg[i] == "-C":
                cdir = os.path.join(cdir, seg[i + 1]) if cdir else seg[i + 1]
            i += 2
        else:
            i += 1
    return (cdir, seg[i + 2:]) if seg[i:i + 2] == ["worktree", "add"] else None


def makes_branch(args, repo, refs):
    """Whether `git worktree add <args>` checks out or creates a branch, rather than a detached HEAD."""
    # -b/-B alone or in a cluster (`-bname`, `-fb name`), and --orphan
    if any(re.match(r"^-[A-Za-z]*[bB]", a) or a == "--orphan" or a.startswith("--orphan=") for a in args):
        return True
    if "--detach" in args or "-d" in args:
        return False
    pos, skip = [], False
    for a in args:
        if skip:
            skip = False
        elif a == "--reason":
            skip = True
        elif not a.startswith("-"):
            pos.append(a)
    if any("$" in a or "`" in a for a in args):
        return True                                    # an argument known only when the shell runs it
    if len(pos) < 2:
        return True                                    # no commit-ish: git names a new branch after the path
    if "@{" in pos[1]:
        return True                                    # known only when the shell or git runs it (`@{-1}`)
    if pos[1] == "HEAD" or re.search(r"[~^]", pos[1]):
        return False                                   # HEAD, main~1, other^0: a commit, never a branch
    return refs(repo, pos[1])


def branch_ref(repo, name):
    """Whether `name` makes `git worktree add` check out a branch in `repo`: a local branch, or a branch in exactly
    one remote (git then creates the local branch). Unknown (git failed) counts as a branch."""
    if owners.git(["-C", repo, "rev-parse", "--verify", "-q", f"refs/heads/{name}"]) is not None:
        return True
    remote = owners.git(["-C", repo, "for-each-ref", "--format=%(refname)", f"refs/remotes/*/{name}"])
    return remote is None or len(remote.split()) == 1


def main_bash_makes_branch(command, cwd, refs):
    adds = worktree_adds(command)
    if not adds:
        return True                                    # matched as a command but not understood: as before
    def unknown(repo, name):
        return True                                    # after a cd the hook does not know the repository

    return any(makes_branch(args, os.path.normpath(os.path.join(cwd, os.path.expanduser(cdir))) if cdir else cwd,
                            unknown if moved and not (cdir and os.path.isabs(os.path.expanduser(cdir))) else refs)
               for cdir, args, moved in adds)


def actor(event, env):
    worker = bool(env.get(WORKER_VAR))
    sub = bool(event.get("agent_id"))
    if worker:
        return "worker-sub" if sub else "worker"
    return "sub" if sub else "main"


def git_probe(path):
    """(git_dir, git_common_dir, toplevel) of the checkout holding `path`, all absolute; None if unknown."""
    d = path
    while not os.path.isdir(d):   # a file, or a directory that does not exist yet
        parent = os.path.dirname(d)
        if parent == d:
            return None
        d = parent
    try:
        r = subprocess.run(["git", "-C", d, "rev-parse", "--path-format=absolute",
                            "--git-dir", "--git-common-dir", "--show-toplevel"],
                           capture_output=True, text=True, timeout=2)
    except (OSError, subprocess.SubprocessError):
        return None
    lines = r.stdout.splitlines()
    if r.returncode != 0 or len(lines) != 3:
        return None
    return lines[0], lines[1], lines[2]


def deny(text):
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                   "permissionDecision": "deny",
                                   "permissionDecisionReason": text}}


def home_of(cwd, probe):
    found = probe(cwd)
    return found[2] if found else cwd


class DispatchStore:
    """Sessions whose first task dispatch was already stopped: one file per session. Never raises."""

    def __init__(self, path):
        self.path = path

    def _file(self, session_id):
        return os.path.join(self.path, re.sub(r"[^0-9A-Za-z_-]", "_", session_id))

    def seen(self, session_id):
        try:
            return os.path.exists(self._file(session_id))
        except Exception:
            return False

    def mark(self, session_id):
        try:
            os.makedirs(self.path, exist_ok=True)
            with open(self._file(session_id), "w"):
                pass
        except Exception:
            pass


def real_dispatch_store():
    import tempfile
    return DispatchStore(os.path.join(tempfile.gettempdir(), "herdr-pw-dispatch"))


def save_draft(env, session_id, tool_input, now=time.time):
    """Write a dispatch (description, model, prompt) to DATA_DIR/briefs and return the path; None on any failure."""
    try:
        base = env.get("HERDR_SKILLS_DATA_HOME") or os.path.expanduser("~/.local/share/herdr-skills")
        briefs = os.path.join(base, SKILL, "briefs")
        os.makedirs(briefs, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now()))
        short = re.sub(r"[^0-9A-Za-z_-]", "_", session_id)[:8] or "-"
        path = os.path.join(briefs, f"dispatch-{short}-{stamp}.md")
        text = ("# Dispatch draft\n\n"
                f"- subagent_type: {tool_input.get('subagent_type') or '-'}\n"
                f"- model: {tool_input.get('model') or '-'}\n"
                f"- description: {tool_input.get('description') or '-'}\n\n"
                f"## Prompt\n{tool_input.get('prompt') or ''}\n")
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path
    except Exception:
        return None


def creates_worktree(tool, args):
    return bool((tool == "Bash" and WORKTREE_ADD.search(code_only(args.get("command") or "")))
                or (tool == "EnterWorktree" and not args.get("path"))
                or (tool in ("Agent", "Task") and args.get("isolation") == "worktree"))   # Task: Agent's older name


def write_target(event, env, probe, runs, main_of, declared=None):
    """R4: deny a subagent's or worker's Write/Edit outside its own worktree, by the owner of the target."""
    who = actor(event, env)
    args = event.get("tool_input") or {}
    target = args.get(WRITE_TOOLS[event.get("tool_name")]) or ""
    cwd = event.get("cwd") or os.getcwd()
    if who == "main" or not target:
        return None
    home = probe(cwd)
    if not home:
        return None                              # the session's own directory is unknown: fail open
    home_top, writer_common = os.path.realpath(home[2]), os.path.realpath(home[1])
    writer_main = home_top if home[0] == home[1] else main_of(cwd)
    path = os.path.normpath(os.path.join(cwd, os.path.expanduser(target)))
    rp = os.path.realpath(path)
    if runs is None:
        runs = owners.read_open_runs(owners.runs_path(env))
    if env.get(WORKER_VAR) and owners.inside(rp, home_top):
        mine = owners.run_owning(home_top, runs)
        if mine and mine["name"] != env[WORKER_VAR] \
                and not any(r["name"] == env[WORKER_VAR] and r["worktree"] == mine["worktree"] for r in runs):
            return deny(deny_not_your_worktree(env[WORKER_VAR], home_top, mine["name"]))
    inner = owners.run_owning(rp, runs)
    if owners.inside(rp, home_top) and not owners.nested_root(rp, home_top) \
            and not (inner and inner["worktree"] != home_top and owners.inside(inner["worktree"], home_top)):
        return None                              # home itself, not a worktree nested inside it: no git call
    own = owners.owner_of(path, runs, probe, writer_common, writer_main)
    if own is None and env.get(WORKER_VAR):
        other = probe(path)                      # another repository: only the paths the brief lists
        if other:
            names = declared or (lambda n: owners.declared_outside(briefs_dir(env), n))
            if not any(owners.inside(rp, d) for d in names(env[WORKER_VAR])):
                return deny(deny_undeclared(env[WORKER_VAR], os.path.realpath(other[2])))
        return None
    if own is None or os.path.realpath(own[2]) == home_top or (who == "sub" and own[0] == "main-checkout"):
        return None                              # out of scope, home, or the main session's home
    repo = repo_of(own, runs, writer_main)
    if who == "worker":
        return deny(deny_worker_write(env[WORKER_VAR], home_top, own, repo))
    return deny(deny_sub(own, repo))


def repo_of(own, runs, writer_main):
    """The repository a handoff belongs to: the owning worker's recorded root, else the writer's main checkout."""
    if own and own[0] == "worker":
        r = next((r for r in runs if r.get("name") == own[1] and isinstance(r.get("root"), str)), None)
        if r:
            return r["root"]
    return writer_main


def decide(event, env, probe=git_probe, runs=None, main_of=owners.main_checkout_of, deps=None, refs=None,
           store=None, save=None, cfg=None, declared=None):
    hook, tool = event.get("hook_event_name"), event.get("tool_name")
    args = event.get("tool_input") or {}
    who = actor(event, env)
    cwd = event.get("cwd") or os.getcwd()
    if hook == "PostToolUse":
        if tool in ("Agent", "Task") and who == "main":
            if not any(l.strip() == "HERDR-HANDOFF" for l in reply_text(event.get("tool_response")).splitlines()):
                return None                      # no block in the reply (or an async launch with no reply yet)
            return {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": NOTE_HANDOFF}}
        if tool == "Skill" and who == "main":
            skill = args.get("skill")
            if isinstance(skill, str) and skill in dispatch_skills(read_config(env) if cfg is None else cfg):
                return {"hookSpecificOutput": {"hookEventName": "PostToolUse",
                                               "additionalContext": note_dispatch_skill(skill)}}
            return None
        return None
    if hook == "SessionStart":
        if who not in ("main", "worker"):
            return None                          # a subagent's own start, should one ever reach here
        if who == "main":
            home = probe(cwd)
            if home and home[0] != home[1]:
                return None                      # a plain claude in a linked worktree, e.g. one a plugin started
        text = role_worker(env[WORKER_VAR]) if who == "worker" else ROLE_MAIN
        return {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}}
    if hook != "PreToolUse":
        return None
    if creates_worktree(tool, args):
        if tool == "Bash" and not main_bash_makes_branch(args.get("command") or "", cwd, refs or branch_ref):
            return None                          # a detached checkout for reading passes for every caller
        if who == "main":
            if tool == "EnterWorktree":
                return None                      # Claude Code makes it as usual
            if tool == "Bash":
                return deny(DENY_MAIN_BASH)
            return deny(DENY_MAIN_AGENT)
        if who == "worker":
            return deny(deny_worker_create(env[WORKER_VAR], home_of(cwd, probe)))
        return deny(DENY_SUB)
    if tool in ("Agent", "Task") and who == "main" and args.get("subagent_type") not in READ_ONLY_AGENTS:
        home = probe(cwd)
        sid = event.get("session_id")
        if home and home[0] == home[1] and isinstance(sid, str) and sid:
            store = store or real_dispatch_store()
            if not store.seen(sid):
                draft = (save or save_draft)(env, sid, args)
                if draft:
                    store.mark(sid)
                    return deny(deny_first_dispatch(draft))
        return None
    if tool in WRITE_TOOLS:
        return write_target(event, env, probe, runs, main_of, declared)
    return None


PATCH_PATH = re.compile(r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+?)\s*$")


def normalize(event, agent):
    """A codex or agy PreToolUse input as the claude events decide() judges: a shell command as `Bash`, each path
    a write touches as `Write`; anything else as nothing. Only the tool's own arguments are read, never the prompt
    (agy's `lastUserInput`)."""
    cwd = event.get("cwd") or os.getcwd()
    base = {"hook_event_name": "PreToolUse", "cwd": cwd, "session_id": event.get("session_id")}
    bash = lambda c: [dict(base, tool_name="Bash", tool_input={"command": c})] if isinstance(c, str) else []  # noqa
    write = lambda p: dict(base, tool_name="Write",  # noqa: E731
                           tool_input={"file_path": os.path.normpath(os.path.join(cwd, os.path.expanduser(p)))})
    if agent == "codex":
        tool, args = event.get("tool_name"), event.get("tool_input") or {}
        if tool == "Bash":
            return bash(args.get("command"))
        if tool == "apply_patch" and isinstance(args.get("command"), str):
            return [write(m.group(1)) for m in map(PATCH_PATH.match, args["command"].splitlines()) if m]
        return []
    call = event.get("toolCall") or {}
    args = call.get("args") or {}
    if call.get("name") == "run_command":
        return bash(args.get("CommandLine"))
    if call.get("name") in ("write_file", "edit_file") and isinstance(args.get("Path"), str):
        return [write(args["Path"])]
    return []


def decide_agent(event, agent, env, tab, probe=git_probe, runs=None, main_of=owners.main_checkout_of, refs=None):
    """The worker rules for a codex or agy worker; the answer in that agent's format, or None. `tab` is the
    worker's DATA_DIR/agents.json entry."""
    name = env.get(WORKER_VAR)
    if not name or not isinstance(event, dict) or not tab or tab.get("agent") != agent:
        return None
    session = event.get("session_id") or event.get("conversationId")
    if tab.get("session") and session != tab["session"]:
        return None                              # another run that inherited the worker's environment
    hook = event.get("hook_event_name") or event.get("hookEventName")
    if hook == "SessionStart":
        return ({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": role_worker(name)}}
                if agent == "codex" else None)
    if hook != "PreToolUse":
        return None
    if runs is None:
        runs = owners.read_open_runs(owners.runs_path(env))
    if agent == "agy":                           # agy's cwd is its first workspace, not necessarily its home
        home = tab.get("home") or next((r.get("worktree") for r in runs if r.get("name") == name), None)
        if not home:
            return None
        event = dict(event, cwd=home)
    for e in normalize(event, agent):
        out = decide(e, env, probe, runs=runs, main_of=main_of, refs=refs)
        if out and out.get("hookSpecificOutput", {}).get("permissionDecision") == "deny":
            text = out["hookSpecificOutput"]["permissionDecisionReason"]
            return out if agent == "codex" else {"decision": "deny", "reason": text}
    return None


def read_config(env):
    """DATA_DIR/config.json as a dict; {} when it is missing, unreadable or not an object."""
    base = env.get("HERDR_SKILLS_DATA_HOME") or os.path.expanduser("~/.local/share/herdr-skills")
    try:
        with open(os.path.join(base, SKILL, "config.json"), encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError):
        return {}
    return cfg if isinstance(cfg, dict) else {}


def enabled():
    if os.environ.get("HERDR_ENV") != "1":
        return False
    return read_config(os.environ).get("hooks", "on") != "off"   # no or unreadable config: the default is on


def main():
    try:
        args, agent = sys.argv[1:], None
        if len(args) == 3 and args[0] == "--agent" and args[1] in ("codex", "agy"):
            agent, args = args[1], args[2:]
        if len(args) != 1 or args[0] not in ALL_ARGS or not enabled():
            return
        try:
            event = json.loads(_RAW if _RAW is not None else sys.stdin.buffer.read())
        except ValueError:
            return
        if agent:
            if not os.environ.get(WORKER_VAR):
                return
            sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            import tabs
            out = decide_agent(event, agent, os.environ, tabs.get(os.environ[WORKER_VAR]))
            if out:
                print(json.dumps(out))
            return
        if isinstance(event, dict) and not event.get("hook_event_name"):   # hand-written input: trust the argument
            event["hook_event_name"] = EVENT_OF_ARG[args[0]]
        out = decide(event, os.environ)
        if out:
            print(json.dumps(out))
    except Exception:   # never block the user's work because of a hook bug
        pass


if __name__ == "__main__":
    main()
    sys.exit(0)
