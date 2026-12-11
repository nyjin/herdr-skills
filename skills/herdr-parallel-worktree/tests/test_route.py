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
    in a worktree, and is denied. Subagents and workers get the same split."""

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

    def test_detached_checkouts_pass_for_subagents_and_workers(self):
        cmd = "git worktree add --detach /tmp/base"
        self.assertIsNone(self.decide(cmd, sub=True))
        self.assertIsNone(route.decide(event("Bash", cwd="/w/a", command=cmd), WORKER_ENV, fake_probe, refs=fake_refs))

    def test_clustered_branch_flags_and_previous_branch_are_branch_checkouts(self):
        for cmd in ("git worktree add -bx1 ../x1 HEAD~1", "git worktree add -fb x2 ../x2 origin/main",
                    "git worktree add -Bx3 ../x3 HEAD~1", "git worktree add ../x4 @{-1}",
                    "git worktree add ../x5 -"):
            with self.subTest(cmd=cmd):
                self.assertEqual(reason(self.decide(cmd, sub=True)), route.DENY_SUB)
                self.assertEqual(reason(self.decide(cmd)), route.DENY_MAIN_BASH)

    def test_unknown_repository_or_arguments_are_branch_checkouts(self):
        # after a cd the commit-ish names a ref in a repository the hook did not look in; `$` is known only at run time
        for cmd in ("cd /o && git worktree add ../b-fix develop", "(cd /o; git worktree add ../b develop)",
                    "pushd /o && git worktree add ../b develop", "OPT=-b; git worktree add $OPT x ../x"):
            with self.subTest(cmd=cmd):
                self.assertEqual(reason(self.decide(cmd, sub=True)), route.DENY_SUB)
                self.assertEqual(reason(route.decide(event("Bash", cwd="/w/a", command=cmd), WORKER_ENV, fake_probe,
                                                     refs=fake_refs)), route.deny_worker_create("w1", "/w/a"))
        self.assertIsNone(self.decide("cd /o && git worktree add --detach ../b develop", sub=True))

    def test_branch_checkouts_stay_denied_for_subagents_and_workers(self):
        cmd = "git worktree add -b x ../x"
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
from unittest import mock


class WriteRuleTest(unittest.TestCase):
    def test_sub_write_into_other_worktree_is_denied(self):
        for tool, key in (("Write", "file_path"), ("Edit", "file_path"), ("MultiEdit", "file_path"),
                          ("NotebookEdit", "notebook_path")):
            with self.subTest(tool=tool):
                out = route.decide(event(tool, sub=True, **{key: "/w/b/f.py"}), MAIN_ENV, fake_probe)
                self.assertEqual(reason(out), route.deny_sub(("none", None, "/w/b"), "/r"))

    def test_sub_bash_is_not_read_for_write_targets(self):
        # Bash is not read for write targets: only creating a worktree is judged before a command runs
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


def agent_fixture(name, **changes):
    import json
    with open(os.path.join(HERE, "fixtures", "hook-inputs", name), encoding="utf-8") as f:
        data = json.load(f)
    data.update(changes)
    return data


class AgentGuardTest(unittest.TestCase):
    """codex and agy workers are held to the worker rules, read from their own hook input (design doc, 5.14)."""

    CODEX_TAB = {"name": "w1", "agent": "codex", "home": "/w/a", "session": None}
    AGY_TAB = {"name": "w1", "agent": "agy", "home": "/w/a", "session": None}

    def decide(self, event, agent, tab, runs=()):
        return route.decide_agent(event, agent, WORKER_ENV, tab, fake_probe, runs=list(runs),
                                  main_of=lambda p: "/r", refs=fake_refs)

    def test_normalize(self):
        patch = ("*** Begin Patch\n*** Add File: new.py\n+a\n*** Update File: /w/b/f.py\n*** Move to: g.py\n"
                 "*** Delete File: old.py\n*** End Patch")
        e = agent_fixture("codex-pretooluse-apply-patch.json", cwd="/w/a", tool_input={"command": patch})
        self.assertEqual([(n["tool_name"], n["tool_input"]["file_path"]) for n in route.normalize(e, "codex")],
                         [("Write", "/w/a/new.py"), ("Write", "/w/b/f.py"), ("Write", "/w/a/g.py"),
                          ("Write", "/w/a/old.py")])
        self.assertEqual([(n["tool_name"], n["tool_input"]) for n in
                          route.normalize(agent_fixture("agy-pretooluse-run-command.json"), "agy")],
                         [("Bash", {"command": "mv a.txt b.txt && mkdir -p d && rm b.txt"})])
        for name in ("agy-pretooluse-write-file.json", "agy-pretooluse-edit-file.json"):
            self.assertEqual([n["tool_name"] for n in route.normalize(agent_fixture(name), "agy")], ["Write"])
        self.assertEqual(route.normalize(agent_fixture("agy-pretooluse-write-file.json", toolCall={
            "name": "view_file", "args": {"Path": "/w/b/f"}}), "agy"), [])

    def test_codex_apply_patch_paths_are_judged(self):
        patch = "*** Begin Patch\n*** Add File: allowed.txt\n+a\n*** Update File: ../b/f.py\n*** End Patch"
        out = self.decide(agent_fixture("codex-pretooluse-apply-patch.json", cwd="/w/a",
                                        tool_input={"command": patch}), "codex", self.CODEX_TAB)
        self.assertIn("/w/b", reason(out))   # codex takes claude's format
        ok = agent_fixture("codex-pretooluse-apply-patch.json", cwd="/w/a")
        self.assertIsNone(self.decide(ok, "codex", self.CODEX_TAB))

    def test_codex_bash_worktree_add_is_denied(self):
        e = agent_fixture("codex-pretooluse-bash.json", cwd="/w/a", tool_input={"command": "git worktree add ../x -b x"})
        self.assertEqual(reason(self.decide(e, "codex", self.CODEX_TAB)),
                         route.deny_worker_create("w1", "/w/a"))

    def test_agy_write_outside_home_is_denied(self):
        e = agent_fixture("agy-pretooluse-write-file.json")
        e["toolCall"]["args"]["Path"] = "/w/b/a.txt"
        out = self.decide(e, "agy", self.AGY_TAB)
        self.assertEqual(set(out), {"decision", "reason"})
        self.assertEqual(out["decision"], "deny")
        self.assertIn("/w/b", out["reason"])

    def test_agy_home_from_record_not_cwd(self):
        # agy's cwd is the first workspace it was given, here the briefs folder outside git
        e = agent_fixture("agy-pretooluse-edit-file.json", cwd="/x/briefs", workspacePaths=["/x/briefs"])
        e["toolCall"]["args"]["Path"] = "/w/a/f.txt"
        self.assertIsNone(self.decide(e, "agy", self.AGY_TAB))
        e["toolCall"]["args"]["Path"] = "/w/b/f.txt"
        self.assertEqual(self.decide(e, "agy", self.AGY_TAB)["decision"], "deny")
        # no home in the registry: the open run's worktree
        tab = dict(self.AGY_TAB, home=None)
        runs = [{"name": "w1", "worktree": "/w/a", "root": "/r", "state": "open"}]
        self.assertEqual(self.decide(e, "agy", tab, runs)["decision"], "deny")

    def test_agy_prompt_text_is_not_read(self):
        e = agent_fixture("agy-pretooluse-write-file.json", lastUserInput="write /w/b/f.py and git worktree add ../x -b x")
        e["toolCall"]["args"]["Path"] = "/w/a/a.txt"
        self.assertIsNone(self.decide(e, "agy", self.AGY_TAB))

    def test_only_the_workers_own_agent_and_session(self):
        e = agent_fixture("codex-pretooluse-bash.json", cwd="/w/a", tool_input={"command": "git worktree add ../x -b x"})
        self.assertIsNone(self.decide(e, "codex", dict(self.CODEX_TAB, agent="claude")))
        self.assertIsNone(self.decide(e, "codex", dict(self.CODEX_TAB, session="another")))
        self.assertIsNone(self.decide(e, "codex", None))

    def test_codex_session_start_role(self):
        out = self.decide(agent_fixture("codex-session-start.json", cwd="/w/a"), "codex", self.CODEX_TAB)
        self.assertEqual(out, {"hookSpecificOutput": {"hookEventName": "SessionStart",
                                                      "additionalContext": route.role_worker("w1")}})


class ParsingFixTest(unittest.TestCase):
    def decide(self, command):
        return route.decide(event("Bash", command=command), MAIN_ENV, fake_probe, refs=fake_refs)

    def test_multiline_quote_does_not_hide_a_detached_add(self):
        # Review focus 5
        cmd = 'python3 -c "import os\nprint(1)\n" && git worktree add --detach /tmp/base'
        self.assertIsNone(self.decide(cmd))
        cmd = 'python3 -c "import os\nprint(1)\n" && git worktree add -b x /tmp/base'
        self.assertEqual(reason(self.decide(cmd)), route.DENY_MAIN_BASH)

    def test_handoff_note_needs_the_block_line(self):
        e = event("Agent", hook="PostToolUse", prompt="x")
        e["tool_response"] = {"handbackReport": {"text": "No HERDR-HANDOFF block was needed."}}
        self.assertIsNone(route.decide(e, MAIN_ENV, fake_probe))
        e["tool_response"] = {"handbackReport": {"text": "done\n  HERDR-HANDOFF\nowner: none"}}
        self.assertIsNotNone(route.decide(e, MAIN_ENV, fake_probe))

    def test_head_and_ancestry_refs_are_detached(self):
        def refs(repo, name):   # a repository where every name looks like a branch (origin/HEAD exists)
            return True
        for ref in ("HEAD", "main~1", "other^0", "HEAD~2", "main^"):
            with self.subTest(ref=ref):
                self.assertIsNone(route.decide(event("Bash", command=f"git worktree add /tmp/b {ref}"), MAIN_ENV,
                                               fake_probe, refs=refs))

    def test_deny_texts_say_a_detached_checkout_passes(self):
        for text in (route.DENY_SUB, route.deny_worker_create("w1", "/w/a")):
            self.assertIn("--detach", text)


class PostToolUseTest(unittest.TestCase):
    # Shape measured on Claude Code 2.1.289: PostToolUse(Agent) fires at launch with an async status.
    RESPONSE = {"isAsync": True, "status": "async_launched", "agentId": "a17c", "description": "probe"}

    def post(self, tool="Agent", sub=False):
        e = event(tool, sub=sub, hook="PostToolUse", prompt="x", subagent_type="general-purpose")
        e["tool_response"] = self.RESPONSE
        return e

    DONE = {"status": "completed", "prompt": "fix it", "handbackReport": {"text": "done\n\nHERDR-HANDOFF\nowner: none"}}

    def test_note_when_the_reply_has_a_block(self):
        for tool in ("Agent", "Task"):
            with self.subTest(tool=tool):
                e = self.post(tool); e["tool_response"] = self.DONE
                self.assertEqual(route.decide(e, MAIN_ENV, fake_probe),
                                 {"hookSpecificOutput": {"hookEventName": "PostToolUse",
                                                         "additionalContext": route.NOTE_HANDOFF}})

    def test_no_note_without_a_block_in_the_reply(self):
        cases = {"async launch": self.RESPONSE,
                 "plain reply": {"status": "completed", "handbackReport": {"text": "all done"}},
                 "block only in the prompt": {"status": "completed", "prompt": "end with HERDR-HANDOFF if blocked",
                                              "handbackReport": {"text": "all done"}}}
        for name, resp in cases.items():
            with self.subTest(name):
                e = self.post(); e["tool_response"] = resp
                self.assertIsNone(route.decide(e, MAIN_ENV, fake_probe))

    def test_reply_text_shapes(self):
        self.assertEqual(route.reply_text("x"), "x")
        self.assertEqual(route.reply_text({"content": [{"type": "text", "text": "a"}, {"type": "image"}]}), "a")
        self.assertEqual(route.reply_text({"prompt": "p"}), "")

    def test_no_note_for_sub_worker_or_other_tools(self):
        for e, env in ((self.post(sub=True), MAIN_ENV), (self.post(), WORKER_ENV)):
            e["tool_response"] = self.DONE
            self.assertIsNone(route.decide(e, env, fake_probe))
        e = event("Bash", hook="PostToolUse", command="ls")
        self.assertIsNone(route.decide(e, MAIN_ENV, fake_probe))

    def test_enter_and_exit_worktree_get_no_post_tool_use_output(self):
        for tool in ("EnterWorktree", "ExitWorktree"):
            with self.subTest(tool=tool):
                e = event(tool, hook="PostToolUse", name="beta")
                e["tool_response"] = {"worktreePath": "/w/c", "worktreeBranch": "worktree-beta", "action": "remove"}
                self.assertIsNone(route.decide(e, MAIN_ENV, fake_probe))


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

    def test_post_tool_use_note(self):
        e = event("Agent", hook="PostToolUse", prompt="x")
        e["tool_response"] = {"status": "completed", "handbackReport": {"text": "HERDR-HANDOFF\nowner: none"}}
        out = self.run_route("post-tool-use", _json.dumps(e), {"HERDR_ENV": "1"}, self.data)
        self.assertEqual(_json.loads(out)["hookSpecificOutput"]["additionalContext"], route.NOTE_HANDOFF)

    def test_agent_argument_reads_the_registry(self):
        # route.py --agent agy pre-tool-use, as agy's registered hook runs it: the worker's record gives its home
        repo, home = os.path.join(self.data, "repo"), os.path.join(self.data, "home")
        for d in (repo, home):   # the write goes to another repository the brief does not list
            os.makedirs(d)
            subprocess.run(["git", "init", "-q", d], check=True)
        reg = os.path.join(self.data, "herdr-parallel-worktree")
        os.makedirs(reg, exist_ok=True)
        with open(os.path.join(reg, "agents.json"), "w") as f:
            _json.dump({"w1": {"name": "w1", "agent": "agy", "home": os.path.join(self.data, "home"),
                               "session": None}}, f)
        e = agent_fixture("agy-pretooluse-write-file.json")
        e["toolCall"]["args"]["Path"] = os.path.join(repo, "f.txt")
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERDR_")}
        env.update(HERDR_ENV="1", HERDR_PW_WORKER="w1", HERDR_SKILLS_DATA_HOME=self.data)
        r = subprocess.run([_sys.executable, ROUTE_PATH, "--agent", "agy", "pre-tool-use"], input=_json.dumps(e),
                           capture_output=True, text=True, env=env, timeout=10)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(_json.loads(r.stdout)["decision"], "deny")
        env["HERDR_PW_WORKER"] = "nobody"   # not a recorded worker of this agent: nothing
        r = subprocess.run([_sys.executable, ROUTE_PATH, "--agent", "agy", "pre-tool-use"], input=_json.dumps(e),
                           capture_output=True, text=True, env=env, timeout=10)
        self.assertEqual(r.stdout, "")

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
        self.assertIn("a main checkout outside the working directory your brief gives you", w)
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
    """Every rule for every caller, cell by cell: §3 of docs/superpowers/specs/2026-10-13-register-claude-worktrees-design.md
    as changed by docs/superpowers/specs/2026-12-06-trim-by-usage-and-worker-reports-design.md (R7 and R8 removed,
    R6 only when the reply carries a block)."""
    RULES = {
        "R1": lambda sub, cwd: event("Bash", sub=sub, cwd=cwd, command="git worktree add ../x -b x"),
        "R2": lambda sub, cwd: event("EnterWorktree", sub=sub, cwd=cwd),
        "R3": lambda sub, cwd: event("Agent", sub=sub, cwd=cwd, prompt="p", isolation="worktree"),
        "R4": lambda sub, cwd: event("Write", sub=sub, cwd=cwd, file_path="/w/b/f.py"),
        "R5": lambda sub, cwd: event("Bash", sub=sub, cwd=cwd, command="cd /w/b && make"),
        "R6": lambda sub, cwd: dict(event("Agent", sub=sub, cwd=cwd, hook="PostToolUse", prompt="p"),
                                    tool_response={"handbackReport": {"text": "HERDR-HANDOFF\nowner: none"}}),
    }
    ACTORS = {"main": (False, "/r", MAIN_ENV), "sub": (True, "/r", MAIN_ENV),
              "worker": (False, "/w/a", WORKER_ENV), "worker-sub": (True, "/w/a", WORKER_ENV)}
    #          main     sub    worker    worker-sub
    TABLE = {
        "R1": ("MAIN_BASH", "SUB", "WORKER", "SUB"),
        "R2": (None, "SUB", "WORKER", "SUB"),        # the main session's EnterWorktree goes through (2026-10-13)
        "R3": ("MAIN_AGENT", "SUB", "WORKER", "SUB"),
        "R4": (None, "SUB", "WORKER_WRITE", "SUB"),
        "R5": (None, None, None, None),   # removed: Bash is not read for write targets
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


class EarlyExitTest(unittest.TestCase):
    """The hook that fires on every edit stops before importing json for the main session."""

    def run_route(self, arg, payload, extra_env=None):
        env = {k: v for k, v in os.environ.items() if k not in ("HERDR_ENV", "HERDR_PW_WORKER")}
        env.update({"HERDR_ENV": "1", "HERDR_SKILLS_DATA_HOME": NO_DATA}, **(extra_env or {}))
        r = subprocess.run([_sys.executable, "-S", "-X", "importtime", ROUTE_PATH, arg], input=payload,
                           capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(r.returncode, 0)
        imported = {line.split("|")[-1].strip() for line in r.stderr.splitlines() if "|" in line}
        return r.stdout, imported

    def test_main_session_stops_before_json(self):
        payload = _json.dumps(event("Write", file_path="/w/b/f.py"))
        for arg in route.NON_MAIN_ARGS:
            with self.subTest(arg=arg):
                out, imported = self.run_route(arg, payload)
                self.assertEqual(out, "")
                self.assertNotIn("json", imported)

    def test_subagent_or_worker_goes_on(self):
        sub = _json.dumps(event("Write", sub=True, file_path="/w/b/f.py"))
        self.assertIn("json", self.run_route("pre-tool-use-write", sub)[1])
        main = _json.dumps(event("Write", file_path="/w/b/f.py"))
        self.assertIn("json", self.run_route("pre-tool-use-write", main, {"HERDR_PW_WORKER": "w1"})[1])

    def test_main_arguments_never_stop_early(self):
        payload = _json.dumps(event("Agent", prompt="x", isolation="worktree"))
        out, imported = self.run_route("pre-tool-use", payload)
        self.assertIn("deny", out)

    def test_empty_or_broken_input(self):
        for payload in ("", "\x00\xff not json"):
            for arg in ("pre-tool-use-write", "pre-tool-use"):
                with self.subTest(payload=payload, arg=arg):
                    self.assertEqual(self.run_route(arg, payload)[0], "")


class RemovedArgsTest(unittest.TestCase):
    """Old installs keep registrations for removed hooks until `manage.py on` replaces them."""
    def test_removed_arguments_exit_silently(self):
        cases = {"post-tool-use-bash": _json.dumps(event("Bash", sub=True, hook="PostToolUse", command="ls")),
                 "post-tool-use-failure": _json.dumps(event("Bash", sub=True, hook="PostToolUseFailure", command="ls")),
                 "user-prompt-submit": _json.dumps({"hook_event_name": "UserPromptSubmit",
                                                    "prompt": "/superpowers:subagent-driven-development"})}
        for arg, payload in cases.items():
            with self.subTest(arg=arg):
                r = subprocess.run([_sys.executable, "-S", ROUTE_PATH, arg],
                                   input=payload,
                                   capture_output=True, text=True, timeout=10,
                                   env=dict({k: v for k, v in os.environ.items() if k != "HERDR_PW_WORKER"},
                                            HERDR_ENV="1", HERDR_SKILLS_DATA_HOME=NO_DATA))
                self.assertEqual((r.returncode, r.stdout), (0, ""))


class NestedWorktreeTest(unittest.TestCase):
    """Final review finding: worker worktrees inside the main checkout (`.worktrees/`, a layout SKILL.md names)
    must be guarded like any other worktree, by R4, through the real decide() path."""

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


if __name__ == "__main__":
    unittest.main()
