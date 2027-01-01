"""Concurrent updates to agy's settings file."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from skill_paths import SKILL_DIR

SCRIPTS = os.path.join(SKILL_DIR, "scripts")


class AgyTrustLockTest(unittest.TestCase):
    def test_writes_wait_for_the_lock(self):
        # two starts (or a start and a cleanup) changing agy's settings at once must not lose each other's entry
        import fcntl
        import time
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        settings = os.path.join(tmp, "settings.json")
        with open(settings, "w") as f:
            json.dump({"model": "m"}, f)
        env = dict(os.environ, HERDR_PW_AGY_SETTINGS=settings, PYTHONPATH=SCRIPTS)
        with open(settings + ".herdr-pw.lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            p = subprocess.Popen([sys.executable, "-c", "from hpw.state import agy_trust; agy_trust.add('/w')"], env=env)
            time.sleep(0.5)
            with open(settings) as f:
                self.assertEqual(json.load(f), {"model": "m"})
            fcntl.flock(lock, fcntl.LOCK_UN)
        self.assertEqual(p.wait(timeout=20), 0)
        with open(settings) as f:
            self.assertEqual(json.load(f), {"model": "m", "trustedWorkspaces": ["/w"]})


if __name__ == "__main__":
    unittest.main()
