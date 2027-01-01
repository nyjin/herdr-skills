# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hpw.workers import worktrees

if __name__ == "__main__":
    sys.exit(worktrees.main())
