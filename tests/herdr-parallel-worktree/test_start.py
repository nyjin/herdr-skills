"""Tests for scripts/start.py against fake_herdr.py, with a throwaway git repository and a temporary DATA_DIR
and agy settings file. No agent runs and nothing touches the user's herdr or agy settings.
Run from the repo root: python3 -m unittest discover -s tests/herdr-parallel-worktree -v
"""
import io
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from skill_paths import SKILL_DIR
from start_fixture import START, StartFixture
from test_finalize import NO_BRANCH_TAIL, READ_ONLY_TAIL, TAIL

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(SKILL_DIR, "scripts")
import fake_herdr
from hpw.start import agents, start


class GitLaunchFailureTests(unittest.TestCase):
    @patch.object(start.git_cli, "run", return_value=(None, "", "cannot launch git"))
    def test_outside_git_stops_on_launch_failure(self, run):
        with self.assertRaisesRegex(start.Failed, "cannot launch git"):
            start.outside_git("/repo")

    @patch.object(start.git_cli, "run")
    def test_symbolic_ref_launch_failure_stops_source_resolution(self, run):
        args = SimpleNamespace(root="/repo", existing=False, base="HEAD")
        run.side_effect = [(0, "abc", ""), (None, "", "cannot launch git")]
        with self.assertRaisesRegex(start.Failed, "cannot launch git"):
            start.resolve_source(args)

    @patch.object(start.git_cli, "run")
    def test_tip_launch_failure_stops_source_resolution(self, run):
        args = SimpleNamespace(root="/repo", existing=False, base="HEAD")
        run.side_effect = [(0, "abc", ""), (0, "topic", ""), (None, "", "cannot launch git")]
        with self.assertRaisesRegex(start.Failed, "cannot launch git"):
            start.resolve_source(args)


