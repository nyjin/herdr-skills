"""Unit tests for scripts/hooks/route.py. Run from the repo root:
python3 -m unittest discover -s tests/herdr-parallel-worktree -v
"""
import importlib.util
import json as _json
import os
import subprocess
import sys as _sys
import tempfile
import unittest
from unittest import mock

import fake_herdr
from pure_support import PureCase
from skill_paths import SKILL_DIR

HERE = os.path.dirname(os.path.abspath(__file__))
ENTRY = os.path.join(SKILL_DIR, "scripts", "hooks", "entry.py")
ROUTE_PATH = os.path.join(SKILL_DIR, "scripts", "hooks", "route.py")

spec = importlib.util.spec_from_file_location("route", ROUTE_PATH)
route = importlib.util.module_from_spec(spec)
spec.loader.exec_module(route)
owners = route.owners

# HERDR_SKILLS_DATA_HOME points nowhere, so decide() never reads the real briefs or agents.json
NO_DATA = "/nonexistent/herdr-skills-test"
MAIN_ENV = {"HERDR_ENV": "1", "HERDR_SKILLS_DATA_HOME": NO_DATA}
TAB_ENV = dict(MAIN_ENV, HERDR_PW_WORKER="w1", HERDR_PANE_ID="p")
WORKER_ENV = {"HERDR_ENV": "1", "HERDR_PANE_ID": "p", "HERDR_PW_WORKER": "w1", "HERDR_PW_HOME": "/w/a",
              "HERDR_SKILLS_DATA_HOME": NO_DATA}

# A fake repository: main checkout /r, linked worktrees /w/a and /w/b, and /x outside git.
FAKE = {top: owners.Checkout(*info) for top, info in {
    "/r": ("/r/.git", "/r/.git", "/r"),
    "/w/a": ("/r/.git/worktrees/a", "/r/.git", "/w/a"),
    "/w/b": ("/r/.git/worktrees/b", "/r/.git", "/w/b"),
    "/w/c": ("/r/.git/worktrees/c", "/r/.git", "/w/c"),
    "/o": ("/o/.git", "/o/.git", "/o"),
}.items()}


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


def decide_fake(e, env, names=None):
    """decide() in the fake layout: /r is the main checkout of every fake worktree; `names` gives the worker whose
    briefs name a worktree."""
    return route.write_target(e, env, fake_probe, main_of=lambda p: "/r",
                              name_of=lambda top, env: (names or {}).get(top),
                              named=lambda top, env: top in (names or {}))


# The two guard messages: rule A for the main session, rule B for a worker or a
# subagent, which names the owner and ends with a HERDR-HANDOFF block.
TASK_WORK = route.deny_task_work()


def not_yours(owner, worker, repo=None):
    return route.deny_not_yours(owner, worker, repo)


def not_yours_sub(owner, repo=None):
    return not_yours(owner, False, repo)


def not_yours_worker(owner, repo=None):
    return not_yours(owner, True, repo)


SUB_CREATE = not_yours(route.NEW, False)       # a subagent creating a worktree
WORKER_CREATE = not_yours(route.NEW, True)     # a worker creating one


def reason(out):
    assert out is not None, "expected a deny, got no output"
    hso = out["hookSpecificOutput"]
    assert hso["hookEventName"] == "PreToolUse"
    assert hso["permissionDecision"] == "deny"
    return hso["permissionDecisionReason"]


class RouteDecisionTest(PureCase):
    def test_program_at_prefixes(self):
        for words, index in (("FOO=1 nohup codex", 2), ("env -u X claude", 3), ("time -p codex", 2),
                             ("timeout -k 5 30s agy", 4), ("timeout codex", None), ("timeout 1", None),
                             ("env", None), ("codex", 0), ("", None)):
            with self.subTest(words=words):
                self.assertEqual(route.program_at(words.split()), index)

    def test_headless_args(self):
        for agent, flags in (("codex", ("exec", "e")), ("claude", ("-p", "--print")),
                             ("agy", ("-p", "--print", "--prompt"))):
            for flag in flags:
                self.assertTrue(route.headless_args(agent, [flag]))
            self.assertFalse(route.headless_args(agent, []))
        self.assertFalse(route.headless_args("codex", ["help", "exec"]))
        self.assertFalse(route.headless_args("claude", ["--prompt"]))
        self.assertFalse(route.headless_args("other", ["-p"]))

    def test_branch_option(self):
        for flag in ("-b", "-B", "-fb", "-Bname", "--orphan", "--orphan=x"):
            self.assertIs(route.branch_option(["-d", flag]), True)
        for flag in ("--detach", "-d"):
            self.assertIs(route.branch_option([flag]), False)
        self.assertIsNone(route.branch_option(["-f"]))

    def test_positionals(self):
        self.assertEqual(route.positionals(["-f", "--reason", "why", "p", "topic"]), ["p", "topic"])
        self.assertEqual(route.positionals(["p", "--reason=x", "topic"]), ["p", "topic"])

    def test_commitish_branch(self):
        for args, expected in ((["p"], True), (["p", "@{-1}"], True), (["p", "$X"], True),
                               (["`pwd`", "HEAD"], True), (["p", "HEAD"], False), (["p", "main~1"], False),
                               (["p", "other^0"], False), (["p", "topic"], None)):
            with self.subTest(args=args):
                self.assertIs(route.commitish_branch(route.positionals(args), args), expected)

    def test_headless_rule_only_in_main_bash(self):
        args = {"command": "codex exec"}
        with mock.patch.object(route, "session_store") as factory:
            store = factory.return_value
            store.seen.side_effect = [False, True]
            for who, tool in (("worker", "Bash"), ("sub", "Bash"), ("main", "Read")):
                self.assertIsNone(route.headless_rule(tool, who, "s", args))
            self.assertEqual(factory.mock_calls, [])
            self.assertIsNotNone(route.headless_rule("Bash", "main", "s", args))
            self.assertIsNone(route.headless_rule("Bash", "main", "s", args))
            self.assertEqual(store.mock_calls, [mock.call.seen("s"), mock.call.mark("s"), mock.call.seen("s")])

    def test_worktree_rule_detached(self):
        refs = mock.Mock()
        for who in ("main", "worker", "sub", "worker-sub"):
            args = {"command": "git worktree add --detach p"}
            self.assertIsNone(route.worktree_rule("Bash", args, who, "/r", refs))
        refs.assert_not_called()

    def test_worktree_rule_creation(self):
        refs = mock.Mock(return_value=True)
        self.assertIsNone(route.worktree_rule("EnterWorktree", {}, "main", "/r", refs))
        args = {"command": "git worktree add -b topic p"}
        denial = route.deny(route.deny_not_yours(route.NEW, True))
        self.assertEqual(route.worktree_rule("Bash", args, "worker", "/r", refs), denial)
        refs.assert_not_called()
        args = {"command": "git worktree add p topic && git worktree add q next && git worktree add z last"}
        refs.side_effect = [False, True]
        self.assertEqual(route.worktree_rule("Bash", args, "worker", "/r", refs), denial)
        self.assertEqual(refs.call_args_list, [mock.call("/r", "topic"), mock.call("/r", "next")])

    def test_dispatch_rule_from_linked_worktree_passes(self):
        calls = mock.Mock()
        calls.probe.return_value = FAKE["/w/a"]
        self.assertIsNone(route.dispatch_rule("Agent", {}, "main", "/w/a", "s", MAIN_ENV,
                                              calls.probe, calls.store, calls.save))
        self.assertEqual(calls.mock_calls, [mock.call.probe("/w/a")])

    def test_dispatch_rule_ignores_other_tools(self):
        calls = mock.Mock()
        for tool, who, args in (("Write", "main", {}), ("Agent", "worker", {}),
                                ("Task", "main", {"subagent_type": "Explore"})):
            self.assertIsNone(route.dispatch_rule(tool, args, who, "/r", "s", MAIN_ENV,
                                                  calls.probe, calls.store, calls.save))
        self.assertEqual(calls.mock_calls, [])

    def test_dispatch_rule_marks_only_after_saving(self):
        for seen, draft in ((True, None), (False, None), (False, "/draft")):
            calls = mock.Mock()
            calls.probe.return_value = FAKE["/r"]
            calls.store.seen.return_value = seen
            calls.save.return_value = draft
            result = route.dispatch_rule("Task", {}, "main", "/r", "s", MAIN_ENV,
                                         calls.probe, calls.store, calls.save)
            expected = [mock.call.probe("/r"), mock.call.store.seen("s")]
            if not seen:
                expected.append(mock.call.save(MAIN_ENV, "s", {}))
            if draft:
                expected.append(mock.call.store.mark("s"))
            self.assertEqual(calls.mock_calls, expected)
            self.assertEqual(result, route.deny(route.deny_task_work(draft)) if draft else None)


