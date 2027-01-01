"""Load skill scripts and guard decision tests against external calls."""
import subprocess
import unittest
from unittest.mock import patch

import skill_paths  # noqa: F401
from hpw.adapters import git_cli, herdr_cli


class PureCase(unittest.TestCase):
    """Fail a decision test if it runs a program."""

    extra = ()

    def setUp(self):
        """Block the shared adapters and any feature-specific calls."""
        blocked = ((git_cli, "run"), (herdr_cli, "call"), (herdr_cli, "result"),
                   (herdr_cli, "pane_text"), (subprocess, "run"))
        for module, name in blocked + self.extra:
            patcher = patch.object(module, name, side_effect=AssertionError(f"{name} called from a decision"))
            patcher.start()
            self.addCleanup(patcher.stop)
