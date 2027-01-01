"""Shell commands and direct program execution."""
import os
import sys
import unittest

from skill_paths import SKILL_DIR

sys.path.insert(0, os.path.join(SKILL_DIR, "scripts"))
import proc  # noqa: E402


class ProcTest(unittest.TestCase):
    def test_string_runs_through_sh(self):
        self.assertEqual(proc.run('echo "$A"; exit 3', env={"A": "x", "PATH": os.environ["PATH"]}), (3, "x\n", ""))

    def test_direct_command_preserves_output(self):
        self.assertEqual(proc.run(["sh", "-c", "echo out; echo err >&2; exit 4"]), (4, "out\n", "err\n"))

    def test_no_exit_code_without_a_finished_process(self):
        for call in (lambda: proc.run(["/nonexistent"]), lambda: proc.run("sleep 5", timeout=0.1),
                     lambda: proc.run("true", cwd="/nonexistent")):
            with self.subTest():
                code, out, error = call()
                self.assertIsNone(code)
                self.assertEqual(out, "")
                self.assertTrue(error)
