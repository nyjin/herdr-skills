"""Load skill scripts and guard decision tests against external calls."""
import importlib.util
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from skill_paths import SKILL_DIR

SCRIPTS = Path(SKILL_DIR) / "scripts"
sys.path.insert(0, str(SCRIPTS))
import git_cli  # noqa: E402
import herdr_cli  # noqa: E402


def load(script):
    """Load a script by filename, including names with hyphens."""
    path = SCRIPTS / script
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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
