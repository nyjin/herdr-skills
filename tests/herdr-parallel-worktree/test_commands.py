"""Shell text in hook registrations and briefs."""
import os
import sys

from pure_support import PureCase
from skill_paths import SKILL_DIR

sys.path.insert(0, os.path.join(SKILL_DIR, "scripts"))
import commands  # noqa: E402


class CommandsTest(PureCase):
    def test_exact_text(self):
        self.assertEqual(commands.hook("/s/entry.py", "codex", "stop"), 'python3 -S "/s/entry.py" --agent codex stop')
        self.assertEqual(commands.declare("/s/declare.py", "result"), 'python3 "/s/declare.py" --kind result')
