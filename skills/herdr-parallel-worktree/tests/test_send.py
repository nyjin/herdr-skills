"""Tests for scripts/send.py against tests/fake_herdr.py, with a temporary DATA_DIR. Nothing reaches a real herdr.
Run from the repo root: python3 -m unittest discover -s skills/herdr-parallel-worktree/tests -v
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(HERE)
SEND = os.path.join(SKILL_DIR, "scripts", "send.py")
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(SKILL_DIR, "scripts"))
import fake_herdr  # noqa: E402


class SendTest(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.fake = os.path.join(self.tmp, "fake")
        os.makedirs(self.fake)
        self.data = os.path.join(self.tmp, "data", "herdr-parallel-worktree")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("HERDR_", "FAKE_HERDR_"))}
        self.env = dict(env, HERDR_SKILLS_DATA_HOME=os.path.dirname(self.data), FAKE_HERDR_DIR=self.fake,
                        PATH=fake_herdr.install(os.path.join(self.tmp, "bin")) + os.pathsep + os.environ["PATH"])

    def send(self, *args, expect=0, **env):
        r = subprocess.run([sys.executable, SEND, "--name", "w", *args], env=dict(self.env, **env),
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, expect, r.stderr)
        return json.loads(r.stdout) if r.stdout.strip() else r.stderr

    def calls(self, *prefix):
        return [c for c in fake_herdr.calls(self.fake) if c[:len(prefix)] == list(prefix)]

    def put(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)

    def test_blocked_is_refused(self):
        out = self.send("--text", "hi", expect=3, FAKE_HERDR_AGENT_STATUS="blocked")
        self.assertEqual((out["sent"], out["status_before"]), (False, "blocked"))
        self.assertEqual(self.calls("agent", "prompt"), [])
        # turning blocked between the check and the send: herdr refuses before sending anything
        out = self.send("--text", "hi", expect=3, FAKE_HERDR_PROMPT="agent_blocked")
        self.assertFalse(out["sent"])

    def test_send_refuses_a_dialog(self):
        # herdr may show a dialog as `idle` (claude's folder trust): typing would answer it
        screen = os.path.join(HERE, "fixtures", "screens", "codex-folder-trust.txt")
        out = self.send("--text", "hi", expect=3, FAKE_HERDR_SCREEN=screen)
        self.assertEqual((out["sent"], out["reason"]), (False, "dialog"))
        self.assertEqual(self.calls("agent", "prompt"), [])

    def test_file_must_exist(self):
        self.assertIn("not found", self.send("--file", os.path.join(self.tmp, "missing.md"), expect=1))
        self.assertEqual(self.calls("agent", "prompt"), [])

    def test_working_waits_then_sends(self):
        out = self.send("--text", "hi", "--wait-ms", "5000", FAKE_HERDR_AGENT_STATUS="working")
        self.assertTrue(out["sent"])
        names = [c[:2] for c in fake_herdr.calls(self.fake)]
        self.assertLess(names.index(["agent", "wait"]), names.index(["agent", "prompt"]))
        self.assertEqual(self.calls("agent", "wait")[0],
                         ["agent", "wait", "w", "--until", "idle", "--until", "done", "--until", "blocked",
                          "--timeout", "5000"])

    def test_file_sends_one_pointer_line(self):
        path = os.path.join(self.tmp, "f.md")
        self.put(path, "x")
        out = self.send("--file", path)
        self.assertEqual(self.calls("agent", "prompt"),
                         [["agent", "prompt", "w", f"[w] Follow-up: read {path} and follow it."]])
        self.assertEqual(out["arrives_as"], "plain")

    def worker(self, **entry):
        """Record worker w at home in a fresh git repository, its reports live in session s1; returns its home."""
        home = os.path.join(self.tmp, "repo")
        subprocess.run(["git", "init", "-q", "-b", "feat", home], check=True)
        self.put(os.path.join(self.data, "agents.json"), json.dumps({"w": dict(
            {"name": "w", "agent": "claude", "home": home, "session": "s1", "hooks_live": True}, **entry)}))
        return home

    def events(self, events):
        self.put(os.path.join(self.data, "config.json"), json.dumps({"events": events}))

    def test_pause_and_resume_send_their_built_in_steps(self):
        self.worker()
        out = self.send("--event", "pause", "--param", "reason=usage limit")
        self.assertEqual((out["steps"], out["failed"]), ([{"name": "wrap-up", "kind": "prompt", "result": "ok"}], None))
        self.send("--event", "resume")
        sent = [c[3] for c in self.calls("agent", "prompt")]
        for path, text in (("wrap-up.md", sent[0]), ("continue.md", sent[1])):
            with open(os.path.join(SKILL_DIR, "assets", path)) as f:
                self.assertEqual(text, f.read().strip().replace("{{reason}}", "usage limit"))

    def test_steps_run_in_order_in_the_workers_directory(self):
        home = self.worker()
        self.events({"resume": [{"name": "check-progress", "skip": True}, {"run": "env > env.txt"},
                                {"prompt": "first"}, {"run": "touch last"}]})
        out = self.send("--event", "resume", FAKE_HERDR_TURN_END="ok", FAKE_HERDR_SESSION_START="s1")
        self.assertEqual([st["result"] for st in out["steps"]], ["ok", "ok", "ok"])
        with open(os.path.join(home, "env.txt")) as f:
            env = dict(line.split("=", 1) for line in f.read().splitlines() if line.startswith("HERDR_PW_"))
        self.assertEqual((env["HERDR_PW_WORKER"], env["HERDR_PW_BRANCH"], env["HERDR_PW_ROOT"], env["HERDR_PW_AGENT"]),
                         ("w", "feat", home, "claude"))
        self.assertTrue(os.path.exists(os.path.join(home, "last")))

    def test_a_question_ends_a_prompt_step_as_failed(self):
        self.worker()
        self.events({"resume": [{"prompt": "second"}]})
        out = self.send("--event", "resume", expect=1, FAKE_HERDR_TURN_END="## Question\nWhich one?",
                        FAKE_HERDR_SESSION_START="s1")
        self.assertEqual(out["failed"], "check-progress")
        self.assertIn("Which one?", out["steps"][0]["error"])
        self.assertEqual(len(self.calls("agent", "prompt")), 1)

    def test_pre_start_runs_in_a_recreated_worktree(self):
        # reopen.md recreates a cleaned worker's worktree and runs pre-start there, with no agent running yet
        # in another repository than the recorded worker of that name: its layer and its own facts apply
        home = self.worker()
        other, wt = os.path.join(self.tmp, "other"), os.path.join(self.tmp, "recreated")
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", other]
        subprocess.run(["git", "init", "-q", "-b", "main", other], check=True)
        subprocess.run(git + ["commit", "-q", "--allow-empty", "-m", "i"], check=True)
        subprocess.run(git + ["worktree", "add", "-q", "-b", "b2", wt], check=True)
        layer = os.path.join(self.data, "repos", re.sub(r"[^A-Za-z0-9]", "-", other), "config.json")
        self.put(layer, json.dumps({"events": {"pre-start": [{"run": "env > env.txt"}]}}))
        self.send("--event", "pre-start", "--dir", wt, "--agent", "codex", FAKE_HERDR_AGENT_GET="agent_not_found")
        with open(os.path.join(wt, "env.txt")) as f:
            env = dict(line.split("=", 1) for line in f.read().splitlines() if line.startswith("HERDR_PW_"))
        self.assertEqual((env["HERDR_PW_BRANCH"], env["HERDR_PW_ROOT"], env["HERDR_PW_AGENT"]), ("b2", other, "codex"))
        self.assertFalse(os.path.exists(os.path.join(home, "env.txt")))

    def test_a_failing_step_ends_the_event(self):
        home = self.worker()
        self.events({"pause": [{"name": "wrap-up", "skip": True}, {"name": "check", "run": "echo no >&2; exit 3"},
                               {"run": "touch later"}]})
        out = self.send("--event", "pause", expect=1)
        self.assertEqual((out["failed"], out["steps"][-1]["error"]), ("check", "exit 3: no"))
        self.assertFalse(os.path.exists(os.path.join(home, "later")))

    def test_unfilled_placeholder_fails_before_any_step(self):
        home = self.worker()
        self.events({"pause": [{"run": "touch ran"}]})
        self.assertIn("{{reason}}", self.send("--event", "pause", expect=1))
        self.assertEqual(self.calls("agent", "prompt"), [])
        self.assertFalse(os.path.exists(os.path.join(home, "ran")))

    def test_pre_cleanup_skips_prompts_without_a_running_agent(self):
        home = self.worker()
        self.events({"pre-cleanup": [{"name": "finish", "prompt": "finish"}, {"run": "touch down"}]})
        out = self.send("--event", "pre-cleanup", "--dir", home, FAKE_HERDR_AGENT_GET="agent_not_found")
        self.assertEqual([(st["name"], st["result"]) for st in out["steps"]], [("finish", "skipped"),
                                                                                ("pre-cleanup[1]", "ok")])
        self.assertEqual(self.calls("agent", "prompt"), [])
        self.assertTrue(os.path.exists(os.path.join(home, "down")))
        # a failing step: the caller keeps the worktree
        self.events({"pre-cleanup": [{"run": "exit 1"}]})
        self.assertEqual(self.send("--event", "pre-cleanup", expect=1)["failed"], "pre-cleanup[0]")

    def test_a_step_waits_for_its_own_turn_and_leaves_reports_to_wait_py(self):
        # the worker is busy: the turn it was in ends while send.py waits, before the prompt goes out
        home = self.worker()
        self.events({"pause": [{"run": "touch after"}]})
        out = self.send("--event", "pause", "--param", "reason=r", FAKE_HERDR_AGENT_STATUS="working",
                        FAKE_HERDR_SESSION_START="s1", FAKE_HERDR_WAIT_TURN_END="## Question\nOld?",
                        FAKE_HERDR_TURN_END="## Result\nwrapped up")
        self.assertEqual(out["failed"], None)
        self.assertTrue(os.path.exists(os.path.join(home, "after")))
        # pause takes no report: the old question and wrap-up's result are still the orchestrator's
        self.assertEqual(len(os.listdir(os.path.join(self.data, "events"))), 2)

    def test_a_refused_prompt_step_exits_3(self):
        self.worker()
        out = self.send("--event", "resume", expect=3, FAKE_HERDR_AGENT_STATUS="blocked")
        self.assertEqual((out["failed"], out["steps"][0]["reason"]), ("check-progress", "blocked"))

    def test_an_agy_turn_that_simply_ended_is_no_failure(self):
        # agy's Stop reports terminationReason NO_TOOL_CALL for every ordinary turn (fixtures/hook-inputs/agy-stop.json)
        import steps
        self.assertIsNone(steps.judged({"kind": "stopped", "reason": "NO_TOOL_CALL"}))
        self.assertIn("rate limit", steps.judged({"kind": "stopped", "reason": "rate limit"}))

    def test_arrives_as(self):
        for text, how in (("a" * 800, "plain"), ("a" * 801, "pasted"), ("a\nb", "pasted")):
            with self.subTest(size=len(text)):
                self.assertEqual(self.send("--text", text)["arrives_as"], how)
        self.assertEqual(self.send("--text", "é")["bytes"], 2)

    def test_receiver_context_from_its_newest_event(self):
        self.assertIsNone(self.send("--text", "x")["receiver_context_tokens"])
        events = os.path.join(self.data, "events")
        self.put(os.path.join(events, "w-1.json"), json.dumps({"name": "w", "context_tokens": 100}))
        self.put(os.path.join(events, "w-x-2.json"), json.dumps({"name": "w-x", "context_tokens": 999}))
        self.assertEqual(self.send("--text", "x")["receiver_context_tokens"], 100)
        # wait.py moves an event it returned to events/seen/: still the newest known
        os.makedirs(os.path.join(events, "seen"))
        os.replace(os.path.join(events, "w-1.json"), os.path.join(events, "seen", "w-1.json"))
        self.assertEqual(self.send("--text", "x")["receiver_context_tokens"], 100)


if __name__ == "__main__":
    unittest.main()
