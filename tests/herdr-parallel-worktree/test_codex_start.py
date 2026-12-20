"""Codex sandbox arguments, through start.py and the fake herdr."""
import os
import subprocess

from start_fixture import StartFixture


class CodexStartTest(StartFixture):
    def assert_start_args(self, expected):
        call = self.calls("agent", "start")[-1]
        self.assertEqual(call[call.index("--") + 1:-1], expected)

    def test_codex_default_worktree_arguments(self):
        self.start("default", "--agent", "codex")
        self.assert_start_args(["--approve-for-me", "--add-dir", os.path.join(self.repo, ".git")])

    def test_codex_worktree_arguments_respect_sandbox_and_added_dirs(self):
        common = os.path.join(self.repo, ".git")
        add = ["--add-dir", common]
        # --arg replaces even a configured bypass, so inspect the effective arguments.
        self.config({"agents": {"codex": {"args": ["--yolo"]}}})
        for name, args, extra in (
                ("bypass", ["--dangerously-bypass-approvals-and-sandbox"], []),
                ("yolo", ["--yolo"], []),
                ("full", ["--sandbox", "danger-full-access"], []),
                ("full-equals", ["--sandbox=danger-full-access"], []),
                ("full-short", ["-s", "danger-full-access"], []),
                ("full-short-equals", ["-s=danger-full-access"], []),
                ("full-short-attached", ["-sdanger-full-access"], []),
                ("sandboxed", ["--sandbox", "workspace-write"], add),
                ("added", add, []),
                ("added-equals", ["--add-dir=" + common], []),
                ("added-relative", ["--add-dir", "../../.git"], []),
                ("added-other", ["--add-dir", self.tmp], add)):
            with self.subTest(args=args):
                self.start(name, "--agent", "codex", *["--arg=" + arg for arg in args])
                self.assert_start_args(args + extra)

    def test_codex_configured_arguments_are_used(self):
        self.config({"defaultAgent": "codex", "agents": {"codex": {"args": ["--yolo"]}}})
        self.start("configured")
        self.assert_start_args(["--yolo"])
        self.config({"defaultAgent": "codex", "agents": {"codex": {"args": ["--add-dir", "../../.git"]}}})
        self.start("configured-dir")
        self.assert_start_args(["--add-dir", "../../.git"])

    def test_codex_uses_git_common_dir_even_outside_the_repository(self):
        common = os.path.join(self.tmp, "git metadata")
        subprocess.run(["git", "-C", self.repo, "init", "-q", "--separate-git-dir", common],
                       env=self.env, check=True)
        self.start("separate", "--agent", "codex", env={"FAKE_HERDR_REPO_KEY": common})
        self.assert_start_args(["--approve-for-me", "--add-dir", common])

    def test_codex_replacement_and_read_only_tab_args(self):
        self.config({"defaultAgent": "codex"})
        default = ["--approve-for-me"]
        owner = default + ["--add-dir", os.path.join(self.repo, ".git")]
        self.start("impl")
        self.assert_start_args(owner)
        self.start("impl", "--replace", worktree=False)
        self.assert_start_args(owner)
        self.start("review", "--tab-of", "impl", worktree=False)
        self.assert_start_args(default)
        self.start("review", "--replace", worktree=False)
        self.assert_start_args(default)

    def test_codex_dir_worker_gets_no_git_write_access(self):
        # A directory that happens to be a linked worktree is still a --dir worker.
        self.config({"defaultAgent": "codex"})
        own = os.path.join(self.tmp, "users-own")
        subprocess.run(["git", "-C", self.repo, "worktree", "add", "-q", "-b", "own", own],
                       env=self.env, check=True)
        self.start("dir", "--dir", own, worktree=False)
        self.assert_start_args(["--approve-for-me"])
        self.start("dir", "--replace", worktree=False)
        self.assert_start_args(["--approve-for-me"])

    def test_other_agents_get_no_git_write_access(self):
        for agent in ("claude", "agy"):
            with self.subTest(agent=agent):
                self.start(agent, "--agent", agent)
                self.assertNotIn("--add-dir", self.calls("agent", "start")[-1])
