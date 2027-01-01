"""Tests for scripts/finalize-brief.py, run as a subprocess. Run from the repo root:
python3 -m unittest discover -s tests/herdr-parallel-worktree -v
"""
import os
import subprocess
import sys
import tempfile
import unittest

from pure_support import PureCase
from skill_paths import SKILL_DIR

SCRIPT = os.path.join(SKILL_DIR, "scripts", "finalize-brief.py")
QUESTION = ("If you need a decision before you can go on, end your turn with a `## Question` heading that says what "
            "you need, instead of asking in this pane. ")
# Old generated closings should be removed on a second pass.
ONE = "End with one of these two headings, never both. "
EXACT = ONE + "The heading is a line that reads exactly `## Result` or `## Question`. "
TAIL = (
    "When the work is done, commit any changes you made to this branch, and end your final response "
    "with a `## Result` heading that covers the change summary, test results and open issues. "
    + QUESTION + EXACT + "Do not push or open a pull request."
)
NO_BRANCH_TAIL = (
    "When the work is done, end your final response with a `## Result` heading that covers what you did, "
    "test results and open issues. You have no branch of your own: do not commit, and change no file git tracks. "
    + QUESTION + EXACT + "Do not push or open a pull request."
)
READ_ONLY_TAIL = (
    "When the work is done, end your final response with a `## Result` heading that covers what you did, "
    "test results and open issues. You are a read-only worker: do not commit, and write only in the owner's worker "
    "folder your brief gives. " + QUESTION + EXACT + "Do not push or open a pull request."
)
RULES = ("Write only in the worktree or directory your brief gives you and the outside paths it lists. "
         "Return work elsewhere as a HERDR-HANDOFF block in `## Result`. Send nothing to the orchestrator's pane. "
         "Do not start workers or create worktrees.")
SUBAGENTS = ("Use subagents for your own task as you need (searches, helpers), but start none to review, verify or "
             "evaluate your work unless a step of this brief asks for that review.")
PREVIOUS_TAIL = TAIL.replace(EXACT, "")   # the closing paragraph before the exact-heading sentence
OLD_TAIL = (   # the closing paragraph without the ## Question sentence
    "When the work is done, commit any changes you made to this branch, and end your final response "
    "with a `## Result` heading that covers the change summary, test results and open issues. "
    "Do not push or open a pull request."
)
LAST = "Do not push or open a pull request."
DECLARE = os.path.join(os.path.dirname(os.path.realpath(SCRIPT)), "declare.py")
REPORT = (f'When you finish the task, run `python3 "{DECLARE}" --kind result` as your last command, then end '
          'the turn with your result, including the change summary, test results and open issues. '
          f'If you need a decision to proceed, run `python3 "{DECLARE}" --kind question` as your last command, '
          'then end the turn with your question. '
          'Declare only one kind per turn. ' + LAST)
TAIL = "Commit any changes you made to this branch when the work is done. " + REPORT
NO_BRANCH_TAIL = "You have no branch of your own: do not commit, and change no file git tracks. " + REPORT
READ_ONLY_TAIL = ("You are a read-only worker: do not commit, and write only in the owner's worker folder "
                  "your brief gives. " + REPORT)
RULES = RULES.replace("in `## Result`", "in your result reply")
BRIEF = "# [t] x\n\n## Goal\ndone\n"
ENV_ARGS = ["--role", "reviewer", "--worktree", "/w/a", "--branch", "b", "--outside", "/o/data", "shared output"]
ENV_BLOCK = (
    "## Environment\n\n"
    "- Role: reviewer\n"
    "- Worktree: `/w/a` (branch `b`)\n"
    "- Outside path: `/o/data` — shared output\n"
)


from hpw.state import finalize_brief as brief


class StripDecisionTest(PureCase):
    def test_finalized_names_the_given_path(self):
        with self.assertRaisesRegex(brief.BriefError, r"^/b/x\.md: not finalized"):
            brief.finalized("# [x] {{goal}}\n\n## Goal\nx\n", brief.Options(), "/b/x.md")

    def test_fence_update_opens_and_closes(self):
        self.assertEqual(brief.fence_update("```", False, ""), (True, "```"))
        self.assertEqual(brief.fence_update("````", True, "```"), (False, "```"))
        self.assertEqual(brief.fence_update("```", True, "````"), (True, "````"))
        self.assertIsNone(brief.fence_update("``", False, ""))
        self.assertIsNone(brief.fence_update("    ```", False, ""))

    def test_backticks_do_not_close_tilde_fence(self):
        self.assertEqual(brief.fence_update("```", True, "~~~"), (True, "~~~"))
        text = "~~~\n```\n<!-- keep -->\n~~~"
        self.assertEqual(brief.strip_comments(text), text)

    def test_fence_inside_comment_is_text(self):
        self.assertEqual(brief.strip_comments("<!--\n```\n-->\nx"), "x")

    def test_strip_line_inline(self):
        self.assertEqual(brief.strip_line("a<!-- b -->c", False), ("ac", False))

    def test_strip_line_open(self):
        self.assertEqual(brief.strip_line("a<!-- b", False), ("a", True))
        self.assertEqual(brief.strip_line("b -->c", True), ("c", False))

    def test_kept_line_drops_comment_only(self):
        self.assertIsNone(brief.kept_line("  <!-- x -->", "  "))
        self.assertEqual(brief.kept_line("", ""), "")

    def test_kept_line_trims_space(self):
        self.assertEqual(brief.kept_line("  a <!-- x -->", "  a "), "  a")
        self.assertEqual(brief.kept_line("  <!-- x --> a ", "   a "), "a")


class FinalizeTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.brief = os.path.join(self.dir.name, "brief.md")

    def write(self, name, text):
        path = os.path.join(self.dir.name, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def read(self, path=None):
        with open(path or self.brief, encoding="utf-8") as f:
            return f.read()

    def run_script(self, *args):
        return subprocess.run([sys.executable, SCRIPT, self.brief, *args], capture_output=True, text=True, check=False)

    def test_title_with_one_placeholder(self):
        for title in ("# [{{name}}] Task", "# [t] {{summary}}"):
            with self.subTest(title=title):
                self.write("brief.md", title + "\n\n## Goal\ndone\n")
                r = self.run_script("--name", "t", "--summary", "Task")
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertTrue(self.read().startswith("# [t] Task\n"))

    def test_only_title_placeholders_are_filled(self):
        for text, remaining in (("# [{{name}}] {{other}}", "{{other}}"),
                                ("# Title\n\n## Goal\n{{name}} and {{summary}}", "{{name}} and {{summary}}")):
            with self.subTest(text=text):
                self.write("brief.md", text)
                r = self.run_script("--name", "t", "--summary", "Task")
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("unfilled placeholder", r.stderr)
                self.assertIn(remaining, r.stderr)

    def test_launch_lines(self):
        for args, mode in ((["--worktree", "/wt"], "owner"), (["--workdir", "/d"], "dir"),
                           (["--worktree", "/wt", "--read-only"], "read-only"),
                           (["--workdir", "/d", "--read-only"], "read-only")):
            with self.subTest(args=args):
                self.write("brief.md", BRIEF)
                result = self.run_script(*args, "--agent", "codex", "--name", "w")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(f"- Worker: `w`\n- Mode: `{mode}`\n- Agent: `codex`", self.read())

    def test_environment_follows_the_title(self):
        self.write("brief.md", BRIEF)
        r = self.run_script(*ENV_ARGS)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.read(), "# [t] x\n\n" + ENV_BLOCK + "\n## Goal\ndone\n\n"
                         + RULES + "\n\n" + SUBAGENTS + "\n\n" + TAIL + "\n")

    def test_worker_line_beside_the_worktree_is_what_the_skill_reads_back(self):
        from hpw.state import owners
        self.write("brief.md", BRIEF)
        r = self.run_script("--worktree", "/w/a", "--branch", "b", "--name", "t-impl", "--repository", "/r")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("- Worktree: `/w/a` (branch `b`)\n- Repository: `/r`\n- Worker: `t-impl`\n", self.read())
        got = owners.read_brief(self.brief)
        self.assertEqual((got["name"], got["worktree"], got["branch"], got["repository"], got["summary"]),
                         ("t-impl", "/w/a", "b", "/r", "x"))
        # a brief from before the Repository line
        self.write("brief.md", BRIEF)
        self.run_script("--worktree", "/w/a", "--branch", "b")
        self.assertIsNone(owners.read_brief(self.brief)["repository"])
        # A directory worker has a name even without a worktree.
        self.write("brief.md", BRIEF)
        self.run_script("--workdir", "/d", "--name", "t")
        self.assertIn("- Worker: `t`", self.read())
        self.assertIsNone(owners.read_brief(self.brief))

    def test_tail_declares_one_kind_and_keeps_its_last_sentence(self):
        self.write("brief.md", BRIEF + "\n" + OLD_TAIL + "\n")
        r = self.run_script("--worktree", "/w/a")
        self.assertEqual(r.returncode, 0, r.stderr)
        text = self.read()
        self.assertTrue(text.endswith(TAIL + "\n"), text)
        self.assertNotIn(OLD_TAIL, text)
        # The last version specified the exact heading but still let workers include both.
        self.write("brief.md", BRIEF + "\n" + PREVIOUS_TAIL.replace(ONE, "") + "\n")
        self.run_script("--worktree", "/w/a")
        self.assertEqual(self.read().count("Do not push"), 1)
        self.write("brief.md", BRIEF + "\n" + PREVIOUS_TAIL + "\n")
        self.run_script("--worktree", "/w/a")
        self.assertEqual(self.read().count("Do not push"), 1)   # a brief finalized before is replaced, not doubled
        self.assertTrue(NO_BRANCH_TAIL.endswith("Do not push or open a pull request."))

    def test_worker_rules(self):
        # An older agy brief can carry an entire role section.
        for agent in ("claude", "agy", "codex"):
            self.write("brief.md", BRIEF + "\n## Worker role\nOld context.\n")
            for _ in range(2):
                r = self.run_script("--worktree", "/w/a", "--agent", agent)
                self.assertEqual(r.returncode, 0, r.stderr)
            text = self.read()
            self.assertEqual(text.count("HERDR-HANDOFF"), 1)
            self.assertIn("orchestrator's pane", text)
            self.assertIn("Do not start workers or create worktrees", text)
            self.assertEqual(text.count("require_escalated"), int(agent == "codex"))
            self.assertNotIn("Old context.", text)
            self.assertNotIn("## Worker role", text)

    def test_codex_nonowners(self):
        # A tab beside an owner shares the linked worktree but has no permission to commit there.
        # A directory worker also lacks a branch, even when that directory is a git checkout.
        for mode in ("dir", "tab-of"):
            self.write("brief.md", BRIEF)
            r = self.run_script("--mode", mode, "--agent", "codex")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn(RULES, self.read())
            self.assertNotIn("require_escalated", self.read())

    def test_removed_output_option_is_rejected(self):
        """A stale caller must learn that it cannot grant an extra write to a read-only worker.

        Use a path that does not exist and check the original brief too. Argument parsing should
        fail before any of the generated closing lines reach disk.
        """
        self.write("brief.md", BRIEF)
        result = self.run_script("--read-only", "--result-path", "/tmp/obsolete.md")
        self.assertIn("--result-path", result.stderr)
        self.assertEqual(self.read(), BRIEF)

    def test_examples_do_not_authorize_writes(self):
        """An instruction in the task body must survive as ordinary text.

        Include both a fenced example and a final line immediately above the generated rules.
        Neither changes the read-only closing paragraph on a second pass.
        """
        example = "Also write your `## Result` or `## Question` section, as it stands, to /path/other/notes.md."
        sample = BRIEF + "\n~~~text\n" + example + "\n~~~\n\n" + example + "\n"
        self.write("brief.md", sample)
        for _ in range(2):
            self.assertEqual(self.run_script("--mode", "tab-of").returncode, 0)
            text = self.read()
            self.assertEqual(text.count(example), 2)
            self.assertIn("~~~text\n" + example + "\n~~~", text)
            self.assertIn(RULES, text)
            self.assertTrue(text.endswith(READ_ONLY_TAIL + "\n"))

    def test_rerun_replaces_sections(self):
        self.write("brief.md", BRIEF)
        for _ in range(2):
            r = self.run_script(*ENV_ARGS)
            self.assertEqual(r.returncode, 0, r.stderr)
        text = self.read()
        self.assertEqual(text.count("## Environment"), 1)
        self.assertEqual(text.count(TAIL), 1)

    def test_unencodable_outside_path_preserves_brief(self):
        from pathlib import Path

        path = Path(self.brief)
        original = BRIEF.encode("utf-8")
        path.write_bytes(original)
        options = brief.Options(outside=[("/tmp/\udcff", "data")])
        with self.assertRaises(brief.BriefError) as error:
            brief.finalize_file(self.brief, options)
        self.assertIn(self.brief, str(error.exception))
        self.assertEqual(path.read_bytes(), original)

    def test_relative_outside_path_fails(self):
        self.write("brief.md", BRIEF)
        r = self.run_script("--outside", "rel", "x")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(self.read(), BRIEF)

    def test_no_options_upgrades_existing_ending(self):
        # Bare reruns have no agent option. They must still replace the old fixed lines exactly once.
        self.write("brief.md", BRIEF + SUBAGENTS + "\n\n" + TAIL + "\n")
        r = self.run_script()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, self.brief + "\n")
        self.assertEqual(self.read(), BRIEF + "\n" + RULES + "\n\n" + SUBAGENTS + "\n\n" + TAIL + "\n")

    def test_help_lists_every_option(self):
        r = subprocess.run([sys.executable, SCRIPT, "--help"], capture_output=True, text=True, check=False)
        self.assertEqual(r.returncode, 0)
        for opt in ("--role", "--worktree", "--branch", "--workdir", "--outside", "--mode", "--read-only"):
            self.assertIn(opt, r.stdout)

    def test_all_closing_lines_are_unique_on_rerun_and_mode_change(self):
        self.write("brief.md", BRIEF)
        for args, tail in ((("--worktree", "/w/a", "--branch", "b"), TAIL),
                           (("--read-only", "--outside", "/o/owner", "worker folder"), READ_ONLY_TAIL),
                           (("--workdir", "/w/eval"), NO_BRANCH_TAIL)):
            for _ in range(2):
                r = self.run_script(*args)
                self.assertEqual(r.returncode, 0, r.stderr)
                text = self.read()
                self.assertTrue(text.endswith(SUBAGENTS + "\n\n" + tail + "\n"), text)
                self.assertEqual(text.count(SUBAGENTS), 1)
                for candidate in (TAIL, NO_BRANCH_TAIL, READ_ONLY_TAIL):
                    self.assertEqual(text.count(candidate), int(candidate == tail))

    def test_workdir_writes_the_line_and_the_no_commit_tail(self):
        self.write("brief.md", BRIEF)
        r = self.run_script("--role", "evaluator", "--workdir", "/w/eval")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.read(), "# [t] x\n\n## Environment\n\n- Role: evaluator\n"
                         "- Working directory: `/w/eval` (no worktree or branch of its own)\n\n## Goal\ndone\n\n"
                         + RULES + "\n\n" + SUBAGENTS + "\n\n" + NO_BRANCH_TAIL + "\n")
        self.assertTrue(NO_BRANCH_TAIL.endswith("Do not push or open a pull request."))   # step 3's wait-output

    def test_rerun_keeps_one_no_commit_tail(self):
        self.write("brief.md", BRIEF)
        self.assertEqual(self.run_script("--workdir", "/w/eval").returncode, 0)
        r = self.run_script()
        self.assertEqual(r.returncode, 0, r.stderr)
        text = self.read()
        self.assertEqual(text.count(NO_BRANCH_TAIL), 1)
        self.assertNotIn(TAIL, text)

    def test_rerun_with_other_options_keeps_the_workdir(self):
        # dispatch.md adds outside paths on a rerun; the Environment is rewritten, the working directory stays
        self.write("brief.md", BRIEF)
        self.assertEqual(self.run_script("--workdir", "/w/eval").returncode, 0)
        for extra in (["--outside", "/o/x", "shared"], ["--role", "reviewer"]):
            with self.subTest(extra=extra):
                r = self.run_script(*extra)
                self.assertEqual(r.returncode, 0, r.stderr)
                text = self.read()
                self.assertIn("- Working directory: `/w/eval`", text)
                self.assertEqual(text.count(NO_BRANCH_TAIL), 1)
                self.assertNotIn(TAIL, text)

    def test_only_the_environment_section_marks_a_workdir_brief(self):
        self.write("brief.md", "# [t] x\n\n## Goal\ndone\n\n## Notes\n- Working directory: `/elsewhere` is mentioned\n")
        r = self.run_script("--worktree", "/w/a", "--branch", "b")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self.read().endswith(TAIL + "\n"))

    def test_a_branch_tail_gives_way_to_workdir(self):
        self.write("brief.md", BRIEF + "\n" + TAIL + "\n")
        self.assertEqual(self.run_script("--workdir", "/w/eval").returncode, 0)
        self.assertNotIn(TAIL, self.read())
        self.assertEqual(self.read().count(NO_BRANCH_TAIL), 1)

    def test_workdir_with_worktree_is_refused(self):
        self.write("brief.md", BRIEF)
        for extra in (["--worktree", "/w/a"], ["--branch", "b"]):
            with self.subTest(extra=extra):
                r = self.run_script("--workdir", "/w/eval", *extra)
                self.assertNotEqual(r.returncode, 0)
                self.assertEqual(self.read(), BRIEF)

    def test_repository_without_worktree_is_refused(self):
        # the Repository line says which repository the worktree belongs to: without one it says nothing
        self.write("brief.md", BRIEF)
        for extra in ([], ["--workdir", "/w/eval"]):
            with self.subTest(extra=extra):
                r = self.run_script("--repository", "/r", *extra)
                self.assertNotEqual(r.returncode, 0)
                self.assertEqual(self.read(), BRIEF)

    def test_replacement_keeps_the_next_section(self):
        self.write("brief.md", "# [t] x\n\n## Environment\n\n- Role: old\n\n## Goal\ndone\n\n## Notes\nn\n")
        r = self.run_script("--role", "new")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.read(), "# [t] x\n\n## Environment\n\n- Role: new\n\n## Goal\ndone\n\n"
                         "## Notes\nn\n\n" + RULES + "\n\n" + SUBAGENTS + "\n\n" + TAIL + "\n")


if __name__ == "__main__":
    unittest.main()
