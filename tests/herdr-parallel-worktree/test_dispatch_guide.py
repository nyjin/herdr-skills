"""The dispatch guide maps another skill's agents to owners and read-only workers, with the same session and
worker-folder rules as SKILL.md. It routes follow-ups through deliver.md and documents the start.py options.
Run from the repo root: python3 -m unittest discover -s tests/herdr-parallel-worktree -v
"""
import importlib.util
import os
import re
import unittest

from doc_test_support import help_text, markdown_parts
from skill_paths import SKILL_DIR

GUIDE = os.path.join(SKILL_DIR, "references", "dispatch.md")
START = os.path.join(SKILL_DIR, "scripts", "start.py")
ROUTE_PATH = os.path.join(SKILL_DIR, "scripts", "hooks", "route.py")

spec = importlib.util.spec_from_file_location("route", ROUTE_PATH)
route = importlib.util.module_from_spec(spec)
spec.loader.exec_module(route)

# A line that runs `herdr agent prompt`: indentation, an inline-code backtick or a shell `$ ` may come first
SEND = re.compile(r"^[\s`$]*herdr agent prompt\b")
OPTION = re.compile(r"(?<![\w-])--[a-z][a-z-]*")
START_OPTIONS = ("--role", "--outside", "--draft", "--replace", "--name")


def read_guide():
    with open(GUIDE, encoding="utf-8") as f:
        return f.read()


def fenced_lines(text):
    """Lines inside fenced code blocks, fences themselves excluded."""
    return [line for language, lines in markdown_parts(text) if language is not None for line in lines]


class DispatchGuideTest(unittest.TestCase):
    def test_guide_is_where_the_skill_points(self):
        self.assertTrue(os.path.isfile(GUIDE), GUIDE)
        with open(os.path.join(SKILL_DIR, "SKILL.md"), encoding="utf-8") as f:
            self.assertIn("references/dispatch.md", f.read())

    def test_names_the_contract(self):
        text = read_guide()
        for word in ("orchestrator", "owner", "read-only worker", "<name>", "<name>-<suffix>",
                     "worker folder", "owner's first brief", "start.py", "--outside", "--role",
                     "start.py --replace --name <name>", "deliver.md", "wait.py", "in the background"):
            with self.subTest(word=word):
                self.assertIn(word, text)

    def test_guide_names_exactly_the_agents_the_hook_lets_through(self):
        # The exact allowlist now lives in the dispatch guide; hooks.md describes the same search/question rule.
        allowed = re.search(r"the hook lets exactly (.+?) through", read_guide())
        self.assertIsNotNone(allowed)
        self.assertEqual(set(re.findall(r"`([^`]+)`", allowed[1])), set(route.READ_ONLY_AGENTS))
        with open(os.path.join(SKILL_DIR, "references", "hooks.md"), encoding="utf-8") as f:
            self.assertIn("searches and questions pass", f.read())
        self.assertNotIn("research)", read_guide())

    def test_follows_dispatching_skills_steps_and_routes_followups(self):
        text = read_guide()
        self.assertIn("That skill's steps stay its own, its reviews and limits included", text)
        self.assertIn("a follow-up into that worker's session (`deliver.md` steps 2, 4 and 5)", text)
        self.assertIn("Never send anything to the orchestrator's pane", text)
        self.assertEqual([l for l in fenced_lines(text) if SEND.match(l)], [])

    def test_start_options_in_the_guide_exist(self):
        text = read_guide()
        offered = set(OPTION.findall(help_text(START)))
        for opt in START_OPTIONS:
            with self.subTest(option=opt):
                self.assertIn(opt, text)
                self.assertIn(opt, offered)
        self.assertIn("`start.py` finalizes each brief with the worker's worktree and branch", text)

if __name__ == "__main__":
    unittest.main()
