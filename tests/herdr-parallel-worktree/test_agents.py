"""Tests for scripts/agents.py: the command each agent is started with, from the merged config.
Run from the repo root: python3 -m unittest discover -s tests/herdr-parallel-worktree -v
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from skill_paths import SKILL_DIR

SCRIPTS = os.path.join(SKILL_DIR, "scripts")
from hpw.start import agents
from hpw.state import config


class AgentsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)

    def cfg(self, user):
        """The merged config with `user` as the user layer."""
        data = os.path.join(self.tmp, "herdr-parallel-worktree")
        os.makedirs(data, exist_ok=True)
        with open(os.path.join(data, "config.json"), "w") as f:
            json.dump(user, f)
        old = os.environ.get("HERDR_SKILLS_DATA_HOME")
        os.environ["HERDR_SKILLS_DATA_HOME"] = self.tmp
        try:
            return config.load(None)
        finally:
            os.environ.pop("HERDR_SKILLS_DATA_HOME") if old is None else os.environ.__setitem__(
                "HERDR_SKILLS_DATA_HOME", old)

    def test_claude_argv(self):
        cfg = self.cfg({"agents": {"claude": {"model": "opus", "effort": "medium"}}})
        self.assertEqual(agents.agent_argv("claude", cfg, "LINE"),
                         ["--permission-mode", "auto", "--model", "opus", "--effort", "medium", "--", "LINE"])

    def test_claude_never_gets_add_dir(self):
        # claude asks whether to trust a folder named by --add-dir that it has never trusted, and herdr shows that
        # dialog as `idle`; in auto mode it reads the brief without --add-dir anyway.
        # An --arg the orchestrator passes still goes through.
        self.assertNotIn("add_dir", agents.agent_argv.__code__.co_varnames)
        for settings in ({}, {"agents": {"claude": {"args": ["--dangerously-skip-permissions"]}}}):
            cfg = self.cfg(settings)
            with self.subTest(config=settings):
                self.assertNotIn("--add-dir", agents.agent_argv("claude", cfg, "LINE"))
        cfg = self.cfg({})
        self.assertEqual(agents.agent_argv("claude", cfg, "L", args=["--add-dir=/x"]), ["--add-dir=/x", "--", "L"])

    def test_codex_and_agy_argv(self):
        cfg = self.cfg({"agents": {
            "codex": {"args": ["--yolo"], "model": "gpt-6.2-sol", "effort": "high"},
            "agy": {"model": "gemini-4-neon", "effort": "medium"}}})
        self.assertEqual(agents.agent_argv("codex", cfg, "LINE"),
                         ["--yolo", "-m", "gpt-6.2-sol", "-c", "model_reasoning_effort=high", "LINE"])
        self.assertEqual(agents.agent_argv("agy", cfg, "LINE"),
                         ["--model", "gemini-4-neon", "--effort", "medium", "-i", "LINE"])

    def test_orchestrator_values_replace_defaults(self):
        cfg = self.cfg({"agents": {"claude": {"model": "opus", "effort": "medium"}}})
        self.assertEqual(agents.agent_argv("claude", cfg, "L", model="fable", effort="xhigh",
                                           args=["--dangerously-skip-permissions"]),
                         ["--dangerously-skip-permissions", "--model", "fable", "--effort", "xhigh", "--", "L"])

    def test_worker_gets_report_hooks(self):
        env = dict(os.environ, HERDR_SKILLS_DATA_HOME=self.tmp)
        data = os.path.join(self.tmp, "herdr-parallel-worktree")
        os.makedirs(data)
        r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "agents.py"), "argv", "--agent", "claude",
                            "--worker", "w", "--pane", "w9:p1"], env=env, capture_output=True, text=True, check=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        argv = json.loads(r.stdout)
        self.assertFalse(os.path.exists(os.path.join(data, "settings")))
        settings = json.loads(argv[argv.index("--settings") + 1])
        self.assertEqual(set(settings["hooks"]), {"SessionStart", "Stop", "StopFailure", "PreToolUse"})
        # codex and agy also start with a fresh session, without --settings
        r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "agents.py"), "argv", "--agent", "codex",
                            "--worker", "x", "--pane", "w9:p2"], env=env, capture_output=True, text=True, check=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("--settings", json.loads(r.stdout))


if __name__ == "__main__":
    unittest.main()
