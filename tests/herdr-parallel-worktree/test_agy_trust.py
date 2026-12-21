"""The agy trust CLI's help and usage-error contracts."""
import os
import subprocess
import sys
import tempfile
import unittest

from skill_paths import SKILL_DIR

SCRIPT = os.path.join(SKILL_DIR, "scripts", "agy_trust.py")


class AgyTrustHelpTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.settings = os.path.join(tmp.name, "settings.json")
        self.env = dict(os.environ, HERDR_PW_AGY_SETTINGS=self.settings)

    def run_script(self, *args):
        return subprocess.run([sys.executable, SCRIPT, *args], env=self.env,
                              capture_output=True, text=True, check=False)

    def test_help_prints_contract_to_stdout_and_exits_zero(self):
        for flag in ("--help", "-h"):
            with self.subTest(flag=flag):
                result = self.run_script(flag)
                self.assertEqual((result.returncode, result.stderr), (0, ""))
                for text in ("agy_trust.py remove PATH", "trustedWorkspaces", '"removed"', "Exit 0", "Exit 1"):
                    self.assertIn(text, result.stdout)
        self.assertFalse(os.path.exists(self.settings))

    def test_invalid_usage_still_exits_one(self):
        for args in ((), ("remove",), ("other", "/w"), ("--help", "/w")):
            with self.subTest(args=args):
                result = self.run_script(*args)
                self.assertEqual((result.returncode, result.stdout), (1, ""))
                self.assertIn("Usage: agy_trust.py remove PATH", result.stderr)
        self.assertFalse(os.path.exists(self.settings))


if __name__ == "__main__":
    unittest.main()
