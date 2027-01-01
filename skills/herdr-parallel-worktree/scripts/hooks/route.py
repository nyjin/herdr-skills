#!/usr/bin/env python3
"""PreToolUse rules for entry.py.

Rule A: the main session hands task work to a worker (deny_task_work). Rule B: a worker or subagent stays in its
own worktree and hands the rest back as a HERDR-HANDOFF block (deny_not_yours); a subagent of the main session may
write only in the main checkout and linked worktrees no brief names, wherever they run. HERDR_PW_WORKER
marks a worker, `agent_id` in the hook input a subagent; HERDR_PW_HOME is a worker's own worktree (empty: none).
Without the variable, the worker record and pane session marker identify its worktree or directory.
Owners come from git and the briefs (owners.py). Rule C stops the first headless agent command in the main session.

"""
import json
import os
import re
import shlex
import sys
import time

HOOKS = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HOOKS, os.path.dirname(HOOKS)]
import metadata
import owners
import tabs

SKILL = "herdr-parallel-worktree"
WORKER_VAR = "HERDR_PW_WORKER"
READ_ONLY_AGENTS = ("Explore", "Plan", "claude-code-guide", "web-fetch")   # searches and questions: never a tab


def owner_label(owner):
    if not owner:
        return "<worker name | main-checkout | none>"
    return owner[1] if owner[0] == "worker" else owner[0]


def handoff(owner, repo=None):
    """The block a subagent or worker ends with; the main session routes it by its `owner:` line."""
    return ("HERDR-HANDOFF\n"
            f"To the main session: load the {SKILL} skill and route by owner: (SKILL.md step 0); "
            "do not ask to bypass the hooks.\n"
            "name: <task name>\n"
            f"repo: {repo or '<absolute repo path>'}\n"
            f"owner: {owner_label(owner)}\n"
            "goal: <one line>\n"
            "branch: <branch, or ->\n"
            "steps:\n"
            "- <step>\n"
            "done: <what is done, or nothing>")


NEW = ("none", None, None)   # a new worktree: nobody owns it yet


def deny_task_work(draft=None):
    """Rule A: the main session hands task work to a worker. `draft`: the saved first dispatch, else a worktree."""
    choice = "This is the user's choice: do not ask to bypass it."
    if draft:
        return (f"herdr: this dispatch is saved at {draft}. Start it as a herdr worker the user can watch, with the "
                f"{SKILL} skill (its references/dispatch.md), then continue. {choice} Only the first dispatch is "
                "stopped; resend searches and questions unchanged.")
    return (f"herdr: task work runs as a herdr worker the user can watch; start it with the {SKILL} skill. "
            f"{choice} A detached checkout for reading (--detach) passes; EnterWorktree is for moving this session itself "
            "when the user asks.")


def deny_not_yours(owner, worker, repo=None):
    """Rule B. `owner` is what was stopped (NEW: creating a worktree); `worker`: the block goes in a result declaration."""
    kind, name, top = owner
    what = f"writing in `{top}`" if top else "creating a worktree"
    label = f"worker {name}" if kind == "worker" else kind
    text = f"herdr: {what} is not yours (owner: {label}). Do not retry another way."
    if not top:
        text += " A detached checkout for reading (--detach) passes."
    if worker and not top:
        text += (" Work in your own worktree instead; only if the task needs a separate worker, put this block, "
                 "filled in, in your result declaration's reply:")
    elif worker:
        text += " Finish your own part, then put this block, filled in, in your result declaration's reply:"
    else:
        text += " Stop and end your reply with this block, filled in:"
    return text + "\n\n" + handoff(owner, repo)


# `git [global options] worktree add` in command position, optionally behind VAR=value; matched on code_only().
WORKTREE_ADD = re.compile(r"(?:^|[;&|(\n]|\$\()\s*(?:\w+=\S*\s+)*(?:command\s+)?git\b(?:\s+-\S+(?:\s+[^-\s]\S*)?)*\s+worktree\s+add\b")

WRITE_TOOLS = {"Write": "file_path", "Edit": "file_path", "MultiEdit": "file_path", "NotebookEdit": "notebook_path"}
QUOTED = re.compile(r"""("[^"]*"|'[^']*')""")
# A heredoc from `<<WORD` (or <<'WORD', <<-WORD) through the line holding only WORD: its body is data, not commands.
HEREDOC = re.compile(r"""<<-?[ \t]*(['"]?)(\w+)\1([^\n]*)\n(?:.*?\n)?[ \t]*\2[ \t]*(?=\n|$)""", re.DOTALL)


