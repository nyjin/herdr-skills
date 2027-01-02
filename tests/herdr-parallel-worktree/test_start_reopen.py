"""Fresh worker sessions on retained worktrees or existing branches."""
import json
import os
import subprocess
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from skill_paths import SCRIPT
from start_fixture import BRIEF, START, StartFixture
from test_finalize import READ_ONLY_TAIL, TAIL

# isort: split
from hpw.start import start
from hpw.state import owners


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

    def remove_mode(self, brief, mode):
        path = Path(brief)
        original = path.read_text()
        line = f"- Mode: `{owners.BRIEF_MODES[mode]}`\n"
        self.assertIn(line, original)
        path.write_text(original.replace(line, ""))
        return original

    def assert_mode_required(self, brief, name, *args):
        before = self.read_state()
        self.start(name, *args, worktree=False, expect=1, error=f"{brief}: add - Mode: `{owners.BRIEF_MODES['worktree']}`")
        self.assertEqual(self.read_state(), before)

    def test_closed_tab_refuses_a_companion_even_without_a_mode(self):
        old, brief = self.start("writer")
        subprocess.run(["herdr", "tab", "close", old["tab"]], env=self.env, check=True, capture_output=True)
        original = self.remove_mode(brief, "worktree")
        self.assert_mode_required(brief, "writer", "--replace")
        before = self.read_state()
        for text in (Path(brief).read_text(), original):
            with self.subTest(mode="- Mode:" in text):
                Path(brief).write_text(text)
                self.start("reader", "--tab-of", "writer", worktree=False, expect=1,
                           error="cannot tell the workspace of writer")
                self.assertEqual(self.read_state(), before)
        writer, _ = self.start("writer", "--replace", worktree=False)
        self.assertEqual((writer["mode"], writer["home"]), ("worktree", old["home"]))

    def test_agent_exit_switches_from_launch_tokens_to_the_brief_mode(self):
        old, brief = self.start("folder", "--dir", self.tmp, worktree=False)
        original = self.remove_mode(brief, "dir")
        with patch.dict(os.environ, self.env, clear=True):
            self.assertEqual(start.recorded_tab("folder")["mode"], "dir")
        state = self.read_state()
        state["panes"][old["pane"]].pop("agent")
        self.write_state(state)
        self.assert_mode_required(brief, "folder", "--replace")
        self.assert_mode_required(brief, "reader", "--tab-of", "folder")
        Path(brief).write_text(original)
        new, _ = self.start("folder", "--replace", worktree=False)
        self.assertEqual(new["mode"], "dir")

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

    def test_renamed_old_pane_keeps_its_cursor_on_refusal(self):
        old, tokens = self.renamed_worker()
        self.start("renamed", "--replace", worktree=False, expect=1, env={"FAKE_HERDR_AGENT_START": "refused"})
        panes = self.read_state()["panes"]
        self.assertEqual(panes[old["pane"]]["tokens"], tokens)
        failed = self.calls("agent", "start")[-1]
        self.assertEqual(panes[failed[failed.index("--pane") + 1]]["tokens"], {})
        self.assertEqual(self.workers()["renamed"]["pane"], old["pane"])

    def test_refused_retry_keeps_the_ended_workers_unread_report(self):
        old, _ = self.start("retry", "--dir", self.tmp, worktree=False)
        state = self.read_state()
        pane = state["panes"][old["pane"]]
        pane["tokens"].update(hpw_cursor="s4;n1", hpw_9_seq="9", hpw_9_kind="result")
        pane.pop("agent")
        self.write_state(state)
        self.start("retry", "--dir", self.tmp, worktree=False, expect=1, env={"FAKE_HERDR_AGENT_START": "refused"})
        self.assertEqual(self.read_state()["panes"][old["pane"]]["tokens"], pane["tokens"])

    def test_second_start_cannot_erase_the_first_before_detection(self):
        first, second = "wf1:p1", "wf1:p2"
        self.write_state({"panes": {first: {}, second: {}}})
        args = SimpleNamespace(name="overlap", replace=False)

        def launch_state(pane):
            return SimpleNamespace(mode="dir", pane={"pane": pane}, agent="claude", model=None, effort=None,
                                   made=[], trusted=False, unstarted_pane=None)

        with patch.dict(os.environ, self.env, clear=True):
            start.mark_launch(args, launch_state(first))
            later = launch_state(second)
            start.mark_launch(args, later)
            start.start_agent(args, "claude", first, [])
            with self.assertRaises(start.Failed), patch.dict(os.environ, FAKE_HERDR_AGENT_START="refused"):
                start.start_agent(args, "claude", second, [])
            start.roll_back(args, later)
            self.assertEqual(start.metadata.live().get("overlap", {}).get("pane"), first)

    def test_replacement_uses_the_failed_read_only_launch_over_an_old_directory_shell(self):
        owner, _ = self.start("w")
        old, _ = self.start("w-rev", "--dir", self.tmp, worktree=False)
        state = self.read_state()
        state["panes"][old["pane"]].pop("agent", None)
        state["started"].remove("w-rev")
        self.write_state(state)
        self.start("w-rev", "--tab-of", "w", worktree=False, expect=1, env={"FAKE_HERDR_AGENT_START": "refused"})
        with patch.dict(os.environ, self.env, clear=True):
            record = start.recorded_tab("w-rev")
        new, brief = self.start("w-rev", "--replace", worktree=False)
        self.assertEqual((new["mode"], new["home"]), ("tab-of", owner["home"]))
        self.assertIn("HERDR_PW_HOME=", self.calls("tab", "create")[-1])
        self.assertEqual(record["repository"], self.repo)
        self.assert_closing(brief, READ_ONLY_TAIL)

    def test_late_start_preserves_a_newer_launch(self):
        with patch.object(start.metadata, "workers") as listing, patch.object(start.metadata, "release") as release:
            listing.return_value = [{"name": "worker", "pane": "B"}]
            start.release_others("worker", "A")
            listing.assert_called_once_with()
            release.assert_not_called()
            listing.return_value.append({"name": "unrelated", "pane": "A"})
            start.release_others("worker", "A")
            release.assert_not_called()
            listing.return_value[-1]["name"] = "worker"
            start.release_others("worker", "A")
            release.assert_called_once_with("B")

    def test_directory_source_depends_on_the_agent_and_brief(self):
        previous, brief = self.start("cd", "--dir", self.tmp, worktree=False)
        state = self.read_state()
        pane = state["panes"][previous["pane"]]
        pane["cwd"] = self.repo
        self.write_state(state)
        with patch.dict(os.environ, self.env, clear=True):
            self.assertEqual(start.recorded_tab("cd")["home"], self.repo)
            pane.pop("agent")
            self.write_state(state)
            self.assertEqual(start.recorded_tab("cd")["home"], previous["home"])
            os.unlink(brief)
            self.assertEqual(start.recorded_tab("cd")["home"], self.repo)

    def test_release_failure_warns_after_success(self):
        previous, _ = self.renamed_worker()
        binary = os.path.join(self.tmp, "bin", "herdr")
        os.rename(binary, binary + ".fake")
        with open(binary, "w") as f:
            f.write(f"""#!/bin/sh
if [ "$2" = report-metadata ] && [ "$3" = {previous['pane']} ] && [ "$6" = --clear-token ]; then
    echo '{{"error":{{"code":"metadata_refused"}}}}' >&2
    exit 1
fi
exec "$0.fake" "$@"
""")
        os.chmod(binary, 0o755)
        result = subprocess.run([*SCRIPT, START, "--name", "renamed", "--summary", "again", "--replace",
                                 "--brief", self.brief("renamed")], env=self.env, text=True, capture_output=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(previous["pane"], result.stderr)
        self.assertIn("metadata_refused", result.stderr)
        self.assertNotEqual(json.loads(result.stdout)["pane"], previous["pane"])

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
        # A cleaned branch can reopen from an older brief with no mode.
        self.remove_mode(old_brief, "worktree")
        os.remove(os.path.join(self.fake, "state.json"))
        self.config({"events": {"pre-start": [{"run": "test \"$HERDR_PW_BRANCH\" = b-reopen"}],
                                "post-start": [{"prompt": "Prepare the worktree."}]}})
        new_brief = os.path.join(self.briefs, "reopen-2.md")
        with open(new_brief, "w") as f:
            f.write(BRIEF.format(name="reopen") + f"See {old_brief}.\n")
        env = self.start_env({"FAKE_HERDR_SESSION_START": "new", "FAKE_HERDR_TURN_END": "ok"})
        result = subprocess.run([*SCRIPT, START, "--name", "reopen", "--summary", "Fresh task",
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
