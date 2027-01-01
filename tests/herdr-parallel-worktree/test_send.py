"""Tests for scripts/send.py against fake_herdr.py, with a temporary DATA_DIR. Nothing reaches a real herdr.
Run from the repo root: uv run --no-project --python 3.15 python -m unittest discover -s tests/herdr-parallel-worktree
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

import fake_herdr
from fake_herdr_state import worker_state
from pure_support import worker_record
from session_stores import Stores
from skill_paths import SCRIPT, SKILL_DIR, python_dir

HERE = os.path.dirname(os.path.abspath(__file__))
SEND = os.path.join(SKILL_DIR, "scripts", "send.py")


class SendTest(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.fake = os.path.join(self.tmp, "fake")
        os.makedirs(self.fake)
        self.data = os.path.join(self.tmp, "data", "herdr-parallel-worktree")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("HERDR_", "FAKE_HERDR_"))}
        env.pop("CLAUDE_CONFIG_DIR", None)
        self.env = dict(env, UV_PYTHON_INSTALL_DIR=python_dir(),
                        HOME=self.tmp, HERDR_SKILLS_DATA_HOME=os.path.dirname(self.data), FAKE_HERDR_DIR=self.fake,
                        PATH=fake_herdr.install(os.path.join(self.tmp, "bin")) + os.pathsep + os.environ["PATH"])

    def send(self, *args, expect=0, **env):
        r = subprocess.run([*SCRIPT, SEND, "--name", "w", *args], env=dict(self.env, **env),
                           capture_output=True, text=True, check=False)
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
        self.worker(mode="worktree")
        path = os.path.join(self.tmp, "f.md")
        self.put(path, "x")
        out = self.send("--file", path)
        self.assertEqual(self.calls("agent", "prompt"),
                         [["agent", "prompt", "w", f"[w] Follow-up: read {path} and follow it."]])
        self.assertEqual(out["arrives_as"], "plain")

    def worker(self, **entry):
        """Launch worker w at home in a fresh git repository,  returns its home."""
        home = os.path.join(self.tmp, "repo")
        if not os.path.isdir(home):
            subprocess.run(["git", "init", "-q", "-b", "feat", home], check=True)
        state = worker_state([worker_record("w", cwd=home, **entry)])
        self.put(os.path.join(self.fake, "state.json"), json.dumps(state))
        return home

    def test_running_worker_without_launch_tokens(self):
        path = os.path.join(self.tmp, "followup.md")
        self.put(path, "Task")
        self.env["FAKE_HERDR_AGENTS"] = json.dumps([{"name": "w", "pane_id": "p", "agent": "claude"}])
        self.assertIn("no worker mode", self.send("--file", path, expect=1))
        self.assertTrue(self.send("--text", "continue")["sent"])

    def test_file_finalizes_for_each_worker_mode(self):
        """Even a follow-up sent while the marker is pending must stay inside the recorded write limits.

        Compare the entire finalized text after a retry. The first send might have stopped after the
        rewrite but before the worker received the pointer.
        """
        from test_finalize import NO_BRANCH_TAIL, READ_ONLY_TAIL, TAIL

        path = os.path.join(self.tmp, "followup.md")
        for mode, tail in (("worktree", TAIL), ("tab-of", READ_ONLY_TAIL), ("dir", NO_BRANCH_TAIL)):
            with self.subTest(mode=mode):
                # A fresh follow-up has no earlier ending to copy. The launch gives both agent and mode.
                self.worker(mode=mode, agent="codex")
                self.put(path, "## Goal\n<!-- comment -->\nContinue.\n")
                self.assertTrue(self.send("--file", path)["sent"])
                with open(path) as f:
                    body = f.read()
                # The owner can commit. A read-only tab can share that very checkout, so checking the path
                # alone would give the shared tab permission guidance that conflicts with its closing lines.
                self.assertEqual("require_escalated" in body, mode == "worktree")
                self.assertNotIn("result file", body)
                self.assertTrue(body.endswith(tail + "\n"))
                self.assertNotIn("<!--", body)
                self.assertNotIn("Also write your", body)
                self.send("--file", path)  # retry is idempotent
                with open(path) as f:
                    self.assertEqual(f.read(), body)

    def test_file_requires_a_recorded_mode_and_valid_content(self):
        path = os.path.join(self.tmp, "followup.md")
        self.put(path, "## Goal\n")
        self.assertIn("no worker mode", self.send("--file", path, expect=1))
        self.worker(mode="worktree")
        self.assertIn("empty section", self.send("--file", path, expect=1))
        self.assertEqual(self.calls("agent", "prompt"), [])
        with open(path) as f:
            self.assertEqual(f.read(), "## Goal\n")

    def test_arrives_as(self):
        for text, how in (("a" * 800, "plain"), ("a" * 801, "pasted"), ("a\nb", "pasted")):
            with self.subTest(size=len(text)):
                self.assertEqual(self.send("--text", text)["arrives_as"], how)
        self.assertEqual(self.send("--text", "é")["bytes"], 2)

    def test_context_reads_the_latest_assistant_usage(self):
        home = self.worker()
        Stores(self.tmp).claude_session(home, "recent", 1, [
            {"type": "assistant", "message": {"content": "first", "usage": {"input_tokens": 55}}},
            {"type": "user"},
            {"type": "assistant", "message": {"content": "ready", "usage": {
                "input_tokens": 99, "cache_read_input_tokens": 11, "cache_creation_input_tokens": 2}}},
            {"type": "assistant", "message": {"usage": {"input_tokens": "invalid"}}},
            {"type": "user"}])
        self.assertEqual(self.send("--text", "next")["receiver_context_tokens"], 112)

    def test_context_is_nullable_without_a_session(self):
        self.assertIsNone(self.send("--text", "x")["receiver_context_tokens"])
        self.worker()
        self.assertIsNone(self.send("--text", "x", HOME=self.tmp)["receiver_context_tokens"])


if __name__ == "__main__":
    unittest.main()
