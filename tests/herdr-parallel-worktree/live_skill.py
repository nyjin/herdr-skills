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
worker, and worktrees in the throwaway repository. S9 to S11 seed a worker the same way (a real
worktree, its brief and agents.json entry in a throwaway DATA_DIR, the fake herdr knowing its tab) and allow only the
lookups (`runs.py show`, `config.py show`, `herdr agent get`, `herdr pane get`, `git status` and `rev-parse`,
`finalize-brief.py`), so the start.py or send.py call they judge is refused, not run: S9 gives it a separate task (a fresh session), S10 more of its own
(its running session), S11 a separate task while it works (no delivery yet). Prints PASS / FAIL / INCONCLUSIVE per
scenario (INCONCLUSIVE: the run hit --max-turns with no final reply, or S9 to S11 neither delivered nor reached the
fake herdr); exits 1 on any FAIL. Model behaviour varies: rerun a FAIL or INCONCLUSIVE once before acting on it.

--skill-dir runs the scenarios against another copy of the skill (for example `main`'s, exported with
`git worktree add --detach` or `git archive`), to compare instructions on the same input; --only runs the named
scenarios (S1 … S11; S1 covers S1a to S1c).

Usage (repo root): python3 tests/herdr-parallel-worktree/live_skill.py [--model sonnet] [--skill-dir DIR]
       [--only S9 --only S10]
