# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
"""Run wait.py."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hpw.deliver import wait

if __name__ == "__main__":
    sys.exit(wait.main())
