"""Tests for scripts/config.py: the three layers (built-in, user, repository) and how they merge, one test per rule.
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
SKILL_DIR = os.path.dirname(HERE)
SCRIPTS = os.path.join(SKILL_DIR, "scripts")
sys.path.insert(0, SCRIPTS)
import config  # noqa: E402

# a user config holding every built-in agent value: it works as the user layer as it is
DEFAULTS_AS_USER_CONFIG = {"agents": {"claude": {"args": ["--permission-mode", "auto"]},
                                      "codex": {"args": ["--approve-for-me"]}, "agy": {"args": []}},
                           "defaultAgent": "claude", "hooks": "on"}


class ConfigTest(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.repo = os.path.join(self.tmp, "my repo")
        os.makedirs(self.repo)
        subprocess.run(["git", "-C", self.repo, "init", "-q"], check=True)
        self.env = dict(os.environ, HERDR_SKILLS_DATA_HOME=self.tmp)
        self.data = config.tabs.data_dir(self.env)
        self.old = os.environ.get("HERDR_SKILLS_DATA_HOME")
        os.environ["HERDR_SKILLS_DATA_HOME"] = self.tmp
        self.addCleanup(self.restore_env)

    def restore_env(self):
        if self.old is None:
            os.environ.pop("HERDR_SKILLS_DATA_HOME", None)
        else:
            os.environ["HERDR_SKILLS_DATA_HOME"] = self.old

    def put(self, path, obj):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            json.dump(obj, f)
        return path

    def user(self, obj):
        return self.put(os.path.join(self.data, "config.json"), obj)

    def repository(self, obj):
        return self.put(config.repo_config_path(self.repo), obj)

    def test_repository_key_is_the_main_checkout_with_non_alphanumerics_as_dashes(self):
        key = self.repo.replace("/", "-").replace(" ", "-").replace("_", "-").replace(".", "-")
        self.assertEqual(config.repo_config_path(self.repo), os.path.join(self.data, "repos", key, "config.json"))
        # a linked worktree of the repository reads the same file
        subprocess.run(["git", "-C", self.repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q",
                        "--allow-empty", "-m", "i"], check=True)
        wt = os.path.join(self.tmp, "wt")
        subprocess.run(["git", "-C", self.repo, "worktree", "add", "-q", wt], check=True)
        self.assertEqual(config.load(wt)["files"]["repository"], config.repo_config_path(self.repo))

    def test_a_user_config_of_agents_default_agent_and_hooks_works_as_it_is(self):
        self.user(DEFAULTS_AS_USER_CONFIG)
        cfg = config.load(self.repo)
        self.assertEqual(cfg["agents"]["claude"], {"args": ["--permission-mode", "auto"], "model": None,
                                                   "effort": None})
        self.assertEqual((cfg["defaultAgent"], cfg["hooks"]), ("claude", "on"))
        self.assertEqual([s["name"] for s in cfg["events"]["pause"]], ["wrap-up"])
        # no user file: the built-in layer alone gives the same, and nothing is written
        os.remove(os.path.join(self.data, "config.json"))
        self.assertEqual(config.load(self.repo)["agents"], cfg["agents"])
        self.assertFalse(os.path.exists(os.path.join(self.data, "config.json")))

    def test_later_layer_wins_for_default_agent_model_and_effort(self):
        self.user({"defaultAgent": "codex", "agents": {"claude": {"model": "opus", "effort": "high"}}})
        self.repository({"defaultAgent": "agy", "agents": {"claude": {"effort": "low"}}})
        cfg = config.load(self.repo)
        self.assertEqual(cfg["defaultAgent"], "agy")
        self.assertEqual((cfg["agents"]["claude"]["model"], cfg["agents"]["claude"]["effort"]), ("opus", "low"))

    def test_agents_merge_key_by_key(self):
        self.user({"agents": {"codex": {"model": "gpt"}}})
        self.repository({"agents": {"agy": {"effort": "medium"}}})
        agents = config.load(self.repo)["agents"]
        self.assertEqual(agents["codex"], {"args": ["--approve-for-me"], "model": "gpt", "effort": None})
        self.assertEqual(agents["agy"], {"args": [], "model": None, "effort": "medium"})
        self.assertEqual(agents["claude"]["args"], ["--permission-mode", "auto"])

    def test_args_are_replaced_as_a_whole(self):
        self.user({"agents": {"claude": {"args": ["--a", "--b"]}}})
        self.repository({"agents": {"claude": {"args": ["--c"]}}})
        self.assertEqual(config.load(self.repo)["agents"]["claude"]["args"], ["--c"])

    def test_events_append_in_layer_order(self):
        self.user({"events": {"pre-start": [{"run": "make deps"}]}})
        self.repository({"events": {"pre-start": [{"run": "npm ci"}]}})
        self.assertEqual([s["run"] for s in config.load(self.repo)["events"]["pre-start"]], ["make deps", "npm ci"])

    def test_same_name_replaces_in_place(self):
        self.user({"events": {"pause": [{"run": "date"}]}})
        self.repository({"events": {"pause": [{"name": "wrap-up", "prompt": "Stop: {{reason}}"}]}})
        steps = config.load(self.repo)["events"]["pause"]
        self.assertEqual([(s["name"], s.get("prompt")) for s in steps], [("wrap-up", "Stop: {{reason}}"),
                                                                         (None, None)])

    def test_skip_removes_a_step(self):
        # a skip names the step it removes; it needs no run or prompt of its own
        self.repository({"events": {"resume": [{"name": "check-progress", "skip": True}]}})
        self.assertEqual(config.load(self.repo)["events"]["resume"], [])

    def test_hooks_only_in_the_user_layer(self):
        self.user({"hooks": "off"})
        self.assertEqual(config.load(self.repo)["hooks"], "off")
        path = self.repository({"hooks": "on"})
        with self.assertRaisesRegex(config.ConfigError, "hooks"):
            config.load(self.repo)
        with self.assertRaises(config.ConfigError) as e:
            config.load(self.repo)
        self.assertIn(path, str(e.exception))

    def test_initialized_only_in_the_repository_layer(self):
        self.user({"initialized": True})
        with self.assertRaisesRegex(config.ConfigError, "initialized"):
            config.load(self.repo)

    def test_prompt_file_resolves_against_its_layer_folder(self):
        self.repository({"events": {"pause": [{"name": "wrap-up", "prompt_file": "mine.md"}]}})
        builtin = config.load(None)["events"]["pause"][0]["prompt_file"]
        self.assertEqual(builtin, os.path.join(SKILL_DIR, "assets", "wrap-up.md"))
        mine = config.load(self.repo)["events"]["pause"][0]["prompt_file"]
        self.assertEqual(mine, os.path.join(os.path.dirname(config.repo_config_path(self.repo)), "mine.md"))

    def test_step_shape_and_event_names_are_checked(self):
        for bad, words in (({"pre-start": [{"prompt": "x"}]}, "pre-start allows run"),
                           ({"later": [{"run": "x"}]}, "unknown event later"),
                           ({"pause": [{"run": "x", "prompt": "y"}]}, "exactly one of"),
                           ({"pause": [{"skip": True}]}, "skip needs a name")):
            with self.subTest(events=bad):
                self.user({"events": bad})
                with self.assertRaisesRegex(config.ConfigError, words):
                    config.load(self.repo)

    def test_a_step_name_twice_in_one_layers_event_is_an_error(self):
        path = self.repository({"events": {"pause": [{"name": "x", "run": "a"}, {"name": "x", "skip": True}]}})
        with self.assertRaisesRegex(config.ConfigError, r"events\.pause: step name x appears twice") as e:
            config.load(self.repo)
        self.assertIn(path, str(e.exception))

    def test_mark_initialized_once(self):
        self.repository({"defaultAgent": "codex"})
        self.assertEqual(config.mark_initialized(self.repo), config.repo_config_path(self.repo))
        with open(config.repo_config_path(self.repo)) as f:
            self.assertEqual(json.load(f), {"defaultAgent": "codex", "initialized": True})
        self.assertIsNone(config.mark_initialized(self.repo))
        self.assertIsNone(config.mark_initialized(self.tmp))   # outside git: no repository, no notice

    def test_show_prints_the_merged_config(self):
        self.repository({"defaultAgent": "agy"})
        r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "config.py"), "show", "--root", self.repo],
                           env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["defaultAgent"], "agy")
        self.user({"agents": 1})
        r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "config.py"), "show"], env=self.env,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn(os.path.join(self.data, "config.json"), r.stderr)


if __name__ == "__main__":
    unittest.main()