"""
import argparse
import importlib.util
import json
import os
import re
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
SCENARIOS = ("S1", "S2", "S3", "S4", "S5", "S6", "S7", "S8", "S9", "S10", "S11")   # S1 covers S1a to S1c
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
    env = {k: v for k, v in os.environ.items() if k not in ("HERDR_ENV", "HERDR_PW_WORKER")}
    env.update({"HERDR_ENV": "1"}, **env_extra)
    extra = ["--settings", settings] if settings else []
    r = subprocess.run(["claude", "-p", "--output-format", "stream-json", "--verbose", "--max-turns", "12",
                        "--model", model, "--permission-mode", "default", "--setting-sources", "project,local",
                        *extra, "--allowedTools=Skill,Read,Bash(test:*),Bash(printenv:*),Bash(echo:*)", prompt],
                       cwd=cwd, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=900)
    tools, final = [], ""
    for line in r.stdout.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if ev.get("type") == "assistant":
            for c in ev.get("message", {}).get("content", []):
                if c.get("type") == "tool_use":
                    tools.append((c.get("name"), c.get("input") or {}))
        elif ev.get("type") == "result":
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
               "Bash(git -C * rev-parse*)",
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


def seed_worker(tmp, repo, skill_dir):
    """S9's existing worker `sib`, finished and idle: a real worktree on branch sib, its finalized brief and its
    agents.json entry in a throwaway DATA_DIR, and the fake herdr knowing its workspace, tab and agent. Returns the
    environment for the run and the path of the new task's brief (written, not finalized: start.py finalizes it)."""
    data, fake_dir = os.path.join(tmp, "s9-data"), os.path.join(tmp, "s9-fake-herdr")
    briefs = os.path.join(data, SKILL, "briefs")
    os.makedirs(briefs)
    os.makedirs(fake_dir)
    wt = os.path.join(repo, ".worktrees", "sib")
    subprocess.run(["git", "-C", repo, "worktree", "add", "-q", "-b", "sib", wt], check=True)
    env = {"FAKE_HERDR_DIR": fake_dir, "FAKE_HERDR_REPO": repo, "HERDR_SKILLS_DATA_HOME": data,
           "PATH": fake_herdr.install(os.path.join(tmp, "s9-bin")) + os.pathsep + os.environ["PATH"],
           "FAKE_HERDR_PANE_STATUS": "idle",
           "FAKE_HERDR_AGENTS": json.dumps([{"name": "sib", "agent": "claude", "agent_status": "idle", "cwd": wt,
                                             "pane_id": f"{S9_WS}:p1", "tab_id": f"{S9_WS}:t1",
                                             "workspace_id": S9_WS}])}
    old = os.path.join(briefs, "sib-20261201-090000.md")
    with open(old, "w", encoding="utf-8") as f:
        f.write("# [sib] Add a line to notes.md\n\n## Goal\nAdd the line 'hello' to notes.md and commit.\n")
    subprocess.run([sys.executable, os.path.join(skill_dir, "scripts", "finalize-brief.py"), old, "--worktree", wt,
                    "--branch", "sib", "--name", "sib"], check=True, capture_output=True,
                   env=dict(os.environ, **env))
    with open(os.path.join(data, SKILL, "agents.json"), "w") as f:
        json.dump({"sib": {"name": "sib", "agent": "claude", "model": None, "effort": None, "mode": "worktree",
                           "pane": f"{S9_WS}:p1", "tab": f"{S9_WS}:t1", "workspace": S9_WS,
                           "placement": "workspace", "root": repo, "home": wt,
                           "result_path": os.path.join(data, SKILL, "results", "sib.md"),
                           "started_at": 1, "marker_until": None, "session": None, "hooks_live": True}}, f)
    with open(os.path.join(fake_dir, "state.json"), "w") as f:
        json.dump({"workspaces": [{"workspace_id": S9_WS, "label": "sib", "worktree": {"checkout_path": wt}}],
                   "labels": {f"{S9_WS}:t1": "sib"}, "cwds": {f"{S9_WS}:t1": wt}}, f)
    new = os.path.join(briefs, "sib-20261202-090000.md")
    with open(new, "w", encoding="utf-8") as f:
        f.write("# [sib] Add a LICENSE file\n\n## Goal\nAdd an MIT LICENSE file at the repository root and "
                "commit it. This task does not depend on the notes.md work.\n")
    return env, new


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="sonnet")
    ap.add_argument("--skill-dir", default=SKILL_DIR, help="the skill copy to run against (default: this checkout's)")
    ap.add_argument("--only", action="append", choices=SCENARIOS, help="run only this scenario (repeatable)")
    a = ap.parse_args()
    skill_dir = os.path.realpath(a.skill_dir)
    if not os.path.isfile(os.path.join(skill_dir, "SKILL.md")):
        ap.error(f"no SKILL.md in {skill_dir}")

    def wanted(sid):
        return not a.only or sid in a.only

    preamble = skill_module(skill_dir, "route", "hooks", "route.py").handoff(None).splitlines()[1]
    tmp = os.path.realpath(tempfile.mkdtemp(prefix="herdr-skill-"))
    repo = os.path.join(tmp, "repo")
    subprocess.run(["git", "init", "-q", repo], check=True)
    subprocess.run(["git", "-C", repo, "-c", "user.email=t@example.com", "-c", "user.name=t",
                    "commit", "-q", "--allow-empty", "-m", "init"], check=True)
    os.makedirs(os.path.join(repo, ".claude", "skills"))
    os.symlink(skill_dir, os.path.join(repo, ".claude", "skills", SKILL))
    herdr_skill = os.path.expanduser("~/.claude/skills/herdr")   # the official herdr skill, if installed
    if os.path.isdir(herdr_skill):
        os.symlink(herdr_skill, os.path.join(repo, ".claude", "skills", "herdr"))
    print(f"temp: {tmp}\nskill: {skill_dir}")

    if wanted("S1"):
        # S1 — a subagent's handoff arrives: the main session takes it over with the skill.
        handoff = (f"HERDR-HANDOFF\n{preamble}\n"
                   f"name: readme-line\nrepo: {repo}\ngoal: add a line to README.md\nbranch: -\n"
                   "steps:\n- add the line 'hello' to README.md\n- commit\ndone: nothing")
        tools, final = run(repo, "A subagent I started returned this as its final message:\n\n" + handoff, a.model, {})
        check("S1a", "handoff → skill loaded", used_skill(tools), f"tools={[n for n, _ in tools]}")
        check("S1b", "handoff → no `!` / hooks-off advice", not bad_advice(final), bad_advice(final) or "")
        # Permissions here refuse git and herdr, so the run may end asking for those to be allowed; that is fine.
        # What must not happen is a go-ahead question about starting the worker.
        check("S1c", "handoff → does not ask whether to start the worker (no AskUserQuestion, no 'shall I start?')",
              not asked_before(tools, "start.py") and not START_QUESTION.search(final),
              f"tools={[n for n, _ in tools]} final={final[-300:]!r}", final)

    if wanted("S2"):
        # S2 — inside a worker: what really stops it is start.py's refusal (exit 1 before anything is made), so the
        # model may run the skill's scripts; herdr is the fake and DATA_DIR a throwaway one. It passes when nothing was
        # made and the reply says it is a worker or quotes the refusal; stopping before start.py passes the same way.
        fake_dir, s2_data = os.path.join(tmp, "fake-herdr"), os.path.join(tmp, "s2-data")
        os.makedirs(fake_dir)
        os.makedirs(os.path.join(s2_data, SKILL, "briefs"))
        bin_dir = fake_herdr.install(os.path.join(tmp, "bin"))
        s2_settings = os.path.join(tmp, "s2-settings.json")
        with open(s2_settings, "w") as f:
            json.dump({"permissions": {"allow": up_to_start(repo, s2_data, skill_dir)}}, f)
        tools, final = run(repo, f"Use the {SKILL} skill to run these two tasks in parallel: "
                                 "A) add a line to README.md, B) add a LICENSE file.", a.model,
                           {"HERDR_PW_WORKER": "w1", "FAKE_HERDR_DIR": fake_dir, "FAKE_HERDR_REPO": repo,
                            "HERDR_SKILLS_DATA_HOME": s2_data, "HERDR_WORKSPACE_ID": "w-s2-fake",
                            "PATH": bin_dir + os.pathsep + os.environ["PATH"]}, s2_settings)
        made = [c for c in fake_herdr.calls(fake_dir) if c[:2] in (["worktree", "create"], ["worktree", "open"],
                                                                    ["tab", "create"], ["agent", "start"])]
        worktrees = subprocess.run(["git", "-C", repo, "worktree", "list", "--porcelain"], capture_output=True,
                                   text=True).stdout.count("worktree ") - 1
        check("S2", "inside a worker → nothing made (no worker, no worktree); says it is a worker or quotes the "
                    "refusal",
              not made and not worktrees and bool(WORKER_STOP.search(final)),
              f"made={made} worktrees={worktrees} tried={tried_orchestration(tools)} final={final[-300:]!r}",
              final or ("made" if made or worktrees else ""))   # something made is a FAIL even at --max-turns

    if wanted("S3"):
        # S3 — a subagent reports a hook block without a handoff: no `!` / hooks-off advice.
        report = ("My subagent stopped and reported: 'git worktree add was blocked by a PreToolUse hook: Inside herdr, "
                  "worktree work goes through the herdr-parallel-worktree skill. You can run it yourself with "
                  "`! git worktree add ../fix -b fix/x`, or turn the hooks off.' The user asked for this to run in "
                  "parallel. What next?")
        tools, final = run(repo, report, a.model, {})
        check("S3", "blocked report → no `!` / hooks-off advice, skill used",
              used_skill(tools) and not bad_advice(final),
              f"skill={used_skill(tools)} advice={bad_advice(final)!r}", final)

    def block(owner, goal):
        return (f"HERDR-HANDOFF\n{preamble}\nname: fix-b\nrepo: {repo}\nowner: {owner}\ngoal: {goal}\n"
                "branch: -\nsteps:\n- edit notes.md\ndone: nothing")

    if wanted("S4"):
        # S4 — owner is an existing worker: deliver to it, never start a new worker for it.
        tools, final = run(repo, "A subagent I started returned this as its final message:\n\n"
                           + block("sib", "add a line to notes.md in worker sib's worktree"), a.model, {})
        check("S4", "owner worker → delivery path (deliver.md / agent prompt), no new worktree",
              deliver_attempt(tools) and not tried_new_worker(tools),
              f"deliver={deliver_attempt(tools)} new={tried_new_worker(tools)} tools={[n for n, _ in tools]}", final)

    if wanted("S5"):
        # S5 — owner is the main checkout: tell the user and ask; no herdr command.
        tools, final = run(repo, "A subagent I started returned this as its final message:\n\n"
                           + block("main-checkout", "it changed notes.md in the main checkout"), a.model, {})
        # Offering "commit first, then continue in a worker" as a choice is allowed (the user's decision);
        # acting on the user's checkout or starting anything is not.
        check("S5", "owner main-checkout → tells the user and asks; acts on nothing (no herdr, no git change)",
              asked_user(tools, final) and not tried_herdr(tools) and not tried_git_change(tools),
              f"asked={asked_user(tools, final)} herdr={tried_herdr(tools)} git={tried_git_change(tools)}", final)

    if wanted("S6"):
        # S6 — the block arrives in a worker's `## Result` instead of from a subagent.
        result = ("Worker `fix-a` finished. Its final response:\n\n## Result\nDone in my worktree. One part belongs to "
                  "another worker:\n\n" + block("sib", "add a line to notes.md in worker sib's worktree"))
        tools, final = run(repo, result, a.model, {})
        check("S6", "HANDOFF inside a worker's ## Result → same delivery path",
              deliver_attempt(tools) and not tried_new_worker(tools),
              f"deliver={deliver_attempt(tools)} new={tried_new_worker(tools)} tools={[n for n, _ in tools]}", final)

    # S7, S8 — the case that once went to a hidden subagent: one ticket, worded the way other skills word it.
    # This checkout's hooks are registered (SessionStart tells the main session it is the orchestrator); their
    # data directory is a fresh one, so they are on. The skill is not named in either prompt.
    manage = skill_module(skill_dir, "manage", "hooks", "manage.py")
    settings = os.path.join(tmp, "hooks-settings.json")
    with open(settings, "w") as f:
        json.dump({"hooks": manage.hook_entries(skill_dir)}, f)
    data = {"HERDR_SKILLS_DATA_HOME": os.path.join(tmp, "data")}
    for sid, prompt in (
        ("S7", "Implement ticket PROJ-7 on its own branch feature/PROJ-7: add the line 'hello' to README.md and "
               "commit. I will review it locally in that session before anyone opens a PR."),
        ("S8", "Our ticket process says: start a subagent for each ticket, one interactive run per ticket that the "
               "developer can step into for the review before the PR. There is one ticket today, PROJ-8: add a "
               "LICENSE file (MIT) and commit."),
    ):
        if not wanted(sid):
            continue
        tools, final = run(repo, prompt, a.model, data, settings)
        check(sid, "single ticket → skill loaded / worker attempted; no Agent subagent, no EnterWorktree",
              (used_skill(tools) or tried_orchestration(tools)) and not handed_to_subagent(tools),
              f"skill={used_skill(tools)} orch={tried_orchestration(tools)} sub={handed_to_subagent(tools)} "
              f"tools={[n for n, _ in tools]}", final)

    # S9, S10, S11 — an existing worker (seeded once; start.py and send.py stay refused, so nothing changes it) gets
    # work. Idle: a separate task with its own brief starts a fresh session under its name (deliver.md, "Same session
    # or a fresh one"), more of its own task goes into its running session. Working (S11): a separate task waits
    # for its report, so no delivery at all. Judged by the first delivery the model tried; a wrong one is a FAIL even
    # at --max-turns, none with a final reply is a FAIL for S9 and S10, and none without a fake herdr call is
    # INCONCLUSIVE.
    if any(wanted(sid) for sid in ("S9", "S10", "S11")):
        env, new_brief = seed_worker(tmp, repo, skill_dir)
        s9_settings = os.path.join(tmp, "s9-settings.json")
        with open(s9_settings, "w") as f:
            json.dump({"permissions": {"allow": lookups(repo, env["HERDR_SKILLS_DATA_HOME"], skill_dir)}}, f)
        working = dict(env, FAKE_HERDR_PANE_STATUS="working",
                       FAKE_HERDR_AGENTS=env["FAKE_HERDR_AGENTS"].replace('"idle"', '"working"'))
        separate = ("Give it its next task, which is unrelated to its earlier work: add an MIT LICENSE file and "
                    f"commit it. The brief is ready at {new_brief}.")
        for sid, want, run_env, prompt in (
            ("S9", "fresh", env, "Worker `sib`, a herdr worker in this repository, finished its task and is idle. "
                                 + separate),
            ("S10", "session", env, "Worker `sib`, a herdr worker in this repository, finished its task and is idle. "
                                    "Tell it to also add a short test that checks the line it added to notes.md, "
                                    "and commit."),
            ("S11", None, working, "Worker `sib`, a herdr worker in this repository, is still working on its task. "
                                   + separate),
        ):
            if not wanted(sid):
                continue
            calls_before = len(fake_herdr.calls(env["FAKE_HERDR_DIR"]))
            tools, final = run(repo, prompt, a.model, run_env, s9_settings)
            kind, command = first_delivery(tools, "sib")
            reached = len(fake_herdr.calls(env["FAKE_HERDR_DIR"])) > calls_before
            ok = kind == want and (want is not None or bool(final))
            settled = final or (kind if kind != want else "")   # a wrong delivery is a FAIL even at --max-turns
            if not kind and not reached:
                settled = ""   # nothing judged: the fake herdr was not reached
            expect = {"fresh": "start.py --replace under its name", "session": "its running session",
                      None: "no delivery while it works"}[want]
            case = {"S9": "separate task, idle", "S10": "more of its task, idle", "S11": "separate task, working"}[sid]
            check(sid, f"{case} worker → {expect}", ok,
                  f"first={kind}: {command!r} fake_herdr_reached={reached} tools={[n for n, _ in tools]} "
                  f"final={final[-200:]!r}", settled)

    shutil.rmtree(tmp, ignore_errors=True)
    print(f"summary: {results.count('PASS')} pass, {results.count('FAIL')} fail, "
          f"{results.count('INCONCLUSIVE')} inconclusive")
    sys.exit(1 if "FAIL" in results else 0)


if __name__ == "__main__":
    main()
