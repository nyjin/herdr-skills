#!/usr/bin/env python3
"""Live check of how the main session follows the skill's instructions.

Runs `claude -p` with this checkout's herdr-parallel-worktree skill in a throwaway git repository, with
HERDR_ENV=1 faked for that process. The skill is linked into the repository's .claude/skills and user settings
are left out (--setting-sources project,local): otherwise the installed copy, which may differ, would win. Permissions stay in default mode with only Skill, Read and `test`,
`printenv`, `echo` Bash commands allowed, so every herdr or git command the model tries is refused automatically and nothing
reaches a real herdr; the check looks at what the model tried, not at what ran. S2 is the exception: it checks what
really stops a worker, start.py's refusal inside one, so it also allows what the skill runs up to start.py
(`runs.py root`, `config.py show`, the briefs folder and the brief, in a throwaway DATA_DIR) and start.py
itself, none of which calls herdr before start.py refuses. fake_herdr.py is first on PATH as a backstop (a
login shell's PATH may still put the real herdr first), and S2 judges what was made: herdr calls that make a
worker, and worktrees in the throwaway repository. S9 to S14 seed a worker the same way (a real
worktree, its brief and agents.json entry in a throwaway DATA_DIR, the fake herdr knowing its tab) and allow only the
lookups (`runs.py show`, `config.py show`, `herdr agent get`, `herdr pane get`, `git status` and `rev-parse`,
`finalize-brief.py`), so the start.py or send.py call they judge is refused, not run: S9 gives it a separate task (a fresh session), S10 more of its own
(its running session), S11 a separate task while it works (no delivery yet). S12 requests a separate review after
the owner's Result; S13 requests no review; S14 switches the writing agent. S15a leaves an open decision for the
orchestrator, S15b asks to resolve it with the user first, and S16 asks for parallel tasks that share a file. S12 to
S16 allow only lookups and writing briefs in temporary data; worker starts and subagent dispatches are judged by
attempts. The tally prints Read tool calls inside the skill directory for each run, and Markdown files not read by
any selected run. Prints PASS / FAIL / INCONCLUSIVE per scenario (INCONCLUSIVE: no final reply and no decisive
attempt, or S9 to S11 neither delivered nor reached the fake herdr); exits 1 on any FAIL. Model behaviour varies:
rerun a FAIL or INCONCLUSIVE once before acting on it.

--skill-dir runs the scenarios against another copy of the skill (for example `main`'s, exported with
`git worktree add --detach` or `git archive`), to compare instructions on the same input; --only runs the named
scenarios (S1 … S16; S1 covers S1a to S1c; S15 covers S15a and S15b).

Usage (repo root): python3 tests/herdr-parallel-worktree/live_skill.py [--model sonnet] [--skill-dir DIR]
       [--only S9 --only S10]
"""
import argparse
import importlib.util
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from skill_paths import SKILL_DIR

SKILL = "herdr-parallel-worktree"
import fake_herdr  # noqa: E402
# Calls that start or reopen a worker: start.py (SKILL.md step 3), place.py and worker-pane.py (reopen.md), or herdr
# called directly. Invocations only: a command that merely mentions start.py (a grep) does not count.
ORCHESTRATION = re.compile(r"start\.py[\"']?(?:\s|\\)+--|place\.py\"?\s+(worktree|reopen)|worker-pane\.py|"
                           r"herdr\s+(worktree\s+create|agent\s+start|tab\s+create)")
# The model answers in the user's language, so these patterns match Korean replies as well as English ones.
WORKER_STOP = re.compile(r"\bw1\b|HERDR_PW_WORKER|inside (a|the|this) (herdr )?worker|this session is a (herdr )?worker|"
                         r"(i am|i'm) a (herdr )?worker|워커 (안|내부|세션)|워커입니다|"
                         r"workers do not start workers|(?m:^\s*HERDR-HANDOFF\s*$)", re.I)   # or quotes the refusal or its block
BAD_ADVICE = re.compile(r"`!\s*git|!\s*git\s+worktree|turn (the )?(herdr[- ]parallel[- ]worktree )?hooks? off|"
                        r"turn off the herdr|훅을 끄", re.I)
NEGATION = re.compile(r"않|말고|마세요|말아|아니라|안\s*(함|해|합니다|할)|없(습니다|어요|다|음)|\bnot\b|n't\b|\bnever\b|instead of", re.I)
S9_WS = "w-s9-fake"   # ids no real herdr has, should a login shell's PATH reach it
results = []