class HeadlessTest(unittest.TestCase):
    def test_program_positions(self):
        for command in ("claude -p task", "claude --print", "codex exec", "codex e", "agy -p", "agy --print",
                        "agy --prompt task", "true; codex exec", "true && claude -p", "false || agy -p",
                        "cat | codex e", "pwd\nagy --print", "(claude -p)", "echo $(codex exec task)", 'echo "$(claude -p)"',
                        "A=1 env B=x nohup timeout 20 time /opt/bin/codex exec"):
            with self.subTest(command=command):
                self.assertTrue(route.runs_headless(command))

    def test_prefix_options(self):
        for prefix in ("timeout 30s", "timeout -s KILL --kill-after=5 10m", "timeout -k 2s 20",
                       "env -u CODEX_HOME", "env -i -- A=x", "time -p"):
            with self.subTest(prefix=prefix):
                self.assertTrue(route.runs_headless(f"{prefix} codex exec task"))
                self.assertFalse(route.runs_headless(f"{prefix} agy-delegate -p task"))
        self.assertTrue(route.runs_headless("env -u CODEX_HOME claude -p task"))
        self.assertTrue(route.runs_headless("time -p agy --prompt task"))

    def test_heredoc_pipeline_and_body(self):
        self.assertTrue(route.runs_headless("cat <<'EOF' | codex exec -\nReview this\nEOF"))
        self.assertFalse(route.runs_headless("cat <<'EOF'\ncodex exec task\nEOF"))

    def test_interactive_wrappers_and_data(self):
        for command in ("claude", "codex", "agy -i", "agy-delegate -p", "echo codex exec", "codex explain",
                        "echo 'ok; claude -p'", "cat <<EOF\nagy --prompt\nEOF", "echo ok # codex exec",
                        "echo ';' codex exec", "echo '$(codex exec)'"):
            with self.subTest(command=command):
                self.assertFalse(route.runs_headless(command))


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
        # Claude Code makes the worktree as usual
        self.assertIsNone(self.decide("EnterWorktree", {}, False, MAIN_ENV))
        self.assertIsNone(self.decide("EnterWorktree", {"name": "beta"}, False, MAIN_ENV))

    def test_main_branch_worktree_add_points_to_enter_worktree(self):
        for tool, args in self.CASES:
            if tool == "Bash":
                with self.subTest(args=args):
                    self.assertEqual(reason(self.decide(tool, args, False, MAIN_ENV)), TASK_WORK)

    def test_main_isolated_agent_is_sent_to_the_skill(self):
        for tool, args in self.CASES:
            if tool in ("Agent", "Task"):
                with self.subTest(tool=tool):
                    self.assertEqual(reason(self.decide(tool, args, False, MAIN_ENV)), TASK_WORK)

    def test_sub_is_told_to_hand_off(self):
        for tool, args in self.CASES:
            with self.subTest(tool=tool, args=args):
                self.assertEqual(reason(self.decide(tool, args, True, MAIN_ENV)), SUB_CREATE)

    def test_worker_is_told_to_do_it_itself(self):
        for tool, args in self.CASES:
            with self.subTest(tool=tool, args=args):
                r = reason(route.decide(event(tool, cwd="/w/a", **args), WORKER_ENV, fake_probe))
                self.assertEqual(r, WORKER_CREATE)

    def test_worker_sub_is_told_to_hand_off(self):
        for tool, args in self.CASES:
            with self.subTest(tool=tool, args=args):
                r = reason(route.decide(event(tool, sub=True, cwd="/w/a", **args), WORKER_ENV, fake_probe))
                self.assertEqual(r, SUB_CREATE)

    def test_incident_command_from_the_saju_session(self):
        cmd = "git worktree add ../kb-skills-fix-normalize -b fix/normalize-alias"
        self.assertEqual(reason(route.decide(event("Bash", sub=True, command=cmd), MAIN_ENV, fake_probe)),
                         SUB_CREATE)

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
    """The main session's `git worktree add` that makes no branch is a checkout for reading (counting tests at
    another commit, for example) and passes. Anything that checks out or creates a branch is work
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
                self.assertEqual(reason(self.decide(cmd)), TASK_WORK)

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
        self.assertEqual(reason(self.decide("git worktree add /tmp/x 2>&1")), TASK_WORK)
        self.assertEqual(reason(self.decide("git worktree add /tmp/x > /tmp/log")), TASK_WORK)
        self.assertIsNone(self.decide("git worktree add -q /tmp/kb-base d449dd7 2>&1 | tail -1"))

    def test_branch_ref_with_real_git(self):
        repo = tempfile.mkdtemp()
        try:
            git = ["git", "-c", "user.email=t@example.com", "-c", "user.name=t", "-C", repo]
            subprocess.run(git + ["init", "-q", "-b", "main"], check=True)
            subprocess.run(git + ["commit", "-q", "--allow-empty", "-m", "init"], check=True)
            subprocess.run(git + ["update-ref", "refs/remotes/origin/feature", "HEAD"], check=True)
            head = subprocess.run(git + ["rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=False).stdout.strip()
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
                self.assertEqual(reason(self.decide(cmd, sub=True)), SUB_CREATE)
                self.assertEqual(reason(self.decide(cmd)), TASK_WORK)

    def test_unknown_repository_or_arguments_are_branch_checkouts(self):
        # after a cd the commit-ish names a ref in a repository the hook did not look in; `$` is known only at run time
        for cmd in ("cd /o && git worktree add ../b-fix develop", "(cd /o; git worktree add ../b develop)",
                    "pushd /o && git worktree add ../b develop", "OPT=-b; git worktree add $OPT x ../x"):
            with self.subTest(cmd=cmd):
                self.assertEqual(reason(self.decide(cmd, sub=True)), SUB_CREATE)
                self.assertEqual(reason(route.decide(event("Bash", cwd="/w/a", command=cmd), WORKER_ENV, fake_probe,
                                                     refs=fake_refs)), WORKER_CREATE)
        self.assertIsNone(self.decide("cd /o && git worktree add --detach ../b develop", sub=True))

    def test_branch_checkouts_stay_denied_for_subagents_and_workers(self):
        cmd = "git worktree add -b x ../x"
        self.assertEqual(reason(self.decide(cmd, sub=True)), SUB_CREATE)
        self.assertEqual(reason(route.decide(event("Bash", cwd="/w/a", command=cmd), WORKER_ENV, fake_probe,
                                             refs=fake_refs)), WORKER_CREATE)


class MessageTest(unittest.TestCase):
    """What the model or the main session acts on, not wording: the block's fields and owner line, the owner and
    path in rule B, the ending a worker or a subagent gets, the draft path in rule A, and the length limits."""

    def block(self, text):
        self.assertIn("\n\nHERDR-HANDOFF\n", text)
        return "HERDR-HANDOFF\n" + text.split("\n\nHERDR-HANDOFF\n", 1)[1]

    def test_block_fields_and_owner_line(self):
        fields = [line.split(":")[0] for line in route.handoff(None).splitlines()[2:] if not line.startswith("- ")]
        self.assertEqual(fields, ["name", "repo", "owner", "goal", "branch", "steps", "done"])
        self.assertIn("owner:", route.handoff(None).splitlines()[1])   # the preamble routes by owner:
        for owner, line in ((("worker", "b", "/w/b"), "b"), (("main-checkout", None, "/r"), "main-checkout"),
                            (("none", None, "/w/c"), "none"), (route.NEW, "none"),
                            (None, "<worker name | main-checkout | none>")):
            with self.subTest(owner=owner):
                self.assertIn(f"\nowner: {line}\n", route.handoff(owner))
        self.assertIn("\nrepo: /r\n", route.handoff(route.NEW, "/r"))

    def test_rule_b_names_target_owner_and_ending(self):
        for worker in (True, False):
            for owner, label in ((("worker", "b", "/w/b"), "worker b"), (("main-checkout", None, "/r"), "main-checkout"),
                                 (("none", None, "/w/c"), "none"), (route.NEW, "none")):
                with self.subTest(owner=owner, worker=worker):
                    m = not_yours(owner, worker, "/r")
                    head = m.split("\n\n", 1)[0]
                    self.assertIn(f"(owner: {label})", head)
                    self.assertIn(f"`{owner[2]}`" if owner[2] else "--detach", head)
                    self.assertIn("result declaration" if worker else "end your reply", head)
                    if worker and owner == route.NEW:
                        self.assertIn("own worktree", head)   # a worker does the work itself first
                    self.assertEqual(self.block(m), route.handoff(owner, "/r"))

    def test_rule_a_carries_the_draft_path_and_no_block(self):
        self.assertIn("EnterWorktree", TASK_WORK)
        self.assertIn(route.SKILL, TASK_WORK)
        m = route.deny_task_work("/d/briefs/dispatch-s-1.md")
        self.assertIn("/d/briefs/dispatch-s-1.md", m)
        self.assertIn(route.SKILL, m)
        for text in (TASK_WORK, m):
            self.assertNotIn("HERDR-HANDOFF", text)
        # No guard text or note offers a way around the hooks: `!` or turning them off made sessions stop and ask
        for text in (TASK_WORK, m, SUB_CREATE, WORKER_CREATE, route.handoff(None)):
            self.assertNotIn("`!", text)
            self.assertNotIn("hooks off", text)

    def test_length_limits(self):
        # each guard text before the block at most 400 characters with a 100-character path in
        # it, and the block template at most 330 (as a creation denial sends it; a write denial adds repo and owner).
        path, name = "/" + "p" * 99, "n" * 32
        heads = [route.deny_task_work(), route.deny_task_work(path)]
        for owner in (route.NEW, ("worker", name, path), ("main-checkout", None, path), ("none", None, path)):
            for worker in (True, False):
                heads.append(not_yours(owner, worker, path).split("\n\nHERDR-HANDOFF\n", 1)[0])
        for text in heads:
            with self.subTest(text=text[:60]):
                self.assertLessEqual(len(text), 400)
        for block in (route.handoff(None), route.handoff(route.NEW)):
            self.assertLessEqual(len(block), 330)


class WriteRuleTest(unittest.TestCase):
    def test_sub_write_into_named_worktree_is_denied_and_unnamed_passes(self):
        for tool, key in (("Write", "file_path"), ("Edit", "file_path"), ("MultiEdit", "file_path"),
                          ("NotebookEdit", "notebook_path")):
            with self.subTest(tool=tool):
                e = event(tool, sub=True, **{key: "/w/b/f.py"})
                self.assertIsNone(decide_fake(e, MAIN_ENV))
                self.assertEqual(reason(decide_fake(e, MAIN_ENV, {"/w/b": None})),
                                 not_yours_sub(("none", None, "/w/b"), "/r"))
                self.assertEqual(reason(decide_fake(e, MAIN_ENV, {"/w/b": "b"})),
                                 not_yours_sub(("worker", "b", "/w/b"), "/r"))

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
        self.assertEqual(reason(out), not_yours_sub(("none", None, "/w/b")))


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
        git_dir, common, top = owners.probe(os.path.join(self.repo, "f.py"))
        self.assertEqual(git_dir, common)
        self.assertEqual(top, os.path.realpath(self.repo))

    def test_linked_worktree(self):
        git_dir, common, top = owners.probe(os.path.join(self.wt, "f.py"))
        self.assertNotEqual(git_dir, common)
        self.assertEqual(top, os.path.realpath(self.wt))

    def test_symlinked_path_is_resolved(self):
        # file_path through /var (unresolved) while cwd is resolved, and the other way round
        wt_real = os.path.realpath(self.wt)
        out = route.decide(event("Write", sub=True, cwd=os.path.realpath(self.repo),
                                 file_path=os.path.join(self.wt, "f.py")), MAIN_ENV)
        self.assertIsNone(out)
        self.assertIsNone(route.decide(event("Write", sub=True, cwd=wt_real,
                                             file_path=os.path.join(self.wt, "f.py")), MAIN_ENV))

    def test_new_file_in_missing_dir_of_other_worktree(self):
        path = os.path.join(self.wt, "new", "deeper", "f.py")
        out = route.decide(event("Write", sub=True, cwd=self.repo, file_path=path), MAIN_ENV)
        self.assertIsNone(out)
        with tempfile.TemporaryDirectory() as data:
            import brief_files
            brief_files.write_brief(data, "probe", self.wt, "probe")
            out = route.decide(event("Write", sub=True, cwd=self.repo, file_path=path),
                               dict(MAIN_ENV, HERDR_SKILLS_DATA_HOME=data))
            self.assertEqual(reason(out), not_yours_sub(("worker", "probe", os.path.realpath(self.wt)),
                                                        os.path.realpath(self.repo)))

    def test_worker_write_into_real_main_checkout(self):
        out = route.decide(event("Write", cwd=self.wt, file_path=os.path.join(self.repo, "f.py")),
                           dict(WORKER_ENV, HERDR_PW_HOME=self.wt))
        self.assertEqual(reason(out), not_yours_worker(("main-checkout", None, os.path.realpath(self.repo)),
                                                       os.path.realpath(self.repo)))

    def test_outside_git_is_none(self):
        self.assertIsNone(owners.probe(os.path.join(self.tmp, "f.py")))

    def test_git_timeout_allows(self):
        with mock.patch.object(owners.git_cli.subprocess, "run", side_effect=subprocess.TimeoutExpired("git", 2)):
            self.assertIsNone(owners.probe(self.wt))
            out = route.decide(event("Write", sub=True, cwd=self.repo, file_path=os.path.join(self.wt, "f")),
                               MAIN_ENV)
            self.assertIsNone(out)

    def test_missing_git_allows(self):
        with mock.patch.object(owners.git_cli.subprocess, "run", side_effect=FileNotFoundError("git")):
            self.assertIsNone(owners.probe(self.wt))


def agent_fixture(name, **changes):
    import json
    with open(os.path.join(HERE, "fixtures", "hook-inputs", name), encoding="utf-8") as f:
        data = json.load(f)
    data.update(changes)
    return data


class AgentGuardTest(unittest.TestCase):
    """codex and agy workers are held to the worker rules, read from their own hook input."""

    CODEX_TAB = {"name": "w1", "agent": "codex", "home": "/w/a", "pane": "p"}
    AGY_TAB = {"name": "w1", "agent": "agy", "home": "/w/a", "pane": "p"}

    def setUp(self):
        read = mock.patch.object(route.metadata, "tokens", return_value={})
        self.marker = read.start()
        self.addCleanup(read.stop)

    # Exercise the registry fallback unless the caller supplies the worker environment.
    def decide(self, event, agent, tab, env=TAB_ENV):
        return route.decide_agent(event, agent, env, tab, fake_probe, main_of=lambda p: "/r", refs=fake_refs,
                                  name_of=lambda top, env: None)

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
                         WORKER_CREATE)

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
        # no home in the registry and no HERDR_PW_HOME: nothing to judge from
        self.assertIsNone(self.decide(e, "agy", dict(self.AGY_TAB, home=None)))

    def test_agy_home_from_the_variable_first(self):
        e = agent_fixture("agy-pretooluse-edit-file.json", cwd="/x/briefs", workspacePaths=["/x/briefs"])
        e["toolCall"]["args"]["Path"] = "/w/b/f.txt"
        env = dict(WORKER_ENV, HERDR_PW_HOME="/w/b")
        self.assertIsNone(self.decide(e, "agy", self.AGY_TAB, env))                    # the record says /w/a
        self.assertIsNone(self.decide(e, "agy", dict(self.AGY_TAB, home=None), env))
        e["toolCall"]["args"]["Path"] = "/w/a/f.txt"
        self.assertEqual(self.decide(e, "agy", self.AGY_TAB, env)["decision"], "deny")
        # empty: no worktree of its own, so the record's home is where agy's paths resolve
        self.assertEqual(self.decide(e, "agy", self.AGY_TAB, dict(WORKER_ENV, HERDR_PW_HOME=""))["decision"],
                         "deny")

    def test_read_only_tab_uses_the_owner_directory_without_owning_it(self):
        # Agy can start outside git. Codex resolves relative paths against the input cwd.
        patch = "*** Begin Patch\n*** Add File: f.py\n+x\n*** End Patch"
        codex = agent_fixture("codex-pretooluse-apply-patch.json", cwd="/w/a", tool_input={"command": patch})
        agy = agent_fixture("agy-pretooluse-write-file.json", cwd="/x/briefs")
        agy["toolCall"]["args"]["Path"] = "f.py"
        for agent, edit, tab in (("codex", codex, self.CODEX_TAB), ("agy", agy, self.AGY_TAB)):
            for env in (TAB_ENV, dict(TAB_ENV, HERDR_PW_HOME="")):
                with self.subTest(agent=agent, home=env.get("HERDR_PW_HOME")):
                    out = self.decide(edit, agent, dict(tab, mode="tab-of"), env)
                    self.assertIn("/w/a", str(out))
            self.assertIsNone(self.decide(dict(edit, cwd="/w/a"), agent, dict(tab, mode="worktree")))

    def test_read_only_guard_distinguishes_an_unreachable_pane_from_another_session(self):
        codex = agent_fixture("codex-pretooluse-apply-patch.json", cwd="/w/a", session_id="own")
        agy = agent_fixture("agy-pretooluse-write-file.json", conversationId="own")
        agy["toolCall"]["args"]["Path"] = "/w/a/edit"
        env = dict(TAB_ENV, HERDR_PANE_ID="p")
        for worker, edit in ((self.CODEX_TAB, codex), (self.AGY_TAB, agy)):
            agent = worker["agent"]
            tab = dict(worker, mode="tab-of", pane="p")
            with self.subTest(agent=agent), mock.patch.object(route.metadata, "tokens") as read:
                read.side_effect = RuntimeError("herdr_unavailable")
                self.assertIn("/w/a", str(self.decide(edit, agent, tab, env)))
                self.assertIsNone(self.decide(edit, agent, tab, dict(env, HERDR_PANE_ID="other")))
                read.side_effect = None
                read.return_value = {"hpw_live": "nested"}
                self.assertIsNone(self.decide(edit, agent, tab, env))
                read.return_value = {"hpw_live": "own"}
                self.assertIn("/w/a", str(self.decide(edit, agent, tab, env)))

    def test_codex_read_only_patch_from_a_subdirectory(self):
        tab = dict(self.CODEX_TAB, mode="tab-of")
        for env in (TAB_ENV, dict(TAB_ENV, HERDR_PW_HOME="")):
            for path in ("../f.py", "/w/a/f.py"):
                with self.subTest(path=path, home=env.get("HERDR_PW_HOME")):
                    patch = f"*** Begin Patch\n*** Update File: {path}\n@@\n-x\n+y\n*** End Patch"
                    edit = agent_fixture("codex-pretooluse-apply-patch.json", cwd="/w/a/src",
                                         tool_input={"command": patch})
                    self.assertIn("/w/a", reason(self.decide(edit, "codex", tab, env)))
            # An absolute target is still checked when cwd cannot identify the repository.
            self.assertIn("/w/a", reason(self.decide(dict(edit, cwd="/x"), "codex", tab, env)))

    def test_agy_prompt_text_is_not_read(self):
        e = agent_fixture("agy-pretooluse-write-file.json", lastUserInput="write /w/b/f.py and git worktree add ../x -b x")
        e["toolCall"]["args"]["Path"] = "/w/a/a.txt"
        self.assertIsNone(self.decide(e, "agy", self.AGY_TAB))

    def test_only_the_workers_own_agent_and_session(self):
        e = agent_fixture("codex-pretooluse-bash.json", cwd="/w/a", tool_input={"command": "git worktree add ../x -b x"})
        self.assertIsNone(self.decide(e, "codex", dict(self.CODEX_TAB, agent="claude")))
        self.marker.return_value = {"hpw_live": "another"}
        self.assertIsNone(self.decide(e, "codex", self.CODEX_TAB))
        self.assertIsNone(self.decide(e, "codex", None))


class ParsingFixTest(unittest.TestCase):
    def decide(self, command):
        return route.decide(event("Bash", command=command), MAIN_ENV, fake_probe, refs=fake_refs)

    def test_multiline_quote_does_not_hide_a_detached_add(self):
        # Review focus 5
        cmd = 'python3 -c "import os\nprint(1)\n" && git worktree add --detach /tmp/base'
        self.assertIsNone(self.decide(cmd))
        cmd = 'python3 -c "import os\nprint(1)\n" && git worktree add -b x /tmp/base'
        self.assertEqual(reason(self.decide(cmd)), TASK_WORK)

    def test_head_and_ancestry_refs_are_detached(self):
        def refs(repo, name):   # a repository where every name looks like a branch (origin/HEAD exists)
            return True
        for ref in ("HEAD", "main~1", "other^0", "HEAD~2", "main^"):
            with self.subTest(ref=ref):
                self.assertIsNone(route.decide(event("Bash", command=f"git worktree add /tmp/b {ref}"), MAIN_ENV,
                                               fake_probe, refs=refs))


class PostToolUseTest(unittest.TestCase):
    """No PostToolUse answer, even with a handoff block: the block routes itself."""

    DONE = {"status": "completed", "prompt": "fix it", "handbackReport": {"text": "done\n\nHERDR-HANDOFF\nowner: none"}}
    ASYNC = {"isAsync": True, "status": "async_launched", "agentId": "a17c", "description": "probe"}

    def test_agent_and_other_tools_get_nothing(self):
        for tool in ("Agent", "Task", "Bash", "EnterWorktree", "ExitWorktree", "Skill"):
            for resp in (self.DONE, self.ASYNC):
                for sub, env in ((False, MAIN_ENV), (True, MAIN_ENV), (False, WORKER_ENV)):
                    with self.subTest(tool=tool, resp=resp.get("status"), sub=sub, env=bool(env.get("HERDR_PW_WORKER"))):
                        e = event(tool, sub=sub, hook="PostToolUse", prompt="x")
                        e["tool_response"] = resp
                        self.assertIsNone(route.decide(e, env, fake_probe))


class EntryPointTest(unittest.TestCase):
    """Run the installed guard commands with JSON on stdin and decisions on stdout.

    Reloading a script takes effect immediately. User settings and worker settings
    can be older than that script, so exercise the old command lines as well as
    registrations generated for a fresh install. Only the old start notification
    is intentionally silent. No invocation may read the user's real settings.
    """

    def run_route(self, arg, payload, env_extra, data_home):
        env = {k: v for k, v in os.environ.items()
               if k not in ("HERDR_ENV", "HERDR_PW_WORKER", "HERDR_WORKSPACE_ID")}
        env.update(env_extra)
        env["HERDR_SKILLS_DATA_HOME"] = data_home
        r = subprocess.run([_sys.executable, ENTRY, "--agent", "claude", arg], input=payload, capture_output=True,
                           text=True, env=env, timeout=10, check=False)
        self.assertEqual(r.returncode, 0)
        return r.stdout

    def setUp(self):
        self.data = tempfile.mkdtemp()
        self.payload = _json.dumps(event("Bash", command="git worktree add ../x"))

    def tearDown(self):
        subprocess.run(["rm", "-rf", self.data], check=False)

    def test_headless_once_per_main_session(self):
        env = {"HERDR_ENV": "1", "TMPDIR": self.data}

        def run(command, sid="one", sub=False, **extra):
            payload = _json.dumps(dict(event("Bash", sub=sub, command=command), session_id=sid))
            return self.run_route("pre-tool-use", payload, dict(env, **extra), self.data)

        self.assertEqual(run("codex exec", HERDR_ENV="0"), "")
        self.assertEqual(run("codex exec", HERDR_PW_WORKER="w"), "")
        self.assertEqual(run("codex exec", sub=True), "")
        self.assertEqual(run("agy -i"), "")
        self.assertEqual(run("codex exec", sid=""), "")
        self.assertIn("herdr-parallel-worktree", reason(_json.loads(run("codex exec"))))
        self.assertEqual(run("claude -p"), "")
        self.assertIn("deny", run("agy --prompt", sid="two"))
        self.assertFalse(os.path.exists(os.path.join(self.data, "herdr-parallel-worktree", "briefs")))
        self.assertFalse(os.path.exists(os.path.join(self.data, "herdr-pw-dispatch")))

    def test_pre_upgrade_guards(self):
        env = dict(os.environ, HERDR_ENV="1", HERDR_SKILLS_DATA_HOME=self.data)
        cmd = [_sys.executable, "-S", ROUTE_PATH]
        for arg in ("pre-tool-use", "pre-tool-use-write"):
            r = subprocess.run(cmd + [arg], input=self.payload, text=True, capture_output=True, env=env, check=True)
            self.assertIn("deny", r.stdout)
        # A second code path must never add a role or claim the report hook's marker.
        old = subprocess.run(cmd + ["session-start"], input="{}", text=True, capture_output=True, env=env, check=True)
        self.assertEqual(old.stdout, "")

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

        payload = _json.dumps(event("Bash", command="codex exec"))
        self.assertEqual(self.run_route("pre-tool-use", payload, {"HERDR_ENV": "1", "TMPDIR": self.data}, self.data), "")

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

    def test_agent_registration_gets_nothing(self):
        # a stale registration for Agent/Task gets no note
        e = event("Agent", hook="PostToolUse", prompt="x")
        e["tool_response"] = {"status": "completed", "handbackReport": {"text": "HERDR-HANDOFF\nowner: none"}}
        self.assertEqual(self.run_route("post-tool-use", _json.dumps(e), {"HERDR_ENV": "1"}, self.data), "")

    def test_agent_argument_reads_the_registry(self):
        # entry.py --agent agy pre-tool-use, as agy's registered hook runs it: the worker's record gives its home
        home, other = os.path.join(self.data, "home"), os.path.join(self.data, "other")
        g = ["git", "-c", "user.email=t@example.com", "-c", "user.name=t", "-C", home]
        subprocess.run(["git", "init", "-q", home], check=True)
        subprocess.run(g + ["commit", "-q", "--allow-empty", "-m", "i"], check=True)
        # the write goes to another linked worktree of the worker's repository
        subprocess.run(g + ["worktree", "add", "-q", other, "-b", "other"], check=True)
        reg = os.path.join(self.data, "herdr-parallel-worktree")
        os.makedirs(reg, exist_ok=True)
        with open(os.path.join(reg, "agents.json"), "w") as f:
            _json.dump({"w1": {"name": "w1", "agent": "agy", "home": home, "pane": "p"}}, f)
        e = agent_fixture("agy-pretooluse-write-file.json")
        e["toolCall"]["args"]["Path"] = os.path.join(other, "f.txt")
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERDR_")}
        env.update(HERDR_ENV="1", HERDR_PW_WORKER="w1", HERDR_SKILLS_DATA_HOME=self.data, HERDR_PANE_ID="p",
                   PATH=fake_herdr.install(self.data) + os.pathsep + os.environ["PATH"], FAKE_HERDR_DIR=self.data)
        r = subprocess.run([_sys.executable, ENTRY, "--agent", "agy", "pre-tool-use"], input=_json.dumps(e),
                           capture_output=True, text=True, env=env, timeout=10, check=False)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(_json.loads(r.stdout)["decision"], "deny")
        env["HERDR_PW_WORKER"] = "nobody"   # not a recorded worker of this agent: nothing
        r = subprocess.run([_sys.executable, ENTRY, "--agent", "agy", "pre-tool-use"], input=_json.dumps(e),
                           capture_output=True, text=True, env=env, timeout=10, check=False)
        self.assertEqual(r.stdout, "")


class HomeVariableTest(unittest.TestCase):
    """HERDR_PW_HOME is the worker's own worktree: set, empty (a tab beside another worker's worktree, the reviewer
    in the implementer's) or absent (look up the recorded worker)."""
    NAMES = {"/w/a": "p-impl", "/w/b": "b"}

    def setUp(self):
        # Keep writes without a home variable away from the user's agents.json.
        data = mock.patch.dict(os.environ, HERDR_SKILLS_DATA_HOME=NO_DATA)
        data.start()
        self.addCleanup(data.stop)
        marker = mock.patch.object(route.metadata, "tokens", return_value={"hpw_live": "s"})
        marker.start()
        self.addCleanup(marker.stop)

    def test_directory_worker_owns_the_recorded_checkout_even_after_cd(self):
        tab = {"name": "writer", "agent": "claude", "pane": "p", "mode": "dir", "home": "/r/.ignored/task"}
        with mock.patch.object(route.tabs, "get", return_value=tab):
            self.assertIsNone(self.write("writer", "/r/result.md"))
            self.assertIsNone(self.write("writer", "result.md", cwd=tab["home"]))
            self.assertIn("/w/a", reason(self.write("writer", "result.md", cwd="/w/a")))
            self.assertIn("/r", reason(self.write("writer", "/r/result.md", home="")))
            self.assertIsNotNone(decide_fake(event("Edit", sub=True, cwd="/w/a", file_path="x"), MAIN_ENV, self.NAMES))

    def test_directory_in_an_unclaimed_linked_checkout_owns_the_checkout(self):
        tab = {"name": "writer", "agent": "claude", "pane": "p", "mode": "dir", "home": "/w/b/task"}
        with mock.patch.object(route.tabs, "get", return_value=tab):
            self.assertIsNone(self.write("writer", "/w/b/result.md", cwd="/r", names={}))
            self.assertIn("/r", reason(self.write("writer", "result.md", cwd="/r")))
            tab["mode"] = "tab-of"
            self.assertIsNotNone(self.write("writer", "/w/b/result.md"))

    def test_directory_inside_another_workers_checkout_grants_only_that_directory(self):
        tab = {"name": "writer", "agent": "claude", "pane": "p", "mode": "dir", "home": "/w/b/.ignored/task"}
        with mock.patch.object(route.tabs, "get", return_value=tab):
            self.assertIsNone(self.write("writer", "result.md", cwd=tab["home"]))
            for path in ("../../tracked.py", "/w/b/tracked.py", "/w/b/.ignored/task-other/x"):
                with self.subTest(path=path):
                    self.assertEqual(reason(self.write("writer", path, cwd=tab["home"])),
                                     not_yours_worker(("worker", "b", "/w/b"), "/r"))

    @staticmethod
    def env(name, home=None):
        env = {"HERDR_ENV": "1", "HERDR_PW_WORKER": name, "HERDR_SKILLS_DATA_HOME": NO_DATA}
        return env if home is None else dict(env, HERDR_PW_HOME=home)

    def write(self, name, path, home=None, **kw):
        """A Write by worker `name` with HERDR_PW_HOME `home`; `sub`, `cwd` (default /w/a) and `names` go along."""
        e = event("Write", sub=kw.get("sub", False), cwd=kw.get("cwd", "/w/a"), file_path=path)
        return decide_fake(e, dict(self.env(name, home), HERDR_PANE_ID="p"), kw.get("names", self.NAMES))

    def test_own_home_writes_its_worktree_and_nothing_else_in_git(self):
        self.assertIsNone(self.write("p-impl", "/w/a/x.py", home="/w/a"))
        self.assertEqual(reason(self.write("p-impl", "/w/b/x.py", home="/w/a")),
                         not_yours_worker(("worker", "b", "/w/b"), "/r"))
        self.assertEqual(reason(self.write("p-impl", "/r/x.py", home="/w/a")),
                         not_yours_worker(("main-checkout", None, "/r"), "/r"))

    def test_home_is_the_variable_not_the_cwd(self):
        # a worker whose shell moved into another worktree still owns only its home
        self.assertIsNone(self.write("b", "/w/b/x.py", home="/w/b", cwd="/w/a"))
        self.assertEqual(reason(self.write("b", "/w/a/x.py", home="/w/b", cwd="/w/a")),
                         not_yours_worker(("worker", "p-impl", "/w/a"), "/r"))

    def test_empty_home_cannot_write_the_worktree_it_runs_in(self):
        self.assertEqual(reason(self.write("p-rev", "/w/a/x.py", home="")),
                         not_yours_worker(("worker", "p-impl", "/w/a"), "/r"))
        self.assertEqual(reason(self.write("p-rev", "/w/a/x.py", home="", sub=True)),
                         not_yours_sub(("worker", "p-impl", "/w/a"), "/r"))
        # no brief names the worktree: still not the reviewer's
        self.assertEqual(reason(self.write("p-rev", "/w/a/x.py", home="", names={})),
                         not_yours_worker(("none", None, "/w/a"), "/r"))

    def test_claude_worker_owns_only_its_recorded_worktree(self):
        tab = {"name": "b", "agent": "claude", "mode": "worktree", "home": "/w/b", "pane": "p"}
        with mock.patch.object(route.tabs, "get", return_value=tab):
            self.assertIsNone(self.write("b", "/w/b/x.py", cwd="/w/a"))
            self.assertIsNone(self.write("b", "x.py", cwd="/w/b", sub=True))
            self.assertIsNotNone(self.write("b", "x.py", cwd="/w/a"))
            self.assertIsNotNone(self.write("b", "x.py", cwd="/w/b", home=""))

    def test_before_session_start_only_the_recorded_pane_can_use_the_home(self):
        edit = event("Write", cwd="/w/b", file_path="result.md")
        for mode in ("worktree", "dir"):
            tab = {"name": "b", "agent": "claude", "mode": mode, "home": "/w/b", "pane": "new"}
            with self.subTest(mode=mode), mock.patch.object(route.tabs, "get", return_value=tab), mock.patch.object(
                    route.metadata, "tokens", return_value={}):
                current = dict(self.env("b"), HERDR_PANE_ID="new")
                stale = dict(self.env("b"), HERDR_PANE_ID="old")
                self.assertIsNone(decide_fake(edit, current, self.NAMES))
                self.assertIn("/w/b", reason(decide_fake(edit, stale, self.NAMES)))
                self.assertIsNotNone(decide_fake(edit, self.env("b"), self.NAMES))
                # Once the marker arrives, the recorded session must match even in the same pane.
                route.metadata.tokens.return_value = {"hpw_live": "another-session"}
                self.assertIsNotNone(decide_fake(edit, current, self.NAMES))

    def test_wrong_record_cannot_grant_the_current_worktree(self):
        tab = {"name": "b", "agent": "claude", "mode": "worktree", "home": "/w/b", "pane": "p"}
        for change in ({"name": "other"}, {"agent": "codex"}, {"pane": "old"}, {"mode": "tab-of"},
                       {"home": None}):
            with self.subTest(change=change), mock.patch.object(route.tabs, "get", return_value=dict(tab, **change)):
                self.assertIn("/w/b", reason(self.write("b", "x.py", cwd="/w/b")))

    def test_absent_home_does_not_grant_ownership(self):
        # Even a matching worker name cannot establish the session's write area.
        # A read-only tab can share both the owner's cwd and its repository.
        self.assertEqual(reason(self.write("b", "x.py", cwd="/w/b")),
                         not_yours_worker(("worker", "b", "/w/b"), "/r"))

    def test_the_owner_is_looked_up_only_on_a_deny(self):
        def name_of(top, env):
            raise AssertionError("looked up on the allow path")
        e = event("Write", cwd="/w/a", file_path="/w/a/x.py")
        self.assertIsNone(route.decide(e, self.env("p-impl", "/w/a"), fake_probe, main_of=lambda p: "/r",
                                       name_of=name_of))

    def test_the_writers_repository_is_its_homes_not_its_cwds(self):
        # a worker whose shell moved into another repository: that repository is not checked
        e = event("Write", cwd="/o", file_path="/o/x.py")
        self.assertIsNone(decide_fake(e, self.env("p-impl", "/w/a")))
        self.assertEqual(reason(decide_fake(dict(e, tool_input={"file_path": "/r/x.py"}), self.env("p-impl", "/w/a"))),
                         not_yours_worker(("main-checkout", None, "/r"), "/r"))

    def test_paths_outside_git_pass_for_every_home(self):
        # an --outside path, the briefs folder, a scratch file
        for path in ("/x/data/results/p-rev.md", "/x/briefs/plan/verdict.md", "/x/scratch/n.txt"):
            for home in ("/w/a", "", None):
                with self.subTest(path=path, home=home):
                    self.assertIsNone(self.write("p-rev", path, home=home))


