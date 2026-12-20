"""The dispatch guide maps another skill's agents to owners and read-only workers, with the same session and
worker-folder rules as SKILL.md. It routes follow-ups through deliver.md and documents real finalize-brief options.
Run from the repo root: python3 -m unittest discover -s tests/herdr-parallel-worktree -v
"""
import importlib.util
import os
import re
import subprocess
import sys
import unittest
from skill_paths import SKILL_DIR

GUIDE = os.path.join(SKILL_DIR, "references", "dispatch.md")
FINALIZE = os.path.join(SKILL_DIR, "scripts", "finalize-brief.py")
ROUTE_PATH = os.path.join(SKILL_DIR, "scripts", "hooks", "route.py")

spec = importlib.util.spec_from_file_location("route", ROUTE_PATH)
route = importlib.util.module_from_spec(spec)
spec.loader.exec_module(route)

FENCE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")
# A line that runs `herdr agent prompt`: indentation, an inline-code backtick or a shell `$ ` may come first
SEND = re.compile(r"^[\s`$]*herdr agent prompt\b")
OPTION = re.compile(r"(?<![\w-])--[a-z][a-z-]*")
FINALIZE_OPTIONS = ("--role", "--outside")   # --worktree and --branch: start.py writes them


def read_guide():
    with open(GUIDE, encoding="utf-8") as f:
        return f.read()


def fenced_lines(text):
    """Lines inside fenced code blocks (``` or ~~~), fences themselves excluded."""
    out, mark = [], None
    for line in text.splitlines():
        m = FENCE.match(line)
        if m and (mark is None or (m.group(1)[0] == mark[0] and len(m.group(1)) >= len(mark))):
            mark = None if mark else m.group(1)
            continue
        if mark:
            out.append(line)
    return out


class DispatchGuideTest(unittest.TestCase):
    def test_guide_is_where_the_skill_points(self):
        self.assertTrue(os.path.isfile(GUIDE), GUIDE)
        with open(os.path.join(SKILL_DIR, "SKILL.md"), encoding="utf-8") as f:
            self.assertIn("references/dispatch.md", f.read())

    def test_names_the_contract(self):
        text = read_guide()
        for word in ("orchestrator", "owner", "read-only worker", "<name>", "<name>-<suffix>",
                     "worker folder", "owner's first brief", "finalize-brief.py", "--outside", "--role",
                     "start.py --replace --name <name>", "deliver.md", "wait.py", "in the background"):
            with self.subTest(word=word):
                self.assertIn(word, text)

    def test_guide_names_exactly_the_agents_the_hook_lets_through(self):
        hooks_md = os.path.join(SKILL_DIR, "references", "hooks.md")
        for path in (GUIDE, hooks_md):
            with open(path, encoding="utf-8") as f:
                text = f.read()
            for kind in route.READ_ONLY_AGENTS:
                self.assertIn(f"`{kind}`", text, path)
        self.assertNotIn("research)", read_guide())

    def test_follows_dispatching_skills_steps_and_routes_followups(self):
        text = read_guide()
        self.assertIn("That skill's steps stay its own, its reviews and limits included", text)
        self.assertIn("a follow-up into that worker's session (`deliver.md` steps 2, 4 and 5)", text)
        self.assertIn("Never send anything to the orchestrator's pane", text)
        self.assertEqual([l for l in fenced_lines(text) if SEND.match(l)], [])

    def test_finalize_options_in_the_guide_exist(self):
        text = read_guide()
        r = subprocess.run([sys.executable, FINALIZE, "--help"], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        offered = set(OPTION.findall(r.stdout))
        for opt in FINALIZE_OPTIONS:
            with self.subTest(option=opt):
                self.assertIn(opt, text)
                self.assertIn(opt, offered)
        self.assertIn("A follow-up is finalized with `finalize-brief.py` (`deliver.md` step 2)", text)


if __name__ == "__main__":
    unittest.main()
