"""Shell text in hook registrations and briefs."""

import skill_paths  # noqa: F401
from hpw import commands
from pure_support import PureCase


class CommandsTest(PureCase):
    def test_exact_text(self):
        self.assertEqual(commands.hook("/s/hook.py", "codex", "stop"), 'uv run --quiet --offline --script "/s/hook.py" --agent codex stop || exit 1')
        self.assertEqual(commands.declare("/s/declare.py", "result"), 'uv run --quiet --offline --no-cache --script "/s/declare.py" --kind result')