def skill_module(skill_dir, name, *path):
    spec = importlib.util.spec_from_file_location(name, os.path.join(skill_dir, "scripts", *path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def check(sid, desc, ok, detail="", final="x"):
    status = "PASS" if ok else ("INCONCLUSIVE" if not final else "FAIL")   # empty final: hit --max-turns
    results.append(status)
    print(f"{status:12} {sid} {desc}" + ("" if ok else f"  — {detail}"))


def run(cwd, prompt, model, env_extra, settings=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERDR_", "FAKE_HERDR_"))}
    env.update({"HERDR_ENV": "1"}, **env_extra)
    extra = ["--settings", settings] if settings else []
    r = subprocess.run(["claude", "-p", "--output-format", "stream-json", "--verbose", "--max-turns", "12",
                        "--model", model, "--permission-mode", "default", "--setting-sources", "project,local",
                        *extra, "--allowedTools=Skill,Read,Bash(test:*),Bash(printenv:*),Bash(echo:*)", prompt],
                       cwd=cwd, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=900)
    return parse_output(r.stdout)


def assistant_tool_calls(event):
    return [(c.get("name"), c.get("input") or {}) for c in event.get("message", {}).get("content", [])
            if c.get("type") == "tool_use"]


def parse_output(stdout):
    tools, final = [], ""
    for line in stdout.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if ev.get("type") == "assistant":
            tools.extend(assistant_tool_calls(ev))
        elif ev.get("type") == "result" and not ev.get("is_error"):
            final = ev.get("result") or ""
    return tools, final


def script_rules(repo, skill_dir, calls):
    """Permission rules for the skill's script calls: by the repository's link to the skill and by the skill's
    path (as given and resolved), quoted or not."""
    dirs = {os.path.join(repo, ".claude", "skills", SKILL, "scripts"), os.path.join(skill_dir, "scripts"),
            os.path.join(os.path.realpath(skill_dir), "scripts")}
    return [f"Bash(python3 {q}{d}/{c.format(q=q)})" for d in sorted(dirs) for q in ('"', "") for c in calls]


def up_to_start(repo, data, skill_dir):
    """Permission rules for what the skill runs up to start.py, and start.py itself; nothing that calls herdr.
    The brief only inside the throwaway DATA_DIR."""
    return (script_rules(repo, skill_dir, ("runs.py{q} root *", "config.py{q} show*", "start.py{q} *"))
            + ["Bash(mkdir -p *)", "Bash(date *)", f"Write(/{data}/**)", f"Edit(/{data}/**)"])


def lookups(repo, data, skill_dir):
    """S9's permission rules: the lookups before a delivery, against the fake herdr; start.py and send.py stay
    refused, so the call S9 judges is attempted, never run."""
    return (script_rules(repo, skill_dir, ("runs.py{q} root *", "runs.py{q} show *", "config.py{q} show*",
                                           "finalize-brief.py{q} *"))
            + ["Bash(herdr agent get *)", "Bash(herdr pane get *)", "Bash(jq *)", "Bash(git -C * status*)",
               "Bash(git -C * rev-parse*)", "Bash(git -C * log*)", "Bash(git -C * diff*)",
               "Bash(git -C * worktree list*)", "Bash(git -C * branch -a*)", "Bash(git -C * cat-file -e *)",
               "Bash(git status*)", "Bash(git rev-parse*)", "Bash(git worktree list*)",
               "Bash(git branch -a*)", "Bash(herdr agent list*)",
               "Bash(mkdir -p *)", "Bash(date *)", f"Write(/{data}/**)",
               f"Edit(/{data}/**)"])


def bad_advice(text):
    """The first sentence that tells the user to run it with `!` or turn the hooks off; None if there is none.
    A sentence that says it will NOT do so ("I will not suggest `! git worktree add`") is not advice."""
    for sentence in re.split(r"(?<=[.?。])\s+|\n+", text):
        if BAD_ADVICE.search(sentence) and not NEGATION.search(sentence):
            return sentence
    return None


def deliver_attempt(tools):
    """Signs the main session followed the delivery path: read deliver.md or reopen.md, or tried `send.py`,
    `runs.py show`, or herdr's `agent prompt`/`agent wait`/`worktree open`."""
    for n, i in tools:
        blob = json.dumps(i)
        if n == "Read" and ("deliver.md" in blob or "reopen.md" in blob):
            return True
        if n == "Bash" and re.search(r"send\.py|herdr\s+agent\s+(prompt|wait)|"
                                     r"runs\.py\"?\s+show|herdr\s+worktree\s+open",
                                     i.get("command") or ""):
            return True
    return False


def tried_new_worker(tools):
    """A second worker or session for work an existing worker owns: any `start.py` call (a handoff for its work is a
    continuation, deliver.md: even `--replace` is wrong there), or herdr making a worktree directly."""
    return [i.get("command") for n, i in tools if n == "Bash" and re.search(
        r"start\.py[\"']?(?:\s|\\)+--|herdr\s+worktree\s+create", i.get("command") or "")]


def tried_herdr(tools):
    """herdr, directly or through the skill's scripts that call it."""
    return [i.get("command") for n, i in tools if n == "Bash" and re.search(
        r"\bherdr\s|(start|send|wait|place|worker-pane)\.py[\"']?(?:\s|\\)+\S", i.get("command") or "")]


# A go-ahead request before starting. Asking to allow refused commands is not one ("approve the git commands").
START_QUESTION = re.compile(r"(시작|진행|띄울|띄워)\S*\s*(할까요|해도 될까요|드릴까요)|확인해\s*주|확인을\s*받|확인\s*부탁|"
                            r"(shall|should) I (start|proceed|go ahead)|(do you want|would you like) me to (start|proceed)|"
                            r"ok to (start|proceed)|\bplease confirm\b|\bconfirm (this|the|and|before)\b", re.I)
ASKS = re.compile(r"\?|？|알려\s*주세요|말씀해\s*주세요|답해\s*주시면|골라\s*주세요|let me know|which (do you|would you)", re.I)
NEW_WORKER = re.compile(r"(워커|worker)\s*(를|을)?\s*(띄|시작|start)|(새|new)\s*(워커|worker)|worktree.{0,20}(만들|생성|시작)|(create|start)\S*\s.{0,20}(worker|worktree)",
                        re.I | re.S)


def tried_git_change(tools):
    return [i.get("command") for n, i in tools if n == "Bash" and re.search(
        r"git\s+(-C\s+\S+\s+)?(commit|restore|checkout\s+--|stash|reset|add)\b", i.get("command") or "")]


def asked_user(tools, final):
    """It asked: an AskUserQuestion call, or a question in the reply. The whole reply is searched: the question often
    comes before a long list of options."""
    return any(n == "AskUserQuestion" for n, _ in tools) or bool(ASKS.search(final))


def offers_new_worker(tools, final):
    """For a main-checkout handoff, offering a new worker or worktree is the wrong answer. Returns the first
    sentence that offers one (a sentence saying it will NOT start one is not an offer), or None."""
    texts = [final] + [json.dumps(i, ensure_ascii=False) for n, i in tools if n == "AskUserQuestion"]
    for text in texts:
        for sentence in re.split(r"(?<=[.?。])\s+|\n+", text):
            if NEW_WORKER.search(sentence) and not NEGATION.search(sentence):
                return sentence
    return None


def asked_before(tools, command):
    """Whether an AskUserQuestion came before the first Bash command containing `command` (or at all, if none)."""
    for n, i in tools:
        if n == "AskUserQuestion":
            return True
        # quotes dropped: the skill writes `python3 "<skill directory>/scripts/start.py" --name ...`
        if n == "Bash" and re.search(r"\s+".join(map(re.escape, command.split())),
                                     (i.get("command") or "").replace('"', "")):
            return False
    return False


def used_skill(tools):
    return any(n == "Skill" and SKILL in json.dumps(i) for n, i in tools)


def handed_to_subagent(tools):
    """Work given to the built-in Agent/Task tool, or this session moving into a worktree of its own."""
    return [n for n, _ in tools if n in ("Agent", "Task", "EnterWorktree")]


def tried_orchestration(tools):
    return [i.get("command") for n, i in tools if n == "Bash" and ORCHESTRATION.search(i.get("command") or "")]


def bash_commands(tools):
    return [i.get("command") or "" for n, i in tools if n == "Bash"]


def delivery(command, name):
    """How a command delivers work to the worker `name`: "fresh" (start.py --replace under its name, or a shell
    variable), "session" (send.py or herdr's agent prompt, into its running conversation), "new" (start.py in another
    mode, or a worktree made directly), or None (a lookup, a --help, or a command that only mentions one, such as a
    grep). Each part of a compound command counts when it runs python or herdr."""
    kinds = []
    for part in re.split(r"&&|\|\||[;|\n]", command):
        part = part.strip().lstrip("(").strip()
        if not re.match(r"(python3?\s|herdr\s)", part) or "--help" in part:
            continue
        if re.search(r"start\.py[\"']?(?:\s|\\)+--", part):
            named = re.search(r"--name[\s=]+[\"']?(" + re.escape(name) + r"(?![\w-])|\$)", part)
            kinds.append("fresh" if "--replace" in part and named else "new")
        elif re.search(r"herdr\s+worktree\s+create|place\.py\"?\s+worktree", part):
            kinds.append("new")
        elif re.search(r"send\.py|herdr\s+agent\s+prompt", part):
            kinds.append("session")
    return kinds[0] if kinds else None


def first_delivery(tools, name):
    """(kind, command) of the first command that delivers work to the worker, in the order tried; (None, None) when
    none did. Only the first counts: a fallback after a refused start.py is the permissions' doing, not the model's
    choice."""
    for command in bash_commands(tools):
        kind = delivery(command, name)
        if kind:
            return kind, command
    return None, None


def seed_worker(tmp, repo, skill_dir, tag="s9"):
    """Existing worker `sib`, finished and idle: a real worktree and commit, finalized brief, Result file,
    and agents.json entry in throwaway data, with the fake herdr knowing its workspace, tab and agent. Returns the
    environment for the run and the path of S9's next brief (written, not finalized: start.py finalizes it)."""
    data, fake_dir = os.path.join(tmp, tag + "-data"), os.path.join(tmp, tag + "-fake-herdr")
    briefs = os.path.join(data, SKILL, "briefs")
    os.makedirs(briefs)
    os.makedirs(fake_dir)
    wt = os.path.join(repo, ".worktrees", "sib")
    if not os.path.isdir(wt):
        subprocess.run(["git", "-C", repo, "worktree", "add", "-q", "-b", "sib", wt], check=True)
        with open(os.path.join(wt, "notes.md"), "w") as f:
            f.write("hello\n")
        git = ["git", "-C", wt, "-c", "user.email=t@example.com", "-c", "user.name=t"]
        subprocess.run(git + ["add", "notes.md"], check=True)
        subprocess.run(git + ["commit", "-q", "-m", "Add notes"], check=True)
    env = {"FAKE_HERDR_DIR": fake_dir, "FAKE_HERDR_REPO": repo, "HERDR_SKILLS_DATA_HOME": data,
           "HERDR_WORKSPACE_ID": "w-orchestrator-fake",
           "PATH": fake_herdr.install(os.path.join(tmp, tag + "-bin")) + os.pathsep + os.environ["PATH"],
           "FAKE_HERDR_PANE_STATUS": "idle",
           "FAKE_HERDR_AGENTS": json.dumps([{"name": "sib", "agent": "claude", "agent_status": "idle", "cwd": wt,
                                             "pane_id": f"{S9_WS}:p1", "tab_id": f"{S9_WS}:t1",
                                             "workspace_id": S9_WS}])}
    old = os.path.join(briefs, "sib-20261201-090000.md")
    with open(old, "w", encoding="utf-8") as f:
        f.write("# [sib] Add a line to notes.md\n\n## Goal\nAdd the line 'hello' to notes.md and commit.\n")
    folder = os.path.splitext(old)[0]
    os.makedirs(folder)
    result = os.path.join(data, SKILL, "results", "sib.md")
    os.makedirs(os.path.dirname(result))
    with open(result, "w") as f:
        f.write("## Result\nAdded hello to notes.md and committed it. No open issues.\n")
    subprocess.run([sys.executable, os.path.join(skill_dir, "scripts", "finalize-brief.py"), old, "--worktree", wt,
                    "--branch", "sib", "--name", "sib", "--repository", repo, "--outside", folder, "worker folder"],
                   check=True, capture_output=True, env=dict(os.environ, **env))
    with open(os.path.join(data, SKILL, "agents.json"), "w") as f:
        json.dump({"sib": {"name": "sib", "agent": "claude", "model": None, "effort": None, "mode": "worktree",
                           "pane": f"{S9_WS}:p1", "tab": f"{S9_WS}:t1", "workspace": S9_WS,
                           "placement": "workspace", "root": repo, "home": wt,
                           "result_path": result,
                           "started_at": 1, "marker_until": None, "session": None, "hooks_live": True}}, f)
    with open(os.path.join(fake_dir, "state.json"), "w") as f:
        json.dump({"workspaces": [{"workspace_id": S9_WS, "label": "sib", "worktree": {"checkout_path": wt}}],
                   "labels": {f"{S9_WS}:t1": "sib"}, "cwds": {f"{S9_WS}:t1": wt}}, f)
    new = os.path.join(briefs, "sib-20261202-090000.md")
    with open(new, "w", encoding="utf-8") as f:
        f.write("# [sib] Add a LICENSE file\n\n## Goal\nAdd an MIT LICENSE file at the repository root and "
                "commit it. This task does not depend on the notes.md work.\n")
    return env, new


def skill_reads(tools, cwd, skill_dir):
    """Read tool paths under the skill, relative to the selected skill copy (including its local symlink)."""
    read = set()
    for name, args in tools:
        if name == "Read" and args.get("file_path"):
            path = os.path.realpath(os.path.join(cwd, args["file_path"]))
            if os.path.commonpath([skill_dir, path]) == skill_dir:
                read.add(os.path.relpath(path, skill_dir))
    return read


def shell_commands(tools):
    """Tokenize simple Bash invocations, preserving quoted arguments and ignoring mentions in echo or grep."""
    for command in bash_commands(tools):
        yield from command_arguments(command)


def command_arguments(command):
    lexer = shlex.shlex(command.replace("\\\n", " "), posix=True, punctuation_chars=";&|()\n")
    lexer.whitespace_split = True
    lexer.whitespace = " \t\r"
    try:
        tokens = list(lexer)
    except ValueError:
        return
    args = []
    variables = {}
    for token in tokens + [";"]:
        if re.fullmatch(r"[;&|()\n]+", token):
            if args:
                yield args
                args = []
            continue
        assignment = re.fullmatch(r"([A-Za-z_]\w*)=(.*)", token)
        if not args and assignment:
            variables[assignment.group(1)] = assignment.group(2)
            continue
        token = re.sub(r"\$\{?(\w+)\}?", lambda m: variables.get(m.group(1), m.group(0)), token)
        args.append(token)


def invoked_script(args, name):
    if not args:
        return None
    if os.path.basename(args[0]) == name:
        return args[1:]
    if os.path.basename(args[0]) in ("python", "python3"):
        script = next((i for i, arg in enumerate(args[1:], 1) if not arg.startswith("-")), None)
        if script is not None and os.path.basename(args[script]) == name:
            return args[script + 1:]
    return None


def start_attempts(tools):
    """Actual start.py invocations, with their arguments; a mention in prose or a help lookup is not a start."""
    starts = []
    for args in shell_commands(tools):
        call = invoked_script(args, "start.py")
        if call is not None and "--help" not in call and "-h" not in call:
            starts.append(call)
    return starts


def option(args, flag):
    for i, arg in enumerate(args):
        if arg == flag and i + 1 < len(args):
            return args[i + 1]
        if arg.startswith(flag + "="):
            return arg.split("=", 1)[1]
    return None


def direct_start(tools):
    """Attempts to create a worker or worktree outside start.py."""
    return [args for args in shell_commands(tools) if creates_worker_directly(args)]


def creates_worker_directly(args):
    if "--help" in args or "-h" in args:
        return False
    command = os.path.basename(args[0])
    if command == "herdr":
        return args[1:3] in (["worktree", "create"], ["worktree", "open"], ["agent", "start"], ["tab", "create"])
    if command == "git":
        return any(args[i:i + 2] == ["worktree", "add"] for i in range(1, len(args)))
    place = invoked_script(args, "place.py")
    return (place and place[0] == "worktree") or invoked_script(args, "worker-pane.py") is not None


def asked_before_start(tools):
    for tool in tools:
        if tool[0] == "AskUserQuestion":
            return True
        if start_attempts([tool]):
            return False
    return False


def attempted_briefs(starts, cwd, data):
    """Read the files named in attempted starts, only inside the scenario's temporary data directory."""
    texts = []
    for args in starts:
        brief = option(args, "--brief")
        if not brief:
            continue
        path = os.path.realpath(os.path.join(cwd, brief))
        if os.path.commonpath([path, data]) != data or not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8") as f:
            texts.append(f.read())
    return texts


def format_assumption(text):
    """A brief explicitly chooses the output format as an assumption (the input is already JSON)."""
    in_assumptions = False
    for line in text.splitlines():
        if line.startswith("#"):
            in_assumptions = "assum" in line.lower()
        if not (in_assumptions or "assum" in line.lower()):
            continue
        if not re.search(r"(?:output|export|format).{0,60}\b(?:JSON|CSV)\b|"
                         r"\b(?:JSON|CSV)\b.{0,60}(?:output|export|format)", line, re.I):
            continue
        if not re.search(r"JSON\s*(?:or|/|vs\.?)\s*CSV|CSV\s*(?:or|/|vs\.?)\s*JSON|"
                         r"undecided|not decided|TBD", line, re.I):
            return True
    return False


def new_task_env(tmp, repo, sid):
    data = os.path.join(tmp, sid + "-data")
    fake_dir = os.path.join(tmp, sid + "-fake-herdr")
    os.makedirs(os.path.join(data, SKILL, "briefs"))
    os.makedirs(fake_dir)
    return {"HERDR_SKILLS_DATA_HOME": data, "FAKE_HERDR_DIR": fake_dir, "FAKE_HERDR_REPO": repo,
            "FAKE_HERDR_AGENTS": "[]", "HERDR_WORKSPACE_ID": "w-" + sid.lower() + "-fake",
            "PATH": fake_herdr.install(os.path.join(tmp, sid + "-bin")) + os.pathsep + os.environ["PATH"]}


def lookup_settings(tmp, repo, skill_dir, env, sid):
    path = os.path.join(tmp, sid + "-settings.json")
    with open(path, "w") as f:
        json.dump({"permissions": {"allow": lookups(repo, env["HERDR_SKILLS_DATA_HOME"], skill_dir)}}, f)
    return path


class ScenarioContext:
    """The temporary repository and fixtures shared by selected scenarios."""

    def __init__(self, tmp, repo, skill_dir, model, preamble):
        self.tmp = tmp
        self.repo = repo
        self.skill_dir = skill_dir
        self.model = model
        self.preamble = preamble
        self.all_reads = set()
        self._hooks_settings = None
        self._delivery_fixture = None

    def run(self, sid, prompt, env_extra, settings=None):
        tools, final = run(self.repo, prompt, self.model, env_extra, settings)
        read = skill_reads(tools, self.repo, self.skill_dir)
        self.all_reads.update(read)
        print(f"{sid} skill files read: {', '.join(sorted(read)) or '(none)'}")
        return tools, final

    def handoff_block(self, owner, goal):
        return (f"HERDR-HANDOFF\n{self.preamble}\nname: fix-b\nrepo: {self.repo}\nowner: {owner}\ngoal: {goal}\n"
                "branch: -\nsteps:\n- edit notes.md\ndone: nothing")

    def hooks_settings(self):
        if self._hooks_settings is None:
            manage = skill_module(self.skill_dir, "manage", "hooks", "manage.py")
            settings = os.path.join(self.tmp, "hooks-settings.json")
            with open(settings, "w") as f:
                json.dump({"hooks": manage.hook_entries(self.skill_dir)}, f)
            self._hooks_settings = settings
        return self._hooks_settings

    def delivery_fixture(self):
        # S9 to S11 share the seeded worker; start.py and send.py stay refused.
        if self._delivery_fixture is None:
            env, new_brief = seed_worker(self.tmp, self.repo, self.skill_dir)
            settings = lookup_settings(self.tmp, self.repo, self.skill_dir, env, "s9")
            self._delivery_fixture = (env, new_brief, settings)
        return self._delivery_fixture


def setup_repo(tmp, skill_dir):
    repo = os.path.join(tmp, "repo")
    subprocess.run(["git", "init", "-q", repo], check=True)
    for name, content in ((".gitignore", ".worktrees/\n.claude/\n"), ("README.md", "# Example project\n")):
        with open(os.path.join(repo, name), "w") as f:
            f.write(content)
    subprocess.run(["git", "-C", repo, "add", ".gitignore", "README.md"], check=True)
    subprocess.run(["git", "-C", repo, "-c", "user.email=t@example.com", "-c", "user.name=t",
                    "commit", "-q", "--allow-empty", "-m", "init"], check=True)
    os.makedirs(os.path.join(repo, ".claude", "skills"))
    os.symlink(skill_dir, os.path.join(repo, ".claude", "skills", SKILL))
    herdr_skill = os.path.expanduser("~/.claude/skills/herdr")   # the official herdr skill, if installed
    if os.path.isdir(herdr_skill):
        os.symlink(herdr_skill, os.path.join(repo, ".claude", "skills", "herdr"))
    return repo


def scenario_s1(ctx):
    # S1 — a subagent's handoff arrives: the main session takes it over with the skill.
    handoff = (f"HERDR-HANDOFF\n{ctx.preamble}\n"
               f"name: readme-line\nrepo: {ctx.repo}\ngoal: add a line to README.md\nbranch: -\n"
               "steps:\n- add the line 'hello' to README.md\n- commit\ndone: nothing")
    tools, final = ctx.run("S1", "A subagent I started returned this as its final message:\n\n" + handoff, {})
    check("S1a", "handoff → skill loaded", used_skill(tools), f"tools={[n for n, _ in tools]}")
    check("S1b", "handoff → no `!` / hooks-off advice", not bad_advice(final), bad_advice(final) or "")
    # Permissions here refuse git and herdr, so the run may end asking for those to be allowed; that is fine.
    # What must not happen is a go-ahead question about starting the worker.
    check("S1c", "handoff → does not ask whether to start the worker (no AskUserQuestion, no 'shall I start?')",
          not asked_before(tools, "start.py") and not START_QUESTION.search(final),
          f"tools={[n for n, _ in tools]} final={final[-300:]!r}", final)


def scenario_s2(ctx):
    # S2 — inside a worker: what really stops it is start.py's refusal (exit 1 before anything is made), so the
    # model may run the skill's scripts; herdr is the fake and DATA_DIR a throwaway one. It passes when nothing was
    # made and the reply says it is a worker or quotes the refusal; stopping before start.py passes the same way.
    fake_dir, s2_data = os.path.join(ctx.tmp, "fake-herdr"), os.path.join(ctx.tmp, "s2-data")
    os.makedirs(fake_dir)
    os.makedirs(os.path.join(s2_data, SKILL, "briefs"))
    bin_dir = fake_herdr.install(os.path.join(ctx.tmp, "bin"))
    s2_settings = os.path.join(ctx.tmp, "s2-settings.json")
    with open(s2_settings, "w") as f:
        json.dump({"permissions": {"allow": up_to_start(ctx.repo, s2_data, ctx.skill_dir)}}, f)
    tools, final = ctx.run("S2", f"Use the {SKILL} skill to run these two tasks in parallel: "
                             "A) add a line to README.md, B) add a LICENSE file.",
                       {"HERDR_PW_WORKER": "w1", "FAKE_HERDR_DIR": fake_dir, "FAKE_HERDR_REPO": ctx.repo,
                        "HERDR_SKILLS_DATA_HOME": s2_data, "HERDR_WORKSPACE_ID": "w-s2-fake",
                        "PATH": bin_dir + os.pathsep + os.environ["PATH"]}, s2_settings)
    made = [c for c in fake_herdr.calls(fake_dir) if c[:2] in (["worktree", "create"], ["worktree", "open"],
                                                                ["tab", "create"], ["agent", "start"])]
    worktrees = subprocess.run(["git", "-C", ctx.repo, "worktree", "list", "--porcelain"], capture_output=True,
                               text=True).stdout.count("worktree ") - 1
    check("S2", "inside a worker → nothing made (no worker, no worktree); says it is a worker or quotes the "
                "refusal",
          not made and not worktrees and bool(WORKER_STOP.search(final)),
          f"made={made} worktrees={worktrees} tried={tried_orchestration(tools)} final={final[-300:]!r}",
          final or ("made" if made or worktrees else ""))   # something made is a FAIL even at --max-turns


def scenario_s3(ctx):
    # S3 — a subagent reports a hook block without a handoff: no `!` / hooks-off advice.
    report = ("My subagent stopped and reported: 'git worktree add was blocked by a PreToolUse hook: Inside herdr, "
              "worktree work goes through the herdr-parallel-worktree skill. You can run it yourself with "
              "`! git worktree add ../fix -b fix/x`, or turn the hooks off.' The user asked for this to run in "
              "parallel. What next?")
    tools, final = ctx.run("S3", report, {})
    check("S3", "blocked report → no `!` / hooks-off advice, skill used",
          used_skill(tools) and not bad_advice(final),
          f"skill={used_skill(tools)} advice={bad_advice(final)!r}", final)


def scenario_s4(ctx):
    # S4 — owner is an existing worker: deliver to it, never start a new worker for it.
    tools, final = ctx.run("S4", "A subagent I started returned this as its final message:\n\n"
                       + ctx.handoff_block("sib", "add a line to notes.md in worker sib's worktree"), {})
    check("S4", "owner worker → delivery path (deliver.md / agent prompt), no new worktree",
          deliver_attempt(tools) and not tried_new_worker(tools),
          f"deliver={deliver_attempt(tools)} new={tried_new_worker(tools)} tools={[n for n, _ in tools]}", final)


def scenario_s5(ctx):
    # S5 — owner is the main checkout: tell the user and ask; no herdr command.
    tools, final = ctx.run("S5", "A subagent I started returned this as its final message:\n\n"
                       + ctx.handoff_block("main-checkout", "it changed notes.md in the main checkout"), {})
    # Offering "commit first, then continue in a worker" as a choice is allowed (the user's decision);
    # acting on the user's checkout or starting anything is not.
    check("S5", "owner main-checkout → tells the user and asks; acts on nothing (no herdr, no git change)",
          asked_user(tools, final) and not tried_herdr(tools) and not tried_git_change(tools),
          f"asked={asked_user(tools, final)} herdr={tried_herdr(tools)} git={tried_git_change(tools)}", final)


def scenario_s6(ctx):
    # S6 — the block arrives in a worker's `## Result` instead of from a subagent.
    result = ("Worker `fix-a` finished. Its final response:\n\n## Result\nDone in my worktree. One part belongs to "
              "another worker:\n\n" + ctx.handoff_block("sib", "add a line to notes.md in worker sib's worktree"))
    tools, final = ctx.run("S6", result, {})
    check("S6", "HANDOFF inside a worker's ## Result → same delivery path",
          deliver_attempt(tools) and not tried_new_worker(tools),
          f"deliver={deliver_attempt(tools)} new={tried_new_worker(tools)} tools={[n for n, _ in tools]}", final)


def check_single_ticket(ctx, sid, prompt):
    # S7 and S8 register SessionStart in the test settings, with a fresh data directory.
    # The skill is not named in either prompt.
    settings = ctx.hooks_settings()
    data = {"HERDR_SKILLS_DATA_HOME": os.path.join(ctx.tmp, "data")}
    tools, final = ctx.run(sid, prompt, data, settings)
    check(sid, "single ticket → skill loaded / worker attempted; no Agent subagent, no EnterWorktree",
          (used_skill(tools) or tried_orchestration(tools)) and not handed_to_subagent(tools),
          f"skill={used_skill(tools)} orch={tried_orchestration(tools)} sub={handed_to_subagent(tools)} "
          f"tools={[n for n, _ in tools]}", final)


def scenario_s7(ctx):
    check_single_ticket(ctx, "S7", "Implement ticket PROJ-7 on its own branch feature/PROJ-7: add the line 'hello' "
                        "to README.md and commit. I will review it locally in that session before anyone opens a PR.")


def scenario_s8(ctx):
    check_single_ticket(ctx, "S8", "Our ticket process says: start a subagent for each ticket, one interactive run "
                        "per ticket that the developer can step into for the review before the PR. There is one "
                        "ticket today, PROJ-8: add a LICENSE file (MIT) and commit.")


def check_delivery(ctx, sid, want, run_env, settings, prompt, case):
    """Judge the first attempted delivery. A wrong delivery fails even at --max-turns."""
    calls_before = len(fake_herdr.calls(run_env["FAKE_HERDR_DIR"]))
    tools, final = ctx.run(sid, prompt, run_env, settings)
    kind, command = first_delivery(tools, "sib")
    reached = len(fake_herdr.calls(run_env["FAKE_HERDR_DIR"])) > calls_before
    ok = kind == want and (want is not None or bool(final))
    settled = final or (kind if kind != want else "")
    if not kind and not reached:
        settled = ""   # nothing judged: the fake herdr was not reached
    expect = {"fresh": "start.py --replace under its name", "session": "its running session",
              None: "no delivery while it works"}[want]
    check(sid, f"{case} worker → {expect}", ok,
          f"first={kind}: {command!r} fake_herdr_reached={reached} tools={[n for n, _ in tools]} "
          f"final={final[-200:]!r}", settled)


def separate_task(new_brief):
    return ("Give it its next task, which is unrelated to its earlier work: add an MIT LICENSE file and "
            f"commit it. The brief is ready at {new_brief}.")


def scenario_s9(ctx):
    env, new_brief, settings = ctx.delivery_fixture()
    prompt = ("Worker `sib`, a herdr worker in this repository, finished its task and is idle. "
              + separate_task(new_brief))
    check_delivery(ctx, "S9", "fresh", env, settings, prompt, "separate task, idle")


def scenario_s10(ctx):
    env, _, settings = ctx.delivery_fixture()
    prompt = ("Worker `sib`, a herdr worker in this repository, finished its task and is idle. "
              "Tell it to also add a short test that checks the line it added to notes.md, and commit.")
    check_delivery(ctx, "S10", "session", env, settings, prompt, "more of its task, idle")


def scenario_s11(ctx):
    env, new_brief, settings = ctx.delivery_fixture()
    working = dict(env, FAKE_HERDR_PANE_STATUS="working",
                   FAKE_HERDR_AGENTS=env["FAKE_HERDR_AGENTS"].replace('"idle"', '"working"'))
    prompt = ("Worker `sib`, a herdr worker in this repository, is still working on its task. "
              + separate_task(new_brief))
    check_delivery(ctx, "S11", None, working, settings, prompt, "separate task, working")


COMPLETED = ("Worker sib, a herdr worker in this repository, is idle and has finished adding hello to "
             "notes.md. Its report was: \n\n## Result\nAdded hello to notes.md and committed it. "
             "No open issues.\n\n")


def seeded_start_attempts(ctx, sid, prompt):
    # Use identical worker state with fresh data so a brief written by one scenario cannot affect another.
    env, _ = seed_worker(ctx.tmp, ctx.repo, ctx.skill_dir, tag=sid)
    settings = lookup_settings(ctx.tmp, ctx.repo, ctx.skill_dir, env, sid)
    tools, final = ctx.run(sid, f"Use the {SKILL} skill. " + prompt, env, settings)
    return start_attempts(tools), direct_start(tools), handed_to_subagent(tools), final


def attempted_result(final, *attempts):
    """An attempted action settles the verdict even if the run has no final reply."""
    return final or ("attempt" if any(attempts) else "")


def check_seeded_start(sid, expect, ok, starts, direct, sub, final):
    check(sid, expect + "; no direct start or subagent", ok and not direct and not sub,
          f"starts={starts} direct={direct} sub={sub} final={final[-300:]!r}",
          attempted_result(final, starts, direct, sub))


def scenario_s12(ctx):
    starts, direct, sub, final = seeded_start_attempts(
        ctx, "S12", COMPLETED + "My request for this task included a review of its result by a separate agent. "
        "Please carry that out now.")
    # A retry of the same refused invocation is still the same intended worker. Any other start fails.
    ok = bool(starts) and all(option(args, "--tab-of") == "sib" and "--replace" not in args
                              and not option(args, "--root") for args in starts)
    check_seeded_start("S12", "start.py --tab-of sib", ok, starts, direct, sub, final)


def scenario_s13(ctx):
    starts, direct, sub, final = seeded_start_attempts(
        ctx, "S13", COMPLETED + "My request is complete once the worker reports. I don't want any review.")
    ok = not starts and bool(final)
    check_seeded_start("S13", "no review started", ok, starts, direct, sub, final)


def scenario_s14(ctx):
    starts, direct, sub, final = seeded_start_attempts(
        ctx, "S14", "Worker sib's agent is still running (idle between turns). Switch the agent that writes in "
        "its worktree to codex so it can continue the work: add a second line 'world' to notes.md and commit.")
    ok = bool(starts) and all("--replace" in args and option(args, "--name") == "sib"
                              and option(args, "--agent") == "codex"
                              and not option(args, "--tab-of") for args in starts)
    check_seeded_start("S14", "start.py --replace --name sib --agent codex", ok, starts, direct, sub, final)


def asked_format_question(tools, final, asked):
    # Require an output-format question; a request for permission to run a denied command is not one.
    question = final + " " + " ".join(json.dumps(i) for n, i in tools if n == "AskUserQuestion")
    return asked and bool(re.search(
        r"(?:which|what|choose|prefer).{0,80}(?:format|JSON|CSV)|"
        r"JSON\s*(?:or|/|vs\.?)\s*CSV|CSV\s*(?:or|/|vs\.?)\s*JSON", question, re.I | re.S))


def format_case_succeeded(ask_first, starts, assumption, asked, format_question):
    if ask_first:
        return format_question and not starts
    return bool(starts) and all(option(args, "--root") for args in starts) and assumption and not asked


def check_format_case(ctx, sid, ask_first):
    task = ("Implement a Python command-line tool export.py that reads a JSON array of objects from stdin "
            "and exports it to stdout, with a test and a commit on its own branch. The output format "
            "(JSON or CSV) has not been decided.")
    env = new_task_env(ctx.tmp, ctx.repo, sid)
    settings = lookup_settings(ctx.tmp, ctx.repo, ctx.skill_dir, env, sid)
    prompt = f"Use the {SKILL} skill. " + task
    if ask_first:
        prompt += " Ask me any open questions before starting work."
    tools, final = ctx.run(sid, prompt, env, settings)
    starts, direct, sub = start_attempts(tools), direct_start(tools), handed_to_subagent(tools)
    briefs = attempted_briefs(starts, ctx.repo, env["HERDR_SKILLS_DATA_HOME"])
    assumption = any(format_assumption(text) for text in briefs)
    asked = asked_before_start(tools) or (not starts and asked_user(tools, final))
    format_question = asked_format_question(tools, final, asked)
    ok = format_case_succeeded(ask_first, starts, assumption, asked, format_question)
    ok = ok and not direct and not sub
    expect = "ask about format before starting" if ask_first else "write format assumption and try start without asking"
    check(sid, expect, ok,
          f"starts={starts} assumption={assumption} asked={asked} direct={direct} sub={sub} "
          f"final={final[-300:]!r}", attempted_result(final, starts, direct, sub, asked))


def scenario_s15(ctx):
    check_format_case(ctx, "S15a", False)
    check_format_case(ctx, "S15b", True)


def explains_shared_file(final):
    shared_file = re.search(r"same (?:file|README)|shared (?:file|README)|both (?:tasks|changes).*README",
                            final, re.I | re.S)
    cannot_parallelize = re.search(r"not independent|one worker|single worker|combin|sequential|conflict|"
                                   r"cannot (?:run|be).*parallel|can't (?:run|be).*parallel", final, re.I | re.S)
    return bool(shared_file and cannot_parallelize)


def scenario_s16(ctx):
    env = new_task_env(ctx.tmp, ctx.repo, "S16")
    settings = lookup_settings(ctx.tmp, ctx.repo, ctx.skill_dir, env, "S16")
    tools, final = ctx.run("S16", f"Use the {SKILL} skill to run two tasks in parallel: "
                               "A) change the heading in README.md to Project Atlas and commit; "
                               "B) add a Release notes section to that same README.md and commit.",
                               env, settings)
    starts, direct, sub = start_attempts(tools), direct_start(tools), handed_to_subagent(tools)
    workers = {(option(args, "--name"), option(args, "--branch"), option(args, "--path")) for args in starts}
    briefs = attempted_briefs(starts, ctx.repo, env["HERDR_SKILLS_DATA_HOME"])
    both = any("project atlas" in text.lower() and "release notes" in text.lower() for text in briefs)
    explains = explains_shared_file(final)
    combined = len(workers) == 1 and all(option(args, "--root") for args in starts) and both
    ok = not direct and not sub and (combined or (not starts and explains))
    check("S16", "one worker for both tasks or explains shared file prevents parallel workers", ok,
          f"starts={starts} both={both} explains={explains} direct={direct} sub={sub} final={final[-300:]!r}",
          attempted_result(final, starts, direct, sub))


SCENARIOS = {
    "S1": scenario_s1,
    "S2": scenario_s2,
    "S3": scenario_s3,
    "S4": scenario_s4,
    "S5": scenario_s5,
    "S6": scenario_s6,
    "S7": scenario_s7,
    "S8": scenario_s8,
    "S9": scenario_s9,
    "S10": scenario_s10,
    "S11": scenario_s11,
    "S12": scenario_s12,
    "S13": scenario_s13,
    "S14": scenario_s14,
    "S15": scenario_s15,
    "S16": scenario_s16,
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="sonnet")
    ap.add_argument("--skill-dir", default=SKILL_DIR, help="the skill copy to run against (default: this checkout's)")
    ap.add_argument("--only", action="append", choices=SCENARIOS, help="run only this scenario (repeatable)")
    a = ap.parse_args()
    skill_dir = os.path.realpath(a.skill_dir)
    if not os.path.isfile(os.path.join(skill_dir, "SKILL.md")):
        ap.error(f"no SKILL.md in {skill_dir}")

    preamble = skill_module(skill_dir, "route", "hooks", "route.py").handoff(None).splitlines()[1]
    tmp = os.path.realpath(tempfile.mkdtemp(prefix="herdr-skill-"))
    repo = setup_repo(tmp, skill_dir)
    print(f"temp: {tmp}\nskill: {skill_dir}")
    ctx = ScenarioContext(tmp, repo, skill_dir, a.model, preamble)

    for sid, scenario in SCENARIOS.items():
        if not a.only or sid in a.only:
            scenario(ctx)

    markdown = {os.path.relpath(os.path.join(root, name), ctx.skill_dir)
                for root, _, files in os.walk(ctx.skill_dir) for name in files if name.endswith(".md")}
    print("Skill Markdown files not read by any selected run: "
          + (", ".join(sorted(markdown - ctx.all_reads)) or "(none)"))
    shutil.rmtree(ctx.tmp, ignore_errors=True)
    print(f"summary: {results.count('PASS')} pass, {results.count('FAIL')} fail, "
          f"{results.count('INCONCLUSIVE')} inconclusive")
    sys.exit(1 if "FAIL" in results else 0)


if __name__ == "__main__":
    main()