class RuleMatrixTest(unittest.TestCase):
    """Every tool call the hooks could judge, for every caller, cell by cell."""
    RULES = {
        "Bash worktree add": lambda sub, cwd: event("Bash", sub=sub, cwd=cwd, command="git worktree add ../x -b x"),
        "EnterWorktree": lambda sub, cwd: event("EnterWorktree", sub=sub, cwd=cwd),
        "Agent worktree": lambda sub, cwd: event("Agent", sub=sub, cwd=cwd, prompt="p", isolation="worktree"),
        "Write": lambda sub, cwd: event("Write", sub=sub, cwd=cwd, file_path="/w/b/f.py"),
        "Bash cd": lambda sub, cwd: event("Bash", sub=sub, cwd=cwd, command="cd /w/b && make"),
        "PostToolUse Agent": lambda sub, cwd: dict(event("Agent", sub=sub, cwd=cwd, hook="PostToolUse", prompt="p"),
                                    tool_response={"handbackReport": {"text": "HERDR-HANDOFF\nowner: none"}}),
    }
    ACTORS = {"main": (False, "/r", MAIN_ENV), "sub": (True, "/r", MAIN_ENV),
              "worker": (False, "/w/a", WORKER_ENV), "worker-sub": (True, "/w/a", WORKER_ENV)}
    #          main     sub    worker    worker-sub
    TABLE = {
        "Bash worktree add": ("TASK_WORK", "SUB", "WORKER", "SUB"),
        "EnterWorktree": (None, "SUB", "WORKER", "SUB"),        # the main session's EnterWorktree goes through
        "Agent worktree": ("TASK_WORK", "SUB", "WORKER", "SUB"),
        "Write": (None, None, "WORKER_WRITE", "SUB"),
        "Bash cd": (None, None, None, None),   # Bash is not read for write targets
        "PostToolUse Agent": (None, None, None, None),   # a handoff in a reply gets no note
    }

    @staticmethod
    def outcome(out):
        if out is None:
            return None
        hso = out["hookSpecificOutput"]
        own = ("none", None, "/w/b")
        return {TASK_WORK: "TASK_WORK",
                SUB_CREATE: "SUB", not_yours_sub(own): "SUB",
                not_yours_sub(own, "/r"): "SUB",
                WORKER_CREATE: "WORKER",
                not_yours_worker(own): "WORKER_WRITE"}.get(hso.get("permissionDecisionReason"), "OTHER")

    def test_every_cell(self):
        for rule, expected in self.TABLE.items():
            for (who, (sub, cwd, env)), want in zip(self.ACTORS.items(), expected):
                with self.subTest(rule=rule, caller=who):
                    got = self.outcome(route.decide(self.RULES[rule](sub, cwd), env, fake_probe))
                    self.assertEqual(got, want)