def code_only(command):
    """`command` without heredoc bodies and quoted spans, so data (a commit message, an echo) is never a command."""
    return QUOTED.sub("Q", HEREDOC.sub(r"<<HEREDOC\3", command))


CONTROL = re.compile(r"^[;&|()]+$")
GIT_VALUE_OPTS = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env"}


def shell_tokens(command):
    """Shell words and control operators, or None for unbalanced quotes."""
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
    return toks


def worktree_adds(command):
    """[(the -C directory or None, the arguments after `worktree add`, whether a cd/pushd came first)] for each
    `git … worktree add` in command position; None when the quotes do not balance."""
    toks = shell_tokens(command)
    if toks is None:
        return None
    found, moved = [], False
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


def after_options(words, i, flags, value_options):
    while i < len(words):
        option = words[i]
        if option == "--":
            return i + 1
        if option in flags:
            i += 1
        elif option in value_options:
            i += 2
        elif option.partition("=")[0] in value_options or option[:2] in value_options:
            i += 1  # attached value, e.g. --kill-after=5 or -sKILL
        else:
            break
    return i


# Wrapper options without and with a value.
WRAPPERS = {
    "nohup": (set(), set()),
    "env": ({"-", "-i", "--ignore-environment", "-v", "--debug"},
            {"-u", "--unset", "-C", "--chdir", "-S", "--split-string"}),
    "time": ({"-p"}, set()),
    "timeout": ({"--foreground", "--preserve-status", "-v", "--verbose"},
                {"-s", "--signal", "-k", "--kill-after"}),
}


def program_at(words):
    """Rule C: find the program after assignments and wrappers with valid options and durations."""
    i = 0
    while i < len(words):
        word = words[i]
        if re.match(r"^[A-Za-z_]\w*=", word):
            i += 1
            continue
        if word not in WRAPPERS:
            break
        i = after_options(words, i + 1, *WRAPPERS[word])
        if word == "timeout":
            if i >= len(words) or not re.fullmatch(r"(?:\d+\.?\d*|\.\d+)[smhd]?", words[i]):
                return None
            i += 1
    return i if i < len(words) else None


# Each row gives headless options anywhere in the arguments and subcommands in first position.
HEADLESS = {
    "claude": (("-p", "--print"), ()),
    "codex": ((), ("exec", "e")),
    "agy": (("-p", "--print", "--prompt"), ()),
}


def headless_args(program, args):
    """Rule C: match each agent's non-interactive invocation."""
    options, subcommands = HEADLESS.get(program, ((), ()))
    return any(arg in options for arg in args) or bool(args and args[0] in subcommands)


def headless_program(words):
    """Rule C: check the program word and its arguments in one shell segment."""
    i = program_at(words)
    return i is not None and headless_args(os.path.basename(words[i]), words[i + 1:])


def runs_headless(command):
    """Check program words, including simple substitutions inside double quotes."""
    command = HEREDOC.sub(r"<<HEREDOC\3", command)
    for quoted in QUOTED.findall(command):
        if quoted.startswith('"') and any(runs_headless(body) for body in re.findall(r"\$\(([^()]*)\)", quoted)):
            return True
    # shlex drops quotes, so keep a quoted operator from becoming a command boundary.
    command = QUOTED.sub(lambda m: "Q" if CONTROL.match(m[0][1:-1]) else m[0], command)
    segment = []
    for token in shell_tokens(command) or []:
        if CONTROL.match(token):
            if headless_program(segment):
                return True
            segment = []
        else:
            segment.append(token)
    return False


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


def branch_option(args):
    """Rules A and B: explicit branch creation takes precedence over detaching."""
    # -b/-B alone or in a cluster (`-bname`, `-fb name`), and --orphan
    if any(re.match(r"^-[A-Za-z]*[bB]", a) or a == "--orphan" or a.startswith("--orphan=") for a in args):
        return True
    if "--detach" in args or "-d" in args:
        return False
    return None


def positionals(args):
    """Rules A and B: collect the path and revision, skipping the value of --reason."""
    pos, skip = [], False
    for a in args:
        if skip:
            skip = False
        elif a == "--reason":
            skip = True
        elif not a.startswith("-"):
            pos.append(a)
    return pos


