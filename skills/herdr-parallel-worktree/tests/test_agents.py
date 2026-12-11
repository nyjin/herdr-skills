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
        self.assertEqual(agents.agent_argv("claude", cfg, "LINE", add_dir="/b"),
                         ["--permission-mode", "auto", "--model", "opus", "--effort", "medium", "--add-dir", "/b",
                          "--", "LINE"])

    def test_bypass_drops_add_dir_and_legacy_worker_args_apply(self):
        # Review focus 1: a legacy config keeps starting claude bypassing, without --add-dir, as before
        cfg = agents.load_config(self.write({"workerArgs": ["--dangerously-skip-permissions"]}))
        self.assertEqual(agents.agent_argv("claude", cfg, "LINE", add_dir="/b"),
                         ["--dangerously-skip-permissions", "--", "LINE"])
        # the first-run file of earlier versions: an empty list stays empty, it is not replaced by the default
        cfg = agents.load_config(self.write({"workerArgs": []}))
        self.assertEqual(agents.agent_argv("claude", cfg, "LINE", add_dir="/b"), ["--add-dir", "/b", "--", "LINE"])
        for args in (["--permission-mode", "bypassPermissions"], ["--permission-mode=bypassPermissions"]):
            with self.subTest(args=args):
                self.assertTrue(agents.bypasses("claude", args))
        self.assertFalse(agents.bypasses("claude", ["--allow-dangerously-skip-permissions"]))

    def test_codex_and_agy_argv(self):
        cfg = agents.load_config(self.write({"agents": {
            "codex": {"args": ["--yolo"], "model": "gpt-6.2-sol", "effort": "high"},
            "agy": {"model": "gemini-4-neon", "effort": "medium"}}}))
        self.assertEqual(agents.agent_argv("codex", cfg, "LINE", add_dir="/b"),
                         ["--yolo", "-m", "gpt-6.2-sol", "-c", "model_reasoning_effort=high", "LINE"])
        self.assertEqual(agents.agent_argv("agy", cfg, "LINE", add_dir="/b"),
                         ["--model", "gemini-4-neon", "--effort", "medium", "-i", "LINE"])

    def test_orchestrator_values_replace_defaults(self):
        cfg = agents.load_config(self.write({"agents": {"claude": {"model": "opus", "effort": "medium"}}}))
        self.assertEqual(agents.agent_argv("claude", cfg, "L", model="fable", effort="xhigh",
                                           args=["--dangerously-skip-permissions"]),
                         ["--dangerously-skip-permissions", "--model", "fable", "--effort", "xhigh", "--", "L"])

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
