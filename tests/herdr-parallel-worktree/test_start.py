"""Tests for scripts/start.py against fake_herdr.py, with a throwaway git repository and a temporary DATA_DIR
and agy settings file. No agent runs and nothing touches the user's herdr, registry or agy settings.
Run from the repo root: python3 -m unittest discover -s tests/herdr-parallel-worktree -v
"""
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

from skill_paths import SKILL_DIR
from test_finalize import NO_BRANCH_TAIL, READ_ONLY_TAIL, SUBAGENTS, TAIL

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(SKILL_DIR, "scripts")
START = os.path.join(SCRIPTS, "start.py")
RUNS = os.path.join(SCRIPTS, "runs.py")
sys.path.insert(0, HERE)
sys.path.insert(0, SCRIPTS)
import agents  # noqa: E402
import fake_herdr  # noqa: E402

BRIEF = "# [{name}] Task\n\n## Goal\nDo it.\n"


class StartTest(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.fake = os.path.join(self.tmp, "fake")
        os.makedirs(self.fake)
        self.data = os.path.join(self.tmp, "data")
        self.briefs = os.path.join(self.data, "herdr-parallel-worktree", "briefs")
        os.makedirs(self.briefs)
        self.repo = os.path.join(self.tmp, "repo")
        self.agy = os.path.join(self.tmp, "agy-settings.json")
        gitconfig = os.path.join(self.tmp, "gitconfig")
        open(gitconfig, "w").close()
        env = {k: v for k, v in os.environ.items() if not k.startswith(("HERDR_", "FAKE_HERDR_"))}
        self.codex_hooks = os.path.join(self.tmp, "codex-hooks.json")
        self.agy_hooks = os.path.join(self.tmp, "agy-hooks.json")
        self.env = dict(env, HERDR_SKILLS_DATA_HOME=self.data, HERDR_PW_AGY_SETTINGS=self.agy,
                        HERDR_PW_CODEX_HOOKS=self.codex_hooks, HERDR_PW_AGY_HOOKS=self.agy_hooks,
                        HERDR_PW_CLAUDE_SETTINGS=os.path.join(self.tmp, "claude-settings.json"),
                        HERDR_PW_MARKER_MS="300", FAKE_HERDR_STARTED_ONLY="1",
                        HERDR_WORKSPACE_ID="w0", HERDR_PW_QUIET_MS="50", FAKE_HERDR_DIR=self.fake,
                        FAKE_HERDR_REPO=self.repo, FAKE_HERDR_REPO_KEY=os.path.join(self.repo, ".git"),
                        PATH=fake_herdr.install(os.path.join(self.tmp, "bin")) + os.pathsep + os.environ["PATH"],
                        GIT_CONFIG_GLOBAL=gitconfig, GIT_CONFIG_NOSYSTEM="1", GIT_AUTHOR_NAME="t",
                        GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
        os.makedirs(self.repo)
        for cmd in (["init", "-q", "-b", "main"], ["commit", "-q", "--allow-empty", "-m", "init"]):
            subprocess.run(["git", "-C", self.repo, *cmd], env=self.env, check=True)

    def config(self, obj):
        with open(os.path.join(self.data, "herdr-parallel-worktree", "config.json"), "w") as f:
            json.dump(obj, f)

    def brief(self, name):
        path = os.path.join(self.briefs, f"{name}-1.md")
        with open(path, "w") as f:
            f.write(BRIEF.format(name=name))
        return path

    def start(self, name, *extra, worktree=True, expect=0, env=None):
        brief = self.brief(name)
        where = (["--root", self.repo, "--branch", f"b-{name}", "--base", "HEAD", "--path", f".worktrees/{name}"]
                 if worktree else [])
        r = subprocess.run([sys.executable, START, "--name", name, "--summary", f"Task {name}", "--brief", brief,
                            *where, *extra], env=dict(self.env, **(env or {})), capture_output=True, text=True)
        self.assertEqual(r.returncode, expect, r.stderr)
        return (json.loads(r.stdout) if r.stdout.strip() else None), brief

    def calls(self, *prefix):
        return [c for c in fake_herdr.calls(self.fake) if c[:len(prefix)] == list(prefix)]

    def runs(self, name):
        r = subprocess.run([sys.executable, RUNS, "show", "--root", self.repo, "--name", name], env=self.env,
                           capture_output=True, text=True, check=True)
        return json.loads(r.stdout)

    def registry(self):
        path = os.path.join(self.data, "herdr-parallel-worktree", "agents.json")
        if not os.path.exists(path):
            return {}
        with open(path) as f:
            return json.load(f)

    def assert_closing(self, brief, tail):
        with open(brief) as f:
            text = f.read()
        self.assertTrue(text.endswith(SUBAGENTS + "\n\n" + tail + "\n"), text)
        self.assertEqual(text.count(SUBAGENTS), 1)
        for candidate in (TAIL, NO_BRANCH_TAIL, READ_ONLY_TAIL):
            self.assertEqual(text.count(candidate), int(candidate == tail))

    def test_worktree_worker_starts_and_is_recorded(self):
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
        settings = os.path.join(self.data, "herdr-parallel-worktree", "settings", "a.json")
        self.assertEqual(start[0][start[0].index("--") + 1:], agents.agent_argv("claude", cfg, line,
                                                                                 settings=settings))
        run = self.runs("a")[0]
        self.assertEqual((run["state"], run["summary"], run["worktree"], run["placement"], run["pane"]),
                         ("open", "Task", wt, "workspace", out["pane"]))
        self.assertEqual(run["base"], subprocess.run(["git", "-C", self.repo, "rev-parse", "HEAD"], env=self.env,
                                                     capture_output=True, text=True).stdout.strip())
        self.assertEqual(run["from_branch"], "main")   # --base HEAD went to herdr as the branch's name
        self.assertEqual(self.calls("worktree", "create")[0][self.calls("worktree", "create")[0].index("--base") + 1],
                         "main")
        self.assertEqual(out["recorded"], ["agents.json"])
        tab = self.registry()["a"]
        self.assertEqual((tab["agent"], tab["model"], tab["effort"], tab["mode"], tab["home"], tab["pane"]),
                         ("claude", "opus", "medium", "worktree", wt, out["pane"]))
        with open(brief) as f:
            self.assertIn(f"- Worktree: `{wt}` (branch `b-a`)\n- Repository: `{self.repo}`\n- Worker: `a`\n", f.read())
        self.assertIn(f"HERDR_PW_HOME={wt}", self.calls("tab", "create")[0])

    def test_existing_branch_reopens_cleaned_worker_with_fresh_session_and_steps(self):
        first, old_brief = self.start("reopen", env={"FAKE_HERDR_SESSION_START": "old"})
        subprocess.run(["git", "-C", self.repo, "worktree", "remove", first["home"]], env=self.env, check=True)
        # The old name disappears from herdr, while its brief and registry entry remain.
        os.remove(os.path.join(self.fake, "state.json"))
        self.config({"events": {"pre-start": [{"run": "test \"$HERDR_PW_BRANCH\" = b-reopen"}],
                                "post-start": [{"prompt": "Prepare the worktree."}]}})
        new_brief = os.path.join(self.briefs, "reopen-2.md")
        with open(new_brief, "w") as f:
            f.write(BRIEF.format(name="reopen") + f"See {old_brief}.\n")
        env = dict(self.env, FAKE_HERDR_SESSION_START="new", FAKE_HERDR_TURN_END="ok")
        result = subprocess.run([sys.executable, START, "--name", "reopen", "--summary", "Fresh task",
                                 "--brief", new_brief, "--root", self.repo, "--branch", "b-reopen",
                                 "--existing", "--path", first["home"]], env=env, capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        out = json.loads(result.stdout)
        self.assertEqual(out["home"], first["home"])
        self.assertEqual([x["result"] for x in out["steps"]["pre-start"]], ["ok"])
        self.assertEqual([x["result"] for x in out["steps"]["post-start"]], ["ok"])
        self.assertEqual(self.registry()["reopen"]["session"], "new")
        self.assertNotIn("--resume", self.calls("agent", "start")[-1])
        self.assertNotIn("--base", self.calls("worktree", "create")[-1])
        self.assertTrue(os.path.isfile(old_brief))

    def test_herdr_repository_trust_refusal_is_reported(self):
        brief = self.brief("untrusted")
        env = dict(self.env, FAKE_HERDR_CREATE_ERROR="repository ownership is untrusted")
        result = subprocess.run([sys.executable, START, "--name", "untrusted", "--summary", "Task",
                                 "--brief", brief, "--root", self.repo, "--branch", "b-untrusted",
                                 "--base", "HEAD"], env=env, capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 1)
        self.assertIn("repository ownership is untrusted", result.stderr)
        self.assertEqual(self.calls("agent", "start"), [])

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

    def test_failing_pre_start_starts_no_agent_and_names_what_is_left(self):
        self.config({"events": {"pre-start": [{"name": "deps", "run": "exit 4"}]}})
        brief = self.brief("f")
        r = subprocess.run([sys.executable, START, "--name", "f", "--summary", "s", "--brief", brief, "--root",
                            self.repo, "--branch", "b-f", "--base", "HEAD", "--path", ".worktrees/f"], env=self.env,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        wt = os.path.join(self.repo, ".worktrees", "f")
        self.assertEqual(self.calls("agent", "start"), [])
        self.assertTrue(os.path.isdir(wt))
        ws = self.calls("worktree", "create") and "wf1"
        self.assertIn(f"Left in place: worktree {wt} (branch b-f, new); workspace {ws}.", r.stderr)
        self.assertIn("Remove them before starting this worker again", r.stderr)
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
        # the answer to that line was waited for and kept from the orchestrator
        self.assertEqual(os.listdir(os.path.join(self.data, "herdr-parallel-worktree", "events")), ["seen"])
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
        self.assertEqual(settings, os.path.join(self.data, "herdr-parallel-worktree", "settings", "s.json"))
        with open(settings) as f:
            hooks = json.load(f)["hooks"]
        report = os.path.join(SCRIPTS, "hooks", "report.py")
        cmd = lambda arg: f'python3 -S "{report}" --agent claude {arg}'   # noqa: E731
        self.assertEqual({e: [(g.get("matcher"), [h["command"] for h in g["hooks"]]) for g in groups]
                          for e, groups in hooks.items()},
                         {"SessionStart": [(None, [cmd("session-start")])], "Stop": [(None, [cmd("stop")])],
                          "StopFailure": [(None, [cmd("stop-failure")])],
                          "PreToolUse": [("AskUserQuestion", [cmd("ask")])]})
        # the marker arrived while start.py waited: the reports are live, nothing more is sent
        self.assertTrue(out["hooks_live"])
        self.assertEqual(self.registry()["s"]["session"], "sess-1")
        self.assertEqual(self.calls("agent", "prompt"), [])

    def test_no_marker_sends_the_result_path_line(self):
        out, brief = self.start("m")
        result = os.path.join(self.data, "herdr-parallel-worktree", "results", "m.md")
        line = f"Also write your `## Result` or `## Question` section, as it stands, to {result}."
        self.assertEqual((out["hooks_live"], out["result_path"]), (False, result))
        self.assertEqual(self.calls("agent", "prompt"), [["agent", "prompt", "m", line]])
        tab = self.registry()["m"]
        self.assertEqual((tab["hooks_live"], tab["result_path"]), (False, result))
        self.assertLessEqual(tab["marker_until"], int(__import__("time").time() * 1000))   # closed on giving up
        with open(brief) as f:
            self.assertIn(line, f.read())

    def test_dialog_with_codex_hooks_puts_the_result_line_in_the_brief(self):
        # codex asks for folder trust once per repository; its hooks may not be trusted yet either
        codex = os.path.join(self.tmp, "bin", "codex")
        open(codex, "a").close()
        os.chmod(codex, 0o755)
        subprocess.run([sys.executable, os.path.join(SCRIPTS, "hooks", "manage.py"), "on",
                        "--skill-dir", os.path.dirname(SCRIPTS)], env=self.env, check=True,
                       capture_output=True)
        screen = os.path.join(HERE, "fixtures", "screens", "codex-folder-trust.txt")
        out, brief = self.start("k", "--agent", "codex", expect=2, env={"FAKE_HERDR_SCREEN": screen})
        with open(brief) as f:
            self.assertIn("as it stands, to " + out["result_path"], f.read())
        self.assertEqual(self.calls("agent", "prompt"), [])

    def test_unregistered_codex_hooks_go_in_the_brief(self):
        # no codex hooks registered: the brief asks for the result file before the worker reads it, so no wait and
        # nothing sent
        out, brief = self.start("c", "--agent", "codex", env={"FAKE_HERDR_SESSION_START": "x"})
        self.assertEqual(out["hooks_live"], False)
        self.assertEqual(self.calls("agent", "prompt"), [])
        with open(brief) as f:
            self.assertIn("as it stands, to " + out["result_path"], f.read())
        self.assertIsNone(self.registry()["c"]["session"])
        self.assertNotIn("--settings", self.calls("agent", "start")[0])

    def test_from_a_linked_worktree(self):
        # the worker starts from the session's checkout (its HEAD and branch); a relative convention path
        # resolves against the main checkout, which names the repository
        co = os.path.join(self.tmp, "co")
        subprocess.run(["git", "-C", self.repo, "worktree", "add", "-q", "-b", "side", co], env=self.env, check=True)
        subprocess.run(["git", "-C", co, "commit", "-q", "--allow-empty", "-m", "side"], env=self.env, check=True)
        brief = self.brief("z")
        r = subprocess.run([sys.executable, START, "--name", "z", "--summary", "s", "--brief", brief, "--root", co,
                            "--branch", "b-z", "--base", "HEAD", "--path", ".worktrees/z"], env=self.env,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        run = self.runs("z")[0]
        head = subprocess.run(["git", "-C", co, "rev-parse", "HEAD"], env=self.env, capture_output=True,
                              text=True).stdout.strip()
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
        self.assertEqual(self.registry()["d"]["mode"], "dir")
        self.assert_closing(brief, NO_BRANCH_TAIL)

    def test_a_tab_beside_a_dir_worker_names_no_worktree(self):
        # the --dir worker works in a linked worktree the user made: no brief may claim it for cleanup
        own = os.path.join(self.tmp, "users-own")
        subprocess.run(["git", "-C", self.repo, "worktree", "add", "-q", "-b", "own", own], env=self.env, check=True)
        self.start("d", "--dir", own, worktree=False)
        out, brief = self.start("drev", "--tab-of", "d", worktree=False)
        self.assert_closing(brief, READ_ONLY_TAIL)
        self.assertEqual((out["mode"], out["home"]), ("tab-of", own))
        with open(brief) as f:
            text = f.read()
        self.assertIn(f"- Working directory: `{own}`", text)
        self.assertNotIn("- Worktree:", text)
        self.assertFalse(any(v.startswith("HERDR_PW_HOME") for v in self.calls("tab", "create")[-1]))
        self.assertEqual(self.runs("drev") + self.runs("d"), [])
        out, brief = self.start("drev", "--replace", worktree=False)    # its own entry says tab-of, with no root
        self.assert_closing(brief, READ_ONLY_TAIL)
        with open(brief) as f:
            self.assertNotIn("- Worktree:", f.read())
        self.assertFalse(any(v.startswith("HERDR_PW_HOME") for v in self.calls("tab", "create")[-1]))
        self.assertEqual(self.runs("drev"), [])

    def test_dialog_exits_2_without_answering(self):
        out, _ = self.start("q", expect=2, env={"FAKE_HERDR_AGENT_START": "agent_not_ready"})
        self.assertIn("Do not push or open a pull request.", out["dialog"])   # the screen, as herdr prints it
        self.assertEqual(self.calls("pane", "send-keys") + self.calls("pane", "send-text"), [])
        # the worker exists, so it is recorded: cleanup and the report find it like any other
        self.assertEqual(self.runs("q")[0]["state"], "open")
        self.assertIn("q", self.registry())

    def test_start_reports_a_dialog_on_an_idle_pane(self):
        # herdr may report claude's --add-dir trust question as `idle`: the screen decides
        screen = os.path.join(HERE, "fixtures", "screens", "claude-add-dir-trust.txt")
        out, _ = self.start("y", expect=2, env={"FAKE_HERDR_AGENT_START": "idle", "FAKE_HERDR_SCREEN": screen})
        self.assertEqual(out["status"], "idle")
        self.assertIn("Is this a directory you created or one you trust?", out["dialog"])
        self.assertEqual(self.runs("y")[0]["state"], "open")

    def test_a_failed_rename_is_a_failure(self):
        # an agent herdr could not name is out of reach of send.py and the hooks: say so, do not record it
        r = subprocess.run([sys.executable, START, "--name", "n", "--summary", "s", "--brief", self.brief("n"),
                            "--root", self.repo, "--branch", "b-n", "--base", "HEAD"],
                           env=dict(self.env, FAKE_HERDR_AGENT_START="timeout", FAKE_HERDR_RENAME="name_taken"),
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn("name_taken", r.stderr)
        self.assertIn("Left in place: worktree", r.stderr)
        self.assertNotIn("n", self.registry())

    def test_interrupted_start_takes_back_agy_trust(self):
        import signal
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

    def test_timeout_names_the_agent(self):
        out, _ = self.start("t", env={"FAKE_HERDR_AGENT_START": "timeout", "FAKE_HERDR_PANE_STATUS": "working"})
        self.assertEqual(out["status"], "working")
        self.assertEqual(self.calls("agent", "rename"), [["agent", "rename", out["pane"], "t"]])
        # herdr's `unknown` still means an agent runs there: name and record it, do not drop it
        out, _ = self.start("u", env={"FAKE_HERDR_AGENT_START": "timeout", "FAKE_HERDR_PANE_STATUS": "unknown"})
        self.assertEqual(out["status"], "unknown")
        self.assertEqual(self.runs("u")[0]["state"], "open")

    def test_refuses_inside_a_worker(self):
        r = subprocess.run([sys.executable, START, "--name", "x", "--summary", "s", "--brief", self.brief("x"),
                            "--root", self.repo, "--branch", "x", "--base", "HEAD"],
                           env=dict(self.env, HERDR_PW_WORKER="w1"), capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout), (1, ""))
        self.assertIn("w1", r.stderr)
        self.assertEqual(self.runs("x"), [])
        self.assertEqual(fake_herdr.calls(self.fake), [])   # nothing asked of herdr, so nothing made

    def test_usage_error_is_not_the_dialog_code(self):
        # exit 2 means "a dialog is open, the worker is recorded"; a mistyped call must not read that way
        r = subprocess.run([sys.executable, START, "--name", "x", "--summary", "s", "--brief", self.brief("x"),
                            "--root", self.repo, "--branch", "b"], env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 1, r.stderr)
        r = subprocess.run([sys.executable, START, "--name", "x", "--arg", "--yolo"], env=self.env,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 1, r.stderr)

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
        import importlib.util
        import start
        spec = importlib.util.spec_from_file_location("finalize", os.path.join(SCRIPTS, "finalize-brief.py"))
        finalize = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(finalize)
        for tail in (finalize.TAIL, finalize.NO_BRANCH_TAIL, finalize.READ_ONLY_TAIL):
            self.assertTrue(tail.endswith(start.LAST_LINE), tail)

    def test_agy_trust_added_once_and_other_keys_kept(self):
        self.config({"agents": {"agy": {"model": "gemini-4-neon", "effort": "medium"}}})
        with open(self.agy, "w") as f:
            json.dump({"model": "Gemini 4 Neon (Medium)", "trustedWorkspaces": ["/x"]}, f)
        out, brief = self.start("g", "--agent", "agy")
        wt = os.path.join(self.repo, ".worktrees", "g")
        with open(brief) as f:
            self.assertIn("## Worker role", f.read())   # agy's SessionStart adds no context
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

    def test_nothing_is_made_when_a_check_fails(self):
        with open(os.path.join(self.briefs, "bad.md"), "w") as f:
            f.write("# [x] Task\n\n## Goal\n{{goal}}\n")
        r = subprocess.run([sys.executable, START, "--name", "x", "--summary", "s", "--brief",
                            os.path.join(self.briefs, "bad.md"), "--root", self.repo, "--branch", "b-x",
                            "--base", "HEAD"], env=self.env, capture_output=True, text=True)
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
        self.assertEqual(self.registry()["p-rev"]["mode"], "tab-of")
        with open(brief) as f:
            self.assertIn(f"- Worktree: `{impl['home']}` (branch `b-p-impl`)", f.read())
        self.assertIn("HERDR_PW_HOME=", self.calls("tab", "create")[-1])   # empty: not its worktree

    def test_a_replaced_read_only_worker_keeps_its_empty_home_whatever_the_worktree_holds(self):
        # mid-rebase the owner's worktree is on no branch: the read-only worker still gets no worktree of its own
        impl, _ = self.start("p-impl")
        self.start("p-rev", "--tab-of", "p-impl", worktree=False)
        subprocess.run(["git", "-C", impl["home"], "checkout", "-q", "--detach"], env=self.env, check=True)
        out, brief = self.start("p-rev", "--replace", worktree=False)
        self.assert_closing(brief, READ_ONLY_TAIL)
        self.assertIn("HERDR_PW_HOME=", self.calls("tab", "create")[-1])
        with open(brief) as f:
            self.assertIn(f"- Worktree: `{impl['home']}`", f.read())

    def test_tab_modes_follow_where_herdr_has_the_pane(self):
        # a reopen moves the worker (agents.py argv --worker --pane): the new tab goes where its pane now is, and a
        # tab id that no longer carries the worker's label is never closed
        self.start("p-impl")
        import tabs
        os.environ["HERDR_SKILLS_DATA_HOME"] = self.data
        self.addCleanup(os.environ.pop, "HERDR_SKILLS_DATA_HOME")
        tabs.update("p-impl", pane="wNEW:p9", workspace="wOLD")
        new, _ = self.start("p-impl", "--replace", worktree=False)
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
                           text=True)
        self.assertIn("a herdr agent named busy is running (idle): pick another name", r.stderr)
        r = subprocess.run([sys.executable, START, "--name", "x", "--summary", "s", "--brief", self.brief("x"),
                            "--dir", work], env=dict(self.env, FAKE_HERDR_AGENT_GET="server_unavailable", FAKE_HERDR_STARTED_ONLY=""),
                           capture_output=True, text=True)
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
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn(f"worker kept still has its worktree {out['home']}", r.stderr)
        subprocess.run(["git", "-C", self.repo, "worktree", "remove", out["home"]], env=self.env, check=True)
        r = subprocess.run([sys.executable, START, "--name", "kept", "--summary", "s", "--brief", self.brief("kept"),
                            "--root", self.repo, "--branch", "b-kept2", "--base", "HEAD"], env=self.env,
                           capture_output=True, text=True)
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
        entry = self.registry()["owned"]
        self.assertEqual((entry["orchestrator_pane"], entry["orchestrator_session"]), ("w0:p1", "fake-session"))
        self.start("owned", "--replace", worktree=False)
        self.assertEqual(self.registry()["owned"]["orchestrator_pane"], "w0:p1")
        self.start("owned", "--replace", worktree=False, env={"HERDR_PANE_ID": "w0:p2"})
        self.assertEqual(self.registry()["owned"]["orchestrator_pane"], "w0:p2")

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
        self.assertEqual(self.registry()["p-impl"]["pane"], new["pane"])
        self.assertEqual(self.registry()["p-impl"]["model"], "fable")

    def test_replace_blockers_boundaries(self):
        # the rule references/deliver.md gives: a worker is not replaced while its agent's turn runs or waits on a
        # dialog, while its own background task runs, or while the user looks at its tab
        import start as start_py
        for status in ("working", "blocked", "idle", "done", None):
            for background in (True, False):
                for focused in (True, False):
                    with self.subTest(status=status, background=background, focused=focused):
                        found = start_py.replace_blockers(status, {"background": background}, focused)
                        self.assertEqual(len(found), (status in ("working", "blocked")) + background + focused)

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
                    path = os.path.join(self.data, "herdr-parallel-worktree", "agents.json")
                    entries = self.registry()
                    entries[name]["background"] = True
                    with open(path, "w") as f:
                        json.dump(entries, f)
                r = subprocess.run([sys.executable, START, "--name", name, "--summary", "s", "--brief",
                                    self.brief(name), "--replace"], env=dict(self.env, **env), capture_output=True,
                                   text=True)
                self.assertEqual(r.returncode, 1)
                self.assertIn(why, r.stderr)
                self.assertIn(f"its tab {old['tab']} was not closed", r.stderr)
                self.assertIn("--force-replace", r.stderr)
                self.assertEqual(self.registry()[name]["pane"], old["pane"])
                _, calls = self.replace_again(name, "--force-replace", env=env)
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
                                                   FAKE_HERDR_RENAME="name_taken"), capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn(f"its tab {old['tab']} was already closed", r.stderr)
        bad = self.brief("gone")   # a brief that fails before anything is placed
        with open(bad, "a") as f:
            f.write("{{left}}\n")
        r = subprocess.run([sys.executable, START, "--name", "gone", "--summary", "s", "--brief", bad, "--replace"],
                           env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn(f"its tab {self.registry()['gone']['tab']} was not closed", r.stderr)

    def test_every_key_step_3_reads_is_in_the_output(self):
        # every field SKILL.md step 3 reads from the output is one start.py prints, or a value it holds
        import re
        sys.path.insert(0, os.path.join(SCRIPTS, "hooks"))
        import report
        import start
        with open(os.path.join(SKILL_DIR, "SKILL.md")) as f:
            text = f.read()
        step3 = text[text.index("## 3. Start the worker"):text.index("## 4. Wait and watch")]
        read = set(re.findall(r"`([a-z_]+)`", "\n".join(l for l in step3.splitlines() if l.startswith("- **Exit"))))
        self.config({"events": {"post-start": [{"name": "check", "run": "exit 2"}]}})
        outs = [self.start("h", expect=4, env={"FAKE_HERDR_SESSION_START": "s1",
                                               "FAKE_HERDR_TURN_END": "Ok."})[0]]          # failed_step, task_line
        self.config({"events": {"post-start": [{"prompt": "/tdd"}]}})
        outs.append(self.start("g", expect=2, env={"FAKE_HERDR_AGENT_START": "blocked"})[0])   # dialog
        self.config({})
        outs.append(self.start("n", env={"FAKE_HERDR_SESSION_START": ""})[0])
        keys = {k for o in outs for k in o} | {k for o in outs for st in o["steps"]["post-start"] for k in st}
        values = set(start.RUNNING) | {report.classify(r)[0] for r in ("## Result", "## Question", "")} \
            | {"true", "false", "null"}
        self.assertTrue({"notice_config", "result_line_sent", "dialog"} & keys)
        self.assertEqual(read - keys - values, set())


class AgyTrustLockTest(unittest.TestCase):
    def test_writes_wait_for_the_lock(self):
        # two starts (or a start and a cleanup) changing agy's settings at once must not lose each other's entry
        import fcntl
        import time
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        settings = os.path.join(tmp, "settings.json")
        with open(settings, "w") as f:
            json.dump({"model": "m"}, f)
        env = dict(os.environ, HERDR_PW_AGY_SETTINGS=settings, PYTHONPATH=SCRIPTS)
        with open(settings + ".herdr-pw.lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            p = subprocess.Popen([sys.executable, "-c", "import agy_trust; agy_trust.add('/w')"], env=env)
            time.sleep(0.5)
            with open(settings) as f:
                self.assertEqual(json.load(f), {"model": "m"})
            fcntl.flock(lock, fcntl.LOCK_UN)
        self.assertEqual(p.wait(timeout=20), 0)
        with open(settings) as f:
            self.assertEqual(json.load(f), {"model": "m", "trustedWorkspaces": ["/w"]})


if __name__ == "__main__":
    unittest.main()