def commitish_branch(pos, args):
    """Rules A and B: count unresolved expansions as branches and leave plain names to refs."""
    if any("$" in a or "`" in a for a in args):
        return True                                    # an argument known only when the shell runs it
    if len(pos) < 2:
        return True                                    # no commit-ish: git names a new branch after the path
    if "@{" in pos[1]:
        return True                                    # known only when the shell or git runs it (`@{-1}`)
    if pos[1] == "HEAD" or re.search(r"[~^]", pos[1]):
        return False                                   # HEAD, main~1, other^0: a commit, never a branch
    return None


def makes_branch(args, repo, refs):
    """Whether `git worktree add <args>` checks out or creates a branch, rather than a detached HEAD."""
    option = branch_option(args)
    if option is not None:
        return option
    pos = positionals(args)
    branch = commitish_branch(pos, args)
    return refs(repo, pos[1]) if branch is None else branch


def branch_ref(repo, name):
    """Whether `name` is a branch to `git worktree add` in `repo`: a local branch, or one in exactly one remote
    (git then creates it). Unknown counts as a branch."""
    if owners.git(["-C", repo, "rev-parse", "--verify", "-q", f"refs/heads/{name}"]) is not None:
        return True
    remote = owners.git(["-C", repo, "for-each-ref", "--format=%(refname)", f"refs/remotes/*/{name}"])
    return remote is None or len(remote.split()) == 1


def main_bash_makes_branch(command, cwd, refs):
    adds = worktree_adds(command)
    if not adds:
        return True                                    # matched as a command but not understood: a branch
    unknown = lambda *_: True
    return any(makes_branch(args, os.path.normpath(os.path.join(cwd, os.path.expanduser(cdir))) if cdir else cwd,
                            unknown if moved and not (cdir and os.path.isabs(os.path.expanduser(cdir))) else refs)
               for cdir, args, moved in adds)


def actor(event, env):
    worker = bool(env.get(WORKER_VAR))
    sub = bool(event.get("agent_id"))
    if worker:
        return "worker-sub" if sub else "worker"
    return "sub" if sub else "main"


def deny(text):
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                   "permissionDecision": "deny",
                                   "permissionDecisionReason": text}}


class DispatchStore:
    """Sessions whose first task dispatch was already stopped: one file per session. Never raises."""

    def __init__(self, path):
        self.path = path

    def _file(self, session_id):
        return os.path.join(self.path, re.sub(r"[^0-9A-Za-z_-]", "_", session_id))

    def seen(self, session_id):
        try:
            return os.path.exists(self._file(session_id))
        except Exception:  # noqa: BLE001
            return False

    def mark(self, session_id):
        try:
            os.makedirs(self.path, exist_ok=True)
            with open(self._file(session_id), "w"):
                pass
        except Exception:  # noqa: S110, BLE001
            pass


def session_store(folder):
    import tempfile
    return DispatchStore(os.path.join(tempfile.gettempdir(), folder))


def stop_first_headless(sid, command):
    """Rule C has its own session marks and saves no draft."""
    if not isinstance(sid, str) or not sid or not runs_headless(command):
        return None
    store = session_store("herdr-pw-headless")
    if store.seen(sid):
        return None
    store.mark(sid)
    return deny(f"herdr: start this task as a visible herdr worker with the {SKILL} skill. "
                "Only the first headless agent command in this session is stopped.")


def save_draft(env, session_id, tool_input, now=time.time):
    """Write a dispatch (description, model, prompt) to DATA_DIR/briefs and return the path; None on any failure."""
    try:
        briefs = os.path.join(tabs.data_dir(env), "briefs")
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
    except Exception:  # noqa: BLE001
        return None


def creates_worktree(tool, args):
    return bool((tool == "Bash" and WORKTREE_ADD.search(code_only(args.get("command") or "")))
                or (tool == "EnterWorktree" and not args.get("path"))
                or (tool in ("Agent", "Task") and args.get("isolation") == "worktree"))   # Task: another name for Agent


HOME_VAR = "HERDR_PW_HOME"


def directory_home(directory, env, probe, named):
    """Any brief naming a linked checkout limits a directory worker to its assigned folder."""
    checkout = probe(directory)
    if not checkout:
        return None
    if checkout.git_dir != checkout.common_dir and named(checkout.top, env):
        return directory
    return checkout.top