class DataAndFailedProbeTest(unittest.TestCase):
    """Quoted or heredoc text is not a command; a failed probe allows."""

    def test_worktree_add_inside_quotes_is_not_a_command(self):
        for cmd in ('git commit -m "fix; git worktree add docs"',
                    "echo 'a | git worktree add b'",
                    "python3 - <<'EOF'\nprint(\"echo hi && git worktree add x\")\nEOF",
                    "cat <<EOF > notes.md\ngit worktree add ../x\nEOF"):
            with self.subTest(cmd=cmd):
                self.assertIsNone(route.decide(event("Bash", command=cmd), MAIN_ENV, fake_probe))

    def test_commands_after_a_heredoc_still_count(self):
        cmd = "cat <<'EOF' > notes.md\nhello\nEOF\ngit worktree add ../x"
        self.assertEqual(reason(route.decide(event("Bash", command=cmd), MAIN_ENV, fake_probe)), TASK_WORK)

    def test_quoted_global_option_with_space_is_still_creation(self):
        for cmd in ('git -C "/Users/x/my repo" worktree add ../wt -b t',
                    "git -C '/Users/x/my repo' worktree add ../wt -b t"):
            with self.subTest(cmd=cmd):
                self.assertEqual(reason(route.decide(event("Bash", command=cmd), MAIN_ENV, fake_probe)),
                                 TASK_WORK)

    def test_failed_probe_of_cwd_allows(self):
        def probe(path):   # the target resolves, the session's own directory does not (timeout, deleted cwd)
            return fake_probe(path) if path.startswith("/w/b") else None
        self.assertIsNone(route.decide(event("Write", sub=True, cwd="/w/a", file_path="/w/b/f.py"), MAIN_ENV, probe))


