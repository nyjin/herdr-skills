"""Workers start without a question by default; assumptions go in the brief and the report after they start.
The explicit exceptions live in Deciding and stopping. Wording that asks for confirmation ("get the user's confirmation once", a step-0
confirmation question) makes the main session stop with "shall I start the workers?". These checks pin the skill
text so the pause does not creep back in.
Run from the repo root: python3 -m unittest discover -s tests/herdr-parallel-worktree -v
"""
import os
import re
import sys
import unittest
from skill_paths import SKILL_DIR

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_skill_text import SKILL_MD, read, section  # noqa: E402

PAUSE = re.compile(r"confirmation question|step-0 confirmation|confirms once|confirming with the user|"
                   r"get the user's confirmation|before asking for confirmation|AskUserQuestion")


def instruction_files(skill_dir):
    yield os.path.join(skill_dir, "SKILL.md")
    refs = os.path.join(skill_dir, "references")
    for f in sorted(os.listdir(refs)):
        if f.endswith(".md"):
            yield os.path.join(refs, f)


def pauses(skill_dir):
    found = []
    for path in instruction_files(skill_dir):
        with open(path, encoding="utf-8") as f:
            for n, line in enumerate(f, 1):
                if PAUSE.search(line):
                    found.append(f"{os.path.relpath(path, skill_dir)}:{n}: {PAUSE.search(line).group(0)}")
    return found


class NoPauseTest(unittest.TestCase):
    def test_no_question_before_workers_start(self):
        self.assertEqual(pauses(SKILL_DIR), [])

    def test_the_rule_and_its_report_are_stated(self):
        with open(os.path.join(SKILL_DIR, "SKILL.md"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("**Do not ask before starting**, except as Deciding and stopping says", text)
        self.assertIn("- Ask the user anything before work starts but what Deciding and stopping sends to them", text)
        self.assertIn("report in one message", text)
        deciding = section(text, "Deciding and stopping")
        self.assertIn("write each into the brief as an assumption, and report it after the start", deciding)
        self.assertIn("Only when the user's request or standing instructions say to ask open questions first", deciding)
        self.assertIn("before starting the work it affects, and start the other work without waiting", deciding)
        self.assertIn("**Always stop and ask first**", deciding)

    def test_step_5_routes_handoffs_without_asking(self):
        step5 = section(read(SKILL_MD), "5. Collect results")
        self.assertIn("exactly as in step 0", step5)
        self.assertNotIn("asking the user once", step5)

    def test_cleanup_still_waits_for_the_user(self):
        # Removing worktrees cannot be undone, so it keeps its go-ahead
        with open(os.path.join(SKILL_DIR, "references", "cleanup.md"), encoding="utf-8") as f:
            self.assertIn("Never clean up without the user's go-ahead", f.read())


if __name__ == "__main__":
    unittest.main()