def claude_home(env, event, probe, named):
    """Resolve a missing home from the current Claude worker record, independent of cwd."""
    name = env[WORKER_VAR]
    tab = tabs.get(name)
    if not tab or tab.get("agent") != "claude" or tab.get("name") != name:
        return None
    if not metadata.matches(tab, env.get("HERDR_PANE_ID"), event.get("session_id")):
        return None
    if tab.get("mode") == "worktree":
        return tab.get("home")
    if tab.get("mode") == "dir" and tab.get("home"):
        return directory_home(tab["home"], env, probe, named)
    return None


def own_home(env, event, probe, named):
    """An explicit empty home keeps a read-only worker out of the registry fallback."""
    if not env.get(WORKER_VAR):
        return None
    home = env[HOME_VAR] if HOME_VAR in env else claude_home(env, event, probe, named)
    return os.path.realpath(home) if home else None


def write_target(event, env, probe, main_of, name_of, named=owners.named):
    """Rule B for a subagent's or worker's write, by the target's owner (owners.owner_of)."""
    who = actor(event, env)
    args = event.get("tool_input") or {}
    target = args.get(WRITE_TOOLS[event.get("tool_name")]) or ""
    cwd = event.get("cwd") or os.getcwd()
    if who == "main" or not target:
        return None
    home = own_home(env, event, probe, named)
    # The cwd identifies the repository for a subagent, but never grants the fast path below.
    seat = home or cwd
    here = probe(seat)
    if not here:
        return None                              # the session's own directory is unknown: fail open
    path = os.path.normpath(os.path.join(cwd, os.path.expanduser(target)))
    rp = os.path.realpath(path)
    if home and owners.inside(rp, home) and not owners.nested_root(rp, home):
        return None                              # home itself, not a worktree nested inside it: no further git call
    main = here.top if here.git_dir == here.common_dir else main_of(seat)
    main = os.path.realpath(main) if main else None
    own = owners.owner_of(path, probe, os.path.realpath(here.common_dir), main)
    if own is None or own[2] == home or (who == "sub" and own[0] == "main-checkout"):
        return None                              # out of scope, home, or the main session's home
    if own[0] == "none":                         # looked up only now: a deny names the worker whose worktree it is
        if who == "sub" and not named(own[2], env):
            return None                          # a linked worktree no brief names: the main session's, as its checkout
        name = name_of(own[2], env)
        own = ("worker", name, own[2]) if name else own
    return deny(deny_not_yours(own, who == "worker", main))


def headless_rule(tool, who, sid, args):
    """Rule C: stop the main session's first headless Bash invocation."""
    if tool == "Bash" and who == "main":
        return stop_first_headless(sid, args.get("command") or "")
    return None


def worktree_rule(tool, args, who, cwd, refs):
    """Rules A and B: allow detached checkouts and the main session's EnterWorktree."""
    if tool == "Bash" and not main_bash_makes_branch(args.get("command") or "", cwd, refs or branch_ref):
        return None                          # a detached checkout for reading passes for every caller
    if who == "main":
        if tool == "EnterWorktree":
            return None                      # Claude Code makes it as usual
        return deny(deny_task_work())
    return deny(deny_not_yours(NEW, who == "worker"))


def dispatch_rule(tool, args, who, cwd, sid, env, probe, store, save):
    """Rule A: stop the first saved task dispatch outside linked worktrees."""
    if tool not in ("Agent", "Task") or who != "main" or args.get("subagent_type") in READ_ONLY_AGENTS:
        return None
    home = probe(cwd)
    if home and home.git_dir != home.common_dir:
        return None  # a linked worktree
    if not isinstance(sid, str) or not sid:
        return None
    store = store or session_store("herdr-pw-dispatch")
    if store.seen(sid):
        return None
    draft = (save or save_draft)(env, sid, args)
    if not draft:
        return None
    store.mark(sid)
    return deny(deny_task_work(draft))


