"""Test brief finalization in memory and on disk."""
import os
import tempfile
import unittest

from pure_support import PureCase
from skill_paths import SKILL_DIR

# isort: split
from hpw.state import finalize_brief as brief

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
DECLARE = os.path.join(os.path.realpath(os.path.join(SKILL_DIR, "scripts")), "declare.py")
REPORT = (f'When you finish the task, run `uv run --quiet --offline --no-cache --script "{DECLARE}" --kind result` as your last command, then end '
          'the turn with your result, including the change summary, test results and open issues. '
          f'If you need a decision to proceed, run `uv run --quiet --offline --no-cache --script "{DECLARE}" --kind question` as your last command, '
          'then end the turn with your question. '
          'Declare only one kind per turn. ' + LAST)
TAIL = "Commit any changes you made to this branch when the work is done. " + REPORT
NO_BRANCH_TAIL = "You have no branch of your own: do not commit, and change no file git tracks. " + REPORT
READ_ONLY_TAIL = ("You are a read-only worker: do not commit, and write only in the owner's worker folder "
                  "your brief gives. " + REPORT)
RULES = RULES.replace("in `## Result`", "in your result reply")
BRIEF = "# [t] x\n\n## Goal\ndone\n"
ENV_ARGS = {"role": "reviewer", "worktree": "/w/a", "branch": "b", "outside": [("/o/data", "shared output")]}
ENV_BLOCK = (
    "## Environment\n\n"
    "- Role: reviewer\n"
    "- Worktree: `/w/a` (branch `b`)\n"
    "- Outside path: `/o/data` — shared output\n"
)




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

    def finalize(self, **kwargs):
        brief.finalize_file(self.brief, brief.Options(**kwargs))

    def test_title_with_one_placeholder(self):
        for title in ("# [{{name}}] Task", "# [t] {{summary}}"):
            with self.subTest(title=title):
                self.write("brief.md", title + "\n\n## Goal\ndone\n")
                self.finalize(name="t", summary="Task")
                self.assertTrue(self.read().startswith("# [t] Task\n"))

    def test_only_title_placeholders_are_filled(self):
        for text, remaining in (("# [{{name}}] {{other}}", "{{other}}"),
                                ("# Title\n\n## Goal\n{{name}} and {{summary}}", "{{name}} and {{summary}}")):
            with self.subTest(text=text):
                self.write("brief.md", text)
                with self.assertRaises(brief.BriefError) as error:
                    self.finalize(name="t", summary="Task")
                self.assertIn("unfilled placeholder", str(error.exception))
                self.assertIn(remaining, str(error.exception))

    def test_launch_lines(self):
        for args, mode in (({"worktree": "/wt"}, "owner"), ({"workdir": "/d"}, "dir"),
                           ({"worktree": "/wt", "read_only": True}, "read-only"),
                           ({"workdir": "/d", "read_only": True}, "read-only")):
            with self.subTest(args=args):
                self.write("brief.md", BRIEF)
                self.finalize(**args, agent="codex", name="w")
                self.assertIn(f"- Worker: `w`\n- Mode: `{mode}`\n- Agent: `codex`", self.read())

    def test_environment_follows_the_title(self):
        self.write("brief.md", BRIEF)
        self.finalize(**ENV_ARGS)
        self.assertEqual(self.read(), "# [t] x\n\n" + ENV_BLOCK + "\n## Goal\ndone\n\n"
                         + RULES + "\n\n" + SUBAGENTS + "\n\n" + TAIL + "\n")

    def test_worker_line_beside_the_worktree_is_what_the_skill_reads_back(self):
        from hpw.state import owners
        self.write("brief.md", BRIEF)
        self.finalize(worktree="/w/a", branch="b", name="t-impl", repository="/r")
        self.assertIn("- Worktree: `/w/a` (branch `b`)\n- Repository: `/r`\n- Worker: `t-impl`\n", self.read())
        got = owners.read_brief(self.brief)
        self.assertEqual((got["name"], got["worktree"], got["branch"], got["repository"], got["summary"]),
                         ("t-impl", "/w/a", "b", "/r", "x"))
        # a brief from before the Repository line
        self.write("brief.md", BRIEF)
        self.finalize(worktree="/w/a", branch="b")
        self.assertIsNone(owners.read_brief(self.brief)["repository"])
        # A directory worker has a name even without a worktree.
        self.write("brief.md", BRIEF)
        self.finalize(workdir="/d", name="t")
        self.assertIn("- Worker: `t`", self.read())
        self.assertIsNone(owners.read_brief(self.brief))

    def test_finalized_workdir_round_trips(self):
        from hpw.state import owners

        for path in ("/tmp/proj", "/tmp/proj`local"):
            with self.subTest(path=path):
                self.write("brief.md", BRIEF)
                self.finalize(workdir=path, name="t")
                self.assertEqual(owners.read_brief(self.brief, include_tabs=True)["workdir"], path)

    def test_refresh_python3_closing(self):
        old = TAIL.replace("uv run --quiet --offline --no-cache --script", "python3")
        self.write("brief.md", BRIEF + "\n" + old + "\n")
        self.finalize(worktree="/w/a")
        self.assertNotIn(old, self.read())
        self.assertEqual(self.read().count("When you finish the task"), 1)

    def test_tail_declares_one_kind_and_keeps_its_last_sentence(self):
        self.write("brief.md", BRIEF + "\n" + OLD_TAIL + "\n")
        self.finalize(worktree="/w/a")
        text = self.read()
        self.assertTrue(text.endswith(TAIL + "\n"), text)
        self.assertNotIn(OLD_TAIL, text)
        # The last version specified the exact heading but still let workers include both.
        self.write("brief.md", BRIEF + "\n" + PREVIOUS_TAIL.replace(ONE, "") + "\n")
        self.finalize(worktree="/w/a")
        self.assertEqual(self.read().count("Do not push"), 1)
        self.write("brief.md", BRIEF + "\n" + PREVIOUS_TAIL + "\n")
        self.finalize(worktree="/w/a")
        self.assertEqual(self.read().count("Do not push"), 1)   # a brief finalized before is replaced, not doubled
        self.assertTrue(NO_BRANCH_TAIL.endswith("Do not push or open a pull request."))

    def test_worker_rules(self):
        # An older agy brief can carry an entire role section.
        for agent in ("claude", "agy", "codex"):
            self.write("brief.md", BRIEF + "\n## Worker role\nOld context.\n")
            for _ in range(2):
                self.finalize(worktree="/w/a", agent=agent)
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
            self.finalize(mode=mode, agent="codex")
            self.assertIn(RULES, self.read())
            self.assertNotIn("require_escalated", self.read())

    def test_removed_output_option_is_rejected(self):
        """A stale caller must learn that it cannot grant an extra write to a read-only worker.

        Building the options should fail before any of the generated closing lines reach disk.
        """
        self.write("brief.md", BRIEF)
        with self.assertRaisesRegex(TypeError, "result_path"):
            self.finalize(read_only=True, result_path="/tmp/obsolete.md")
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
            self.finalize(mode="tab-of")
            text = self.read()
            self.assertEqual(text.count(example), 2)
            self.assertIn("~~~text\n" + example + "\n~~~", text)
            self.assertIn(RULES, text)
            self.assertTrue(text.endswith(READ_ONLY_TAIL + "\n"))

    def test_rerun_replaces_sections(self):
        self.write("brief.md", BRIEF)
        for _ in range(2):
            self.finalize(**ENV_ARGS)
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
        with self.assertRaises(brief.BriefError):
            self.finalize(outside=[("rel", "x")])
        self.assertEqual(self.read(), BRIEF)

    def test_no_options_upgrades_existing_ending(self):
        # Bare reruns have no agent option. They must still replace the old fixed lines exactly once.
        self.write("brief.md", BRIEF + SUBAGENTS + "\n\n" + TAIL + "\n")
        self.finalize()
        self.assertEqual(self.read(), BRIEF + "\n" + RULES + "\n\n" + SUBAGENTS + "\n\n" + TAIL + "\n")

    def test_all_closing_lines_are_unique_on_rerun_and_mode_change(self):
        self.write("brief.md", BRIEF)
        for args, tail in (({"worktree": "/w/a", "branch": "b"}, TAIL),
                           ({"read_only": True, "outside": [("/o/owner", "worker folder")]}, READ_ONLY_TAIL),
                           ({"workdir": "/w/eval"}, NO_BRANCH_TAIL)):
            for _ in range(2):
                self.finalize(**args)
                text = self.read()
                self.assertTrue(text.endswith(SUBAGENTS + "\n\n" + tail + "\n"), text)
                self.assertEqual(text.count(SUBAGENTS), 1)
                for candidate in (TAIL, NO_BRANCH_TAIL, READ_ONLY_TAIL):
                    self.assertEqual(text.count(candidate), int(candidate == tail))

    def test_workdir_writes_the_line_and_the_no_commit_tail(self):
        self.write("brief.md", BRIEF)
        self.finalize(role="evaluator", workdir="/w/eval")
        self.assertEqual(self.read(), "# [t] x\n\n## Environment\n\n- Role: evaluator\n"
                         "- Working directory: `/w/eval` (no worktree or branch of its own)\n\n## Goal\ndone\n\n"
                         + RULES + "\n\n" + SUBAGENTS + "\n\n" + NO_BRANCH_TAIL + "\n")
        self.assertTrue(NO_BRANCH_TAIL.endswith("Do not push or open a pull request."))   # step 3's wait-output

    def test_rerun_keeps_one_no_commit_tail(self):
        self.write("brief.md", BRIEF)
        self.finalize(workdir="/w/eval")
        self.finalize()
        text = self.read()
        self.assertEqual(text.count(NO_BRANCH_TAIL), 1)
        self.assertNotIn(TAIL, text)

    def test_rerun_with_other_options_keeps_the_workdir(self):
        # dispatch.md adds outside paths on a rerun; the Environment is rewritten, the working directory stays
        self.write("brief.md", BRIEF)
        self.finalize(workdir="/w/eval")
        for extra in ({"outside": [("/o/x", "shared")]}, {"role": "reviewer"}):
            with self.subTest(extra=extra):
                self.finalize(**extra)
                text = self.read()
                self.assertIn("- Working directory: `/w/eval`", text)
                self.assertEqual(text.count(NO_BRANCH_TAIL), 1)
                self.assertNotIn(TAIL, text)

    def test_only_the_environment_section_marks_a_workdir_brief(self):
        self.write("brief.md", "# [t] x\n\n## Goal\ndone\n\n## Notes\n- Working directory: `/elsewhere` is mentioned\n")
        self.finalize(worktree="/w/a", branch="b")
        self.assertTrue(self.read().endswith(TAIL + "\n"))

    def test_a_branch_tail_gives_way_to_workdir(self):
        self.write("brief.md", BRIEF + "\n" + TAIL + "\n")
        self.finalize(workdir="/w/eval")
        self.assertNotIn(TAIL, self.read())
        self.assertEqual(self.read().count(NO_BRANCH_TAIL), 1)

    def test_workdir_with_worktree_is_refused(self):
        self.write("brief.md", BRIEF)
        for extra in ({"worktree": "/w/a"}, {"branch": "b"}):
            with self.subTest(extra=extra):
                with self.assertRaises(brief.BriefError):
                    self.finalize(workdir="/w/eval", **extra)
                self.assertEqual(self.read(), BRIEF)

    def test_repository_without_worktree_is_refused(self):
        # the Repository line says which repository the worktree belongs to: without one it says nothing
        self.write("brief.md", BRIEF)
        for extra in ({}, {"workdir": "/w/eval"}):
            with self.subTest(extra=extra):
                with self.assertRaises(brief.BriefError):
                    self.finalize(repository="/r", **extra)
                self.assertEqual(self.read(), BRIEF)

    def test_replacement_keeps_the_next_section(self):
        self.write("brief.md", "# [t] x\n\n## Environment\n\n- Role: old\n\n## Goal\ndone\n\n## Notes\nn\n")
        self.finalize(role="new")
        self.assertEqual(self.read(), "# [t] x\n\n## Environment\n\n- Role: new\n\n## Goal\ndone\n\n"
                         "## Notes\nn\n\n" + RULES + "\n\n" + SUBAGENTS + "\n\n" + TAIL + "\n")


if __name__ == "__main__":
    unittest.main()
