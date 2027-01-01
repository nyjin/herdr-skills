"""Fresh worker sessions on retained worktrees or existing branches."""
import json
import os
import subprocess
import sys
import unittest

from start_fixture import BRIEF, START, StartFixture
from test_finalize import READ_ONLY_TAIL, TAIL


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

    def test_replace_after_close_reads_the_brief(self):
        owner, _ = self.start("writer")
        reader, _ = self.start("reader", "--tab-of", "writer", worktree=False)
        for worker in (owner, reader):
            subprocess.run(["herdr", "tab", "close", worker["tab"]], env=self.env, check=True, capture_output=True)
        for name, writable, tail in (("writer", owner["home"], TAIL), ("reader", "", READ_ONLY_TAIL)):
            with self.subTest(name=name):
                new, brief = self.start(name, "--replace", worktree=False)
                self.assertEqual((new["home"], new["branch"]), (owner["home"], owner["branch"]))
                self.assertIn(f"HERDR_PW_HOME={writable}", self.calls("tab", "create")[-1])
                self.assert_closing(brief, tail)

    def test_replace_after_refused_first_start_uses_its_finalized_brief(self):
        _, path = self.start("retry", expect=1, env={"FAKE_HERDR_AGENT_START": "refused"})
        self.assert_closing(path, TAIL)
        new, _ = self.start("retry", "--replace", worktree=False)
        home = os.path.join(self.repo, ".worktrees", "retry")
        self.assertEqual((new["mode"], new["home"], new["branch"]), ("worktree", home, "b-retry"))
        self.assertIn(f"HERDR_PW_HOME={home}", self.calls("tab", "create")[-1])
        self.assertEqual(len(self.calls("worktree", "create")), 1)

    def test_no_tokens_refuses_replace_even_with_a_brief(self):
        old, _ = self.start("legacy")
        state = self.read_state()
        state["panes"][old["pane"]]["tokens"] = {}
        self.write_state(state)
        before = self.calls("tab", "create")
        self.start("legacy", "--replace", worktree=False, expect=1, error="no tab named legacy is recorded")
        self.assertEqual(self.calls("tab", "create"), before)
        self.assertFalse(self.calls("tab", "close"))

    def renamed_worker(self):
        old, _ = self.start("renamed", env={"HERDR_PANE_ID": "w0:p1"})
        state = self.read_state()
        state["labels"][old["tab"]] = "other"
        tokens = state["panes"][old["pane"]]["tokens"]
        tokens["hpw_cursor"] = "s4;n1"
        self.write_state(state)
        return old, tokens

    def test_renamed_old_pane_loses_its_cursor(self):
        old, _ = self.renamed_worker()
        new, _ = self.start("renamed", "--replace", worktree=False)
        self.assertEqual(self.read_state()["panes"][old["pane"]]["tokens"], {})
        self.assertEqual(self.workers()["renamed"]["pane"], new["pane"])
        launches = [pane["tokens"] for pane in self.read_state()["panes"].values()]
        self.assertEqual(sum(tokens.get("hpw_name") == "renamed" for tokens in launches), 1)

    def test_renamed_old_pane_recovers_its_cursor_on_refusal(self):
        old, tokens = self.renamed_worker()
        self.start("renamed", "--replace", worktree=False, expect=1, env={"FAKE_HERDR_AGENT_START": "refused"})
        panes = self.read_state()["panes"]
        self.assertEqual(panes[old["pane"]]["tokens"], tokens)
        failed = self.calls("agent", "start")[-1]
        self.assertEqual(panes[failed[failed.index("--pane") + 1]]["tokens"], {})
        self.assertEqual(self.workers()["renamed"]["pane"], old["pane"])

    def test_retry_releases_all_provisional_launches(self):
        state = {"workspaces": [], "panes": {}}
        for pane in ("wf0:p9", "wf0:p10"):
            state["panes"][pane] = {"tokens": {"hpw_name": "retry", "hpw_launch": "dir claude - -"}}
        self.write_state(state)
        out, _ = self.start("retry")
        saved = self.read_state()["panes"]
        for pane in state["panes"]:
            self.assertEqual(saved[pane]["tokens"], {})
        self.assertEqual(self.workers()["retry"]["pane"], out["pane"])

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
        """Removal keeps the old branch and finalized brief.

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
        self.assertEqual(first["base"], self.tip(linked))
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
        self.assertEqual(new["workspace"], self.workers()["retained"]["workspace"])

    def test_existing_branch_reopens_cleaned_worker_with_fresh_session_and_steps(self):
        first, old_brief = self.start("reopen", env={"FAKE_HERDR_SESSION_START": "old"})
        subprocess.run(["git", "-C", first["home"], "commit", "--allow-empty", "-qm", "worker progress"],
                       env=self.env, check=True)
        tip = self.tip(first["home"])
        self.assertNotEqual(tip, first["base"])
        subprocess.run(["git", "-C", self.repo, "worktree", "remove", first["home"]], env=self.env, check=True)
        # The old name disappears from herdr, while its brief remains.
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
