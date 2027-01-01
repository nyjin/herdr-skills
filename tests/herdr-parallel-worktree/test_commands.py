"""Shell text in hook registrations and briefs."""

import skill_paths  # noqa: F401
from hpw import commands
from pure_support import PureCase


class CommandsTest(PureCase):
    def test_exact_text(self):
        self.assertEqual(commands.hook("/s/hook.py", "codex", "stop"), 'python3 -S "/s/hook.py" --agent codex stop || exit 1')
        self.assertEqual(commands.declare("/s/declare.py", "result"), 'python3 "/s/declare.py" --kind result')
