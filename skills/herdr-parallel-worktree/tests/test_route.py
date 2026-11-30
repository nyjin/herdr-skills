"""Unit tests for scripts/hooks/route.py. Run from the repo root:
python3 -m unittest discover -s skills/herdr-parallel-worktree/tests -v
"""
import importlib.util
import os
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(HERE)
ROUTE_PATH = os.path.join(SKILL_DIR, "scripts", "hooks", "route.py")

spec = importlib.util.spec_from_file_location("route", ROUTE_PATH)
route = importlib.util.module_from_spec(spec)
spec.loader.exec_module(route)

# HERDR_SKILLS_DATA_HOME points nowhere, so decide() never reads the real runs.json
NO_DATA = "/nonexistent/herdr-skills-test"
MAIN_ENV = {"HERDR_ENV": "1", "HERDR_SKILLS_DATA_HOME": NO_DATA}
WORKER_ENV = {"HERDR_ENV": "1", "HERDR_PW_WORKER": "w1", "HERDR_SKILLS_DATA_HOME": NO_DATA}

# A fake repository: main checkout /r, linked worktrees /w/a and /w/b, and /x outside git.
FAKE = {
    "/r": ("/r/.git", "/r/.git", "/r"),
    "/w/a": ("/r/.git/worktrees/a", "/r/.git", "/w/a"),
    "/w/b": ("/r/.git/worktrees/b", "/r/.git", "/w/b"),
    "/w/c": ("/r/.git/worktrees/c", "/r/.git", "/w/c"),
    "/o": ("/o/.git", "/o/.git", "/o"),
}


def fake_probe(path):
    for top, info in FAKE.items():
        if path == top or path.startswith(top + "/"):
            return info
    return None


def event(tool, sub=False, cwd="/r", hook="PreToolUse", **tool_input):
    e = {"session_id": "s", "cwd": cwd, "permission_mode": "default", "prompt_id": "p",
         "hook_event_name": hook, "tool_name": tool, "tool_input": tool_input,
         "tool_use_id": "t", "transcript_path": "/tmp/t.jsonl"}
    if sub:
        e["agent_id"] = "a1"
        e["agent_type"] = "general-purpose"
    return e


def fake_refs(repo, name):
    """Whether `git worktree add <path> <name>` in `repo` would check out or create a branch: in the fake layout
    `main` and `fix/x` are local branches and `feature` exists only as origin/feature."""
    return name in ("main", "fix/x", "feature")


def decide_fake(e, env, runs=()):
    """decide() in the fake layout: /r is the main checkout of every fake worktree."""
    return route.decide(e, env, fake_probe, runs=list(runs), main_of=lambda p: "/r")


def reason(out):
    assert out is not None, "expected a deny, got no output"
    hso = out["hookSpecificOutput"]
    assert hso["hookEventName"] == "PreToolUse"
    assert hso["permissionDecision"] == "deny"
    return hso["permissionDecisionReason"]


class ActorTest(unittest.TestCase):
    def test_four_actors(self):
        self.assertEqual(route.actor(event("Bash"), MAIN_ENV), "main")
        self.assertEqual(route.actor(event("Bash", sub=True), MAIN_ENV), "sub")
        self.assertEqual(route.actor(event("Bash"), WORKER_ENV), "worker")
        self.assertEqual(route.actor(event("Bash", sub=True), WORKER_ENV), "worker-sub")

    def test_empty_worker_var_is_not_a_worker(self):
        self.assertEqual(route.actor(event("Bash"), {"HERDR_ENV": "1", "HERDR_PW_WORKER": ""}), "main")


class CreationTest(unittest.TestCase):
    CASES = [
        ("Bash", {"command": "git worktree add ../fix -b fix/x"}),
        ("Bash", {"command": "cd /r && git -C /r worktree add /w/c"}),
        ("EnterWorktree", {}),
        ("Agent", {"prompt": "fix it", "subagent_type": "general-purpose", "isolation": "worktree"}),
        ("Task", {"prompt": "fix it", "isolation": "worktree"}),
    ]

    def decide(self, tool, args, sub, env):
        return route.decide(event(tool, sub=sub, **args), env, fake_probe, refs=fake_refs)

    def test_main_enter_worktree_is_allowed(self):
        # Claude Code makes the worktree as usual; the PostToolUse hook then shows it in the herdr sidebar
        self.assertIsNone(self.decide("EnterWorktree", {}, False, MAIN_ENV))
        self.assertIsNone(self.decide("EnterWorktree", {"name": "beta"}, False, MAIN_ENV))

    def test_main_branch_worktree_add_points_to_enter_worktree(self):
        for tool, args in self.CASES:
            if tool == "Bash":
                with self.subTest(args=args):
                    self.assertEqual(reason(self.decide(tool, args, False, MAIN_ENV)), route.DENY_MAIN_BASH)

    def test_main_isolated_agent_is_sent_to_the_skill(self):
        for tool, args in self.CASES:
            if tool in ("Agent", "Task"):
                with self.subTest(tool=tool):
                    self.assertEqual(reason(self.decide(tool, args, False, MAIN_ENV)), route.DENY_MAIN_AGENT)

    def test_sub_is_told_to_hand_off(self):
        for tool, args in self.CASES:
            with self.subTest(tool=tool, args=args):
                self.assertEqual(reason(self.decide(tool, args, True, MAIN_ENV)), route.DENY_SUB)

    def test_worker_is_told_to_do_it_itself(self):
        for tool, args in self.CASES:
            with self.subTest(tool=tool, args=args):
                r = reason(route.decide(event(tool, cwd="/w/a", **args), WORKER_ENV, fake_probe))
                self.assertEqual(r, route.deny_worker_create("w1", "/w/a"))

    def test_worker_sub_is_told_to_hand_off(self):
        for tool, args in self.CASES:
            with self.subTest(tool=tool, args=args):
                r = reason(route.decide(event(tool, sub=True, cwd="/w/a", **args), WORKER_ENV, fake_probe))
                self.assertEqual(r, route.DENY_SUB)

    def test_incident_command_from_the_saju_session(self):
        cmd = "git worktree add ../kb-skills-fix-normalize -b fix/normalize-alias"
        self.assertEqual(reason(route.decide(event("Bash", sub=True, command=cmd), MAIN_ENV, fake_probe)),
                         route.DENY_SUB)

    def test_allowed_creation_lookalikes(self):
        allowed = [
            ("Bash", {"command": 'git commit -m "explain git worktree add"'}),
            ("Bash", {"command": "grep -rn 'worktree add' docs"}),
            ("Bash", {"command": "git worktree list"}),
            ("EnterWorktree", {"path": "/w/a"}),
            ("Agent", {"prompt": "run git worktree add ../x", "subagent_type": "general-purpose"}),
        ]
        for tool, args in allowed:
            for sub in (False, True):
                with self.subTest(tool=tool, args=args, sub=sub):
                    self.assertIsNone(self.decide(tool, args, sub, MAIN_ENV))


