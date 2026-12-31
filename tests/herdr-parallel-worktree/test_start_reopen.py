"""Fresh worker sessions on retained worktrees or existing branches."""
import json
import os
import subprocess
import sys
import unittest

from start_fixture import BRIEF, START, StartFixture


class ReopenTest(StartFixture):
    def tip(self, home):
        return subprocess.check_output(["git", "-C", home, "rev-parse", "HEAD"], env=self.env, text=True).strip()

    def reopen_after_close(self, kind):
        old, _ = self.start("retained", env={"FAKE_HERDR_SESSION_START": "old"})
        home, tip = old["home"], self.tip(old["home"])
        path = os.path.join(home, "unfinished.txt")
        with open(path, "w") as f:
            f.write("keep this work")
        subprocess.run(["herdr", kind, "close", old[kind]], env=self.env, check=True, capture_output=True)
        new, _ = self.start("retained", "--replace", worktree=False, env={"FAKE_HERDR_SESSION_START": "new"})
        self.assertEqual((new["home"], new["branch"], self.tip(home)), (home, old["branch"], tip))
        self.assertTrue(new["hooks_live"])
        self.assertNotEqual(new["pane"], old["pane"])
        self.assertEqual(len(self.calls("worktree", "create")), 1)
        self.assertEqual(len(self.calls("worktree", "open")), 1)
        self.assertNotIn("--resume", self.calls("agent", "start")[-1])
        with open(path) as f:
            self.assertEqual(f.read(), "keep this work")
        return old, new

    def test_replace_directory_owner_checks_other_owners(self):
        target = os.path.join(self.tmp, "target")
        child = os.path.join(target, "child")
        os.makedirs(child)
        self.start("alpha", "--dir", target, worktree=False)
        current, _ = self.start("alpha", "--replace", worktree=False)
        subprocess.run(["herdr", "tab", "close", current["tab"]], env=self.env, check=True, capture_output=True)
        self.start("beta", "--dir", child, worktree=False, env={"HERDR_PANE_ID": "other"})
        self.start("alpha", "--replace", worktree=False, expect=1,
                   error=f"{target} overlaps worker beta's target folder {child}, started by another session\n")

    def test_replace_refuses_recycled_worktree(self):
        """Removal keeps the old branch, registry entry and brief.

        Recreate the directory as a real linked checkout on a different branch.
        A directory check, a branch-exists check, and even checking the Git common
        directory would all pass here. Refusal must precede closing the old tab.
        """
        first, _ = self.start("old")
        home = first["home"]
        self.git_remove_and_reuse(home)
        self.assertEqual(self.runs("old"), [])
        self.start("old", "--replace", worktree=False, expect=1)
        self.assertEqual(len(self.calls("agent", "start")), 1)
        self.assertEqual(self.calls("tab", "close"), [])

    def git_remove_and_reuse(self, home):
        for args in (("remove", home), ("add", "-b", "new", home)):
            subprocess.run(["git", "-C", self.repo, "worktree", *args], env=self.env, check=True, capture_output=True)
        with open(os.path.join(self.briefs, "new-1.md"), "w") as f:
            f.write(f"# [new] Other work\n\n## Environment\n\n- Worktree: `{home}` (branch `new`)\n- Worker: `new`\n")

    def test_replace_after_launch_checkout_is_removed(self):
        """The start checkout and the retained worker are distinct linked worktrees.

        Removing just the source leaves the worker branch and its main repository intact.
        Check the marker and home, since silently starting a new checkout would lose edits.
        """
        linked = os.path.join(self.tmp, "source")
        cmd = ["git", "-C", self.repo, "worktree"]
        subprocess.run(cmd + ["add", "-qb", "source", linked], env=self.env, check=True, capture_output=True)
        first, _ = self.start("kept", "--root", linked, "--branch", "keep", "--base", "HEAD",
                              "--path", ".worktrees/kept", worktree=False)
        self.assertEqual(self.registry()["kept"]["root"], linked)
        subprocess.run(cmd + ["remove", linked], env=self.env, check=True)
        new, _ = self.start("kept", "--replace", worktree=False)
        self.assertEqual((new["home"], new["branch"]), (first["home"], "keep"))
        self.assertEqual(len(self.calls("worktree", "create")), 1)

    def test_replace_after_tab_closed(self):
        old, new = self.reopen_after_close("tab")
        self.assertEqual(new["workspace"], old["workspace"])

    def test_replace_after_workspace_closed(self):
        old, new = self.reopen_after_close("workspace")
        self.assertNotEqual(new["workspace"], old["workspace"])
        self.assertNotIn("workspace", self.registry()["retained"])

    def test_existing_branch_reopens_cleaned_worker_with_fresh_session_and_steps(self):
        first, old_brief = self.start("reopen", env={"FAKE_HERDR_SESSION_START": "old"})
        subprocess.run(["git", "-C", first["home"], "commit", "--allow-empty", "-qm", "worker progress"],
                       env=self.env, check=True)
        tip = self.tip(first["home"])
        self.assertNotEqual(tip, first["base"])
        subprocess.run(["git", "-C", self.repo, "worktree", "remove", first["home"]], env=self.env, check=True)
        # The old name disappears from herdr, while its brief and registry entry remain.
        os.remove(os.path.join(self.fake, "state.json"))
        self.config({"events": {"pre-start": [{"run": "test \"$HERDR_PW_BRANCH\" = b-reopen"}],
                                "post-start": [{"prompt": "Prepare the worktree."}]}})
        new_brief = os.path.join(self.briefs, "reopen-2.md")
        with open(new_brief, "w") as f:
            f.write(BRIEF.format(name="reopen") + f"See {old_brief}.\n")
        env = self.start_env({"FAKE_HERDR_SESSION_START": "new", "FAKE_HERDR_TURN_END": "ok"})
        result = subprocess.run([sys.executable, START, "--name", "reopen", "--summary", "Fresh task",
                                 "--brief", new_brief, "--root", self.repo, "--branch", "b-reopen",
                                 "--existing", "--path", first["home"]], env=env, capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        out = json.loads(result.stdout)
        self.assertEqual(out["home"], first["home"])
        self.assertEqual(out["base"], tip)
        self.assertEqual([x["result"] for x in out["steps"]["pre-start"]], ["ok"])
        self.assertEqual([x["result"] for x in out["steps"]["post-start"]], ["ok"])
        self.assertTrue(out["hooks_live"])
        self.assertNotIn("--resume", self.calls("agent", "start")[-1])
        self.assertNotIn("--base", self.calls("worktree", "create")[-1])
        self.assertTrue(os.path.isfile(old_brief))


if __name__ == "__main__":
    unittest.main()
