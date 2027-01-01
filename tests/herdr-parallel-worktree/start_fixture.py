"""Isolated fake-herdr and Git fixture for start.py tests."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import fake_herdr
from skill_paths import SKILL_DIR
from test_finalize import NO_BRANCH_TAIL, READ_ONLY_TAIL, SUBAGENTS, TAIL

SCRIPTS = os.path.join(SKILL_DIR, "scripts")
START = os.path.join(SCRIPTS, "start.py")
RUNS = os.path.join(SCRIPTS, "runs.py")
BRIEF = "# [{name}] Task\n\n## Goal\nDo it.\n"


class StartFixture(unittest.TestCase):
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
                        HERDR_PW_MARKER_MS="300", FAKE_HERDR_STARTED_ONLY="1", FAKE_HERDR_PANE_STATUS="idle",
                        HERDR_WORKSPACE_ID="w0", HERDR_PW_QUIET_MS="50", FAKE_HERDR_DIR=self.fake,
                        FAKE_HERDR_REPO=self.repo, FAKE_HERDR_REPO_KEY=os.path.join(self.repo, ".git"),
                        PATH=fake_herdr.install(os.path.join(self.tmp, "bin")) + os.pathsep + os.environ["PATH"],
                        GIT_CONFIG_GLOBAL=gitconfig, GIT_CONFIG_NOSYSTEM="1", GIT_AUTHOR_NAME="t",
                        GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
        os.makedirs(self.repo)
        for cmd in (["init", "-q", "-b", "main"], ["commit", "-q", "--allow-empty", "-m", "init"]):
            subprocess.run(["git", "-C", self.repo, *cmd], env=self.env, check=True)
        for agent in ("codex", "agy"):
            binary = os.path.join(self.tmp, "bin", agent)
            open(binary, "a").close()
            os.chmod(binary, 0o755)
        subprocess.run([sys.executable, os.path.join(SCRIPTS, "hooks", "manage.py"), "on",
                        "--skill-dir", SKILL_DIR], env=self.env, check=True, capture_output=True)

    def config(self, obj):
        with open(os.path.join(self.data, "herdr-parallel-worktree", "config.json"), "w") as f:
            json.dump(obj, f)

    def brief(self, name):
        path = os.path.join(self.briefs, f"{name}-1.md")
        # Keep the original ownership record when starting another session under this name.
        if os.path.exists(path):
            path = os.path.join(self.briefs, f"{name}-{time.time_ns()}.md")
        with open(path, "w") as f:
            f.write(BRIEF.format(name=name))
        return path

    def start_env(self, overrides):
        env = dict(self.env, **(overrides or {}))
        # Give the fake SessionStart hook the production deadline. Only shorten waits for absent markers.
        if env.get("FAKE_HERDR_SESSION_START"):
            env.pop("HERDR_PW_MARKER_MS", None)
        return env

    def start(self, name, *extra, worktree=True, expect=0, env=None, error=None):
        brief = self.brief(name)
        where = (["--root", self.repo, "--branch", f"b-{name}", "--base", "HEAD", "--path", f".worktrees/{name}"]
                 if worktree else [])
        r = subprocess.run([sys.executable, START, "--name", name, "--summary", f"Task {name}", "--brief", brief,
                            *where, *extra], env=self.start_env(env), capture_output=True, text=True, check=False)
        self.assertEqual(r.returncode, expect, r.stderr)
        if error:
            self.assertIn(error, r.stderr)
        return (json.loads(r.stdout) if r.stdout.strip() else None), brief

    def calls(self, *prefix):
        return [c for c in fake_herdr.calls(self.fake) if c[:len(prefix)] == list(prefix)]

    def runs(self, name):
        r = subprocess.run([sys.executable, RUNS, "show", "--root", self.repo, "--name", name], env=self.env,
                           capture_output=True, text=True, check=True)
        return json.loads(r.stdout)

    def read_state(self):
        with open(os.path.join(self.fake, "state.json")) as f:
            return json.load(f)

    def write_state(self, state):
        with open(os.path.join(self.fake, "state.json"), "w") as f:
            json.dump(state, f)

    def workers(self):
        from hpw.state import metadata

        with patch.dict(os.environ, self.env, clear=True):
            return metadata.live()

    def assert_closing(self, brief, tail):
        with open(brief) as f:
            text = f.read()
        self.assertTrue(text.endswith(SUBAGENTS + "\n\n" + tail + "\n"), text)
        self.assertEqual(text.count(SUBAGENTS), 1)
        for candidate in (TAIL, NO_BRANCH_TAIL, READ_ONLY_TAIL):
            self.assertEqual(text.count(candidate), int(candidate == tail))
