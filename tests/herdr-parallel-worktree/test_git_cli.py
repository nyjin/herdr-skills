"""Git command construction, output and failure handling."""
import subprocess
import unittest
from unittest import mock

import skill_paths  # noqa: F401
from hpw.adapters import git_cli
from hpw.start import place


class GitCliTests(unittest.TestCase):
    @mock.patch("hpw.adapters.git_cli.subprocess.run")
    def test_runs_in_cwd(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, "ok\n", "")
        self.assertEqual(git_cli.run(["status", "--porcelain"], cwd="/r"), (0, "ok\n", ""))
        run.assert_called_once_with(["git", "-C", "/r", "status", "--porcelain"],
                                    capture_output=True, text=True, check=False, timeout=None)

    @mock.patch("hpw.adapters.git_cli.subprocess.run")
    def test_without_locks(self, run):
        git_cli.run(["status"], cwd="/r", locks=False)
        self.assertEqual(run.call_args.args[0], ["git", "--no-optional-locks", "-C", "/r", "status"])

    @mock.patch("hpw.adapters.git_cli.subprocess.run")
    def test_returns_raw_output(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, " M a\n?? b\n", "")
        self.assertEqual(git_cli.run(["status"])[1], " M a\n?? b\n")

    @mock.patch("hpw.adapters.git_cli.subprocess.run")
    def test_porcelain_bytes(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, b" M a\n", b"\xff\n")
        self.assertEqual(git_cli.run(["status", "--porcelain"], raw_status=True), (0, " M a\n", "\\xff\n"))
        self.assertFalse(run.call_args.kwargs["text"])

    @mock.patch("hpw.adapters.git_cli.subprocess.run")
    def test_nonzero_exit(self, run):
        run.return_value = subprocess.CompletedProcess([], 128, "", "fatal: x\n")
        self.assertEqual(git_cli.run(["status"]), (128, "", "fatal: x\n"))

    @mock.patch("hpw.adapters.git_cli.subprocess.run", side_effect=subprocess.TimeoutExpired("git", 2))
    def test_timeout_returns_none(self, run):
        rc, out, err = git_cli.run(["status"], timeout=2)
        self.assertIsNone(rc)
        self.assertEqual(out, "")
        self.assertIn("timed out", err)

    @mock.patch("hpw.adapters.git_cli.subprocess.run", side_effect=FileNotFoundError("git"))
    def test_missing_git_returns_none(self, run):
        self.assertEqual(git_cli.run(["status"]), (None, "", "git"))

    @mock.patch("hpw.adapters.git_cli.subprocess.run")
    def test_passes_timeout(self, run):
        for timeout in (2, None):
            git_cli.run(["status"], timeout=timeout)
            self.assertEqual(run.call_args.kwargs["timeout"], timeout)

    def test_worktree_add_has_no_timeout(self):
        with mock.patch.object(place.git_cli, "run") as run:
            place.add_worktree("/r", ["-b", "b1", "/w/b1", "HEAD"])
            run.assert_called_once_with(["worktree", "add", "-b", "b1", "/w/b1", "HEAD"], cwd="/r",
                                        timeout=None, finish_on_interrupt=True)


class PlaceLaunchFailureTests(unittest.TestCase):
    @mock.patch("hpw.start.place.current", return_value="ws")
    @mock.patch("hpw.start.place.decide", return_value=("workspace", "ws", "repo"))
    @mock.patch("hpw.start.place.prune_if_stale")
    @mock.patch("hpw.start.place.herdr_cli.result", side_effect=SystemExit(1))
    @mock.patch("hpw.start.place.git_cli.run")
    def test_branch_query_failure_stops_before_creation(self, run, create, prune, decide, current):
        run.side_effect = [(0, "/repo\n", ""), (None, "", "cannot launch git")]
        with self.assertRaisesRegex(place.PlaceError, "cannot launch git"):
            place.add("/repo", "job", "job", base="HEAD", path="job")
        create.assert_not_called()

    @mock.patch("hpw.start.place.git_cli.run", return_value=(None, "", "cannot launch git"))
    def test_toplevel_failure_stops_placement(self, run):
        with self.assertRaisesRegex(place.PlaceError, "cannot launch git"):
            place.toplevel("/repo")
