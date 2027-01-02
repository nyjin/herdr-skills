"""scripts/check.sh gives the same answer inside a herdr worker tab as outside it: the hook checks build their own
callers, so the worker variable the tab's shell carries must not leak into them.
Run from the repo root: uv run --no-project --python 3.15 python -m unittest discover -s tests/herdr-parallel-worktree
"""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from skill_paths import REPO


class CheckScriptTest(unittest.TestCase):
    def test_hooks_check_passes_inside_a_worker(self):
        env = dict(os.environ, HERDR_PW_WORKER="probe", HERDR_WORKSPACE_ID="w1")
        r = subprocess.run(["bash", os.path.join(REPO, "scripts", "check.sh"), "hooks"], capture_output=True,
                           text=True, env=env, cwd=REPO, check=False)
        self.assertEqual(r.returncode, 0, r.stdout[-500:] + r.stderr[-500:])

    def test_lint_without_uv_says_how_to_install(self):
        with tempfile.TemporaryDirectory() as tools:
            for name in ("bash", "env", "python3", "mktemp", "dirname"):
                Path(tools, name).symlink_to(shutil.which(name))
            result = subprocess.run(
                ["bash", "scripts/check.sh", "lint"],
                cwd=REPO,
                env={**os.environ, "PATH": tools, "RUNNER_TEMP": tools},
                capture_output=True,
                text=True,
                check=False,
            )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("::error::uv is not installed", result.stdout)
        self.assertIn("https://docs.astral.sh/uv/", result.stdout)

if __name__ == "__main__":
    unittest.main()