class StartTest(StartFixture):
    def test_marker_can_arrive_after_the_first_read(self):
        args = SimpleNamespace(name="w", replace=False)
        state = SimpleNamespace(pane={"pane": "p"})
        with patch.object(start, "mark_launch"), patch.object(start, "start_agent", return_value=("idle", None)), \
             patch.object(start, "visible_dialog", return_value=None), patch.object(start.metadata, "workers", return_value=[]), \
             patch.object(start.metadata, "tokens", side_effect=[{}, {"hpw_live": "ok"}]) as read, \
             patch.object(start.time, "sleep"), patch.dict(os.environ, HERDR_PW_MARKER_MS="20000"):
            state.agent = "claude"
            start.launch(args, state, [])
        self.assertEqual((read.call_count, state.hooks_live), (2, True))

    def test_start_reserves_a_cursor_and_first_save_uses_the_launch_source(self):
        out, _ = self.start("allocated")
        worker = self.workers()["allocated"]
        self.assertEqual(worker["cursor"], {})
        with patch.dict(os.environ, self.env, clear=True):
            saved = start.metadata.save_cursor(worker, {"seq": 1})
        self.assertTrue(saved)
        updates = self.calls("pane", "report-metadata")
        self.assertIn("hpw_cursor=-", updates[0])
        self.assertEqual(updates[0][4], updates[-1][4])
        self.assertEqual(worker["pane"], out["pane"])

    def test_launch_facts(self):
        from hpw.state import owners

        for name, args, mode in (("a", [], "worktree"), ("b", ["--dir", self.tmp], "dir"),
                                 ("c", ["--tab-of", "a"], "tab-of"), ("a", ["--replace"], "worktree")):
            with self.subTest(name=name, mode=mode):
                out, brief = self.start(name, *args, worktree=not args, env={"HERDR_PANE_ID": "w0:p1"})
                fields = owners.read_brief(brief, include_tabs=True)
                self.assertEqual((fields["name"], fields["agent"], fields["mode"]), (name, "claude", mode))
                calls = self.calls()
                mark = ["pane", "report-metadata", out["pane"], "--source", "herdr-pw", "--token", f"hpw_name={name}",
                        "--token", f"hpw_launch={mode} claude - -", "--token", "hpw_orchestrator=w0:p1",
                        "--token", "hpw_cursor=-"]
                self.assertLess(calls.index(mark), calls.index(self.calls("agent", "start")[-1]))
                tab = self.calls("tab", "create")[-1]
                env = [value for value in tab if value.startswith("HERDR_PW_")]
                expected = [f"HERDR_PW_WORKER={name}", "HERDR_PW_AGENT=claude", f"HERDR_PW_DIR={out['home']}"]
                if mode != "dir":
                    expected.append("HERDR_PW_HOME=" + (out["home"] if mode == "worktree" else ""))
                self.assertCountEqual(env, expected)

    def test_token_limit_stops_launch(self):
        # Refuse the initial write while letting the fake process any cleanup.
        binary = os.path.join(self.tmp, "bin", "herdr")
        os.rename(binary, binary + ".fake")
        with open(binary, "w") as f:
            f.write("""#!/bin/sh
if [ "$2" = report-metadata ] && [ "$6" = --token ]; then
    echo '{"error":{"code":"metadata_token_limit"}}' >&2
    exit 1
fi
exec "$0.fake" "$@"
""")
        os.chmod(binary, 0o755)
        self.start("full", expect=1, error="metadata_token_limit")
        self.assertEqual(self.calls("agent", "start"), [])

    def test_root_outside_git_names_the_directory(self):
        directory = os.path.join(self.tmp, "outside git")
        os.mkdir(directory)
        self.start("plain", "--root", directory, expect=1, error=f"not a git repository: {directory}")

    def test_preflight_writes_nothing(self):
        from pathlib import Path

        os.makedirs(os.path.join(self.repo, ".worktrees", "busy", "x"))
        _, brief = self.start("busy", expect=1, error="already exists")
        self.assertNotIn("## Environment", Path(brief).read_text())

    def test_worktree_worker_starts_and_is_identified_by_its_pane(self):
        self.config({"agents": {"claude": {"model": "opus", "effort": "medium"}}})
        out, brief = self.start("a")
        wt = os.path.join(self.repo, ".worktrees", "a")
        self.assert_closing(brief, TAIL)
        self.assertEqual((out["mode"], out["home"], out["branch"], out["status"]), ("worktree", wt, "b-a", "working"))
        cfg = {"agents": {"claude": {"args": ["--permission-mode", "auto"], "model": "opus", "effort": "medium"}}}
        line = f"[a] Task a. Read the brief at {brief} and follow it."
        start = self.calls("agent", "start")
        self.assertEqual(len(start), 1)
        self.assertEqual(start[0][:7], ["agent", "start", "a", "--kind", "claude", "--pane", out["pane"]])
        settings = agents.claude_settings()
        self.assertEqual(start[0][start[0].index("--") + 1:], agents.agent_argv("claude", cfg, line,
                                                                                 settings=settings))
        self.assertIn("hpw_orchestrator=-", self.calls("pane", "report-metadata")[0])
        self.assertIn("hpw_launch=worktree claude medium opus", self.calls("pane", "report-metadata")[0])
        run = self.runs("a")[0]
        self.assertEqual((run["state"], run["summary"], run["worktree"], run["placement"], run["pane"]),
                         ("open", "Task", wt, "workspace", out["pane"]))
        self.assertEqual(run["base"], subprocess.run(["git", "-C", self.repo, "rev-parse", "HEAD"], env=self.env,
                                                     capture_output=True, text=True, check=False).stdout.strip())
        self.assertEqual(run["from_branch"], "main")   # --base HEAD went to herdr as the branch's name
        self.assertEqual(self.calls("worktree", "create")[0][self.calls("worktree", "create")[0].index("--base") + 1],
                         "main")
        self.assertNotIn("recorded", out)
        tab = self.workers()["a"]
        self.assertEqual((tab["agent"], tab["model"], tab["effort"], tab["mode"], tab["home"], tab["pane"]),
                         ("claude", "opus", "medium", "worktree", wt, out["pane"]))
        with open(brief) as f:
            self.assertIn(f"- Worktree: `{wt}` (branch `b-a`)\n- Repository: `{self.repo}`\n- Worker: `a`\n", f.read())
        self.assertIn(f"HERDR_PW_HOME={wt}", self.calls("tab", "create")[0])

    def test_herdr_repository_trust_refusal_is_reported(self):
        brief = self.brief("untrusted")
        env = dict(self.env, FAKE_HERDR_CREATE_ERROR="repository ownership is untrusted")
        result = subprocess.run([sys.executable, START, "--name", "untrusted", "--summary", "Task",
                                 "--brief", brief, "--root", self.repo, "--branch", "b-untrusted",
                                 "--base", "HEAD"], env=env, capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 1)
        self.assertIn("repository ownership is untrusted", result.stderr)
        self.assertEqual(self.calls("agent", "start"), [])

    def test_integration_guidance_for_the_selected_agent(self):
        status = ("claude: current (v11) (/hooks)\ncodex: not installed (/hooks)\n"
                  "antigravity-cli: outdated (v3 < v4) (/hooks)")
        env = {"FAKE_HERDR_INTEGRATION": status}
        current, _ = self.start("current", env=env)
        self.assertNotIn("integration", current)
        missing, _ = self.start("missing", "--agent", "codex", env=env)
        self.assertEqual(missing["integration"], {"status": "missing", "install": "herdr integration install codex"})
        old, _ = self.start("old", "--agent", "agy", expect=2,
                            env=dict(env, FAKE_HERDR_AGENT_START="blocked", FAKE_HERDR_SESSION_START="agy-id"))
        self.assertEqual(old["integration"], {"status": "outdated", "install": "herdr integration install antigravity-cli"})
        self.assertFalse(self.calls("integration", "install"))
        self.assertTrue(old["hooks_live"])

    def test_the_brief_shows_with_command_cat(self):
        # typed into the worker's interactive shell, where an alias such as cat=bat would change what shows
        out, brief = self.start("a")
        self.assertEqual(self.calls("pane", "run"),
                         [["pane", "run", out["pane"], f"command cat {shlex.quote(brief)}"]])

    def test_pre_start_runs_in_the_new_worktree_before_the_agent(self):
        self.config({"events": {"pre-start": [{"name": "deps", "run": "grep -q '\"agent\", \"start\"' ../../../fake/calls.jsonl "
                                                                     "|| pwd > deps.txt"}]}})
        out, _ = self.start("p")
        with open(os.path.join(out["home"], "deps.txt")) as f:
            self.assertEqual(f.read().strip(), out["home"])
        self.assertEqual(out["steps"]["pre-start"], [{"name": "deps", "kind": "run", "result": "ok"}])

    def refused(self, name, *where):
        result = subprocess.run([sys.executable, START, "--name", name, "--summary", "retry",
                                 "--brief", self.brief(name), *where],
                                env=dict(self.env, FAKE_HERDR_AGENT_START="refused"), capture_output=True,
                                text=True, check=False)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("Left in place:", result.stderr)
        return result.stderr

    def test_retry_preserves_an_existing_branch(self):
        for existing in (False, True):
            name = "kept" if existing else "new"
            if existing:
                for cmd in (["switch", "-qc", name], ["commit", "--allow-empty", "-qm", "progress"],
                            ["switch", "-q", "main"]):
                    subprocess.run(["git", "-C", self.repo, *cmd], env=self.env, check=True)
            choice = ["--existing"] if existing else ["--base", "HEAD"]
            error = self.refused(name, "--root", self.repo, "--branch", name, "--path", f".worktrees/{name}", *choice)
            self.assertIn(f"--replace --name {name}", error)
            self.assertIn("remove the worktree", error)
            if existing:
                self.assertIn("keep the branch", error)
                self.assertNotIn("remove the worktree and branch", error)
            else:
                self.assertIn("remove the worktree and branch", error)

    def test_unfinished_brief_cannot_be_reused(self):
        state = SimpleNamespace(made=["worktree /w"], unstarted_pane=None, trusted=False, finalized=False)
        args = SimpleNamespace(name="unfinished", root=self.repo, existing=False, replace=False)
        with patch.object(sys, "stderr", new_callable=io.StringIO) as error:
            start.roll_back(args, state)
        self.assertNotIn("--replace", error.getvalue())
        self.assertIn("--root", error.getvalue())

    def test_retry_does_not_skip_post_start(self):
        self.config({"events": {"post-start": [{"run": "touch prepared"}]}})
        error = self.refused("setup", "--root", self.repo, "--branch", "setup", "--base", "HEAD")
        self.assertNotIn("--replace", error)
        self.assertIn("steps", error)

    def test_failed_tab_launch_only_names_the_tab_for_cleanup(self):
        self.start("main-worker")
        for name, args in (("local", ["--dir", self.tmp]), ("reader", ["--tab-of", "main-worker"]),
                           ("main-worker", ["--replace"])):
            with self.subTest(name=name):
                error = self.refused(name, *args)
                self.assertNotIn("--root", error)
                self.assertNotIn("branch", error)
                self.assertNotIn("worktree", error)

    def test_failing_pre_start_starts_no_agent_and_names_what_is_left(self):
        self.config({"events": {"pre-start": [{"name": "deps", "run": "exit 4"}]}})
        brief = self.brief("f")
        r = subprocess.run([sys.executable, START, "--name", "f", "--summary", "s", "--brief", brief, "--root",
                            self.repo, "--branch", "b-f", "--base", "HEAD", "--path", ".worktrees/f"], env=self.env,
                           capture_output=True, text=True, check=False)
        self.assertEqual(r.returncode, 1)
        wt = os.path.join(self.repo, ".worktrees", "f")
        self.assertEqual(self.calls("agent", "start"), [])
        self.assertTrue(os.path.isdir(wt))
        ws = self.calls("worktree", "create") and "wf1"
        self.assertIn(f"Left in place: worktree {wt} (branch b-f, new); workspace {ws}.", r.stderr)
        self.assertNotIn("--replace", r.stderr)
        self.assertIn("steps", r.stderr)
        self.assertIn("--root", r.stderr)
        self.assertEqual([x["state"] for x in self.runs("f")], ["open"])   # its brief names it: cleanup lists it

    def test_post_start_steps_run_before_the_task(self):
        self.config({"events": {"post-start": [{"prompt": "/superpowers:test-driven-development"},
                                               {"run": "touch ran"}]}})
        out, brief = self.start("t", env={"FAKE_HERDR_SESSION_START": "s1", "FAKE_HERDR_TURN_END": "ok"})
        self.assertEqual(self.calls("agent", "start")[0][-1], "/superpowers:test-driven-development")
        self.assertTrue(os.path.exists(os.path.join(out["home"], "ran")))
        self.assertEqual(self.calls("agent", "prompt"),
                         [["agent", "prompt", "t", f"[t] Task t. Read the brief at {brief} and follow it."]])
        self.assertEqual(([st["result"] for st in out["steps"]["post-start"]], out["task_sent"]), (["ok", "ok"], True))

    def test_failing_post_start_keeps_the_worker_and_holds_the_task(self):
        self.config({"events": {"post-start": [{"name": "check", "run": "exit 2"}]}})
        out, brief = self.start("h", expect=4, env={"FAKE_HERDR_SESSION_START": "s1", "FAKE_HERDR_TURN_END": "Ok."})
        self.assertEqual((out["failed_step"]["name"], out["task_sent"]), ("check", False))
        self.assertIn("[h] Your task comes in a later message", self.calls("agent", "start")[0][-1])
        with patch.dict(os.environ, self.env):
            self.assertNotIn("kind", start.metadata.tokens(out["pane"]))
        self.assertEqual(self.calls("agent", "prompt"), [])
        self.assertEqual(out["task_line"], f"[h] Task h. Read the brief at {brief} and follow it.")
        self.assertEqual(len(self.runs("h")), 1)

    def test_a_tab_beside_a_worker_fires_no_start_events(self):
        # a dir worker inside the repository, on its branch: its steps see that branch
        work = os.path.join(self.repo, "work")
        os.makedirs(work)
        self.config({"events": {"pre-start": [{"run": "echo \"$HERDR_PW_BRANCH\" >> fired"}]}})
        self.start("d", "--dir", work, worktree=False)
        _, brief = self.start("d", "--replace", worktree=False)
        self.assert_closing(brief, NO_BRANCH_TAIL)
        with open(os.path.join(work, "fired")) as f:
            self.assertEqual(f.read().splitlines(), ["main"])

    def test_a_dialog_at_start_holds_the_post_start_steps(self):
        self.config({"events": {"post-start": [{"prompt": "/tdd"}, {"run": "touch ran"}]}})
        out, _ = self.start("g", expect=2, env={"FAKE_HERDR_AGENT_START": "blocked"})
        self.assertEqual([st["result"] for st in out["steps"]["post-start"]], ["sent with the start", "not run"])
        self.assertEqual((out["task_sent"], self.calls("agent", "prompt")), (False, []))
        self.assertFalse(os.path.exists(os.path.join(out["home"], "ran")))

    def test_first_worker_in_a_repository_gets_the_notice_once(self):
        first, _ = self.start("n1")
        repo_config = first["notice_config"]
        with open(repo_config) as f:
            self.assertEqual(json.load(f), {"initialized": True})
        second, _ = self.start("n2")
        self.assertNotIn("notice_config", second)

    def test_claude_gets_settings_with_report_hooks(self):
        out, _ = self.start("s", env={"FAKE_HERDR_SESSION_START": "sess-1"})
        argv = self.calls("agent", "start")[0]
        settings = argv[argv.index("--settings") + 1]
        self.assertFalse(os.path.exists(os.path.join(self.data, "herdr-parallel-worktree", "settings")))
        hooks = json.loads(settings)["hooks"]
        # These four commands come from --settings even on a fresh install with no user hooks.
        entry = os.path.join(SCRIPTS, "hook.py")
        cmd = lambda arg: f'python3 -S "{entry}" --agent claude {arg} || exit 1'
        self.assertEqual({e: [(g.get("matcher"), [h["command"] for h in g["hooks"]]) for g in groups]
                          for e, groups in hooks.items()},
                         {"SessionStart": [(None, [cmd("session-start")])], "Stop": [(None, [cmd("stop")])],
                          "StopFailure": [(None, [cmd("stop-failure")])],
                          "PreToolUse": [("AskUserQuestion", [cmd("pre-tool-use")])]})
        # the marker arrived while start.py waited: the reports are live, nothing more is sent
        self.assertTrue(out["hooks_live"])
        self.assertFalse(self.workers()["s"].get("start_dialog"))
        self.assertFalse({"session", "hooks_live", "background"} & self.workers()["s"].keys())
        self.assertEqual(self.calls("agent", "prompt"), [])

    def test_missing_marker_never_requests_a_file(self):
        """The launcher can time out before SessionStart reaches the pane."""
        out, _ = self.start("m")
        self.assertFalse(out["hooks_live"])
        self.assertNotIn("hooks_live", self.workers()["m"])
        self.assertEqual(self.calls("agent", "prompt"), [])

    def test_start_checks_for_twenty_seconds_after_launch(self):
        with patch.dict(os.environ, self.env):
            os.environ.pop("HERDR_PW_MARKER_MS", None)
            with patch.object(start, "now_ms", side_effect=[24900, 24900, 25000, 25000]), patch.object(start.time, "sleep") as sleep, \
                 patch.object(start.metadata, "tokens", side_effect=[RuntimeError("unavailable"), {}]) as read:
                self.assertFalse(start.wait_for_marker("w1:p2", 5000))
            sleep.assert_called_once()
            self.assertEqual(read.call_args_list, [call("w1:p2", timeout=0.1)] * 2)

    def test_dialog_skips_the_marker_wait(self):
        """The user may take as long as needed to trust the folder."""
        screen = os.path.join(HERE, "fixtures", "screens", "codex-folder-trust.txt")
        out, _ = self.start("k", "--agent", "codex", expect=2, env={"FAKE_HERDR_SCREEN": screen})
        self.assertIsNone(out["hooks_live"])
        self.assertNotIn("hooks_live", self.workers()["k"])
        self.assertEqual(self.calls("agent", "prompt"), [])

    def test_only_the_selected_agents_hook_file_is_read(self):
        for path in (self.agy_hooks, self.env["HERDR_PW_CLAUDE_SETTINGS"]):
            with open(path, "w") as f:
                f.write("invalid JSON")
        self.start("valid", "--agent", "codex", env={"FAKE_HERDR_SESSION_START": "ok"})
        self.start("bad", "--agent", "agy", expect=1, error=f"cannot read {self.agy_hooks}: Expecting value")
        self.assertNotIn("bad", self.workers())

    def test_malformed_report_event_names_the_file_key_and_repair(self):
        for agent, path, group in (("codex", self.codex_hooks, "hooks"), ("agy", self.agy_hooks, "herdr-parallel-worktree")):
            for event, bad in (("SessionStart", 1), ("Stop", None), ("Stop", {}), ("SessionStart", "bad")):
                with self.subTest(agent=agent, event=event, bad=bad):
                    with open(path, "w") as f:
                        json.dump({group: {event: bad}}, f)
                    error = f"{path}: {group}.{event} must be a list. Correct the value and run hooks.py on."
                    self.start("broken", "--agent", agent, expect=1, error=error)
        self.assertEqual(self.workers(), {})
        self.assertEqual(self.calls("agent", "start"), [])

    def test_old_codex_registration_requires_installation(self):
        with open(self.codex_hooks) as f:
            old = f.read().replace("/scripts/hook.py", "/scripts/hooks/entry.py").replace(" || exit 1", "")
        with open(self.codex_hooks, "w") as f:
            f.write(old)
        self.start("stale", "--agent", "codex", expect=1, error="hooks.py on")
        self.assertEqual(self.calls("agent", "start"), [])

    def test_missing_registration_refused_before_start(self):
        """Exercise the installed groups with either report entry removed, leaving the tool guard intact."""
        for agent, path, group in (("codex", self.codex_hooks, "hooks"), ("agy", self.agy_hooks, "herdr-parallel-worktree")):
            with open(path) as f:
                data = json.load(f)
            for event in ("SessionStart", "Stop"):
                with open(path, "w") as f:
                    json.dump({group: {k: v for k, v in data[group].items() if k != event}}, f)
                self.start("missing", "--agent", agent, expect=1, error="hooks.py on")
            os.unlink(path)
            # Missing files must give the same repair as a partial registration, before any worktree exists.
            self.start("absent", "--agent", agent, expect=1, error="hooks.py on")
            self.assertFalse(os.path.exists(os.path.join(self.repo, ".worktrees", "absent")))
        self.assertEqual(self.workers(), {})
        self.assertEqual(self.calls("agent", "start"), [])


    def test_from_a_linked_worktree(self):
        # the worker starts from the session's checkout (its HEAD and branch); a relative convention path
        # resolves against the main checkout, which names the repository
        co = os.path.join(self.tmp, "co")
        subprocess.run(["git", "-C", self.repo, "worktree", "add", "-q", "-b", "side", co], env=self.env, check=True)
        subprocess.run(["git", "-C", co, "commit", "-q", "--allow-empty", "-m", "side"], env=self.env, check=True)
        brief = self.brief("z")
        r = subprocess.run([sys.executable, START, "--name", "z", "--summary", "s", "--brief", brief, "--root", co,
                            "--branch", "b-z", "--base", "HEAD", "--path", ".worktrees/z"], env=self.env,
                           capture_output=True, text=True, check=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        run = self.runs("z")[0]
        head = subprocess.run(["git", "-C", co, "rev-parse", "HEAD"], env=self.env, capture_output=True,
                              text=True, check=False).stdout.strip()
        self.assertEqual((run["worktree"], run["root"], run["base"], run["from_branch"]),
                         (os.path.join(self.repo, ".worktrees", "z"), self.repo, head, "side"))
        with open(brief) as f:   # the brief names the repository by its main checkout, not the checkout it came from
            self.assertIn(f"- Repository: `{self.repo}`\n", f.read())

    def test_dir_worker_is_not_in_runs(self):
        work = os.path.join(self.tmp, "work")
        os.makedirs(work)
        out, brief = self.start("d", "--dir", work, worktree=False)
        self.assertEqual((out["mode"], out["home"], out["placement"]), ("dir", work, "tab"))
        self.assertEqual(self.runs("d"), [])
        self.assertEqual(self.workers()["d"]["mode"], "dir")
        self.assert_closing(brief, NO_BRANCH_TAIL)

    def test_target_overlap_across_orchestrators(self):
        own = os.path.join(self.tmp, "task")
        child = os.path.join(own, "child")
        sibling = own + "2"
        os.makedirs(child)
        os.mkdir(sibling)
        caller = {"HERDR_PANE_ID": "first"}
        self.start("owner", "--dir", own, worktree=False, env=caller)
        self.start("same", "--dir", own, worktree=False, env=caller, expect=1,
                   error=f"{own} overlaps worker owner's target folder {own}\n")
        other = {"HERDR_PANE_ID": "other", "FAKE_HERDR_AGENT_STATUS": "done"}
        for folder in (own, child, self.tmp):
            with self.subTest(folder=folder):
                self.start("second", "--dir", folder, worktree=False, env=other, expect=1,
                           error=f"{folder} overlaps worker owner's target folder {own}, started by another session\n")
        self.start("neighbor", "--dir", sibling, worktree=False)
        self.start("fresh", "--dir", own, worktree=False, env={"FAKE_HERDR_AGENTS": "[]"})

    def test_no_read_only_worker_beside_a_directory_worker_inside_git(self):
        # the --dir worker works in a linked worktree the user made: no brief may claim it for cleanup
        own = os.path.join(self.tmp, "users-own")
        subprocess.run(["git", "-C", self.repo, "worktree", "add", "-q", "-b", "own", own], env=self.env, check=True)
        self.start("d", "--dir", own, worktree=False)
        self.start("drev", "--tab-of", "d", worktree=False, expect=1, error="without a worktree")
        self.start("another", "--dir", own, worktree=False)

    def test_read_only_worker_beside_a_target_folder_owner(self):
        own = os.path.join(self.tmp, "target")
        os.mkdir(own)
        self.start("d", "--dir", own, worktree=False)
        out, brief = self.start("drev", "--tab-of", "d", worktree=False)
        self.assertEqual(self.workers()["drev"]["mode"], "tab-of")
        self.assert_closing(brief, READ_ONLY_TAIL)
        self.assertEqual((out["mode"], out["home"]), ("tab-of", own))
        with open(brief) as f:
            text = f.read()
        self.assertIn(f"- Working directory: `{own}`", text)
        self.assertNotIn("- Worktree:", text)
        self.assertIn("HERDR_PW_HOME=", self.calls("tab", "create")[-1])
        self.assertEqual(self.runs("drev") + self.runs("d"), [])
        out, brief = self.start("drev", "--replace", worktree=False)    # its own entry says tab-of, with no root
        self.assert_closing(brief, READ_ONLY_TAIL)
        with open(brief) as f:
            self.assertNotIn("- Worktree:", f.read())
        self.assertIn("HERDR_PW_HOME=", self.calls("tab", "create")[-1])
        self.assertEqual(self.runs("drev"), [])

    def test_dialog_exits_2_without_answering(self):
        out, _ = self.start("q", expect=2, env={"FAKE_HERDR_AGENT_START": "agent_not_ready"})
        self.assertIn("Do not push or open a pull request.", out["dialog"])   # the screen, as herdr prints it
        self.assertEqual(self.calls("pane", "send-keys") + self.calls("pane", "send-text"), [])
        # The worker exists, so the pane identifies it: cleanup and the report find it like any other
        self.assertEqual(self.runs("q")[0]["state"], "open")
        self.assertIn("q", self.workers())

    def test_start_reports_a_dialog_on_an_idle_pane(self):
        # herdr may report claude's --add-dir trust question as `idle`: the screen decides
        screen = os.path.join(HERE, "fixtures", "screens", "claude-add-dir-trust.txt")
        out, _ = self.start("y", expect=2, env={"FAKE_HERDR_AGENT_START": "idle", "FAKE_HERDR_SCREEN": screen})
        self.assertEqual(out["status"], "idle")
        self.assertNotIn("start_dialog", self.workers()["y"])
        self.assertIn("Is this a directory you created or one you trust?", out["dialog"])
        self.assertEqual(self.runs("y")[0]["state"], "open")

    def assert_released(self, name):
        mark, clear = self.calls("pane", "report-metadata")[-2:]
        self.assertIn("hpw_name=" + name, mark)
        self.assertEqual(clear[2], mark[2])
        self.assertEqual(clear[5:], ["--clear-token", "hpw_name", "--clear-token", "hpw_launch",
                                     "--clear-token", "hpw_orchestrator", "--clear-token", "hpw_cursor"])
        self.assertNotIn(name, self.workers())

    def test_a_failed_rename_is_a_failure(self):
        # an agent herdr could not name is out of reach of send.py and the hooks: say so, do not record it
        r = subprocess.run([sys.executable, START, "--name", "n", "--summary", "s", "--brief", self.brief("n"),
                            "--root", self.repo, "--branch", "b-n", "--base", "HEAD"],
                           env=dict(self.env, FAKE_HERDR_AGENT_START="timeout", FAKE_HERDR_RENAME="name_taken"),
                           capture_output=True, text=True, check=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("name_taken", r.stderr)
        self.assertIn("Left in place: worktree", r.stderr)
        self.assert_released("n")

    def interrupt_placement(self, name, signum, git):
        import time
        from pathlib import Path

        self.config({"agents": {"agy": {}}})
        binary = Path(self.tmp, "bin", "git" if git else "herdr")
        original = shutil.which("git") if git else str(binary.with_suffix(".original"))
        if not git:
            binary.rename(original)
        marker = Path(self.tmp, name)
        pattern = "*' worktree add '*" if git else "' tab create '*"
        binary.write_text(f"""#!/bin/sh
case " $* " in
  {pattern})
    touch "$MARKER.started"
    for attempt in $(seq 1 300); do
        [ -f "$MARKER.release" ] && break
        sleep 0.05
    done
    echo done >&2
    touch "$MARKER.finished"
    exit 1;;
esac
exec {shlex.quote(original)} "$@"
""")
        binary.chmod(0o755)
        env = dict(self.env, MARKER=str(marker))
        if git:
            # An unbound current workspace selects the git worktree add path.
            herdr = binary.with_name("herdr")
            herdr.rename(herdr.with_suffix(".original"))
            herdr.write_text("""#!/bin/sh
if [ "$1 $2" = "workspace get" ]; then
    echo '{"result":{"workspace":{}}}'
    exit 0
fi
exec "$0.original" "$@"
""")
            herdr.chmod(0o755)
        args = [sys.executable, START, "--name", name, "--summary", "s", "--brief", self.brief(name),
                "--agent", "agy", "--root", self.repo, "--branch", "b-" + name, "--base", "HEAD"]
        with subprocess.Popen(args, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as proc:
            try:
                deadline = time.monotonic() + 20
                while not marker.with_suffix(".started").exists() and time.monotonic() < deadline:
                    if proc.poll() is not None:
                        self.fail(proc.communicate())
                    time.sleep(0.02)
                self.assertTrue(marker.with_suffix(".started").exists())
                if not git:
                    with open(self.agy) as settings:
                        self.assertEqual(len(json.load(settings)["trustedWorkspaces"]), 1)
                proc.send_signal(signum)
                out, err = proc.communicate(timeout=5)
                self.assertEqual((proc.returncode, out), (1, ""))
                self.assertEqual(err.splitlines()[0], f"start.py was interrupted (signal {signum})")
            finally:
                marker.with_suffix(".release").touch()
                if proc.poll() is None:
                    proc.kill()
        if git:
            self.assertFalse(os.path.exists(self.agy))
            deadline = time.monotonic() + 5
            while not marker.with_suffix(".finished").exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertTrue(marker.with_suffix(".finished").exists())
        else:
            with open(self.agy) as settings:
                self.assertEqual(json.load(settings)["trustedWorkspaces"], [], err)

    def test_interrupt_leaves_git_running(self):
        self.interrupt_placement("git-term", signal.SIGTERM, True)

    def test_interrupt_leaves_git_running_on_sigint(self):
        self.interrupt_placement("git-int", signal.SIGINT, True)

    def test_interrupt_opening_tab_restores_trust(self):
        self.interrupt_placement("tab-term", signal.SIGTERM, False)

    def test_interrupt_opening_tab_restores_trust_on_sigint(self):
        self.interrupt_placement("tab-int", signal.SIGINT, False)

    def test_interrupted_start_takes_back_agy_trust(self):
        import time
        self.config({"agents": {"agy": {}}})
        p = subprocess.Popen([sys.executable, START, "--name", "i", "--summary", "s", "--brief", self.brief("i"),
                              "--agent", "agy", "--root", self.repo, "--branch", "b-i", "--base", "HEAD"],
                             env=dict(self.env, FAKE_HERDR_AGENT_START_SLEEP="5"), stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True)
        deadline = time.time() + 20
        while not self.calls("agent", "start") and time.time() < deadline:
            time.sleep(0.05)
        with open(self.agy) as f:
            self.assertEqual(len(json.load(f)["trustedWorkspaces"]), 1)
        p.send_signal(signal.SIGTERM)
        _, err = p.communicate(timeout=20)
        self.assertNotEqual(p.returncode, 0)
        with open(self.agy) as f:
            self.assertEqual(json.load(f)["trustedWorkspaces"], [], err)
        self.assert_released("i")

    def test_timeout_does_not_rename_an_empty_shell(self):
        with patch.object(start.herdr_cli, "call", return_value=({"pane": {"agent_status": "unknown"}}, None)) as call, \
             patch.object(start.herdr_cli, "pane_text", return_value="$ "), self.assertRaisesRegex(start.Failed, "no agent"):
            start.name_running_agent("w", "p")
        self.assertEqual(call.call_count, 1)

    def test_timeout_names_the_agent(self):
        out, _ = self.start("t", env={"FAKE_HERDR_AGENT_START": "timeout", "FAKE_HERDR_PANE_STATUS": "working"})
        self.assertEqual(out["status"], "working")
        self.assertEqual(self.calls("agent", "rename"), [["agent", "rename", out["pane"], "t"]])
        # herdr's `unknown` still means an agent runs there: name and record it, do not drop it
        out, _ = self.start("u", env={"FAKE_HERDR_AGENT_START": "timeout", "FAKE_HERDR_PANE_STATUS": "unknown"})
        self.assertEqual(out["status"], "unknown")
        self.assertEqual(self.runs("u")[0]["state"], "open")

    def test_agent_name_not_found_names_the_running_agent(self):
        out, _ = self.start("lost", env={"FAKE_HERDR_AGENT_START": "agent_name_not_found",
                                         "FAKE_HERDR_PANE_STATUS": "working"})
        self.assertEqual(out["status"], "working")
        self.assertEqual(self.calls("agent", "rename"), [["agent", "rename", out["pane"], "lost"]])

    def test_agent_name_not_found_fails_without_an_agent(self):
        self.start("empty", expect=1, error="herdr detected no agent in the worker's tab",
                   env={"FAKE_HERDR_AGENT_START": "agent_name_not_found", "FAKE_HERDR_PANE_STATUS": ""})
        self.assertEqual(self.calls("agent", "rename"), [])

    def test_refuses_inside_a_worker(self):
        r = subprocess.run([sys.executable, START, "--name", "x", "--summary", "s", "--brief", self.brief("x"),
                            "--root", self.repo, "--branch", "x", "--base", "HEAD"],
                           env=dict(self.env, HERDR_PW_WORKER="w1"), capture_output=True, text=True, check=False)
        self.assertEqual((r.returncode, r.stdout), (1, ""))
        self.assertIn("w1", r.stderr)
        self.assertEqual(self.runs("x"), [])
        self.assertEqual(fake_herdr.calls(self.fake), [])   # nothing asked of herdr, so nothing made

    def test_usage_error_is_not_the_dialog_code(self):
        # Exit 2 means "a dialog is open, the worker is running"; a mistyped call must not read that way
        r = subprocess.run([sys.executable, START, "--name", "x", "--summary", "s", "--brief", self.brief("x"),
                            "--root", self.repo, "--branch", "b"], env=self.env, capture_output=True, text=True, check=False)
        self.assertEqual(r.returncode, 1, r.stderr)
        r = subprocess.run([sys.executable, START, "--name", "x", "--arg", "--yolo"], env=self.env,
                           capture_output=True, text=True, check=False)
        self.assertEqual(r.returncode, 1, r.stderr)

    def test_unexpected_plugin_reply_rolls_back_agy_trust(self):
        self.config({"agents": {"agy": {}}})
        herdr = os.path.join(self.tmp, "bin", "herdr")
        os.rename(herdr, herdr + ".original")
        with open(herdr, "w") as shim:
            shim.write("""#!/bin/sh
if [ "$1 $2 $3" = "plugin log list" ]; then
    echo '{"result":null}'
    exit 0
fi
exec "$0.original" "$@"
""")
        os.chmod(herdr, 0o755)
        result = subprocess.run([sys.executable, START, "--name", "bad", "--summary", "s", "--brief", self.brief("bad"),
                                 "--agent", "agy", "--root", self.repo, "--branch", "b-bad", "--base", "HEAD"],
                                env=self.env, capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("AttributeError: 'NoneType' object has no attribute 'get'", result.stderr)
        self.assertIn("Left in place: worktree", result.stderr)
        with open(self.agy) as settings:
            self.assertEqual(json.load(settings)["trustedWorkspaces"], [], result.stderr)

    def test_interrupt_waiting_for_marker_reports_started_worker(self):
        self.interrupt_at_marker(0)

    def test_interrupt_before_post_start_holds_the_task(self):
        self.interrupt_at_marker(4)

    def interrupt_at_marker(self, expected):
        post = [{"run": "touch ran"}] if expected == 4 else []
        self.config({"agents": {"agy": {}}, "events": {"post-start": post}})
        # Deliver SIGTERM at the marker wait without depending on the polling interval.
        script = """import os, signal, sys
sys.path.insert(0, sys.argv.pop(1))
from hpw.start import start
def stop(*args, **kwargs):
    os.kill(os.getpid(), signal.SIGTERM)
start.wait_for_marker = stop
sys.exit(start.main())
"""
        args = [sys.executable, "-c", script, SCRIPTS, "--name", "late", "--summary", "s", "--brief", self.brief("late"),
                "--agent", "agy", "--root", self.repo, "--branch", "late", "--base", "HEAD"]
        proc = subprocess.run(args, env=self.env, text=True, capture_output=True, timeout=20, check=False)
        self.assertEqual(proc.returncode, expected, proc.stderr)
        worker = json.loads(proc.stdout)
        self.assertEqual(worker["task_sent"], expected == 0)
        if expected == 4:
            self.assertIn("[late]", worker["task_line"])
        self.assertEqual(self.workers()["late"]["pane"], worker["pane"])
        with open(self.agy) as settings:
            self.assertIn(worker["home"], json.load(settings)["trustedWorkspaces"])

    def test_nul_before_launch_takes_back_agy_trust(self):
        self.config({"agents": {"agy": {"args": ["bad\x00argument"]}}})
        self.start("badarg", "--agent", "agy", expect=1, error="embedded null")
        self.assertEqual(self.calls("agent", "start"), [])
        self.assert_released("badarg")
        with open(self.agy) as settings:
            self.assertEqual(json.load(settings)["trustedWorkspaces"], [])

    def test_unexpected_marker_error_keeps_started_agy_worker(self):
        self.config({"agents": {"agy": {}}})
        name = "marker"
        home = os.path.join(self.repo, ".worktrees", name)
        result = subprocess.run([sys.executable, START, "--name", name, "--summary", "s", "--brief", self.brief(name),
                                 "--agent", "agy", "--root", self.repo, "--branch", "b-marker", "--base", "HEAD",
                                 "--path", ".worktrees/marker"], env=dict(self.env, HERDR_PW_MARKER_MS="bad"),
                                capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["home"], home)
        self.assertIn("ValueError", result.stderr)
        self.assertEqual(len(self.calls("agent", "start")), 1)
        self.assertIn(name, self.workers(), result.stderr)
        self.assertEqual(self.workers()[name]["home"], home)
        with open(self.agy) as settings:
            self.assertIn(home, json.load(settings)["trustedWorkspaces"])
        self.assertNotIn("Remove them", result.stderr)

    def test_agy_trust_is_taken_back_when_the_start_fails(self):
        self.config({"agents": {"agy": {}}})
        self.start("v", "--agent", "agy", expect=1,
                   env={"FAKE_HERDR_AGENT_START": "timeout", "FAKE_HERDR_PANE_STATUS": ""})
        with open(self.agy) as f:
            self.assertEqual(json.load(f)["trustedWorkspaces"], [])
        # an agy settings file that cannot be read stops the start before anything is made
        with open(self.agy, "w") as f:
            f.write("{not json")
        self.start("w", "--agent", "agy", expect=1)
        self.assertEqual(len(self.calls("worktree", "create")), 1)

    def test_closing_paragraph_ends_with_the_line_start_waits_for(self):
        from hpw.state import finalize_brief as finalize

        for tail in (finalize.TAIL, finalize.NO_BRANCH_TAIL, finalize.READ_ONLY_TAIL):
            self.assertTrue(tail.endswith(start.LAST_LINE), tail)

    def test_agy_trust_added_once_and_other_keys_kept(self):
        self.config({"agents": {"agy": {"model": "gemini-4-neon", "effort": "medium"}}})
        with open(self.agy, "w") as f:
            json.dump({"model": "Gemini 4 Neon (Medium)", "trustedWorkspaces": ["/x"]}, f)
        out, brief = self.start("g", "--agent", "agy")
        wt = os.path.join(self.repo, ".worktrees", "g")
        with open(brief) as f:
            self.assertIn("HERDR-HANDOFF", f.read())
        self.assertTrue(out["agy_trusted"])
        with open(self.agy) as f:
            self.assertEqual(json.load(f), {"model": "Gemini 4 Neon (Medium)", "trustedWorkspaces": ["/x", wt]})
        self.assertEqual(self.calls("agent", "start")[0][-2:][0], "-i")
        # a path the user already trusts is not the skill's to add, or to take away later
        other = os.path.join(self.repo, ".worktrees", "h")
        with open(self.agy, "w") as f:
            json.dump({"model": "m", "trustedWorkspaces": [other]}, f)
        out, _ = self.start("h", "--agent", "agy")
        self.assertFalse(out["agy_trusted"])
        with open(self.agy) as f:
            self.assertEqual(json.load(f), {"model": "m", "trustedWorkspaces": [other]})

    def test_draft_is_deleted(self):
        draft = os.path.join(self.briefs, "draft.md")
        open(draft, "w").close()
        self.start("r", "--draft", draft)
        self.assertFalse(os.path.exists(draft))

    def test_inline_backticks_do_not_hide_steps_or_assumptions(self):
        lines = ["```inline```", "## Steps", "1. Read.", "```python", "- Hidden", "Assumption: Hidden",
                 "```", "- Run.", "~~~text", "Assumption: Also hidden", "~~~", "Assumption: Visible"]
        self.assertEqual(start.brief_facts(lines), (["1. Read.", "- Run."], ["Assumption: Visible"]))

    def test_assumptions_accept_list_markers_only_at_the_start(self):
        lines = ["1. Assumption: One", "  12) Assumption: Two", "+ Assumption: Three", "Assumption: Four",
                 "1.Assumption: No space", "Note Assumption: Later", "1. Other"]
        self.assertEqual(start.brief_facts(lines)[1], ["Assumption: One", "Assumption: Two",
                                                       "Assumption: Three", "Assumption: Four"])

    def test_start_reports_brief_and_source_changes_on_dialog(self):
        template = ("# [{name}] Task\n\nAssumption: Use HEAD.\n\n## Steps\n1. Read input.\n- Run tests.\n"
                    "More detail.\n\n## Rules\n* Assumption: Keep defaults.\n- Stay here.\n")
        with open(os.path.join(self.repo, "input"), "w") as f:
            f.write("original")
        for cmd in (["add", "input"], ["commit", "-qm", "input"]):
            subprocess.run(["git", "-C", self.repo, *cmd], env=self.env, check=True)
        with open(os.path.join(self.repo, "input"), "a") as f:
            f.write("changed")
        open(os.path.join(self.repo, "notes"), "w").close()
        with patch("start_fixture.BRIEF", template):
            out, _ = self.start("facts", expect=2, env={"FAKE_HERDR_AGENT_START": "blocked"})
        self.assertEqual(out["brief_steps"], ["1. Read input.", "- Run tests."])
        self.assertEqual(out["assumptions"], ["Assumption: Use HEAD.", "Assumption: Keep defaults."])
        self.assertEqual(out["uncommitted"], [" M input", "?? notes"])
        self.assertTrue(out["gitignore_missing"])
        self.assertEqual(out["steps"], {"pre-start": [], "post-start": []})

    def stub_git_status(self, command):
        wrapper = os.path.join(self.tmp, "bin", "git")
        with open(wrapper, "w") as f:
            f.write('#!/bin/sh\nif [ "$5" = status ] && [ "$6" = --porcelain ]; then\n'
                    f'  {command}\nfi\nexec {shlex.quote(shutil.which("git"))} "$@"\n')
        os.chmod(wrapper, 0o755)

    def test_status_requests_git_quoting_and_preserves_quoted_paths(self):
        lines = [r'?? "bad-\377\t\"name"', r'R  "old-\376" -> "new-\377"', " M plain"]
        self.stub_git_status('[ "$1" = -c ] && [ "$2" = core.quotePath=true ] || exit 1\n'
                             rf"  printf '%s\n' {shlex.join(lines)}; exit 0")
        out, _ = self.start("quoted")
        self.assertEqual(out["uncommitted"], lines)

    def test_status_failure_reports_unknown_and_still_starts(self):
        self.stub_git_status('echo "cannot read index" >&2; exit 128')
        out, _ = self.start("unknown")
        self.assertIsNone(out["uncommitted"])
        self.assertEqual(out["uncommitted_error"], "cannot read index")

    def test_start_reports_clean_checkout_with_excluded_worktree(self):
        with open(os.path.join(self.repo, ".git", "info", "exclude"), "a") as f:
            f.write("\n.worktrees/\n")
        out, _ = self.start("clean")
        self.assertEqual(out["brief_steps"], [])
        self.assertEqual(out["assumptions"], [])
        self.assertEqual(out["uncommitted"], [])
        self.assertNotIn("uncommitted_error", out)
        self.assertFalse(out["gitignore_missing"])

    def test_colon_worktree_uses_its_own_ignore_rule(self):
        args = SimpleNamespace(root=self.repo, repository=self.repo, brief=self.brief("colon"))
        home = os.path.join(self.repo, ":job")
        os.mkdir(home)
        with open(os.path.join(self.repo, ".git", "info", "exclude"), "a") as f:
            f.write("\n/job/\n")
        self.assertTrue(start.start_facts(args, home, [])["gitignore_missing"])
        with open(os.path.join(self.repo, ".git", "info", "exclude"), "a") as f:
            f.write("/:job/\n")
        self.assertFalse(start.start_facts(args, home, [])["gitignore_missing"])

    def test_root_reuses_prechecked_main_checkout_after_placement(self):
        args = SimpleNamespace(root=self.repo, repository=None, path="job", name="job", agent="claude",
                               tab_of=None, replace=False, dir=None, branch="b-job", existing=False, draft=None,
                               brief=self.brief("job"))
        state = SimpleNamespace(start=None, made=[], agent="claude")
        with patch.object(start.owners, "repository_root", return_value=self.repo), \
             patch.object(start, "check_name_kept"), patch.object(start, "place", return_value={"worktree": "job"}), \
             patch.object(start, "finalize_home"), \
             patch.object(start.owners, "main_checkout_of", return_value=None) as lookup:
            start.check_worktree_mode(args, {})
            start.prepare_home(args, state)
            lookup.assert_not_called()
            self.assertEqual(args.repository, self.repo)
            self.assertEqual(args.path, os.path.join(self.repo, "job"))

    def test_unknown_main_checkout_reports_error_only_for_root(self):
        args = SimpleNamespace(root=self.repo, repository=None, brief=self.brief("unknown"))
        facts = start.start_facts(args, self.repo, [])
        self.assertIn("main checkout", facts["gitignore_error"])
        args.root = None
        self.assertNotIn("gitignore_error", start.start_facts(args, self.repo, []))

    def test_ignore_rules_follow_real_worktree_paths(self):
        args = SimpleNamespace(root=self.repo, repository=self.repo, brief=self.brief("alias"))
        os.makedirs(os.path.join(self.repo, "actual", "job"))
        os.symlink("actual", os.path.join(self.repo, "alias"))
        home = os.path.join(self.repo, "alias", "job")
        self.assertTrue(start.start_facts(args, home, [])["gitignore_missing"])
        with open(os.path.join(self.repo, ".git", "info", "exclude"), "a") as f:
            f.write("\n/actual/job/\n")
        self.assertFalse(start.start_facts(args, home, [])["gitignore_missing"])

    def test_ignore_query_error_is_distinct_from_external_worktree(self):
        args = SimpleNamespace(root=self.repo, repository=self.repo, brief=self.brief("outside"))
        with patch.object(start.git_cli, "run", return_value=(128, "", "bad rules")) as query:
            outside = start.start_facts(args, self.repo + "-other", [])
            query.assert_not_called()
            self.assertFalse(outside["gitignore_missing"])
            self.assertNotIn("gitignore_error", outside)
            inside = start.start_facts(args, os.path.join(self.repo, "job"), [])
            self.assertEqual(inside["gitignore_error"], "bad rules")

    def test_dir_start_skips_checkout_facts(self):
        open(os.path.join(self.repo, "dirty"), "w").close()
        with patch("start_fixture.BRIEF", "# Task\n\n## Steps\n* Read input.\n- Assumption: Local.\n"):
            out, _ = self.start("local", "--dir", self.repo, worktree=False)
        self.assertEqual(out["brief_steps"], ["* Read input.", "- Assumption: Local."])
        self.assertEqual(out["assumptions"], ["Assumption: Local."])
        self.assertEqual(out["uncommitted"], [])
        self.assertNotIn("uncommitted_error", out)
        self.assertFalse(out["gitignore_missing"])

    def test_start_fills_the_template_title_literally(self):
        summary = "Check `echo $HOME` and $1"
        brief = self.brief("title")
        with open(brief, "w") as f:
            f.write("<!-- guidance -->\n\n# [{{name}}] {{summary}}\n\n## Goal\nDo it.\n")
        r = subprocess.run([sys.executable, START, "--name", "title", "--summary", summary, "--brief", brief,
                            "--dir", self.repo], env=self.env, capture_output=True, text=True, check=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(brief) as f:
            self.assertEqual(f.readline(), f"# [title] {summary}\n")

    def test_nothing_is_made_when_a_check_fails(self):
        with open(os.path.join(self.briefs, "bad.md"), "w") as f:
            f.write("# [x] Task\n\n## Goal\n{{goal}}\n")
        r = subprocess.run([sys.executable, START, "--name", "x", "--summary", "s", "--brief",
                            os.path.join(self.briefs, "bad.md"), "--root", self.repo, "--branch", "b-x",
                            "--base", "HEAD"], env=self.env, capture_output=True, text=True, check=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("{{goal}}", r.stderr)
        self.start("a")
        _, _ = self.start("a", expect=1)   # a herdr agent has the name
        self.assertEqual(len(self.calls("worktree", "create")), 1)

    def test_tab_of_opens_beside_the_worker(self):
        impl, _ = self.start("p-impl")
        before = self.runs("p-impl")
        rev, brief = self.start("p-rev", "--tab-of", "p-impl", worktree=False)
        self.assert_closing(brief, READ_ONLY_TAIL)
        self.assertEqual((rev["mode"], rev["workspace"], rev["home"], rev["branch"]),
                         ("tab-of", impl["workspace"], impl["home"], "b-p-impl"))
        self.assertEqual(self.calls("tab", "create")[-1][self.calls("tab", "create")[-1].index("--workspace") + 1],
                         impl["workspace"])
        after = self.runs("p-impl")
        self.assertEqual([(x["name"], x["names"], x["worktree"]) for x in after],
                         [("p-impl", ["p-impl", "p-rev"], before[0]["worktree"])])
        self.assertEqual(self.runs("p-rev"), after)                     # the same worktree, found by either name
        self.assertEqual(self.workers()["p-rev"]["mode"], "tab-of")
        with open(brief) as f:
            self.assertIn(f"- Worktree: `{impl['home']}` (branch `b-p-impl`)", f.read())
        self.assertIn("HERDR_PW_HOME=", self.calls("tab", "create")[-1])   # empty: not its worktree

    def test_a_replaced_read_only_worker_keeps_its_empty_home_whatever_the_worktree_holds(self):
        # mid-rebase the owner's worktree is on no branch: the read-only worker still gets no worktree of its own
        impl, _ = self.start("p-impl")
        self.start("p-rev", "--tab-of", "p-impl", worktree=False)
        subprocess.run(["git", "-C", impl["home"], "checkout", "-q", "--detach"], env=self.env, check=True)
        _out, brief = self.start("p-rev", "--replace", worktree=False)
        self.assert_closing(brief, READ_ONLY_TAIL)
        self.assertIn("HERDR_PW_HOME=", self.calls("tab", "create")[-1])
        with open(brief) as f:
            self.assertIn(f"- Worktree: `{impl['home']}`", f.read())

    def test_tab_modes_follow_where_herdr_has_the_pane(self):
        # Move the launch tokens to a pane whose tab has another label.
        old, _ = self.start("p-impl")
        state = self.read_state()
        state["panes"]["wNEW:p9"] = state["panes"].pop(old["pane"])
        state["cwds"]["wNEW:t9"] = state["cwds"].pop(old["tab"])
        state["started_panes"]["p-impl"] = "wNEW:p9"
        self.write_state(state)
        new, _ = self.start("p-impl", "--replace", worktree=False)
        mark, clear = self.calls("pane", "report-metadata")[-2:]
        self.assertEqual(clear, ["pane", "report-metadata", "wNEW:p9", "--source", "herdr-pw",
                                 "--clear-token", "hpw_name", "--clear-token", "hpw_launch",
                                 "--clear-token", "hpw_orchestrator", "--clear-token", "hpw_cursor"])
        self.assertIn("hpw_name=p-impl", mark)
        self.assertEqual(new["workspace"], "wNEW")
        self.assertEqual(self.calls("tab", "close"), [])
        rev, _ = self.start("p-rev", "--tab-of", "p-impl", worktree=False)
        self.assertEqual(rev["workspace"], "wNEW")

    def test_names(self):
        # a live agent's name is refused before anything is made, in any mode but --replace
        _, _ = self.start("busy", expect=1, env={"FAKE_HERDR_STARTED_ONLY": ""})          # --root
        self.assertEqual(self.calls("worktree", "create") + self.calls("tab", "create"), [])
        work = os.path.join(self.tmp, "work")
        os.makedirs(work)
        _, _ = self.start("busy", "--dir", work, worktree=False, expect=1, env={"FAKE_HERDR_STARTED_ONLY": ""})
        r = subprocess.run([sys.executable, START, "--name", "busy", "--summary", "s", "--brief", self.brief("busy"),
                            "--dir", work], env=dict(self.env, FAKE_HERDR_STARTED_ONLY=""), capture_output=True,
                           text=True, check=False)
        self.assertIn("a herdr agent named busy is running (idle): pick another name", r.stderr)
        r = subprocess.run([sys.executable, START, "--name", "x", "--summary", "s", "--brief", self.brief("x"),
                            "--dir", work], env=dict(self.env, FAKE_HERDR_AGENT_GET="server_unavailable", FAKE_HERDR_STARTED_ONLY=""),
                           capture_output=True, text=True, check=False)
        self.assertIn("cannot tell whether a herdr agent is named x", r.stderr)
        self.assertEqual(self.calls("tab", "create"), [])
        # --root also refuses a name whose brief names a worktree that still exists, until that worktree is gone
        out, _ = self.start("kept")
        with open(os.path.join(self.fake, "state.json")) as f:
            state = json.load(f)
        state["started"] = []                                           # its agent exited
        with open(os.path.join(self.fake, "state.json"), "w") as f:
            json.dump(state, f)
        old = os.path.join(self.briefs, "kept-old.md")
        os.rename(os.path.join(self.briefs, "kept-1.md"), old)
        r = subprocess.run([sys.executable, START, "--name", "kept", "--summary", "s", "--brief", self.brief("kept"),
                            "--root", self.repo, "--branch", "b-kept2", "--base", "HEAD"], env=self.env,
                           capture_output=True, text=True, check=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn(f"worker kept still has its worktree {out['home']}", r.stderr)
        subprocess.run(["git", "-C", self.repo, "worktree", "remove", out["home"]], env=self.env, check=True)
        r = subprocess.run([sys.executable, START, "--name", "kept", "--summary", "s", "--brief", self.brief("kept"),
                            "--root", self.repo, "--branch", "b-kept2", "--base", "HEAD"], env=self.env,
                           capture_output=True, text=True, check=False)
        self.assertEqual(r.returncode, 0, r.stderr)                    # the old worker is cleaned: the name is free
        _, _ = self.start("busy", "--tab-of", "kept", worktree=False, expect=1,
                          env={"FAKE_HERDR_STARTED_ONLY": ""})                          # --tab-of
        # --replace reuses its own live name
        new, _ = self.start("kept", "--replace", worktree=False)
        self.assertEqual(new["mode"], "worktree")
        self.assertIn(f"HERDR_PW_HOME={new['home']}", self.calls("tab", "create")[-1])

    def test_start_and_replace_record_the_orchestrator(self):
        first = {"HERDR_PANE_ID": "w0:p1"}
        self.start("owned", "--dir", self.repo, worktree=False, env=first)
        entry = self.workers()["owned"]
        self.assertEqual(entry["orchestrator_pane"], "w0:p1")
        self.assertNotIn("orchestrator_session", entry)
        self.start("owned", "--replace", worktree=False)
        self.assertEqual(self.workers()["owned"]["orchestrator_pane"], "w0:p1")
        self.assertIn("hpw_orchestrator=w0:p1", self.calls("pane", "report-metadata")[-1])
        self.start("owned", "--replace", worktree=False, env={"HERDR_PANE_ID": "w0:p2"})
        self.assertEqual(self.workers()["owned"]["orchestrator_pane"], "w0:p2")
        self.assertIn("hpw_orchestrator=w0:p2", self.calls("pane", "report-metadata")[-1])

    def test_replace_opens_new_then_closes_old(self):
        old, _ = self.start("p-impl")
        new, brief = self.start("p-impl", "--replace", "--model", "fable", worktree=False)
        self.assert_closing(brief, TAIL)
        with open(brief) as f:
            self.assertIn(f"- Repository: `{self.repo}`\n", f.read())
        self.assertNotEqual(new["pane"], old["pane"])
        self.assertEqual((new["workspace"], new["home"]), (old["workspace"], old["home"]))
        calls = fake_herdr.calls(self.fake)
        created = max(i for i, c in enumerate(calls) if c[:2] == ["tab", "create"])
        closed = calls.index(["tab", "close", old["tab"]])
        self.assertLess(created, closed)
        self.assertLess(closed, max(i for i, c in enumerate(calls) if c[:2] == ["agent", "start"]))
        run = self.runs("p-impl")
        self.assertEqual((len(run), run[0]["pane"]), (1, new["pane"]))
        self.assertEqual(self.workers()["p-impl"]["pane"], new["pane"])
        self.assertEqual(self.workers()["p-impl"]["model"], "fable")

    def test_replace_checks_background_after_the_agent_settles(self):
        args = SimpleNamespace(name="busy", force_replace=False)
        pane_tokens = {}

        def snapshot(name):
            return {"agent": "claude", "tab": "t", "focused": False, "tokens": pane_tokens.copy()}

        def settle(name, tab):
            pane_tokens["background"] = "1"
            return "done"

        with (patch.object(start, "recorded_tab", side_effect=snapshot),
              patch.object(start, "replacement_status", side_effect=settle),
              self.assertRaisesRegex(start.Failed, "its own background task runs")):
            start.check_replaceable(args)

    def test_replace_uses_the_last_status_when_the_user_leaves_the_pane(self):
        args = SimpleNamespace(name="busy", force_replace=False)
        entry = {"agent": "claude", "pane": "p", "tab": "t"}
        first = {"agent_status": "done", "focused": True}
        for status in ("working", "blocked", "done", "idle"):
            latest = {"agent_status": status, "focused": False}
            with (self.subTest(status=status),
                  patch.object(start, "recorded_tab", side_effect=[dict(entry, **first), dict(entry, **latest)]) as read,
                  patch.object(start, "replacement_status", return_value="done")):
                if status in ("working", "blocked"):
                    with self.assertRaisesRegex(start.Failed, f"its agent is {status}"):
                        start.check_replaceable(args)
                else:
                    start.check_replaceable(args)
                self.assertEqual(read.call_args_list, [call("busy")] * 2)

    def test_replace_waits_only_for_working_agy(self):
        for agent, polls, final in (("agy", 2, "idle"), ("agy", 9, "idle"), ("agy", 9, "working"),
                                    ("claude", 0, "working"), ("codex", 0, "working")):
            with self.subTest(agent=agent, polls=polls, final=final):
                args = SimpleNamespace(name="busy", force_replace=False)
                entry = {"agent": agent, "tab": "t", "focused": False}
                clock = Mock()
                clock.monotonic.side_effect = lambda clock=clock: clock.sleep.call_count * 0.5
                replies = [({"agent": {"agent_status": status}}, None) for status in ["working"] * polls + [final]]
                with patch.object(start, "recorded_tab", return_value=entry) as location, \
                     patch.object(start.herdr_cli, "call", side_effect=replies) as get:
                    if final == "idle":
                        start.check_replaceable(args, clock)
                    else:
                        with self.assertRaisesRegex(start.Failed, "busy is not replaced: its agent is working"):
                            start.check_replaceable(args, clock)
                    self.assertEqual(location.call_args_list, [call("busy")] * (2 if final == "idle" else 1))
                    self.assertEqual(get.call_args_list[:1], [call("agent", "get", "busy", timeout=120)])
                    self.assertEqual(get.call_args_list[1:], [call("agent", "get", "busy", timeout=5 - i * 0.5)
                                                          for i in range(1, polls + 1)])
                    self.assertEqual(clock.sleep.call_args_list, [call(0.5)] * (10 if final == "working" and polls else polls))

    def test_agy_uses_focus_and_location_after_settling(self):
        for focused in (False, True):
            with self.subTest(focused=focused):
                args = SimpleNamespace(name="busy", force_replace=False)
                before = {"agent": "agy", "tab": "old", "focused": not focused}
                after = dict(before, tab="current", focused=focused)
                clock = Mock()
                clock.monotonic.return_value = 0
                with patch.object(start, "recorded_tab", side_effect=[before, after]), \
                     patch.object(start, "replacement_status", side_effect=["working", "idle"]):
                    if focused:
                        with self.assertRaisesRegex(start.Failed, "the user is looking at its tab.*tab current was not closed"):
                            start.check_replaceable(args, clock)
                    else:
                        start.check_replaceable(args, clock)

    def test_agy_timeout_keeps_working_refusal_without_location_lookup(self):
        args = SimpleNamespace(name="busy", force_replace=False)
        entry = {"agent": "agy", "tab": "t", "focused": False}
        clock = Mock()
        clock.monotonic.side_effect = [0, 0, 0.5, 5, 5]
        with patch.object(start, "recorded_tab", return_value=entry) as location, \
             patch.object(start.herdr_cli, "call", side_effect=[
                 ({"agent": {"agent_status": "working"}}, None),
                 (None, start.herdr_cli.UNAVAILABLE),
             ]):
            with self.assertRaisesRegex(start.Failed, "its agent is working"):
                start.check_replaceable(args, clock)
            location.assert_called_once_with("busy")

    def test_agy_poll_deadline(self):
        for arrival in (4.99, 5.0, 5.01):
            with self.subTest(arrival=arrival):
                args = SimpleNamespace(name="busy", force_replace=False)
                entry = {"agent": "agy", "tab": "t", "focused": False}
                clock = Mock()
                clock.monotonic.side_effect = [0, 0, 0.5, arrival]
                with patch.object(start, "recorded_tab", return_value=entry) as location, \
                     patch.object(start.herdr_cli, "call", side_effect=[
                         ({"agent": {"agent_status": "working"}}, None),
                         ({"agent": {"agent_status": "idle"}}, None),
                     ]) as poll:
                    if arrival <= 5:
                        start.check_replaceable(args, clock)
                    else:
                        with self.assertRaisesRegex(start.Failed, "its agent is working"):
                            start.check_replaceable(args, clock)
                    self.assertEqual(location.call_args_list, [call("busy")] * (2 if arrival <= 5 else 1))
                    self.assertEqual(poll.call_args_list[1:], [call("agent", "get", "busy", timeout=4.5)])

    def test_close_replaced_only_closes_a_tab_with_the_worker_label(self):
        for label in ("busy", "another", None):
            with self.subTest(label=label):
                args = SimpleNamespace(name="busy", replace=True, old_tab={"tab": "old", "pane": "old:p1"})
                state = SimpleNamespace(pane={"tab": "new"}, replaced_closed=False)
                tab = {"label": label, "agent_status": "working", "focused": True}
                with patch("hpw.start.start_location.herdr_cli.call", return_value=({"tab": tab}, None)) as query:
                    start.close_replaced(args, state)
                    expected = [call("tab", "get", "old", timeout=120)]
                    if label == args.name:
                        expected.append(call("tab", "close", "old", timeout=120))
                    self.assertEqual(query.call_args_list, expected)
                    self.assertEqual(state.replaced_closed, label == args.name)

    def test_replace_blockers_boundaries(self):
        # the rule references/deliver.md gives: a worker is not replaced while its agent's turn runs or waits on a
        # dialog, while its own background task runs, or while the user looks at its tab
        from hpw.start import start as start_py
        for status in ("working", "blocked", "idle", "done", None):
            for background in (True, False):
                for focused in (True, False):
                    with self.subTest(status=status, background=background, focused=focused):
                        entry = {"tokens": {"background": background}, "focused": focused}
                        found = start_py.replace_blockers(status, entry)
                        self.assertEqual(len(found), (status in ("working", "blocked")) + background + focused)

    def test_replace_skips_handled_tokens_left_on_the_pane(self):
        for tokens in ({"seq": "12", "kind": "question"}, {"stop_seq": "12", "stop": "quota", "mark": "12"}):
            entry = {"pane": "p", "focused": False, "tokens": tokens}
            for position in (11, 12, 13):
                with self.subTest(tokens=tokens, position=position):
                    entry["cursor"] = {"declared": position, "mark": position}
                    self.assertEqual(bool(start.replace_blockers("done", entry)), position < 12)

    def replace_again(self, name, *extra, expect=0, env=None):
        """--replace the worker `name` started; the calls herdr got for it."""
        before = len(fake_herdr.calls(self.fake))
        out, _ = self.start(name, "--replace", *extra, worktree=False, expect=expect, env=env)
        return out, fake_herdr.calls(self.fake)[before:]

    def test_replace_keeps_a_busy_worker_unless_forced(self):
        for why, env in (("its agent is working", {"FAKE_HERDR_AGENT_STATUS": "working"}),
                         ("its agent is blocked", {"FAKE_HERDR_AGENT_STATUS": "blocked"}),
                         ("the user is looking at its tab", {"FAKE_HERDR_FOCUSED": "1"}),
                         ("its own background task runs", {"background": True})):
            with self.subTest(why=why):
                name = "busy-" + why.split()[-1]
                old, _ = self.start(name)
                if env.pop("background", None):
                    self.publish(old["pane"], background="1")
                r = subprocess.run([sys.executable, START, "--name", name, "--summary", "s", "--brief",
                                    self.brief(name), "--replace"], env=dict(self.env, **env), capture_output=True,
                                   text=True, check=False)
                self.assertEqual(r.returncode, 1)
                self.assertIn(why, r.stderr)
                self.assertIn(f"its tab {old['tab']} was not closed", r.stderr)
                self.assertIn("--force-replace", r.stderr)
                self.assertEqual(self.workers()[name]["pane"], old["pane"])
                _, calls = self.replace_again(name, "--force-replace", env=env)
                self.assertIn(["tab", "close", old["tab"]], calls)

    def publish(self, pane, **tokens):
        with patch.dict(os.environ, self.env):
            if "stop" in tokens:
                tokens["stop_seq"] = "12"
            else:
                tokens["seq"] = "12"
            start.metadata.update(pane, tokens)

    def test_replace_keeps_reports_until_handled_or_forced(self):
        for name, tokens in (("declared", {"kind": "result"}), ("stopped", {"stop": "quota"})):
            with self.subTest(name=name):
                old, _ = self.start(name)
                self.publish(old["pane"], **tokens)
                self.start(name, "--replace", worktree=False, expect=1, error="unreturned report")
                self.assertNotIn(["tab", "close", old["tab"]], self.calls("tab", "close"))
                _, calls = self.replace_again(name, "--force-replace")
                self.assertIn(["tab", "close", old["tab"]], calls)

    def test_an_idle_worker_is_replaced(self):
        old, _ = self.start("calm")
        new, calls = self.replace_again("calm", env={"FAKE_HERDR_AGENT_STATUS": "idle"})
        self.assertIn(["tab", "close", old["tab"]], calls)
        _, calls = self.replace_again("calm", env={"FAKE_HERDR_AGENT_GET": "agent_not_found"})   # its agent exited
        self.assertIn(["tab", "close", new["tab"]], calls)

    def test_force_replace_goes_with_replace_only(self):
        _, _ = self.start("f", "--force-replace", expect=1)

    def test_a_replace_that_fails_says_the_old_tab_is_closed(self):
        old, _ = self.start("gone")
        r = subprocess.run([sys.executable, START, "--name", "gone", "--summary", "s", "--brief", self.brief("gone"),
                            "--replace"], env=dict(self.env, FAKE_HERDR_AGENT_START="timeout",
                                                   FAKE_HERDR_RENAME="name_taken"), capture_output=True, text=True, check=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn(f"its tab {old['tab']} was already closed", r.stderr)
        # The brief outlives the closed tab and its id.
        bad = self.brief("gone")   # a brief that fails before anything is placed
        with open(bad, "a") as f:
            f.write("{{left}}\n")
        r = subprocess.run([sys.executable, START, "--name", "gone", "--summary", "s", "--brief", bad, "--replace"],
                           env=self.env, capture_output=True, text=True, check=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("its tab was already closed", r.stderr)

    def test_every_start_command_result_key_is_in_the_output(self):
        # The start.py command row and its error list name the output fields step 3 acts on and their values.
        import re
        with open(os.path.join(SKILL_DIR, "SKILL.md")) as f:
            text = f.read()
        row = next(line for line in text.splitlines() if line.startswith("| `start.py` |"))
        heading = "`start.py` errors (what an exit tells the user is the turn's last message, Deciding and stopping):"
        self.assertIn(heading, text)
        errors = text.split(heading, 1)[1].strip().split("\n\n", 1)[0]
        read = set(re.findall(r"`([a-z_]+)`", row.split("|")[4] + "\n" + errors))
        self.assertLessEqual({"base", "home", "task_line", "failed_step", "integration", "install"}, read)
        self.config({"events": {"post-start": [{"name": "check", "run": "exit 2"}]}})
        outs = [self.start("h", expect=4, env={"FAKE_HERDR_SESSION_START": "s1",
                                               "FAKE_HERDR_TURN_END": "Ok."})[0]]          # failed_step, task_line
        self.config({"events": {"post-start": [{"prompt": "/tdd"}]}})
        outs.append(self.start("g", expect=2, env={"FAKE_HERDR_AGENT_START": "blocked"})[0])   # dialog
        self.config({})
        outs.append(self.start("n", env={"FAKE_HERDR_SESSION_START": "",
                                         "FAKE_HERDR_INTEGRATION": "claude: not installed (/hooks)"})[0])
        keys = {k for o in outs for k in o} | {k for o in outs for st in o["steps"]["post-start"] for k in st}
        keys.update(outs[-1]["integration"])
        values = set(start.RUNNING) | {"true", "false", "null", "stopped", "missing", "outdated"}
        self.assertIn("dialog", keys)
        self.assertEqual(read - keys - values, set())


if __name__ == "__main__":
    unittest.main()