def decide(event, env, probe=owners.probe, main_of=owners.main_checkout_of, refs=None, store=None, save=None,
           name_of=owners.owner_name):
    hook, tool = event.get("hook_event_name"), event.get("tool_name")
    args = event.get("tool_input") or {}
    who = actor(event, env)
    cwd = event.get("cwd") or os.getcwd()
    if hook != "PreToolUse":
        return None
    sid = event.get("session_id")
    denial = headless_rule(tool, who, sid, args)
    if denial:
        return denial
    if creates_worktree(tool, args):
        return worktree_rule(tool, args, who, cwd, refs)
    denial = dispatch_rule(tool, args, who, cwd, sid, env, probe, store, save)
    if denial:
        return denial
    if tool in WRITE_TOOLS:
        return write_target(event, env, probe, main_of, name_of)
    return None


PATCH_PATH = re.compile(r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+?)\s*$")


def normalize(event, agent):
    """A codex or agy PreToolUse input as claude events: a shell command as `Bash`, each path written as `Write`.
    Only the tool's own arguments are read, never the prompt."""
    cwd = event.get("cwd") or os.getcwd()
    base = {"hook_event_name": "PreToolUse", "cwd": cwd, "session_id": event.get("session_id")}
    bash = lambda c: [dict(base, tool_name="Bash", tool_input={"command": c})] if isinstance(c, str) else []
    write = lambda p: dict(base, tool_name="Write",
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


def worker_environment(env, tab):
    """Use the registry for older launches missing the home variable.
    An explicit empty home denies ownership even when the registry gives a directory for relative paths.
    """
    if tab.get("mode") == "tab-of":
        return dict(env, HERDR_PW_HOME="")
    return dict(env, HERDR_PW_HOME=env.get(HOME_VAR, tab.get("home")))


def decide_agent(event, agent, env, tab, probe=owners.probe, main_of=owners.main_checkout_of, refs=None,
                 name_of=owners.owner_name):
    """The worker rules for a codex or agy worker (`tab`: its agents.json entry), in that agent's format, or None."""
    name = env.get(WORKER_VAR)
    if not name or not isinstance(event, dict) or not tab or tab.get("agent") != agent:
        return None
    session = event.get("session_id") or event.get("conversationId")
    if not metadata.matches(tab, env.get("HERDR_PANE_ID"), session, guard=True):
        return None                              # another run that inherited the worker's environment
    hook = event.get("hook_event_name") or event.get("hookEventName")
    if hook != "PreToolUse":
        return None
    env = worker_environment(env, tab)
    if agent == "agy":
        # Agy's first workspace can be the briefs folder outside git.
        home = env.get(HOME_VAR) or tab.get("home")
        if not home:
            return None
        event = dict(event, cwd=home)
    for e in normalize(event, agent):
        # Codex paths are absolute after normalization. The owner directory now only identifies the repository.
        if tab.get("mode") == "tab-of" and tab.get("home") and e["tool_name"] == "Write":
            e["cwd"] = tab["home"]
        out = decide(e, env, probe, main_of=main_of, refs=refs, name_of=name_of)
        if out and out.get("hookSpecificOutput", {}).get("permissionDecision") == "deny":
            text = out["hookSpecificOutput"]["permissionDecisionReason"]
            return out if agent == "codex" else {"decision": "deny", "reason": text}
    return None


def read_config(env):
    """DATA_DIR/config.json as a dict; {} when it is missing, unreadable or not an object."""
    try:
        with open(os.path.join(tabs.data_dir(env), "config.json"), encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError):
        return {}
    return cfg if isinstance(cfg, dict) else {}


def enabled():
    if os.environ.get("HERDR_ENV") != "1":
        return False
    return read_config(os.environ).get("hooks", "on") != "off"   # no or unreadable config: the default is on


# Existing tabs retain commands registered before entry.py was installed.
if __name__ == "__main__":
    from entry import main
    # Previously trusted commands pass the event as a positional argument; their
    # stdin must remain untouched for the new dispatcher. SessionStart was the one
    # route without a corresponding guard. Existing workers get their reports via
    # a separate registration even when the switch for the routing rules is off.
    # Claude's old matcher split edits from shell commands. Both now use the tool name
    # in the payload. Other agents already passed their explicit --agent pair.
    # Ignore the redundant role command: report.py alone owns the startup marker on
    # these installations. Passing both through could claim the marker twice.
    args = sys.argv[1:]
    if args == ["--help"]:
        main(args)
        sys.exit(0)
    if args == ["pre-tool-use-write"]:
        args = ["pre-tool-use"]
    if args[-1:] != ["session-start"]:
        main(["--agent", "claude", *args] if len(args) == 1 else args)
