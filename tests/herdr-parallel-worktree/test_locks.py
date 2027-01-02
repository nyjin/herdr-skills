"""A prompt step owns the next reply. Polls can share a free turn."""
import fcntl
import os
import tempfile
import unittest
from unittest.mock import patch

import skill_paths  # noqa: F401
from hpw.state import locks


class TurnTest(unittest.TestCase):
    def test_default_turn_path(self):
        expected = f"/tmp/herdr-pw-{os.getuid()}-turn-w.lock"
        with patch.dict(os.environ, TMPDIR="/tmp"):
            self.assertEqual(locks.lock_path("turn", "w"), expected)
            del os.environ["TMPDIR"]
            self.assertEqual(locks.lock_path("turn", "w"), expected)
            os.environ["TMPDIR"] = ""
            self.assertEqual(locks.lock_path("turn", "w"), expected)

    def test_turn(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, TMPDIR=folder):
            with locks.turn("w", step=True), locks.turn("w") as available:
                self.assertFalse(available)
                path = os.path.join(folder, f"herdr-pw-{os.getuid()}-turn-w.lock")
                self.assertTrue(os.path.isfile(path))
                with locks.turn("other") as other:
                    self.assertTrue(other)
            with locks.turn("w") as first, locks.turn("w") as second:
                self.assertTrue(first and second)
                with open(path, "a") as contender, self.assertRaises(BlockingIOError):
                    fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
