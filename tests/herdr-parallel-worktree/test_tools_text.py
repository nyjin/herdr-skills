"""The runtime tool table and both READMEs describe the same requirements."""
import os
import re
import unittest

from doc_test_support import REFS, read
from skill_paths import REPO

TOOLS = os.path.join(REFS, "tools.md")


class ToolsTextTest(unittest.TestCase):
    def test_tools_keep_their_scoped_requirements_and_install_commands(self):
        tools = read(TOOLS)
        for phrase in ("only what uses it waits", "Workers do not install tools.",
                       "2.38 or later for the parallel-branch conflict check",
                       "config changes, closing a worker without a worktree", "workers on claude",
                       "workers on codex", "workers on agy", "`cost.py`"):
            self.assertIn(phrase, tools)
        for url in ("https://herdr.dev/install.sh", "https://claude.ai/install.sh",
                    "https://chatgpt.com/codex/install.sh", "https://antigravity.google/cli/install.sh"):
            self.assertIn("curl -fsSL " + url + " |", tools)

    def test_readme_requirements_match_tools(self):
        expected = {"herdr", "git", "python3", "jq", "claude", "codex", "agy", "npx"}
        tools = read(TOOLS)
        self.assertEqual(set(re.findall(r"^\| `([a-z0-9]+)`", tools, re.MULTILINE)), expected)
        # The Korean README has its own translated requirements heading and wording.
        for filename, heading in (("README.md", "Requirements"), ("README.ko.md", "필요한 것")):
            with self.subTest(readme=filename):
                body = re.search(r"^### " + heading + r"\s*$(.*?)(?=^### |\Z)", read(os.path.join(REPO, filename)),
                                 re.MULTILINE | re.DOTALL)[1]
                self.assertIn("2.38", body)
                self.assertIn("HERDR_ENV=1", body)
                self.assertIn("herdr.dev/tui/", body)
                self.assertLessEqual(expected - {"herdr"}, set(re.findall(r"`([a-z0-9]+)`", body)))
                self.assertNotIn("reopen an agent", body)
                self.assertNotIn("에이전트를 다시 열거나", body)


if __name__ == "__main__":
    unittest.main()
