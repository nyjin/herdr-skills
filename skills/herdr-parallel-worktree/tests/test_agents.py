"""Tests for scripts/agents.py: the config's per-agent defaults and the command each agent is started with.
Run from the repo root: python3 -m unittest discover -s skills/herdr-parallel-worktree/tests -v
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), "scripts")
sys.path.insert(0, SCRIPTS)
import agents  # noqa: E402


class AgentsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)

    def write(self, obj):
        path = os.path.join(self.tmp, "config.json")
        with open(path, "w") as f:
            json.dump(obj, f)
        return path

    def test_claude_argv(self):
        cfg = agents.load_config(self.write({"agents": {"claude": {"model": "opus", "effort": "medium"}}}))
        self.assertEqual(agents.agent_argv("claude", cfg, "LINE"),
                         ["--permission-mode", "auto", "--model", "opus", "--effort", "medium", "--", "LINE"])

    def test_claude_never_gets_add_dir(self):
        # claude asks whether to trust a folder named by --add-dir that it has never trusted, and herdr shows that
        # dialog as `idle` (live check C4, 2026-12-12); in auto mode it reads the brief without --add-dir anyway.
        # An --arg the orchestrator passes still goes through.
        self.assertNotIn("add_dir", agents.agent_argv.__code__.co_varnames)
        for config in ({}, {"workerArgs": []}, {"workerArgs": ["--dangerously-skip-permissions"]}):
            cfg = agents.load_config(self.write(config))
            with self.subTest(config=config):
                self.assertNotIn("--add-dir", agents.agent_argv("claude", cfg, "LINE"))
        cfg = agents.load_config(self.write({}))
        self.assertEqual(agents.agent_argv("claude", cfg, "L", args=["--add-dir=/x"]), ["--add-dir=/x", "--", "L"])

    def test_bypass_and_legacy_worker_args_apply(self):
        # Review focus 1: a legacy config keeps starting claude bypassing, without --add-dir, as before
        cfg = agents.load_config(self.write({"workerArgs": ["--dangerously-skip-permissions"]}))
        self.assertEqual(agents.agent_argv("claude", cfg, "LINE"), ["--dangerously-skip-permissions", "--", "LINE"])
        # the first-run file of earlier versions: an empty list stays empty, it is not replaced by the default
        cfg = agents.load_config(self.write({"workerArgs": []}))
        self.assertEqual(agents.agent_argv("claude", cfg, "LINE"), ["--", "LINE"])

    def test_codex_and_agy_argv(self):
        cfg = agents.load_config(self.write({"agents": {
            "codex": {"args": ["--yolo"], "model": "gpt-6.2-sol", "effort": "high"},
            "agy": {"model": "gemini-4-neon", "effort": "medium"}}}))
        self.assertEqual(agents.agent_argv("codex", cfg, "LINE"),
                         ["--yolo", "-m", "gpt-6.2-sol", "-c", "model_reasoning_effort=high", "LINE"])
        self.assertEqual(agents.agent_argv("agy", cfg, "LINE"),
                         ["--model", "gemini-4-neon", "--effort", "medium", "-i", "LINE"])

    def test_orchestrator_values_replace_defaults(self):
        cfg = agents.load_config(self.write({"agents": {"claude": {"model": "opus", "effort": "medium"}}}))
        self.assertEqual(agents.agent_argv("claude", cfg, "L", model="fable", effort="xhigh",
                                           args=["--dangerously-skip-permissions"]),
                         ["--dangerously-skip-permissions", "--model", "fable", "--effort", "xhigh", "--", "L"])

    def test_resumed_worker_gets_report_hooks_and_a_fresh_marker(self):
        # resume.md builds the command with `agents.py argv --worker N --pane P` (review I2)
        env = dict(os.environ, HERDR_SKILLS_DATA_HOME=self.tmp)
        data = os.path.join(self.tmp, "herdr-parallel-worktree")
        os.makedirs(data)
        with open(os.path.join(data, "agents.json"), "w") as f:
            json.dump({"w": {"name": "w", "agent": "claude", "pane": "old", "session": "s0", "hooks_live": True,
                             "marker_until": 1}}, f)
        r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "agents.py"), "argv", "--agent", "claude",
                            "--worker", "w", "--pane", "w9:p1"], env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        argv = json.loads(r.stdout)
        settings = os.path.join(data, "settings", "w.json")
        self.assertEqual(argv[argv.index("--settings") + 1], settings)
        with open(settings) as f:
            self.assertEqual(set(json.load(f)["hooks"]), {"SessionStart", "Stop", "StopFailure", "PreToolUse"})
        with open(os.path.join(data, "agents.json")) as f:
            entry = json.load(f)["w"]
        self.assertEqual((entry["pane"], entry["session"], entry["hooks_live"]), ("w9:p1", None, None))
        self.assertGreater(entry["marker_until"], 1)
        # codex and agy: no --settings, the marker is armed all the same
        r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "agents.py"), "argv", "--agent", "codex",
                            "--worker", "x", "--pane", "w9:p2"], env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("--settings", json.loads(r.stdout))
        with open(os.path.join(data, "agents.json")) as f:
            self.assertEqual(json.load(f)["x"]["agent"], "codex")

    def test_invalid_config_names_the_key(self):
        with self.assertRaisesRegex(agents.ConfigError, "nope"):
            agents.load_config(self.write({"nope": 1}))
        for bad, key in (({"agents": {"gemini": {}}}, "gemini"), ({"agents": {"claude": {"args": "x"}}}, "args"),
                         ({"defaultAgent": "x"}, "defaultAgent"), ({"hooks": "maybe"}, "hooks")):
            with self.subTest(config=bad):
                with self.assertRaisesRegex(agents.ConfigError, key):
                    agents.load_config(self.write(bad))

    def test_check_config_writes_the_defaults_on_first_run(self):
        env = dict(os.environ, HERDR_SKILLS_DATA_HOME=self.tmp)
        cmd = [sys.executable, os.path.join(SCRIPTS, "agents.py"), "check-config"]
        r = subprocess.run(cmd, env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(json.loads(r.stdout)["first_run"])
        with open(agents.config_path(env)) as f:
            self.assertEqual(json.load(f), agents.DEFAULT_CONFIG)
        r = subprocess.run(cmd, env=env, capture_output=True, text=True)
        self.assertFalse(json.loads(r.stdout)["first_run"])
        with open(agents.config_path(env), "w") as f:
            f.write('{"agents": 1}')
        r = subprocess.run(cmd, env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn("agents", r.stderr)


if __name__ == "__main__":
    unittest.main()
