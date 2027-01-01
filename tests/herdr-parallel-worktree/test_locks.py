"""A prompt step owns the next reply. Polls can share a free turn."""
import fcntl
import os
import tempfile
import unittest
from unittest.mock import patch

import skill_paths  # noqa: F401
from hpw import paths
from hpw.state import locks


class TurnTest(unittest.TestCase):
    def test_temp_dir(self):
        with patch.dict(os.environ, TMPDIR="/custom"):
            self.assertEqual(paths.temp_dir(), "/custom/herdr-pw")
            del os.environ["TMPDIR"]
            self.assertEqual(paths.temp_dir(), f"/tmp/herdr-pw-{os.getuid()}")

    def test_turn(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, TMPDIR=folder):
            with locks.turn("w", step=True), locks.turn("w") as available:
                self.assertFalse(available)
                path = os.path.join(paths.temp_dir(), "turn-w.lock")
                self.assertTrue(os.path.isfile(path))
                with locks.turn("other") as other:
                    self.assertTrue(other)
            with locks.turn("w") as first, locks.turn("w") as second:
                self.assertTrue(first and second)
                with open(path, "a") as contender, self.assertRaises(BlockingIOError):
                    fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
