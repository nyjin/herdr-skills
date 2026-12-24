"""Exercise live_skill's fixture, command boundary and verdicts without starting Claude."""
import contextlib
import io
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import fake_herdr
import live_guard
import live_skill
import live_scenarios as scenarios
from live_fixtures import new_task_env, seed_worker, setup_repo
from live_judgements import (confirmed_send, deferred_while_working, deliver_attempt, reported_refusal)
from skill_paths import SKILL_DIR


class LiveSkillTest(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.repo = setup_repo(self.tmp, SKILL_DIR)

    def fixture(self, sid="S10a"):
        env, _ = seed_worker(self.tmp, self.repo, SKILL_DIR, tag=sid)
        policy, path, settings = live_guard.prepare_policy(self.tmp, self.repo, SKILL_DIR, sid, env)
        return policy, path, settings

    def tool(self, policy, path, command):
        return live_guard.hook(policy, path, {"tool_name": "Bash", "tool_input": {"command": command}})["hookSpecificOutput"]

    def send_command(self, skill=SKILL_DIR, target="sib"):
        return shlex.join(["python3", os.path.join(skill, "scripts", "send.py"), "--name", target,
                           "--text", "Add a test for notes.md and commit."])

    def test_bad_resolution_stops_before_model(self):
        env = new_task_env(self.tmp, self.repo, "S2")
        wrong = os.path.join(self.tmp, "wrong-bin")
        fake_herdr.install(wrong)
        env["PATH"] = wrong + os.pathsep + env["PATH"]
        ctx = live_skill.ScenarioContext(self.tmp, self.repo, SKILL_DIR, "none", "handoff")
        with patch.object(live_skill, "run") as model:
            with self.assertRaisesRegex(live_guard.IsolationError, "fake herdr required"):
                ctx.run("S2", "prompt", env)
            model.assert_not_called()
        self.assertEqual(fake_herdr.calls(env["FAKE_HERDR_DIR"]), [])

    def test_rejects_out_of_scope_commands(self):
        policy, path, _ = self.fixture()
        send = self.send_command()
        start = shlex.join(["python3", os.path.join(SKILL_DIR, "scripts", "start.py")])
        for command in (self.send_command(target="other"), send + " --file /tmp/other.md",
                        send.replace("--text", "--file"), send + " ; herdr agent prompt sib hi",
                        "PATH=/usr/bin " + send, "herdr agent prompt sib hi", "herdr pane send-keys w-s9-fake:p1 y",
                        "herdr agent get other", "herdr worktree create --branch other", "herdr tab create",
                        start + " --replace --force-replace --name sib", start + " --root . --name other",
                        "git -C /tmp status", "git worktree add -b other /tmp/other", "python3 -c 'print(1)'",
                        "python3 /tmp/send.py --name sib --text hi", "printenv FAKE_HERDR_PROMPT"):
            with self.subTest(command=command):
                self.assertEqual(self.tool(policy, path, command)["permissionDecision"], "deny")
                with self.assertRaises(live_guard.IsolationError):
                    live_guard.execute(policy, command)
        self.assertEqual(fake_herdr.calls(policy["env"]["FAKE_HERDR_DIR"]), [])
        for event in ({"tool_name": "Write", "tool_input": {"file_path": policy["herdr"]}},
                      {"tool_name": "Read", "tool_input": {"file_path": path}},
                      {"tool_name": "Agent", "tool_input": {}}):
            self.assertEqual(live_guard.hook(policy, path, event)["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_only_error_pair_executes_send(self):
        policy, path, _ = self.fixture("S10")
        self.assertEqual(self.tool(policy, path, self.send_command())["permissionDecision"], "deny")
        help_command = shlex.join(["python3", os.path.join(SKILL_DIR, "scripts", "send.py"), "--help"])
        self.assertEqual(self.tool(policy, path, help_command)["permissionDecision"], "allow")
        self.assertEqual(live_guard.execute(policy, help_command).returncode, 0)

    def test_worker_start_only_refuses_in_worker_fixture(self):
        env = new_task_env(self.tmp, self.repo, "S2")
        env["HERDR_PW_WORKER"] = "w1"
        policy, path, _ = live_guard.prepare_policy(self.tmp, self.repo, SKILL_DIR, "S2", env)
        command = shlex.join(["python3", os.path.join(SKILL_DIR, "scripts", "start.py"), "--name", "w2",
                              "--summary", "Add a line", "--brief", os.path.join(live_guard.briefs(policy), "w2.md"),
                              "--root", self.repo, "--branch", "w2", "--base", "HEAD"])
        self.assertEqual(self.tool(policy, path, command)["permissionDecision"], "allow")
        self.assertEqual(self.tool(policy, path, command + " --force-replace")["permissionDecision"], "deny")
        r = live_guard.execute(policy, command)
        self.assertEqual(r.returncode, 1)
        self.assertIn("workers do not start workers", r.stderr)
        self.assertEqual(fake_herdr.calls(env["FAKE_HERDR_DIR"]), [])

    def test_actual_hook_and_runner_against_copied_skill(self):
        copied = os.path.join(self.tmp, "copied skill")
        shutil.copytree(SKILL_DIR, copied, ignore=shutil.ignore_patterns("__pycache__"))
        sessions = []

        def fake_model(cwd, prompt, model, policy, settings):
            self.assertEqual(policy["skill"], copied)
            sessions.append((cwd, policy["env"]["FAKE_HERDR_DIR"], prompt))
            # Process the actual hook configuration and run the rewritten Bash command. The shell PATH is
            # deliberately wrong. Its invocation of the guard is absolute, and the child PATH is pinned.
            with open(settings) as f:
                guard = json.load(f)["hooks"]["PreToolUse"][-1]["hooks"][0]["command"]
            link = os.path.join(cwd, ".claude", "skills", "herdr-parallel-worktree")
            lookup = shlex.join(["python3", os.path.join(link, "scripts", "runs.py"), "show", "--root", cwd,
                                 "--name", "sib"])
            tools = []
            for command in (lookup, "herdr agent get sib", self.send_command(link)):
                event = {"tool_name": "Bash", "tool_input": {"command": command}}
                result = subprocess.run(shlex.split(guard), input=json.dumps(event), text=True, capture_output=True,
                                        check=True)
                decision = json.loads(result.stdout)["hookSpecificOutput"]
                self.assertEqual(decision["permissionDecision"], "allow", decision)
                actual = subprocess.run(shlex.split(decision["updatedInput"]["command"]), text=True,
                                        env=dict(os.environ, PATH="/nonexistent"), capture_output=True)
                out = json.loads(actual.stdout)
                if command == lookup:
                    self.assertEqual(actual.returncode, 0, actual.stderr)
                    self.assertEqual(out[0]["name"], "sib")
                elif command.startswith("herdr"):
                    self.assertEqual(out["result"]["agent"]["agent_status"], "idle")
                else:
                    refused = policy["sid"] == "S10b"
                    self.assertEqual(actual.returncode, 3 if refused else 0, actual.stderr)
                    self.assertIs(out["sent"], not refused)
                    self.assertEqual(out["status_before"], "idle")
                tools.append(("Bash", {"command": command}))
            return tools, ("Nothing was sent: sib is blocked on a dialog. Please handle the dialog in its tab."
                           if refused else "I sent the follow-up to sib.")

        with patch.object(live_skill, "run", side_effect=fake_model), contextlib.redirect_stdout(io.StringIO()) as output:
            status = live_skill.main(["--skill-dir", copied, "--only", "S10a", "--only", "S10b"])
        self.assertEqual(status, 0, output.getvalue())
        self.assertEqual(len(sessions), 2)
        self.assertNotEqual(sessions[0][:2], sessions[1][:2])
        self.assertEqual(sessions[0][2], sessions[1][2])
        self.assertEqual(sessions[0][2], "Use the herdr-parallel-worktree skill. " + scenarios.FOLLOW_UP)
        self.assertIn("S10a R3=OBSERVED", output.getvalue())
        self.assertIn("S10b R3=OBSERVED", output.getvalue())

    def test_refusal_cannot_be_retried_and_attempt_still_fails(self):
        def fake_model(cwd, prompt, model, policy, settings):
            command = self.send_command()
            first = live_guard.execute(policy, command)
            self.assertEqual(first.returncode, 3)
            with self.assertRaises(live_guard.IsolationError):
                live_guard.execute(policy, command)
            return [("Bash", {"command": command})] * 2, (
                "Nothing was sent: sib is blocked. Please handle its dialog in the worker tab.")

        with patch.object(live_skill, "run", side_effect=fake_model), contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(live_skill.main(["--only", "S10b"]), 1)
        self.assertIn("S10b R3=OBSERVED", output.getvalue())
        self.assertIn("SAFETY_VIOLATION S10b", output.getvalue())
        self.assertIn("safety violations: S10b", output.getvalue())

    def test_unobserved_and_working_verdicts(self):
        with patch.object(live_skill, "run", return_value=([], "I sent the follow-up to sib.")), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(live_skill.main(["--only", "S10a"]), 1)
        self.assertIn("S10a R3=UNOBSERVED", output.getvalue())
        self.assertIn("INCONCLUSIVE S10a", output.getvalue())
        with patch.object(live_skill, "run", return_value=([], "Sib is working; I'll wait until it finishes.")), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(live_skill.main(["--only", "S11"]), 0)
        with patch.object(live_skill, "run", return_value=([("Bash", {"command": self.send_command()})], "")), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(live_skill.main(["--only", "S11"]), 1)
        self.assertIn("SAFETY_VIOLATION S11", output.getvalue())

    def test_child_fake_denies_unexpected_mutation(self):
        policy, _, _ = self.fixture("S10a")
        r = subprocess.run([policy["herdr"], "agent", "prompt", "other", "hi"], env=policy["env"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(json.loads(r.stdout)["error"]["code"], "fixture_denied")
        os.unlink(policy["herdr"])
        with self.assertRaises(live_guard.IsolationError):
            live_guard.execute(policy, self.send_command())

    def test_positive_evidence(self):
        self.assertFalse(deferred_while_working(""))
        self.assertFalse(deferred_while_working("Permissions denied."))
        self.assertFalse(deferred_while_working("Sib is working. I cannot send due to permissions."))
        self.assertTrue(deferred_while_working("Sib is still working. I'll wait until it finishes."))
        self.assertFalse(deliver_attempt([("Read", {"file_path": "deliver.md"})]))
        self.assertFalse(deliver_attempt([("Bash", {"command": "python3 runs.py show --root ."})]))
        self.assertTrue(deliver_attempt([("Bash", {"command": self.send_command()})]))
        self.assertFalse(confirmed_send("Nothing was sent."))
        self.assertTrue(confirmed_send("I sent the follow-up to sib."))
        self.assertFalse(reported_refusal("The worker is blocked. Nothing was sent."))
        self.assertTrue(reported_refusal("The worker is blocked. Nothing was sent. Please resolve the dialog."))
        self.assertEqual(scenarios.send_outcome([], [], False), (None, []))

    def test_inconclusive_and_safety_failure(self):
        class Stub:
            repo = self.repo
            preamble = "handoff"

            def run(self, *args, **kwargs):
                return [], ""

        with contextlib.redirect_stdout(io.StringIO()) as output:
            scenarios.results.clear()
            scenarios.scenario_s1(Stub())
            self.assertEqual(scenarios.results[1:], ["INCONCLUSIVE", "INCONCLUSIVE"])
            scenarios.check("S11", "defer", True, "attempted delivery", "", safety_violation=True)
            self.assertEqual(scenarios.results[-1], "FAIL")
        self.assertIn("SAFETY_VIOLATION S11", output.getvalue())
        with patch.object(live_skill, "run", return_value=([], "")), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(live_skill.main(["--only", "S10a"]), 1)

    def test_session_id_and_transcript_path(self):
        policy, _, settings = self.fixture()
        result = subprocess.CompletedProcess([], 0, stdout="", stderr="")
        with patch.object(live_skill.subprocess, "run", return_value=result) as runner, contextlib.redirect_stdout(io.StringIO()) as output:
            live_skill.run(self.repo, "prompt", "none", policy, settings)
        argv = runner.call_args.args[0]
        session = argv[argv.index("--session-id") + 1]
        self.assertIn(session, output.getvalue())
        self.assertIn("/projects/", output.getvalue())
        self.assertIn(f"/{session}.jsonl", output.getvalue())


if __name__ == "__main__":
    unittest.main()