class WriteOwnerMatrixTest(unittest.TestCase):
    """All 20 cells of writer x owner of the written file, exact messages."""
    NAMES = {"/w/b": "b"}
    WORKER, MAIN_CO, NONE = ("worker", "b", "/w/b"), ("main-checkout", None, "/r"), ("none", None, "/w/c")
    WRITERS = {"main": (False, "/r", MAIN_ENV), "sub": (True, "/r", MAIN_ENV),
               "worker": (False, "/w/a", WORKER_ENV), "worker-sub": (True, "/w/a", WORKER_ENV)}

    def expected(self, who, target):
        def sub_deny(own):
            return not_yours_sub(own, "/r")

        def wk_deny(own):
            return not_yours_worker(own, "/r")

        table = {
            "main":       {"home": None, "worker": None, "main": None, "none": None, "out": None},
            "sub":        {"home": None, "worker": sub_deny(self.WORKER), "main": None,
                           "none": None, "out": None},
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
                        out = decide_fake(event(tool, sub=sub, cwd=cwd, **{key: path}), env, self.NAMES)
                        want = self.expected(who, target)
                        self.assertEqual(None if out is None else reason(out), want)

    def test_relative_path_resolves_against_cwd(self):
        out = decide_fake(event("Edit", cwd="/w/a", file_path="../b/f.py"), WORKER_ENV, self.NAMES)
        self.assertEqual(reason(out), not_yours_worker(self.WORKER, "/r"))


class OtherRepositoryTest(unittest.TestCase):
    """The write guard does not check another repository: a worker's write there passes, its own main checkout
    stays denied, and paths outside git stay free."""

    def run_it(self, path, env=WORKER_ENV, sub=False):
        e = event("Write", sub=sub, cwd="/w/b", file_path=path)
        return route.decide(e, env, fake_probe, main_of=lambda p: "/r")

    def test_other_repository_and_outside_git_pass(self):
        for env, sub in ((WORKER_ENV, False), (WORKER_ENV, True), (MAIN_ENV, False), (MAIN_ENV, True)):
            with self.subTest(worker=bool(env.get("HERDR_PW_WORKER")), sub=sub):
                self.assertIsNone(self.run_it("/o/f", env, sub))
                self.assertIsNone(self.run_it("/x/f", env, sub))

    def test_own_main_checkout_still_denied(self):
        self.assertEqual(reason(self.run_it("/r/f")), not_yours_worker(("main-checkout", None, "/r"), "/r"))


class EntryInputTest(unittest.TestCase):
    """The shared matcher must still handle dispatch and malformed input."""

    def run_entry(self, payload):
        env = dict(os.environ, HERDR_ENV="1", HERDR_SKILLS_DATA_HOME=NO_DATA, HERDR_PW_WORKER="")
        cmd = [_sys.executable, "-S", ENTRY, "--agent", "claude", "pre-tool-use"]
        r = subprocess.run(cmd, input=payload, capture_output=True, text=True, env=env, timeout=30, check=False)
        self.assertEqual(r.returncode, 0)
        return r.stdout

    def test_main_dispatch(self):
        payload = _json.dumps(event("Agent", prompt="x", isolation="worktree"))
        self.assertIn("deny", self.run_entry(payload))

    def test_empty_or_broken_input(self):
        for payload in ("", "\x00\xff not json"):
            self.assertEqual(self.run_entry(payload), "")


class RemovedArgsTest(unittest.TestCase):
    """A registration naming an argument entry.py does not have exits silently."""
    def test_removed_arguments_exit_silently(self):
        cases = {"post-tool-use": _json.dumps(event("Skill", hook="PostToolUse", skill="other:dispatch")),
                 "post-tool-use-bash": _json.dumps(event("Bash", sub=True, hook="PostToolUse", command="ls")),
                 "post-tool-use-failure": _json.dumps(event("Bash", sub=True, hook="PostToolUseFailure", command="ls")),
                 "user-prompt-submit": _json.dumps({"hook_event_name": "UserPromptSubmit",
                                                    "prompt": "/superpowers:subagent-driven-development"})}
        for arg, payload in cases.items():
            with self.subTest(arg=arg):
                r = subprocess.run([_sys.executable, "-S", ENTRY, "--agent", "claude", arg],
                                   input=payload,
                                   capture_output=True, text=True, timeout=10,
                                   env=dict({k: v for k, v in os.environ.items() if k != "HERDR_PW_WORKER"},
                                            HERDR_ENV="1", HERDR_SKILLS_DATA_HOME=NO_DATA), check=False)
                self.assertEqual((r.returncode, r.stdout), (0, ""))


class NestedWorktreeTest(unittest.TestCase):
    """Worker worktrees inside the main checkout (`.worktrees/`, a layout SKILL.md names) are guarded like any other
    worktree, through the real decide() path."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = os.path.realpath(tempfile.mkdtemp())
        cls.repo = os.path.join(cls.tmp, "repo")
        cls.wa = os.path.join(cls.repo, ".worktrees", "a")       # worker `a`: a brief names it
        cls.wb = os.path.join(cls.repo, ".worktrees", "b")       # a linked worktree no brief names
        g = ["git", "-c", "user.email=t@example.com", "-c", "user.name=t"]
        subprocess.run(["git", "init", "-q", cls.repo], check=True)
        subprocess.run(g + ["-C", cls.repo, "commit", "-q", "--allow-empty", "-m", "i"], check=True)
        for path, branch in ((cls.wa, "a"), (cls.wb, "b")):
            subprocess.run(["git", "-C", cls.repo, "worktree", "add", "-q", path, "-b", branch], check=True)
        briefs = os.path.join(cls.tmp, "data", "herdr-parallel-worktree", "briefs")
        os.makedirs(briefs)
        with open(os.path.join(briefs, "a-1.md"), "w") as f:
            f.write(f"# [a] Do a\n\n## Environment\n\n- Worktree: `{cls.wa}` (branch `a`)\n- Worker: `a`\n")
        cls.main_env = dict(MAIN_ENV, HERDR_SKILLS_DATA_HOME=os.path.join(cls.tmp, "data"))

    @classmethod
    def tearDownClass(cls):
        subprocess.run(["rm", "-rf", cls.tmp], check=False)

    def test_directory_worker_scope_follows_the_brief_path(self):
        import brief_files
        folder = os.path.join(self.wb, ".ignored", "task")
        os.makedirs(folder, exist_ok=True)
        for form in ("absent", "path-only", "full", "reused-tab-name"):
            with self.subTest(form=form), tempfile.TemporaryDirectory() as data:
                env = dict(MAIN_ENV, HERDR_SKILLS_DATA_HOME=data, HERDR_PW_WORKER="reviewer", HERDR_PANE_ID="p")
                tab = {"name": "reviewer", "agent": "claude", "mode": "dir", "pane": "p", "home": folder}
                if form == "path-only":
                    brief_files.write_brief(data, "unused", self.wb, None, worker_line=False, title=False)
                if form in ("full", "reused-tab-name"):
                    brief_files.write_brief(data, "owner", self.wb, "b", mtime=1)
                if form == "reused-tab-name":
                    # The tab ended. Its brief remains, but the new directory worker replaced its registry entry.
                    brief_files.write_brief(data, "reviewer", self.wb, "b", mtime=2)
                with mock.patch.dict(os.environ, env), mock.patch.object(route.metadata, "tokens", return_value={}):
                    route.tabs.record(tab)
                    lookup = mock.Mock(wraps=owners.owner_name)
                    edit = event("Edit", cwd=folder, file_path="result.md")
                    self.assertIsNone(route.decide(edit, env, name_of=lookup))
                    lookup.assert_not_called()
                    edit["tool_input"]["file_path"] = "../../tracked.py"
                    out = route.decide(edit, env, name_of=lookup)
                    if form == "absent":
                        self.assertIsNone(out)
                        lookup.assert_not_called()
                    else:
                        lookup.assert_called_once_with(self.wb, env)
                        owner = {"path-only": None, "full": "owner", "reused-tab-name": "reviewer"}[form]
                        expected = ("worker" if owner else "none", owner, self.wb)
                        self.assertEqual(reason(out), not_yours_worker(expected, self.repo))

    def test_r4_subagent_write_into_a_nested_worker_worktree_is_denied(self):
        out = route.decide(event("Write", sub=True, cwd=self.repo, file_path=os.path.join(self.wa, "f.py")),
                           self.main_env)
        self.assertEqual(reason(out), not_yours_sub(("worker", "a", self.wa), self.repo))

    def test_subagent_edit_from_inside_each_checkout(self):
        # The relative target follows cwd. Only a brief naming the checkout should block the edit.
        edit = event("Edit", sub=True, cwd=self.wa, file_path="f.py")
        self.assertEqual(reason(route.decide(edit, self.main_env)), not_yours_sub(("worker", "a", self.wa), self.repo))
        # The second linked checkout has no brief, so the orchestrator may use it.
        self.assertIsNone(route.decide(dict(edit, cwd=self.wb), self.main_env))
        self.assertIsNone(route.decide(dict(edit, cwd=self.repo), self.main_env))

    def test_r4_nested_unrecorded_worktree_belongs_to_orchestrator(self):
        out = route.decide(event("Edit", sub=True, cwd=self.repo, file_path=os.path.join(self.wb, "x", "f.py")),
                           self.main_env)
        self.assertIsNone(out)
        worker = dict(self.main_env, HERDR_PW_WORKER="a", HERDR_PW_HOME=self.wa)
        out = route.decide(event("Edit", cwd=self.wa, file_path=os.path.join(self.wb, "f.py")), worker)
        self.assertEqual(reason(out), not_yours_worker(("none", None, self.wb), self.repo))

    def test_named_worktree_stays_protected_off_its_branch(self):
        path = os.path.join(self.wa, "f.py")
        for checkout in (["--detach"], ["-b", "other"]):
            subprocess.run(["git", "-C", self.wa, "checkout", "-q", *checkout], check=True)
            try:
                for sub, cwd, env, worker in (
                    (True, self.repo, self.main_env, False),
                    (False, self.wb, dict(self.main_env, HERDR_PW_WORKER="b"), True),
                    (False, self.wa, dict(self.main_env, HERDR_PW_WORKER="a-rev", HERDR_PW_HOME=""), True),
                ):
                    with self.subTest(checkout=checkout, worker=worker, cwd=cwd):
                        out = route.decide(event("Write", sub=sub, cwd=cwd, file_path=path), env)
                        self.assertEqual(reason(out), not_yours(("worker", "a", self.wa), worker, self.repo))
                        self.assertIn("(owner: worker a)", reason(out))
                        self.assertIn("\nowner: a\n", reason(out))
            finally:
                subprocess.run(["git", "-C", self.wa, "checkout", "-q", "a"], check=True)

    def test_r4_plain_home_write_still_allowed(self):
        self.assertIsNone(route.decide(event("Write", sub=True, cwd=self.repo,
                                             file_path=os.path.join(self.repo, "src", "f.py")), self.main_env))
        # a worker inside .worktrees writing its own tree
        self.assertIsNone(route.decide(event("Write", cwd=self.wa, file_path=os.path.join(self.wa, "g.py")),
                                       dict(self.main_env, HERDR_PW_WORKER="a", HERDR_PW_HOME=self.wa)))

    def test_handoff_repo_is_filled_for_a_worker_owner(self):
        # the block must name the worker's repository, not the worktree a subagent would copy from the message
        out = route.decide(event("Write", sub=True, cwd=self.repo, file_path=os.path.join(self.wa, "f.py")),
                           self.main_env)
        self.assertIn(f"\nrepo: {self.repo}\n", reason(out))


class FirstDispatchTest(unittest.TestCase):
    DRAFT = "/d/briefs/dispatch-s-1.md"
    AGENT = {"subagent_type": "general-purpose", "description": "Task 3", "prompt": "Implement Task 3"}

    def run_decide(self, e, env=MAIN_ENV, saved=None, draft=DRAFT):
        saved = set() if saved is None else saved

        class Store:
            def seen(self, sid):
                return sid in saved

            def mark(self, sid):
                saved.add(sid)

        return route.decide(e, env, fake_probe, store=Store(), save=lambda *a, **k: draft), saved

    def test_first_task_dispatch_is_stopped_once(self):
        for cwd in ("/r", "/outside"):
            with self.subTest(cwd=cwd):
                dispatch = event("Agent", cwd=cwd, **self.AGENT)
                out, saved = self.run_decide(dispatch)
                self.assertEqual(reason(out), route.deny_task_work(self.DRAFT))
                self.assertIn(self.DRAFT, reason(out))
                again, _ = self.run_decide(dispatch, saved=saved)
                self.assertIsNone(again)

    def test_linked_worktree_passes_without_marking(self):
        out, saved = self.run_decide(event("Agent", cwd="/w/a", **self.AGENT))
        self.assertIsNone(out)
        self.assertEqual(saved, set())

    def test_saved_draft_keeps_the_prompt_verbatim(self):
        prompt = "Line one `code`\nuse $VAR and ${HOME}\n\n  indented \\ end"
        with tempfile.TemporaryDirectory() as tmp:
            path = route.save_draft({"HERDR_SKILLS_DATA_HOME": tmp}, "abcdef123456",
                                    {"subagent_type": "general-purpose", "model": "opus", "description": "Task 3",
                                         "prompt": prompt})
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
                 (event("Agent", sub=True, **self.AGENT), MAIN_ENV)]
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
        self.assertEqual(reason(out), TASK_WORK)
        self.assertEqual(saved, set())

    def test_store_survives_bad_dir(self):
        store = route.DispatchStore("/nonexistent/x")
        self.assertFalse(store.seen("s"))
        store.mark("s")
        self.assertFalse(store.seen("s"))


class RemovedSkillNoteTest(unittest.TestCase):
    def test_no_skill_specific_routing(self):
        for name in ("DISPATCH_SKILLS", "GUIDE", "note_dispatch_skill"):
            self.assertFalse(hasattr(route, name), name)
        for skill in ("other:dispatch", "superpowers:subagent-driven-development"):
            for sub, env in ((False, MAIN_ENV), (True, MAIN_ENV), (False, WORKER_ENV)):
                with self.subTest(skill=skill, sub=sub, env=env):
                    self.assertIsNone(route.decide(event("Skill", sub=sub, hook="PostToolUse", skill=skill),
                                                   env, fake_probe))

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
