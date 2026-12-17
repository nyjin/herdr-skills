"""Tests for where a worker's work stands in runs.py scan (`work`), against the branch it came from.
Run from the repo root: python3 -m unittest discover -s skills/herdr-parallel-worktree/tests -v
"""
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import runs_fixture  # noqa: E402


class WorkStateTest(runs_fixture.RunsCase):
    def work(self, name="w", *args):
        return self.entry(name, *args)["work"]

    def test_from_branch_is_never_the_branch_itself(self):
        # a branch made from origin/<its own name> (`git branch x origin/x`) started from no other branch
        self.git("update-ref", "refs/remotes/origin/x", "main")
        self.git("branch", "x", "origin/x")
        wt = os.path.join(self.tmp, "repo-x")
        self.git("worktree", "add", "-q", wt, "x")
        self.brief("x", wt, "x")
        self.commit(wt, "f", "1\n")
        w = self.work("x")
        self.assertEqual((w["state"], w["text"]), ("not_merged", "not merged (1 commit)"))

    def test_work_no_commits(self):
        self.worker()
        e = self.entry()
        self.assertEqual((e["work"]["state"], e["work"]["text"], e["work"]["commits"]), ("no_commits", "no commits", 0))
        self.assertEqual(e["last_activity"], e["created_at"])
        self.assertTrue(e["cleanable"])

    def test_work_merged(self):
        wt = self.worker()
        self.commit(wt, "f", "1\n")
        self.git("merge", "-q", "--no-ff", "--no-edit", "w")
        w = self.work()
        self.assertEqual((w["state"], w["into"], w["text"]), ("merged", "main", "merged into main"))

    def test_work_merged_into_origin_only(self):
        origin = os.path.join(self.tmp, "origin.git")
        subprocess.run(["git", "init", "-q", "--bare", origin], check=True, env=self.env)
        self.git("remote", "add", "origin", origin)
        self.git("push", "-q", "origin", "main")
        wt = self.worker()
        self.commit(wt, "f", "1\n")
        self.git("push", "-q", "origin", "w:main")                     # merged on the remote; local main is behind
        w = self.work()
        self.assertEqual((w["state"], w["into"], w["pushed"]), ("merged", "origin/main", False))

    def test_work_cherry_picked(self):
        wt = self.worker()
        self.commit(wt, "f1", "1\n")
        self.commit(wt, "f2", "2\n")
        self.commit(self.repo, "z", "z\n")                             # main moved on
        self.git("cherry-pick", "w~1", "w")
        w = self.work()
        self.assertEqual((w["state"], w["into"], w["text"], w["commits"]),
                         ("same_patches", "main", "in main by patch (cherry-pick or rebase)", 2))

    def test_work_one_commit_squash_is_by_patch(self):
        wt = self.worker()
        self.commit(wt, "f1", "1\n")
        self.git("merge", "-q", "--squash", "w")
        self.git("commit", "-q", "-m", "squash")
        self.assertEqual(self.work()["state"], "same_patches")

    def squash(self):
        wt = self.worker()
        self.commit(wt, "f1", "1\n")
        self.commit(wt, "f2", "2\n")
        self.commit(self.repo, "z", "z\n")
        self.git("merge", "-q", "--squash", "w")
        self.git("commit", "-q", "-m", "squash")
        return wt

    def test_work_squash_merged_is_by_content(self):
        self.squash()
        w = self.work()
        self.assertEqual((w["state"], w["into"], w["text"]),
                         ("same_content", "main", "in main by content (squash merge)"))

    def test_work_squash_then_main_changed_the_file(self):
        self.squash()
        self.commit(self.repo, "f1", "changed later\n")
        w = self.work()
        self.assertEqual((w["state"], w["text"]), ("not_merged", "not merged (2 commits)"))

    def test_work_cherry_picked_then_main_merged_back(self):
        # git cherry sees the picked copies on the branch side now and prints "+"; the content still matches
        wt = self.worker()
        self.commit(wt, "f1", "1\n")
        self.commit(wt, "f2", "2\n")
        self.commit(self.repo, "z", "z\n")
        self.git("cherry-pick", "w~1", "w")
        self.git("merge", "-q", "--no-edit", "main", cwd=wt)
        self.assertEqual(self.work()["state"], "same_content")

    def test_work_empty_commits_are_not_claimed_by_content(self):
        wt = self.worker()
        self.git("commit", "-q", "--allow-empty", "-m", "nothing", cwd=wt)
        w = self.work()
        self.assertEqual((w["state"], w["text"]), ("not_merged", "not merged (1 commit)"))

    def test_work_pushed_not_merged(self):
        origin = os.path.join(self.tmp, "origin.git")
        subprocess.run(["git", "init", "-q", "--bare", origin], check=True, env=self.env)
        self.git("remote", "add", "origin", origin)
        wt = self.worker()
        self.commit(wt, "f", "1\n")
        self.git("push", "-q", "origin", "w")
        w = self.work()
        self.assertEqual((w["state"], w["text"], w["pushed"]), ("pushed", "pushed, not merged", True))
        self.commit(wt, "g", "2\n")                                     # one commit not pushed
        w = self.work()
        self.assertEqual((w["state"], w["text"], w["pushed"]), ("not_merged", "not merged (2 commits)", False))

    def test_work_not_merged_is_cleanable(self):
        wt = self.worker()
        self.commit(wt, "f1", "1\n", GIT_COMMITTER_DATE="2026-10-12T10:00:00+09:00")
        self.commit(wt, "f2", "2\n", GIT_COMMITTER_DATE="2026-10-12T11:30:00+09:00")
        e = self.entry()
        self.assertEqual((e["work"]["state"], e["work"]["commits"], e["work"]["text"]),
                         ("not_merged", 2, "not merged (2 commits)"))
        self.assertEqual(e["last_activity"], "2026-10-12T11:30:00+09:00")
        self.assertEqual((e["cleanable"], e["blockers"]), (True, []))
        self.assertEqual(e["remove_command"], "herdr worktree remove --workspace w1")

    def test_work_partly_cherry_picked_is_not_merged(self):
        wt = self.worker()
        self.commit(wt, "f1", "1\n")
        self.commit(wt, "f2", "2\n")
        self.commit(self.repo, "z", "z\n")                             # so the pick is a new commit, not w~1
        self.git("cherry-pick", "w~1")
        self.assertEqual(self.work()["text"], "not merged (2 commits)")


if __name__ == "__main__":
    unittest.main()