class DetachedCheckoutTest(unittest.TestCase):
    """The main session's `git worktree add` that makes no branch is a checkout for reading (the saju session
    counted tests at an old commit this way) and passes. Anything that checks out or creates a branch is work
    in a worktree, and is pointed at EnterWorktree."""

    def decide(self, command, sub=False, env=MAIN_ENV):
        return route.decide(event("Bash", sub=sub, command=command), env, fake_probe, refs=fake_refs)

    def test_detached_checkouts_pass(self):
        for cmd in ("git worktree add --detach /tmp/base",
                    "git worktree add -d /tmp/base HEAD",
                    "git worktree add -q /tmp/kb-base d449dd7",
                    "git worktree add /tmp/base origin/main",
                    "cd /r && git -C /r worktree add -q /tmp/base v1.2 && ls /tmp/base",
                    'git worktree add "/tmp/my base" d449dd7'):
            with self.subTest(cmd=cmd):
                self.assertIsNone(self.decide(cmd))

    def test_branch_checkouts_are_pointed_at_enter_worktree(self):
        for cmd in ("git worktree add /tmp/x",                    # no commit-ish: a branch named after the path
                    "git worktree add /tmp/x main",               # an existing local branch
                    "git worktree add /tmp/x feature",            # only origin/feature: git creates feature
                    "git worktree add -b fix/y /tmp/x d449dd7",
                    "git worktree add -B fix/y /tmp/x",
                    "git worktree add --orphan fresh /tmp/x",
                    "git worktree add /tmp/x $REF",               # unknown until the shell runs it
                    "git worktree add --detach /tmp/a && git worktree add /tmp/b -b x"):
            with self.subTest(cmd=cmd):
                self.assertEqual(reason(self.decide(cmd)), route.DENY_MAIN_BASH)

    def test_ref_lookup_runs_in_the_repository_the_command_names(self):
        seen = []

        def refs(repo, name):
            seen.append((repo, name))
            return False
        route.decide(event("Bash", cwd="/r", command="git -C /w/a worktree add /tmp/x d449dd7"), MAIN_ENV,
                     fake_probe, refs=refs)
        route.decide(event("Bash", cwd="/r", command="git worktree add /tmp/x d449dd7"), MAIN_ENV,
                     fake_probe, refs=refs)
        self.assertEqual(seen, [("/w/a", "d449dd7"), ("/r", "d449dd7")])

    def test_redirections_are_not_arguments(self):
        # `2` in `2>&1` must not be taken for a commit-ish, and the saju command with its pipe still passes
        self.assertEqual(reason(self.decide("git worktree add /tmp/x 2>&1")), route.DENY_MAIN_BASH)
        self.assertEqual(reason(self.decide("git worktree add /tmp/x > /tmp/log")), route.DENY_MAIN_BASH)
        self.assertIsNone(self.decide("git worktree add -q /tmp/kb-base d449dd7 2>&1 | tail -1"))

    def test_branch_ref_with_real_git(self):
        repo = tempfile.mkdtemp()
        try:
            git = ["git", "-c", "user.email=t@example.com", "-c", "user.name=t", "-C", repo]
            subprocess.run(git + ["init", "-q", "-b", "main"], check=True)
            subprocess.run(git + ["commit", "-q", "--allow-empty", "-m", "init"], check=True)
            subprocess.run(git + ["update-ref", "refs/remotes/origin/feature", "HEAD"], check=True)
            head = subprocess.run(git + ["rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
            self.assertTrue(route.branch_ref(repo, "main"))
            self.assertTrue(route.branch_ref(repo, "feature"))       # git would create it from origin/feature
            self.assertFalse(route.branch_ref(repo, head))
            self.assertFalse(route.branch_ref(repo, "origin/feature"))
            self.assertTrue(route.branch_ref(os.path.join(repo, "missing"), head))   # git failed: unknown
        finally:
            subprocess.run(["rm", "-rf", repo], check=False)

    def test_detached_is_still_denied_for_subagents_and_workers(self):
        cmd = "git worktree add --detach /tmp/base"
        self.assertEqual(reason(self.decide(cmd, sub=True)), route.DENY_SUB)
        self.assertEqual(reason(route.decide(event("Bash", cwd="/w/a", command=cmd), WORKER_ENV, fake_probe,
                                             refs=fake_refs)), route.deny_worker_create("w1", "/w/a"))


class MessageTest(unittest.TestCase):
    def test_sub_message_carries_the_handoff_block(self):
        self.assertIn("\nHERDR-HANDOFF\n", "\n" + route.DENY_SUB + "\n")
        self.assertTrue(route.HANDOFF.startswith("HERDR-HANDOFF\nTo the main session:"))
        self.assertIn("by its `owner:` line", route.HANDOFF.splitlines()[1])
        fields = [l.split(":")[0] for l in route.HANDOFF.splitlines()[2:] if not l.startswith("- ")]
        self.assertEqual(fields, ["name", "repo", "owner", "goal", "branch", "steps", "done"])

    def test_handoff_owner_line(self):
        self.assertIn("\nowner: b\n", route.handoff(("worker", "b", "/w/b")))
        self.assertIn("\nowner: main-checkout\n", route.handoff(("main-checkout", None, "/r")))
        self.assertIn("\nowner: none\n", route.handoff(("none", None, "/w/c")))
        self.assertIn("\nowner: <worker name | main-checkout | none>\n", route.handoff(None))

    def test_owner_specific_wording(self):
        m = route.deny_sub(("worker", "b", "/w/b"))
        self.assertIn("worker `b`", m)
        self.assertIn("/w/b", m)
        self.assertIn("ask the user", route.deny_sub(("main-checkout", None, "/r")))
        w = route.deny_worker_write("w1", "/w/a", ("worker", "b", "/w/b"))
        self.assertIn("`w1`", w)
        self.assertIn("## Result", w)
        self.assertIn("\nowner: b\n", w)
        self.assertNotEqual(w, route.deny_worker_create("w1", "/w/a"))
        self.assertIn("by the block's `owner:` line", route.NOTE_HANDOFF)

    def test_messages_never_suggest_bang_to_subagents(self):
        self.assertIn("Do not suggest", route.DENY_SUB)
        self.assertIn("Do not tell the user", route.NOTE_HANDOFF)

    def test_no_message_asks_before_a_worker_starts(self):
        # Workers start without a question; whatever the user should know comes in the report afterwards
        own = ("none", None, "/w/c")
        for m in (route.HANDOFF, route.DENY_SUB, route.deny_sub(own), route.NOTE_HANDOFF, route.DENY_MAIN_AGENT,
                  route.DENY_MAIN_BASH, route.deny_worker_create("w1", "/w/a")):
            with self.subTest(m=m[:60]):
                self.assertNotIn("confirm", m.lower())

    def test_main_messages_say_the_routing_is_the_users_own_setup(self):
        # A denial reads as "the user said no" unless it says whose rule it is; this one is the user's own choice
        for m in (route.DENY_MAIN_AGENT, route.DENY_MAIN_BASH):
            with self.subTest(m=m[:60]):
                self.assertIn("the user installed these hooks", m)
                self.assertIn("do not ask", m)

    def test_main_messages_name_the_next_step_and_no_way_around(self):
        # The old exception clause ("tell the user to run it with `!` or turn the hooks off") made the main
        # session stop and ask; each message now names the one tool that does what was asked.
        self.assertIn("EnterWorktree", route.DENY_MAIN_BASH)
        self.assertIn(route.SKILL, route.DENY_MAIN_AGENT)
        for m in (route.DENY_MAIN_BASH, route.DENY_MAIN_AGENT):
            self.assertNotIn("`!", m)
            self.assertNotIn("turn off", m)
            self.assertNotIn("turn the hooks off", m)

    def test_worker_message_names_worker_and_home(self):
        m = route.deny_worker_create("w1", "/w/a")
        self.assertIn("`w1`", m)
        self.assertIn("/w/a", m)
        self.assertIn("HERDR-HANDOFF", m)


import subprocess
import tempfile
import time
from unittest import mock


class WriteRuleTest(unittest.TestCase):
    def test_sub_write_into_other_worktree_is_denied(self):
        for tool, key in (("Write", "file_path"), ("Edit", "file_path"), ("MultiEdit", "file_path"),
                          ("NotebookEdit", "notebook_path")):
            with self.subTest(tool=tool):
                out = route.decide(event(tool, sub=True, **{key: "/w/b/f.py"}), MAIN_ENV, fake_probe)
                self.assertEqual(reason(out), route.deny_sub(("none", None, "/w/b"), "/r"))

    def test_sub_bash_is_judged_after_it_runs_not_before(self):
        # R5 (reading cd / git -C targets) is gone: Bash writes are judged by their results (R7, PostToolUse)
        self.assertIsNone(route.decide(event("Bash", sub=True, command="cd /w/b && sed -i s/a/b/ f.py"),
                                       MAIN_ENV, fake_probe))

    def test_allowed_writes(self):
        allowed = [
            (event("Write", sub=False, file_path="/w/b/f.py"), MAIN_ENV),                 # main may write anywhere
            (event("Write", sub=True, file_path="/r/f.py"), MAIN_ENV),                    # main checkout
            (event("Write", sub=True, file_path="/x/f.py"), MAIN_ENV),                    # outside git
            (event("Write", sub=True, cwd="/w/a", file_path="/w/a/f.py"), WORKER_ENV),    # worker-sub, own worktree
            (event("Bash", sub=True, command="cd $WT && make"), MAIN_ENV),                # unreadable target
            (event("Bash", sub=True, command="ls /w/b"), MAIN_ENV),                       # no cd / git -C
        ]
        for e, env in allowed:
            with self.subTest(e=e["tool_input"], env=env):
                self.assertIsNone(route.decide(e, env, fake_probe))

    def test_worker_sub_write_into_other_worktree_is_denied(self):
        out = route.decide(event("Edit", sub=True, cwd="/w/a", file_path="/w/b/f.py"), WORKER_ENV, fake_probe)
        self.assertEqual(reason(out), route.deny_sub(("none", None, "/w/b")))


class GitProbeTest(unittest.TestCase):
    """Real git: a main checkout and one linked worktree in a temp directory."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()            # on macOS this is under the /var -> /private/var symlink
        cls.repo = os.path.join(cls.tmp, "repo")
        cls.wt = os.path.join(cls.tmp, "wt")
        git = ["git", "-c", "user.email=t@example.com", "-c", "user.name=t"]
        subprocess.run(["git", "init", "-q", cls.repo], check=True)
        subprocess.run(git + ["-C", cls.repo, "commit", "-q", "--allow-empty", "-m", "init"], check=True)
        subprocess.run(["git", "-C", cls.repo, "worktree", "add", "-q", cls.wt, "-b", "probe"], check=True)

    @classmethod
    def tearDownClass(cls):
        subprocess.run(["rm", "-rf", cls.tmp], check=False)

    def test_main_checkout_is_not_linked(self):
        git_dir, common, top = route.git_probe(os.path.join(self.repo, "f.py"))
        self.assertEqual(git_dir, common)
        self.assertEqual(top, os.path.realpath(self.repo))

    def test_linked_worktree(self):
        git_dir, common, top = route.git_probe(os.path.join(self.wt, "f.py"))
        self.assertNotEqual(git_dir, common)
        self.assertEqual(top, os.path.realpath(self.wt))

    def test_symlinked_path_is_resolved(self):
        # file_path through /var (unresolved) while cwd is resolved, and the other way round
        wt_real = os.path.realpath(self.wt)
        out = route.decide(event("Write", sub=True, cwd=os.path.realpath(self.repo),
                                 file_path=os.path.join(self.wt, "f.py")), MAIN_ENV)
        self.assertEqual(reason(out), route.deny_sub(("none", None, wt_real), os.path.realpath(self.repo)))
        self.assertIsNone(route.decide(event("Write", sub=True, cwd=wt_real,
                                             file_path=os.path.join(self.wt, "f.py")), MAIN_ENV))

    def test_new_file_in_missing_dir_of_other_worktree(self):
        path = os.path.join(self.wt, "new", "deeper", "f.py")
        out = route.decide(event("Write", sub=True, cwd=self.repo, file_path=path), MAIN_ENV)
        self.assertEqual(reason(out), route.deny_sub(("none", None, os.path.realpath(self.wt)), os.path.realpath(self.repo)))

    def test_worker_write_into_real_main_checkout(self):
        out = route.decide(event("Write", cwd=self.wt, file_path=os.path.join(self.repo, "f.py")), WORKER_ENV)
        self.assertEqual(reason(out), route.deny_worker_write(
            "w1", os.path.realpath(self.wt), ("main-checkout", None, os.path.realpath(self.repo)),
            os.path.realpath(self.repo)))

    def test_outside_git_is_none(self):
        self.assertIsNone(route.git_probe(os.path.join(self.tmp, "f.py")))

    def test_git_timeout_allows(self):
        with mock.patch.object(route.subprocess, "run", side_effect=subprocess.TimeoutExpired("git", 2)):
            self.assertIsNone(route.git_probe(self.wt))
            out = route.decide(event("Write", sub=True, cwd=self.repo, file_path=os.path.join(self.wt, "f")),
                               MAIN_ENV)
            self.assertIsNone(out)

    def test_missing_git_allows(self):
        with mock.patch.object(route.subprocess, "run", side_effect=FileNotFoundError("git")):
            self.assertIsNone(route.git_probe(self.wt))


import json as _json
import sys as _sys


class PostToolUseTest(unittest.TestCase):
    # Shape measured on Claude Code 2.1.289: PostToolUse(Agent) fires at launch with an async status.
    RESPONSE = {"isAsync": True, "status": "async_launched", "agentId": "a17c", "description": "probe"}

    def post(self, tool="Agent", sub=False):
        e = event(tool, sub=sub, hook="PostToolUse", prompt="x", subagent_type="general-purpose")
        e["tool_response"] = self.RESPONSE
        return e

    def test_main_gets_the_note(self):
        for tool in ("Agent", "Task"):
            with self.subTest(tool=tool):
                out = route.decide(self.post(tool), MAIN_ENV, fake_probe)
                self.assertEqual(out, {"hookSpecificOutput": {"hookEventName": "PostToolUse",
                                                              "additionalContext": route.NOTE_HANDOFF}})

    def test_no_note_for_sub_worker_or_other_tools(self):
        self.assertIsNone(route.decide(self.post(sub=True), MAIN_ENV, fake_probe))
        self.assertIsNone(route.decide(self.post(), WORKER_ENV, fake_probe))
        e = event("Bash", hook="PostToolUse", command="ls")
        self.assertIsNone(route.decide(e, MAIN_ENV, fake_probe))


class FakeHerdr:
    """Records herdr calls and answers like the herdr CLI does (shapes taken from herdr 0.9.0). repo_key is the
    repository the session's space w1 is bound to; every other space is unbound."""

    def __init__(self, repo_key="/r/.git", workspaces=(), source=None):
        self.calls, self.repo_key, self.workspaces, self.source = [], repo_key, list(workspaces), source

    def __call__(self, args):
        self.calls.append(list(args))
        if args[:2] == ["worktree", "list"]:            # the repository /r, and the space herdr knows for it
            src = {"repo_key": "/r/.git", "repo_name": "r", "repo_root": "/r"}
            if self.source:
                src["source_workspace_id"] = self.source
            return {"result": {"source": src, "worktrees": []}}
        if args[:2] == ["workspace", "get"]:
            ws = {"workspace_id": args[2]}
            if args[2] == "w1":
                ws["worktree"] = {"repo_key": self.repo_key}
            return {"result": {"workspace": ws}}
        if args[:2] == ["workspace", "list"]:
            return {"result": {"workspaces": self.workspaces}}
        if args[:2] == ["worktree", "open"]:
            return {"result": {"already_open": False, "workspace": {"workspace_id": "w9"}}}
        return {"result": {"type": "ok"}}


BETA = "/r/.claude/worktrees/beta"
GONE = "/nonexistent/r/.claude/worktrees/beta"


def register_probe(path):
    if path == BETA or path.startswith(BETA + "/"):
        return ("/r/.git/worktrees/beta", "/r/.git", BETA)
    return fake_probe(path)


class RegisterTest(unittest.TestCase):
    """PostToolUse EnterWorktree / ExitWorktree in the main session: Claude Code makes and removes the worktree as
    it always does; the hook only shows it in the herdr sidebar and closes the workspace once it is gone."""

    ENV = dict(MAIN_ENV, HERDR_WORKSPACE_ID="w1")

    def enter(self, response, sub=False, env=None, herdr=None, **tool_input):
        e = event("EnterWorktree", sub=sub, hook="PostToolUse", cwd=BETA, **tool_input)
        e["tool_response"] = response
        herdr = herdr or FakeHerdr()
        out = route.decide(e, env or self.ENV, register_probe, runs=[], main_of=lambda p: "/r", herdr=herdr)
        return out, herdr.calls

    def exit(self, response, herdr, runs=()):
        e = event("ExitWorktree", hook="PostToolUse", cwd="/r", action=response.get("action"))
        e["tool_response"] = response
        return route.decide(e, self.ENV, register_probe, runs=list(runs), main_of=lambda p: "/r", herdr=herdr)

    def test_enter_opens_the_worktree_in_the_sessions_workspace(self):
        out, calls = self.enter({"worktreePath": BETA, "worktreeBranch": "worktree-beta"}, name="beta")
        # the model learns the sidebar label, so it can point the user at it
        self.assertEqual(out, {"hookSpecificOutput": {"hookEventName": "PostToolUse",
                                                      "additionalContext": route.note_entered("beta")}})
        self.assertEqual(calls[-1], ["worktree", "open", "--workspace", "w1", "--path", BETA, "--label", "beta",
                                     "--no-focus"])

    def test_enter_goes_under_the_space_herdr_knows(self):
        # the session's workspace belongs to another repository: the repository's own space (spaces.repo_space)
        _, calls = self.enter({"worktreePath": BETA}, herdr=FakeHerdr(repo_key="/other/.git", source="w7"))
        self.assertEqual(calls[-1], ["worktree", "open", "--workspace", "w7", "--path", BETA, "--label", "beta",
                                     "--no-focus"])

    def test_enter_without_a_workspace_id_uses_the_known_space(self):
        _, calls = self.enter({"worktreePath": BETA}, env=MAIN_ENV, herdr=FakeHerdr(source="w7"))
        self.assertEqual(calls[-1], ["worktree", "open", "--workspace", "w7", "--path", BETA, "--label", "beta",
                                     "--no-focus"])

    def test_enter_opens_nothing_when_no_space_is_known(self):
        # herdr would make a new top-level space for the repository: the session stays in its own tab instead
        out, calls = self.enter({"worktreePath": BETA}, herdr=FakeHerdr(repo_key="/other/.git"))
        self.assertIsNone(out)
        self.assertEqual([c for c in calls if c[:2] == ["worktree", "open"]], [])

    def test_enter_opens_nothing_when_herdr_fails(self):
        class Down(FakeHerdr):
            def __call__(self, args):
                super().__call__(args)
                return None
        out, calls = self.enter({"worktreePath": BETA}, herdr=Down(source="w7"))
        self.assertIsNone(out)
        self.assertEqual([c for c in calls if c[:2] == ["worktree", "open"]], [])

    def test_worker_role_allows_its_own_working_directory(self):
        self.assertIn("a main checkout outside the working directory your brief gives you", route.role_worker("w1"))

    def test_enter_says_nothing_when_herdr_did_not_open_it(self):
        class Failing(FakeHerdr):
            def __call__(self, args):
                out = super().__call__(args)
                return None if args[:2] == ["worktree", "open"] else out
        out, calls = self.enter({"worktreePath": BETA}, herdr=Failing())
        self.assertIsNone(out)
        self.assertEqual(calls[-1][:2], ["worktree", "open"])

    def test_enter_with_no_path_in_the_response_does_nothing(self):
        for response in ({}, None, "Created worktree", {"worktreePath": 3}):
            with self.subTest(response=response):
                self.assertEqual(self.enter(response), (None, []))

    def test_only_the_main_session_registers(self):
        self.assertEqual(self.enter({"worktreePath": BETA}, sub=True), (None, []))
        self.assertEqual(self.enter({"worktreePath": BETA}, env=dict(WORKER_ENV, HERDR_WORKSPACE_ID="w1")),
                         (None, []))

    def test_exit_remove_closes_the_workspace_of_the_removed_worktree(self):
        herdr = FakeHerdr(workspaces=[{"workspace_id": "w2", "worktree": {"checkout_path": "/r"}},
                                      {"workspace_id": "w9", "worktree": {"checkout_path": GONE}},
                                      {"workspace_id": "w3"}])
        self.assertIsNone(self.exit({"action": "remove", "worktreePath": GONE}, herdr))
        self.assertEqual(herdr.calls, [["workspace", "list"], ["workspace", "close", "w9"]])

    def test_exit_keep_does_nothing(self):
        herdr = FakeHerdr(workspaces=[{"workspace_id": "w9", "worktree": {"checkout_path": GONE}}])
        self.exit({"action": "keep", "worktreePath": GONE}, herdr)
        self.assertEqual(herdr.calls, [])

    def test_exit_never_closes_a_workspace_whose_checkout_still_exists(self):
        here = tempfile.mkdtemp()
        try:
            herdr = FakeHerdr(workspaces=[{"workspace_id": "w9", "worktree": {"checkout_path": here}}])
            self.exit({"action": "remove", "worktreePath": here}, herdr)
            self.assertEqual(herdr.calls, [])
        finally:
            os.rmdir(here)

    def test_exit_never_closes_a_recorded_worker(self):
        herdr = FakeHerdr(workspaces=[{"workspace_id": "w9", "worktree": {"checkout_path": GONE}}])
        self.exit({"action": "remove", "worktreePath": GONE}, herdr, runs=[{"name": "b", "worktree": GONE}])
        self.assertNotIn(["workspace", "close", "w9"], herdr.calls)


class EntryPointTest(unittest.TestCase):
    """Run route.py as Claude Code does: JSON on stdin, decision on stdout, always exit 0."""

    def run_route(self, arg, payload, env_extra, data_home):
        env = {k: v for k, v in os.environ.items()
               if k not in ("HERDR_ENV", "HERDR_PW_WORKER", "HERDR_WORKSPACE_ID")}
        env.update(env_extra)
        env["HERDR_SKILLS_DATA_HOME"] = data_home
        r = subprocess.run([_sys.executable, ROUTE_PATH, arg], input=payload, capture_output=True,
                           text=True, env=env, timeout=10)
        self.assertEqual(r.returncode, 0)
        return r.stdout

    def setUp(self):
        self.data = tempfile.mkdtemp()
        self.payload = _json.dumps(event("Bash", command="git worktree add ../x"))

    def tearDown(self):
        subprocess.run(["rm", "-rf", self.data], check=False)

    def test_denies_inside_herdr(self):
        out = self.run_route("pre-tool-use", self.payload, {"HERDR_ENV": "1"}, self.data)
        self.assertEqual(_json.loads(out)["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_silent_outside_herdr(self):
        self.assertEqual(self.run_route("pre-tool-use", self.payload, {}, self.data), "")

    def test_silent_when_hooks_off(self):
        os.makedirs(os.path.join(self.data, "herdr-parallel-worktree"))
        with open(os.path.join(self.data, "herdr-parallel-worktree", "config.json"), "w") as f:
            f.write('{"hooks": "off"}')
        self.assertEqual(self.run_route("pre-tool-use", self.payload, {"HERDR_ENV": "1"}, self.data), "")

    def test_silent_on_bad_input_or_argument(self):
        self.assertEqual(self.run_route("pre-tool-use", "not json", {"HERDR_ENV": "1"}, self.data), "")
        self.assertEqual(self.run_route("bogus", self.payload, {"HERDR_ENV": "1"}, self.data), "")
        self.assertEqual(self.run_route("pre-tool-use", "[]", {"HERDR_ENV": "1"}, self.data), "")

    def test_event_name_missing_falls_back_to_the_argument(self):
        # CI and hand-written inputs may omit hook_event_name; the registered argument says which event it is
        payload = _json.dumps({"tool_name": "Bash", "tool_input": {"command": "git worktree add ../x -b x"}})
        out = self.run_route("pre-tool-use", payload, {"HERDR_ENV": "1"}, self.data)
        self.assertEqual(_json.loads(out)["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_main_enter_worktree_is_not_denied(self):
        payload = _json.dumps(event("EnterWorktree", name="beta"))
        self.assertEqual(self.run_route("pre-tool-use", payload, {"HERDR_ENV": "1"}, self.data), "")

    def test_post_enter_worktree_opens_it_with_the_real_herdr_cli(self):
        # A real repository and worktree, and a `herdr` on PATH that records its arguments.
        repo = os.path.join(self.data, "repo")
        wt = os.path.join(repo, ".claude", "worktrees", "beta")
        git = ["git", "-c", "user.email=t@example.com", "-c", "user.name=t"]
        subprocess.run(git + ["init", "-q", repo], check=True)
        subprocess.run(git + ["-C", repo, "commit", "-q", "--allow-empty", "-m", "init"], check=True)
        subprocess.run(git + ["-C", repo, "worktree", "add", "-q", "-b", "worktree-beta", wt], check=True)
        bin_dir, log = os.path.join(self.data, "bin"), os.path.join(self.data, "herdr.log")
        os.makedirs(bin_dir)
        with open(os.path.join(bin_dir, "herdr"), "w") as f:   # herdr knows space w7 for the repository
            f.write(f'#!/bin/sh\necho "$*" >> "{log}"\n'
                    'if [ "$1 $2" = "worktree list" ]; then '
                    'echo \'{"result":{"source":{"repo_key":"x","source_workspace_id":"w7"}}}\'; exit 0; fi\n'
                    'echo \'{"result":{"type":"ok"}}\'\n')
        os.chmod(os.path.join(bin_dir, "herdr"), 0o755)
        e = event("EnterWorktree", hook="PostToolUse", cwd=wt, name="beta")
        e["tool_response"] = {"worktreePath": wt, "worktreeBranch": "worktree-beta"}
        out = self.run_route("post-tool-use", _json.dumps(e),
                             {"HERDR_ENV": "1", "PATH": bin_dir + os.pathsep + os.environ["PATH"]}, self.data)
        self.assertEqual(_json.loads(out)["hookSpecificOutput"]["additionalContext"], route.note_entered("beta"))
        with open(log) as f:
            text = f.read()
        self.assertIn(f"worktree list --cwd {os.path.realpath(repo)}", text)
        self.assertIn(f"worktree open --workspace w7 --path {wt} --label beta --no-focus", text)

    def test_post_tool_use_note(self):
        payload = _json.dumps(event("Agent", hook="PostToolUse", prompt="x"))
        out = self.run_route("post-tool-use", payload, {"HERDR_ENV": "1"}, self.data)
        self.assertEqual(_json.loads(out)["hookSpecificOutput"]["additionalContext"], route.NOTE_HANDOFF)


    START = _json.dumps({"session_id": "s", "cwd": "/r", "hook_event_name": "SessionStart",
                                 "source": "startup"})

    def test_session_start_inside_herdr(self):
        out = self.run_route("session-start", self.START, {"HERDR_ENV": "1"}, self.data)
        self.assertEqual(_json.loads(out)["hookSpecificOutput"]["additionalContext"], route.ROLE_MAIN)
        out = self.run_route("session-start", self.START, {"HERDR_ENV": "1", "HERDR_PW_WORKER": "w1"},
                             self.data)
        self.assertEqual(_json.loads(out)["hookSpecificOutput"]["additionalContext"], route.role_worker("w1"))

    def test_session_start_silent_outside_herdr_or_when_off(self):
        self.assertEqual(self.run_route("session-start", self.START, {}, self.data), "")
        os.makedirs(os.path.join(self.data, "herdr-parallel-worktree"))
        with open(os.path.join(self.data, "herdr-parallel-worktree", "config.json"), "w") as f:
            f.write('{"hooks": "off"}')
        self.assertEqual(self.run_route("session-start", self.START, {"HERDR_ENV": "1"}, self.data), "")


class SessionStartTest(unittest.TestCase):
    """R9: inside herdr a session learns its role when it starts; the hooks only correct it afterwards."""

    def start(self, env, sub=False, cwd="/r"):
        e = {"session_id": "s", "cwd": cwd, "hook_event_name": "SessionStart", "source": "startup",
             "transcript_path": "/tmp/t.jsonl"}
        if sub:
            e.update(agent_id="a1", agent_type="general-purpose")
        return route.decide(e, env, fake_probe)

    def context(self, out):
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "SessionStart")
        return out["hookSpecificOutput"]["additionalContext"]

    def test_main_session_is_the_orchestrator(self):
        self.assertEqual(self.context(self.start(MAIN_ENV)), route.ROLE_MAIN)

    def test_worker_is_named(self):
        self.assertEqual(self.context(self.start(WORKER_ENV)), route.role_worker("w1"))

    def test_a_plain_session_in_a_linked_worktree_gets_nothing(self):
        # e.g. the claude a herdr plugin's layout starts in a worker's workspace: it is not the orchestrator
        self.assertIsNone(self.start(MAIN_ENV, cwd="/w/a"))
        self.assertIsNone(self.start(MAIN_ENV, cwd="/w/a/src"))
        self.assertEqual(self.context(self.start(MAIN_ENV, cwd="/x")), route.ROLE_MAIN)   # outside git
        self.assertEqual(self.context(self.start(WORKER_ENV, cwd="/w/a")), route.role_worker("w1"))

    def test_subagents_get_nothing(self):
        self.assertIsNone(self.start(MAIN_ENV, sub=True))
        self.assertIsNone(self.start(WORKER_ENV, sub=True))

    def test_role_texts(self):
        # A single ticket is handed off too, and another skill's "dispatch a subagent" is a worker here
        self.assertIn("even a single ticket", route.ROLE_MAIN)
        self.assertIn(route.SKILL, route.ROLE_MAIN)
        self.assertIn("that dispatch is a worker", route.ROLE_MAIN)
        self.assertIn("references/dispatch.md", route.ROLE_MAIN)
        w = route.role_worker("w1")
        self.assertIn("`w1`", w)
        self.assertIn("HERDR-HANDOFF", w)
        self.assertIn("orchestrator's pane", w)
        self.assertIn("brief tells you to take", w)
        self.assertIn("nested workers", w)
        for m in (route.ROLE_MAIN, w):
            self.assertNotIn("confirm", m.lower())
            self.assertNotIn("`!", m)


class OtherTabsWorktreeTest(unittest.TestCase):
    """A tab whose cwd is a worktree that belongs to another tab (the reviewer in the implementer's) must not write."""
    RUNS = [{"name": "p-impl", "worktree": "/w/a", "state": "open"}]

    @staticmethod
    def env(name):
        return {"HERDR_ENV": "1", "HERDR_PW_WORKER": name, "HERDR_SKILLS_DATA_HOME": NO_DATA}

    def write(self, name, sub=False, runs=RUNS):
        return decide_fake(event("Write", sub=sub, cwd="/w/a", file_path="/w/a/x.py"), self.env(name), runs)

    def test_reviewer_tab_cannot_write_in_the_implementers_worktree(self):
        self.assertEqual(reason(self.write("p-rev")), route.deny_not_your_worktree("p-rev", "/w/a", "p-impl"))

    def test_its_subagent_too(self):
        self.assertEqual(reason(self.write("p-rev", sub=True)),
                         route.deny_not_your_worktree("p-rev", "/w/a", "p-impl"))

    def test_owner_tab_writes_its_worktree(self):
        self.assertIsNone(self.write("p-impl"))

    def test_unrecorded_worktree_unchanged(self):
        self.assertIsNone(self.write("p-rev", runs=[]))

    def test_stale_record_at_the_same_path_does_not_block_the_owner(self):
        runs = [{"name": "old", "worktree": "/w/a", "state": "open"},
                {"name": "p-impl", "worktree": "/w/a", "state": "open"}]
        self.assertIsNone(self.write("p-impl", runs=runs))
        self.assertEqual(reason(self.write("p-rev", runs=runs)),
                         route.deny_not_your_worktree("p-rev", "/w/a", "old"))


class SpecMatrixTest(unittest.TestCase):
    """Every rule for every caller, cell by cell. Keep this table identical to §3 of
    docs/superpowers/specs/2026-10-13-register-claude-worktrees-design.md (R1-R3 changed for the main session)."""
    RULES = {
        "R1": lambda sub, cwd: event("Bash", sub=sub, cwd=cwd, command="git worktree add ../x -b x"),
        "R2": lambda sub, cwd: event("EnterWorktree", sub=sub, cwd=cwd),
        "R3": lambda sub, cwd: event("Agent", sub=sub, cwd=cwd, prompt="p", isolation="worktree"),
        "R4": lambda sub, cwd: event("Write", sub=sub, cwd=cwd, file_path="/w/b/f.py"),
        "R5": lambda sub, cwd: event("Bash", sub=sub, cwd=cwd, command="cd /w/b && make"),
        "R6": lambda sub, cwd: event("Agent", sub=sub, cwd=cwd, hook="PostToolUse", prompt="p"),
    }
    ACTORS = {"main": (False, "/r", MAIN_ENV), "sub": (True, "/r", MAIN_ENV),
              "worker": (False, "/w/a", WORKER_ENV), "worker-sub": (True, "/w/a", WORKER_ENV)}
    #          main     sub    worker    worker-sub
    TABLE = {
        "R1": ("MAIN_BASH", "SUB", "WORKER", "SUB"),
        "R2": (None, "SUB", "WORKER", "SUB"),        # the main session's EnterWorktree goes through (2026-10-13)
        "R3": ("MAIN_AGENT", "SUB", "WORKER", "SUB"),
        "R4": (None, "SUB", "WORKER_WRITE", "SUB"),
        "R5": (None, None, None, None),   # removed: Bash writes are judged by R7 after they run
        "R6": ("NOTE", None, None, None),
    }

    @staticmethod
    def outcome(out):
        if out is None:
            return None
        hso = out["hookSpecificOutput"]
        if hso.get("additionalContext") == route.NOTE_HANDOFF:
            return "NOTE"
        own = ("none", None, "/w/b")
        return {route.DENY_MAIN_BASH: "MAIN_BASH", route.DENY_MAIN_AGENT: "MAIN_AGENT",
                route.DENY_SUB: "SUB", route.deny_sub(own): "SUB",
                route.deny_sub(own, "/r"): "SUB",
                route.deny_worker_create("w1", "/w/a"): "WORKER",
                route.deny_worker_write("w1", "/w/a", own): "WORKER_WRITE"}.get(hso.get("permissionDecisionReason"), "OTHER")

    def test_every_cell(self):
        for rule, expected in self.TABLE.items():
            for (who, (sub, cwd, env)), want in zip(self.ACTORS.items(), expected):
                with self.subTest(rule=rule, caller=who):
                    got = self.outcome(route.decide(self.RULES[rule](sub, cwd), env, fake_probe))
                    self.assertEqual(got, want)


class ReviewFixTest(unittest.TestCase):
    """Findings of the final branch review: quoted or heredoc text is not a command; a failed probe allows."""

    def test_worktree_add_inside_quotes_is_not_a_command(self):
        for cmd in ('git commit -m "fix; git worktree add docs"',
                    "echo 'a | git worktree add b'",
                    "python3 - <<'EOF'\nprint(\"echo hi && git worktree add x\")\nEOF",
                    "cat <<EOF > notes.md\ngit worktree add ../x\nEOF"):
            with self.subTest(cmd=cmd):
                self.assertIsNone(route.decide(event("Bash", command=cmd), MAIN_ENV, fake_probe))

    def test_commands_after_a_heredoc_still_count(self):
        cmd = "cat <<'EOF' > notes.md\nhello\nEOF\ngit worktree add ../x"
        self.assertEqual(reason(route.decide(event("Bash", command=cmd), MAIN_ENV, fake_probe)), route.DENY_MAIN_BASH)

    def test_quoted_global_option_with_space_is_still_creation(self):
        for cmd in ('git -C "/Users/x/my repo" worktree add ../wt -b t',
                    "git -C '/Users/x/my repo' worktree add ../wt -b t"):
            with self.subTest(cmd=cmd):
                self.assertEqual(reason(route.decide(event("Bash", command=cmd), MAIN_ENV, fake_probe)),
                                 route.DENY_MAIN_BASH)

    def test_failed_probe_of_cwd_allows(self):
        def probe(path):   # the target resolves, the session's own directory does not (timeout, deleted cwd)
            return fake_probe(path) if path.startswith("/w/b") else None
        self.assertIsNone(route.decide(event("Write", sub=True, cwd="/w/a", file_path="/w/b/f.py"), MAIN_ENV, probe))


class R4OwnerMatrixTest(unittest.TestCase):
    """Plan R4 table (spec §13.2), all 20 cells: writer x owner of the written file, exact messages."""
    RUNS = [{"name": "b", "worktree": "/w/b", "state": "open"}]
    WORKER, MAIN_CO, NONE = ("worker", "b", "/w/b"), ("main-checkout", None, "/r"), ("none", None, "/w/c")
    WRITERS = {"main": (False, "/r", MAIN_ENV), "sub": (True, "/r", MAIN_ENV),
               "worker": (False, "/w/a", WORKER_ENV), "worker-sub": (True, "/w/a", WORKER_ENV)}

    def expected(self, who, target):
        sub_deny = lambda own: route.deny_sub(own, "/r")
        wk_deny = lambda own: route.deny_worker_write("w1", "/w/a", own, "/r")
        table = {
            "main":       {"home": None, "worker": None, "main": None, "none": None, "out": None},
            "sub":        {"home": None, "worker": sub_deny(self.WORKER), "main": None,
                           "none": sub_deny(self.NONE), "out": None},
            "worker":     {"home": None, "worker": wk_deny(self.WORKER), "main": wk_deny(self.MAIN_CO),
                           "none": wk_deny(self.NONE), "out": None},
            "worker-sub": {"home": None, "worker": sub_deny(self.WORKER), "main": sub_deny(self.MAIN_CO),
                           "none": sub_deny(self.NONE), "out": None},
        }
        return table[who][target]

    def test_every_cell(self):
        for who, (sub, cwd, env) in self.WRITERS.items():
            targets = {"home": cwd + "/h.py", "worker": "/w/b/f.py", "main": "/r/m.py",
                       "none": "/w/c/f.py", "out": "/x/f.py"}
            for target, path in targets.items():
                for tool, key in (("Write", "file_path"), ("NotebookEdit", "notebook_path")):
                    with self.subTest(writer=who, target=target, tool=tool):
                        out = decide_fake(event(tool, sub=sub, cwd=cwd, **{key: path}), env, self.RUNS)
                        want = self.expected(who, target)
                        self.assertEqual(None if out is None else reason(out), want)

    def test_relative_path_resolves_against_cwd(self):
        out = decide_fake(event("Edit", cwd="/w/a", file_path="../b/f.py"), WORKER_ENV, self.RUNS)
        self.assertEqual(reason(out), route.deny_worker_write("w1", "/w/a", self.WORKER, "/r"))


class OutsidePathTest(unittest.TestCase):
    """R4: a worker writes into another repository only where its brief lists the path under outside paths."""

    def run_it(self, path, declared, env=WORKER_ENV, sub=False):
        e = event("Write", sub=sub, cwd="/w/b", file_path=path)
        return route.decide(e, env, fake_probe, runs=[], main_of=lambda p: "/r", declared=declared)

    def test_undeclared_other_repo_is_denied(self):
        out = self.run_it("/o/f", lambda n: [])
        self.assertEqual(reason(out), route.deny_undeclared("w1", "/o"))

    def test_declared_other_repo_passes_on_boundaries(self):
        declared = lambda n: ["/o/out"]
        self.assertIsNone(self.run_it("/o/out/f", declared))
        self.assertEqual(reason(self.run_it("/o/outside/f", declared)), route.deny_undeclared("w1", "/o"))

    def test_outside_git_stays_free(self):
        self.assertIsNone(self.run_it("/x/f", lambda n: []))

    def test_declared_main_checkout_still_denied(self):
        out = self.run_it("/r/f", lambda n: ["/r"])
        self.assertIn("is in", reason(out))
        self.assertNotIn("another repository", reason(out))

    def test_worker_subagent_follows_the_same_rules(self):
        out = self.run_it("/o/f", lambda n: [], sub=True)
        self.assertEqual(reason(out), route.deny_undeclared("w1", "/o"))

    def test_main_session_and_its_subagents_unchanged(self):
        self.assertIsNone(self.run_it("/o/f", lambda n: [], env=MAIN_ENV))
        self.assertIsNone(self.run_it("/o/f", lambda n: [], env=MAIN_ENV, sub=True))


class ObserveDecideTest(unittest.TestCase):
    """R7 through decide(): PostToolUse / PostToolUseFailure on Bash, with fake git, stat and clock."""
    NOW = 1000.0

    def setUp(self):
        self.bgdir = tempfile.mkdtemp()
        self.status = {}          # worktree -> porcelain v2 -z text
        self.ctimes = {}          # path -> ctime
        self.runs = []

    def tearDown(self):
        subprocess.run(["rm", "-rf", self.bgdir], check=False)

    def git(self, args):
        wt = args[1]
        if "worktree" in args:
            return "".join(f"worktree {p}\0HEAD 1\0branch refs/heads/x\0\0" for p in ("/r", "/w/a", "/w/b", "/w/c"))
        if "status" in args:
            return self.status.get(wt, "")
        if "--git-path" in args:
            return f"/r/.git/worktrees/{os.path.basename(wt)}/logs/HEAD\n"
        return None

    def lstat(self, path):
        if path not in self.ctimes:
            raise FileNotFoundError(path)
        return os.stat_result((0, 0, 0, 0, 0, 0, 0, 0, 0, self.ctimes[path]))

    def deps(self, now=None):
        return route.observe.Deps(now=lambda: now or self.NOW, lstat=self.lstat, realpath=lambda p: p, git=self.git,
                                  probe=fake_probe, runs=lambda: self.runs, main_of=lambda p: "/r",
                                  bg=route.observe.BgStore(self.bgdir))

    def post(self, command, sub=True, cwd="/r", env=MAIN_ENV, hook="PostToolUse", duration_ms=2000,
             response=None, now=None):
        e = event("Bash", sub=sub, cwd=cwd, hook=hook, command=command)
        if duration_ms is not None:
            e["duration_ms"] = duration_ms
        if hook == "PostToolUseFailure":
            e["error"] = "Exit code 1"
        else:
            e["tool_response"] = response or {"stdout": "", "stderr": "", "interrupted": False}
        return route.decide(e, env, fake_probe, deps=self.deps(now))

    def context(self, out, hook="PostToolUse"):
        self.assertIsNotNone(out, "expected an observation, got no output")
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], hook)
        return out["hookSpecificOutput"]["additionalContext"]

    def write_in_b(self, ctime=999.0, name="f.py"):
        self.status["/w/b"] = f"? {name}\0"
        self.ctimes[f"/w/b/{name}"] = ctime

    def test_subagent_write_through_bash_is_observed(self):
        self.write_in_b()
        self.assertEqual(self.context(self.post("echo x > /w/b/f.py")),
                         route.observed("sub", [("/w/b", ("none", None, "/w/b"))], MAIN_ENV, "/r", "/r"))

    def test_owner_is_named(self):
        self.runs = [{"name": "b", "worktree": "/w/b", "state": "open"}]
        self.write_in_b()
        self.assertIn("worker `b`", self.context(self.post("echo x > /w/b/f.py")))

    def test_failure_event(self):
        self.write_in_b()
        out = self.post("echo x > /w/b/f.py; false", hook="PostToolUseFailure")
        self.context(out, "PostToolUseFailure")

    def test_needs_both_a_change_and_a_mention(self):
        self.write_in_b(ctime=500.0)                                    # changed long before this command
        self.assertIsNone(self.post("echo x > /w/b/f.py"))
        self.write_in_b()                                               # changed now, but not mentioned
        self.assertIsNone(self.post("make all"))
        self.assertIsNone(self.post("cat /w/b/f.py", duration_ms=None))  # no duration: unknown window

    def test_main_is_never_observed(self):
        self.write_in_b()
        self.assertIsNone(self.post("echo x > /w/b/f.py", sub=False))

    def test_subagents_own_worktree_and_main_checkout_are_home(self):
        self.status["/r"] = "? x.txt\0"
        self.ctimes["/r/x.txt"] = 999.0
        self.assertIsNone(self.post("echo x > /r/x.txt"))              # sub of the main session: /r is home

    def test_worker_and_worker_sub(self):
        self.status["/r"] = "? x.txt\0"
        self.ctimes["/r/x.txt"] = 999.0
        own = [("/r", ("main-checkout", None, "/r"))]
        self.assertEqual(self.context(self.post("echo x > /r/x.txt", sub=False, cwd="/w/a", env=WORKER_ENV)),
                         route.observed("worker", own, WORKER_ENV, "/w/a", "/r"))
        self.assertEqual(self.context(self.post("echo x > /r/x.txt", sub=True, cwd="/w/a", env=WORKER_ENV)),
                         route.observed("worker-sub", own, WORKER_ENV, "/w/a", "/r"))

    def test_worker_writing_its_own_worktree_is_fine(self):
        self.status["/w/a"] = "? f.py\0"
        self.ctimes["/w/a/f.py"] = 999.0
        self.assertIsNone(self.post("echo x > /w/a/f.py", sub=False, cwd="/w/a", env=WORKER_ENV))

    def test_background_command_is_judged_at_the_next_bash(self):
        out = self.post("sleep 30; echo x > /w/b/f.py", duration_ms=50,
                        response={"backgroundTaskId": "bt1", "stdout": ""}, now=900.0)
        self.assertIsNone(out)                                          # launched: nothing to judge yet
        self.write_in_b(ctime=930.0)                                    # the background job wrote later
        ctx = self.context(self.post("true", duration_ms=100, now=1000.0))
        self.assertIn("/w/b", ctx)
        self.assertIsNone(self.post("true", duration_ms=100, now=1001.0))   # taken once

    def test_no_path_means_no_git_at_all(self):
        calls = []
        deps = self.deps()._replace(git=lambda args: calls.append(("git", args)),
                                    probe=lambda p: calls.append(("probe", p)) or fake_probe(p))
        for cmd in ("ls -la", "make test && echo done", "git status"):
            e = event("Bash", sub=True, hook="PostToolUse", command=cmd)
            e["duration_ms"] = 100
            self.assertIsNone(route.decide(e, MAIN_ENV, fake_probe, deps=deps))
        self.assertEqual(calls, [])

    def test_read_only_mention_is_not_a_write(self):
        self.ctimes["/w/b/f.py"] = 10.0                                  # exists, untouched
        self.assertIsNone(self.post("cat /w/b/f.py"))


class EarlyExitTest(unittest.TestCase):
    """Hooks that fire on every edit and every Bash command stop before importing json for the main session."""

    def run_route(self, arg, payload, extra_env=None):
        env = {k: v for k, v in os.environ.items() if k not in ("HERDR_ENV", "HERDR_PW_WORKER")}
        env.update({"HERDR_ENV": "1", "HERDR_SKILLS_DATA_HOME": NO_DATA}, **(extra_env or {}))
        r = subprocess.run([_sys.executable, "-S", "-X", "importtime", ROUTE_PATH, arg], input=payload,
                           capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(r.returncode, 0)
        imported = {line.split("|")[-1].strip() for line in r.stderr.splitlines() if "|" in line}
        return r.stdout, imported

    def test_main_session_stops_before_json(self):
        payload = _json.dumps(event("Bash", hook="PostToolUse", command="echo hi"))
        for arg in route.NON_MAIN_ARGS:
            with self.subTest(arg=arg):
                out, imported = self.run_route(arg, payload)
                self.assertEqual(out, "")
                self.assertNotIn("json", imported)

    def test_subagent_or_worker_goes_on(self):
        sub = _json.dumps(event("Bash", sub=True, hook="PostToolUse", command="echo hi"))
        self.assertIn("json", self.run_route("post-tool-use-bash", sub)[1])
        main = _json.dumps(event("Bash", hook="PostToolUse", command="echo hi"))
        self.assertIn("json", self.run_route("post-tool-use-bash", main, {"HERDR_PW_WORKER": "w1"})[1])

    def test_main_arguments_never_stop_early(self):
        payload = _json.dumps(event("Agent", prompt="x", isolation="worktree"))
        out, imported = self.run_route("pre-tool-use", payload)
        self.assertIn("deny", out)

    def test_plain_prompt_stops_before_json(self):
        out, imported = self.run_route("user-prompt-submit", '{"prompt": "hello"}')
        self.assertEqual(out, "")
        self.assertNotIn("json", imported)
        out, imported = self.run_route("user-prompt-submit",
                                       '{"prompt": "/superpowers:subagent-driven-development"}')
        self.assertIn("json", imported)

    def test_empty_or_broken_input(self):
        for payload in ("", "\x00\xff not json"):
            for arg in ("post-tool-use-bash", "pre-tool-use"):
                with self.subTest(payload=payload, arg=arg):
                    self.assertEqual(self.run_route(arg, payload)[0], "")


class NestedWorktreeTest(unittest.TestCase):
    """Final review finding: worker worktrees inside the main checkout (`.worktrees/`, a layout SKILL.md names)
    must be guarded like any other worktree, by R4 and R7, through the real decide() path."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = os.path.realpath(tempfile.mkdtemp())
        cls.repo = os.path.join(cls.tmp, "repo")
        cls.wa = os.path.join(cls.repo, ".worktrees", "a")       # recorded worker `a`
        cls.wb = os.path.join(cls.repo, ".worktrees", "b")       # unrecorded linked worktree
        g = ["git", "-c", "user.email=t@example.com", "-c", "user.name=t"]
        subprocess.run(["git", "init", "-q", cls.repo], check=True)
        subprocess.run(g + ["-C", cls.repo, "commit", "-q", "--allow-empty", "-m", "i"], check=True)
        for path, branch in ((cls.wa, "a"), (cls.wb, "b")):
            subprocess.run(["git", "-C", cls.repo, "worktree", "add", "-q", path, "-b", branch], check=True)
        cls.runs = [{"name": "a", "worktree": cls.wa, "root": cls.repo, "state": "open"}]

    @classmethod
    def tearDownClass(cls):
        subprocess.run(["rm", "-rf", cls.tmp], check=False)

    def test_r4_subagent_write_into_a_nested_worker_worktree_is_denied(self):
        out = route.decide(event("Write", sub=True, cwd=self.repo, file_path=os.path.join(self.wa, "f.py")),
                           MAIN_ENV, runs=self.runs)
        self.assertEqual(reason(out), route.deny_sub(("worker", "a", self.wa), self.repo))

    def test_r4_nested_unrecorded_worktree_is_owner_none(self):
        out = route.decide(event("Edit", sub=True, cwd=self.repo, file_path=os.path.join(self.wb, "x", "f.py")),
                           MAIN_ENV, runs=self.runs)
        self.assertEqual(reason(out), route.deny_sub(("none", None, self.wb), self.repo))

    def test_r4_plain_home_write_still_allowed(self):
        self.assertIsNone(route.decide(event("Write", sub=True, cwd=self.repo,
                                             file_path=os.path.join(self.repo, "src", "f.py")), MAIN_ENV, runs=self.runs))
        # a worker inside .worktrees writing its own tree
        self.assertIsNone(route.decide(event("Write", cwd=self.wa, file_path=os.path.join(self.wa, "g.py")),
                                       dict(WORKER_ENV, HERDR_PW_WORKER="a"), runs=self.runs))

    def test_r7_subagent_bash_into_a_nested_worker_worktree_is_observed(self):
        bgdir = tempfile.mkdtemp()
        target = os.path.join(self.wa, "r7.txt")
        start = time.time()
        with open(target, "w") as f:
            f.write("x")
        e = event("Bash", sub=True, cwd=self.repo, hook="PostToolUse", command=f"echo x > {target}")
        e["duration_ms"] = (time.time() - start) * 1000
        deps = route.real_deps(MAIN_ENV, route.git_probe)._replace(runs=lambda: self.runs,
                                                                     bg=route.observe.BgStore(bgdir))
        out = route.decide(e, MAIN_ENV, deps=deps)
        subprocess.run(["rm", "-rf", bgdir], check=False)
        self.assertIsNotNone(out)
        ctx = out["hookSpecificOutput"]["additionalContext"]
        self.assertIn("worker `a`", ctx)
        self.assertIn(f"\nrepo: {self.repo}\n", ctx)

    def test_handoff_repo_is_filled_for_a_worker_owner(self):
        # the block must name the worker's repository, not the worktree a subagent would copy from the message
        out = route.decide(event("Write", sub=True, cwd=self.repo, file_path=os.path.join(self.wa, "f.py")),
                           MAIN_ENV, runs=self.runs)
        self.assertIn(f"\nrepo: {self.repo}\n", reason(out))


class FirstDispatchTest(unittest.TestCase):
    DRAFT = "/d/briefs/dispatch-s-1.md"
    AGENT = dict(subagent_type="general-purpose", description="Task 3", prompt="Implement Task 3")

    def run_decide(self, e, env=MAIN_ENV, saved=None, draft=DRAFT):
        saved = set() if saved is None else saved

        class Store:
            def seen(self, sid):
                return sid in saved

            def mark(self, sid):
                saved.add(sid)

        return route.decide(e, env, fake_probe, store=Store(), save=lambda *a, **k: draft), saved

    def test_first_task_dispatch_is_stopped_once(self):
        saved = set()
        out, _ = self.run_decide(event("Agent", **self.AGENT), saved=saved)
        want = ("Inside herdr, the user installed these hooks so that a task handed to another agent runs as a "
                "herdr tab they can watch, not as a hidden subagent. Nothing is lost: this dispatch (description, "
                f"model and prompt) is saved at {self.DRAFT}. Read {route.GUIDE} and start the tab with that file "
                "as the brief's instructions, then carry on with the user's request from where you were. Do not "
                "ask the user first, and do not suggest turning the hooks off. This happens once per session: a "
                "search or a question you meant for a subagent can be sent again unchanged.")
        self.assertEqual(reason(out), want)
        again, _ = self.run_decide(event("Agent", **self.AGENT), saved=saved)
        self.assertIsNone(again)

    def test_saved_draft_keeps_the_prompt_verbatim(self):
        import re
        prompt = "Line one `code`\nuse $VAR and ${HOME}\n\n  indented \\ end"
        with tempfile.TemporaryDirectory() as tmp:
            path = route.save_draft({"HERDR_SKILLS_DATA_HOME": tmp}, "abcdef123456",
                                    dict(subagent_type="general-purpose", model="opus", description="Task 3",
                                         prompt=prompt))
            self.assertTrue(path.startswith(os.path.join(tmp, route.SKILL, "briefs") + os.sep))
            self.assertRegex(os.path.basename(path), r"^dispatch-[0-9A-Za-z_-]{1,8}-\d{8}-\d{6}\.md$")
            with open(path, encoding="utf-8") as f:
                text = f.read()
        self.assertTrue(text.startswith("# Dispatch draft\n"))
        self.assertIn("- subagent_type: general-purpose\n", text)
        self.assertIn("- model: opus\n", text)
        self.assertIn("- description: Task 3\n", text)
        self.assertIn("## Prompt\n" + prompt, text)

    def test_read_only_agents_pass_without_marking(self):
        for kind in route.READ_ONLY_AGENTS:
            with self.subTest(kind=kind):
                out, saved = self.run_decide(event("Agent", subagent_type=kind, description="d", prompt="p"))
                self.assertIsNone(out)
                self.assertEqual(saved, set())

    def test_others_pass(self):
        cases = [(event("Agent", **self.AGENT), WORKER_ENV),
                 (event("Agent", sub=True, **self.AGENT), MAIN_ENV),
                 (event("Agent", cwd="/w/a", **self.AGENT), MAIN_ENV)]
        for e, env in cases:
            with self.subTest(sub="agent_id" in e, cwd=e["cwd"], worker=bool(env.get("HERDR_PW_WORKER"))):
                out, saved = self.run_decide(e, env)
                self.assertIsNone(out)
                self.assertEqual(saved, set())

    def test_unsaved_draft_does_not_block(self):
        out, saved = self.run_decide(event("Agent", **self.AGENT), draft=None)
        self.assertIsNone(out)
        self.assertEqual(saved, set())

    def test_worktree_isolation_keeps_its_own_deny(self):
        out, saved = self.run_decide(event("Agent", isolation="worktree", **self.AGENT))
        self.assertEqual(reason(out), route.DENY_MAIN_AGENT)
        self.assertEqual(saved, set())

    def test_store_survives_bad_dir(self):
        store = route.DispatchStore("/nonexistent/x")
        self.assertFalse(store.seen("s"))
        store.mark("s")
        self.assertFalse(store.seen("s"))


class SkillNoteTest(unittest.TestCase):
    SDD = "superpowers:subagent-driven-development"

    def load(self, skill, **kw):
        return route.decide(event("Skill", hook="PostToolUse", skill=skill), MAIN_ENV, fake_probe, **kw)

    def test_skill_tool_load_adds_note(self):
        out = self.load(self.SDD)
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "PostToolUse")
        self.assertEqual(out["hookSpecificOutput"]["additionalContext"], route.note_dispatch_skill(self.SDD))
        self.assertIn(route.GUIDE, out["hookSpecificOutput"]["additionalContext"])
        self.assertEqual(route.note_dispatch_skill(self.SDD),
                         f"Inside herdr, {self.SDD} hands each task to an agent; here each of those agents runs as "
                         f"a herdr tab the user can watch. Before the first dispatch, read {route.GUIDE}.")

    def test_other_skill_gets_nothing(self):
        self.assertIsNone(self.load("superpowers:brainstorming"))

    def test_worker_and_subagent_get_nothing(self):
        e = event("Skill", hook="PostToolUse", skill=self.SDD)
        self.assertIsNone(route.decide(e, WORKER_ENV, fake_probe))
        e = event("Skill", sub=True, hook="PostToolUse", skill=self.SDD)
        self.assertIsNone(route.decide(e, MAIN_ENV, fake_probe))

    def test_config_list_replaces_default(self):
        self.assertEqual(route.dispatch_skills({"dispatchSkills": ["my:skill"]}), ("my:skill",))
        for cfg in ({"dispatchSkills": "x"}, {"dispatchSkills": [1]}, {}):
            with self.subTest(cfg=cfg):
                self.assertEqual(route.dispatch_skills(cfg), route.DISPATCH_SKILLS)
        cfg = {"dispatchSkills": ["my:skill"]}
        self.assertIsNone(self.load(self.SDD, cfg=cfg))
        out = self.load("my:skill", cfg=cfg)
        self.assertEqual(out["hookSpecificOutput"]["additionalContext"], route.note_dispatch_skill("my:skill"))

    def test_read_config_never_raises(self):
        self.assertEqual(route.read_config(MAIN_ENV), {})
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, route.SKILL))
            path = os.path.join(d, route.SKILL, "config.json")
            env = {"HERDR_SKILLS_DATA_HOME": d}
            for text, want in (("{not json", {}), ("[1, 2]", {}), ('{"hooks": "off"}', {"hooks": "off"})):
                with self.subTest(text=text):
                    with open(path, "w") as f:
                        f.write(text)
                    self.assertEqual(route.read_config(env), want)


class SlashNoteTest(unittest.TestCase):
    SDD = "superpowers:subagent-driven-development"

    def submit(self, prompt, env=MAIN_ENV):
        e = {"hook_event_name": "UserPromptSubmit", "session_id": "s", "cwd": "/r", "prompt": prompt}
        return route.decide(e, env, fake_probe)

    def test_slash_prompt_adds_note(self):
        out = self.submit("/" + self.SDD + " go")
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "UserPromptSubmit")
        self.assertEqual(out["hookSpecificOutput"]["additionalContext"], route.note_dispatch_skill(self.SDD))

    def test_other_or_plain_prompt_gets_nothing(self):
        for prompt in ("/superpowers:brainstorming", "hello /" + self.SDD, ""):
            with self.subTest(prompt=prompt):
                self.assertIsNone(self.submit(prompt))

    def test_worker_gets_nothing(self):
        self.assertIsNone(self.submit("/" + self.SDD + " go", WORKER_ENV))

    def test_slash_skill(self):
        self.assertEqual(route.slash_skill("  /a:b c"), "a:b")
        self.assertEqual(route.slash_skill("/a"), "a")
        self.assertIsNone(route.slash_skill("a /b"))
        self.assertIsNone(route.slash_skill("/"))


if __name__ == "__main__":
    unittest.main()
