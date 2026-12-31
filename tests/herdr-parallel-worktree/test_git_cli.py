"""Git command construction, output and failure handling."""
import io
import os
import subprocess
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

from skill_paths import SKILL_DIR

sys.path.insert(0, os.path.join(SKILL_DIR, "scripts"))
import git_cli  # noqa: E402
import place  # noqa: E402


class GitCliTests(unittest.TestCase):
    @mock.patch("git_cli.subprocess.run")
    def test_runs_in_cwd(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, "ok\n", "")
        self.assertEqual(git_cli.run(["status", "--porcelain"], cwd="/r"), (0, "ok\n", ""))
        run.assert_called_once_with(["git", "-C", "/r", "status", "--porcelain"],
                                    capture_output=True, text=True, check=False, timeout=None)

    @mock.patch("git_cli.subprocess.run")
    def test_without_locks(self, run):
        git_cli.run(["status"], cwd="/r", locks=False)
        self.assertEqual(run.call_args.args[0], ["git", "--no-optional-locks", "-C", "/r", "status"])

    @mock.patch("git_cli.subprocess.run")
    def test_returns_raw_output(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, " M a\n?? b\n", "")
        self.assertEqual(git_cli.run(["status"])[1], " M a\n?? b\n")

    @mock.patch("git_cli.subprocess.run")
    def test_porcelain_bytes(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, b" M a\n", b"\xff\n")
        self.assertEqual(git_cli.run(["status", "--porcelain"], raw_status=True), (0, " M a\n", "\\xff\n"))
        self.assertFalse(run.call_args.kwargs["text"])

    @mock.patch("git_cli.subprocess.run")
    def test_nonzero_exit(self, run):
        run.return_value = subprocess.CompletedProcess([], 128, "", "fatal: x\n")
        self.assertEqual(git_cli.run(["status"]), (128, "", "fatal: x\n"))

    @mock.patch("git_cli.subprocess.run", side_effect=subprocess.TimeoutExpired("git", 2))
    def test_timeout_returns_none(self, run):
        rc, out, err = git_cli.run(["status"], timeout=2)
        self.assertIsNone(rc)
        self.assertEqual(out, "")
        self.assertIn("timed out", err)

    @mock.patch("git_cli.subprocess.run", side_effect=FileNotFoundError("git"))
    def test_missing_git_returns_none(self, run):
        self.assertEqual(git_cli.run(["status"]), (None, "", "git"))

    @mock.patch("git_cli.subprocess.run")
    def test_passes_timeout(self, run):
        for timeout in (2, None):
            git_cli.run(["status"], timeout=timeout)
            self.assertEqual(run.call_args.kwargs["timeout"], timeout)

    def test_worktree_add_has_no_timeout(self):
        with mock.patch.object(place.git_cli, "run") as run:
            place.add_worktree("/r", ["-b", "b1", "/w/b1", "HEAD"])
            run.assert_called_once_with(["worktree", "add", "-b", "b1", "/w/b1", "HEAD"], cwd="/r", timeout=None)


class PlaceLaunchFailureTests(unittest.TestCase):
    @mock.patch("place.current", return_value="ws")
    @mock.patch("place.decide", return_value=("workspace", "ws", "repo"))
    @mock.patch("place.prune_if_stale")
    @mock.patch("place.herdr_cli.result", side_effect=SystemExit(1))
    @mock.patch("place.git_cli.run")
    def test_branch_query_failure_stops_before_creation(self, run, create, prune, decide, current):
        run.side_effect = [(0, "/repo\n", ""), (None, "", "cannot launch git")]
        args = SimpleNamespace(root="/repo", path="job", branch="job", base="HEAD", existing=False, name="job")
        with mock.patch("sys.stderr", new_callable=io.StringIO) as stderr, self.assertRaises(SystemExit):
            place.cmd_worktree(args)
        create.assert_not_called()
        self.assertIn("cannot launch git", stderr.getvalue())

    @mock.patch("place.git_cli.run", return_value=(None, "", "cannot launch git"))
    def test_toplevel_failure_stops_placement(self, run):
        with mock.patch("sys.stderr", new_callable=io.StringIO) as stderr, self.assertRaises(SystemExit):
            place.toplevel("/repo")
        self.assertIn("cannot launch git", stderr.getvalue())
