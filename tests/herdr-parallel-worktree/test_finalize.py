"""Tests for scripts/finalize-brief.py, run as a subprocess. Run from the repo root:
python3 -m unittest discover -s tests/herdr-parallel-worktree -v
"""
import os
import subprocess
import sys
import tempfile
import unittest
from skill_paths import SKILL_DIR

SCRIPT = os.path.join(SKILL_DIR, "scripts", "finalize-brief.py")
QUESTION = ("If you need a decision before you can go on, end your turn with a `## Question` heading that says what "
            "you need, instead of asking in this pane. ")
EXACT = "The heading is a line that reads exactly `## Result` or `## Question`. "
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
SUBAGENTS = ("Use subagents for your own task as you need (searches, helpers), but start none to review, verify or "
             "evaluate your work unless a step of this brief asks for that review.")
PREVIOUS_TAIL = TAIL.replace(EXACT, "")   # the closing paragraph before the exact-heading sentence
OLD_TAIL = (   # the closing paragraph without the ## Question sentence
    "When the work is done, commit any changes you made to this branch, and end your final response "
    "with a `## Result` heading that covers the change summary, test results and open issues. "
    "Do not push or open a pull request."
)
BRIEF = "# [t] x\n\n## Goal\ndone\n"
ENV_ARGS = ["--role", "reviewer", "--worktree", "/w/a", "--branch", "b", "--outside", "/o/data", "shared output"]
ENV_BLOCK = (
    "## Environment\n\n"
    "- Role: reviewer\n"
    "- Worktree: `/w/a` (branch `b`)\n"
    "- Outside path: `/o/data` — shared output\n"
)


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
        return subprocess.run([sys.executable, SCRIPT, self.brief, *args], capture_output=True, text=True)

    def test_environment_follows_the_title(self):
        self.write("brief.md", BRIEF)
        r = self.run_script(*ENV_ARGS)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.read(), "# [t] x\n\n" + ENV_BLOCK + "\n## Goal\ndone\n\n" + SUBAGENTS + "\n\n" + TAIL + "\n")

    def test_worker_line_beside_the_worktree_is_what_the_skill_reads_back(self):
        sys.path.insert(0, os.path.join(SKILL_DIR, "scripts", "hooks"))
        import owners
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
        # a --workdir worker has no worktree, so no Worker line either
        self.write("brief.md", BRIEF)
        self.run_script("--workdir", "/d", "--name", "t")
        self.assertNotIn("- Worker:", self.read())
        self.assertIsNone(owners.read_brief(self.brief))

    def test_tail_asks_for_question_and_keeps_its_last_sentence(self):
        self.write("brief.md", BRIEF + "\n" + OLD_TAIL + "\n")
        r = self.run_script("--worktree", "/w/a")
        self.assertEqual(r.returncode, 0, r.stderr)
        text = self.read()
        self.assertTrue(text.endswith(TAIL + "\n"), text)
        self.assertNotIn(OLD_TAIL, text)
        self.write("brief.md", BRIEF + "\n" + PREVIOUS_TAIL + "\n")
        self.run_script("--worktree", "/w/a")
        self.assertEqual(self.read().count("Do not push"), 1)   # a brief finalized before is replaced, not doubled
        self.assertTrue(NO_BRANCH_TAIL.endswith("Do not push or open a pull request."))

    def test_agy_role_section(self):
        sys.path.insert(0, os.path.join(SKILL_DIR, "scripts", "hooks"))
        import route
        self.write("brief.md", "# [g-1] x\n\n## Goal\ndone\n")
        for _ in range(2):
            r = self.run_script("--worktree", "/w/a", "--agent", "agy")
            self.assertEqual(r.returncode, 0, r.stderr)
        text = self.read()
        self.assertEqual(text.count("## Worker role"), 1)
        env, role = text.index("## Environment"), text.index("## Worker role")
        self.assertLess(env, role)
        self.assertLess(role, text.index("## Goal"))
        self.assertIn(route.role_worker("g-1"), text)
        # agy's brief carries the shared worker role.
        self.assertNotIn("require_escalated", text)
        self.assertIn(route.handoff(None), text)
        # a claude or codex worker gets its role from its SessionStart hook: no section
        r = self.run_script("--worktree", "/w/a", "--agent", "codex")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("## Worker role", self.read())

    def test_result_path_line_on_rerun_once(self):
        self.write("brief.md", BRIEF)
        line = "Also write your `## Result` or `## Question` section, as it stands, to /d/results/t.md."
        r = self.run_script("--worktree", "/w/a", "--result-path", "/d/results/t.md")
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.run_script("--worktree", "/w/a")   # a rerun without it keeps it
        self.assertEqual(r.returncode, 0, r.stderr)
        text = self.read()
        self.assertEqual(text.count(line), 1)
        self.assertTrue(text.endswith(line + "\n\n" + SUBAGENTS + "\n\n" + TAIL + "\n"), text)
        r = self.run_script("--result-path", "/d/results/u.md")   # a new path replaces it
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("/d/results/t.md", self.read())
        self.assertEqual(self.read().count("as it stands, to "), 1)

    def test_rerun_replaces_sections(self):
        self.write("brief.md", BRIEF)
        then = self.write("then.md", "Run the tests.\n")
        for _ in range(2):
            r = self.run_script(*ENV_ARGS, "--then", then)
            self.assertEqual(r.returncode, 0, r.stderr)
        text = self.read()
        self.assertEqual(text.count("## Environment"), 1)
        self.assertEqual(text.count("## On completion"), 1)
        self.assertEqual(text.count(TAIL), 1)

    def test_on_completion_sits_before_the_closing_paragraph(self):
        self.write("brief.md", BRIEF)
        then = self.write("then.md", "Run the tests.\nThen report.\n\n")
        r = self.run_script("--then", then)
        self.assertEqual(r.returncode, 0, r.stderr)
        text = self.read()
        self.assertEqual(text.splitlines()[-1], TAIL)
        self.assertTrue(text.endswith("## On completion\n\nRun the tests.\nThen report.\n\n" + SUBAGENTS + "\n\n" + TAIL + "\n"), text)

    def test_relative_outside_path_fails(self):
        self.write("brief.md", BRIEF)
        r = self.run_script("--outside", "rel", "x")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(self.read(), BRIEF)

    def test_missing_or_empty_then_fails(self):
        self.write("brief.md", BRIEF)
        empty = self.write("empty.md", "\n")
        for then in (os.path.join(self.dir.name, "absent.md"), empty):
            r = self.run_script("--then", then)
            self.assertEqual(r.returncode, 1)
            self.assertEqual(self.read(), BRIEF)

    def test_no_options_keeps_todays_output(self):
        self.write("brief.md", "# [t] x\n\n<!-- guide -->\n## Goal\ndone\n\n\n## Notes\nmore\n\n" + SUBAGENTS + "\n\n" + TAIL + "\n")
        r = self.run_script()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, self.brief + "\n")
        self.assertEqual(self.read(), "# [t] x\n\n## Goal\ndone\n\n## Notes\nmore\n\n" + SUBAGENTS + "\n\n" + TAIL + "\n")

    def test_help_lists_every_option(self):
        r = subprocess.run([sys.executable, SCRIPT, "--help"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0)
        for opt in ("--role", "--worktree", "--branch", "--workdir", "--outside", "--then", "--read-only"):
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
                         + SUBAGENTS + "\n\n" + NO_BRANCH_TAIL + "\n")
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
        self.write("brief.md", "# [t] x\n\n## Environment\n\n- Role: old\n\n## Goal\ndone\n\n## On completion\nold\n\n## Notes\nn\n")
        then = self.write("then.md", "new")
        r = self.run_script("--role", "new", "--then", then)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            self.read(),
            "# [t] x\n\n## Environment\n\n- Role: new\n\n## Goal\ndone\n\n## Notes\nn\n\n## On completion\n\nnew\n\n" + SUBAGENTS + "\n\n" + TAIL + "\n",
        )


if __name__ == "__main__":
    unittest.main()
