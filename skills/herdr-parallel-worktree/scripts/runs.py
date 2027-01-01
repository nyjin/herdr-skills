#!/usr/bin/env python3
"""Run runs.py."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hpw.workers import worktrees

if __name__ == "__main__":
    sys.exit(worktrees.main())
