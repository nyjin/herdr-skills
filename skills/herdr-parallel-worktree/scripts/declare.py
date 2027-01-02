# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
"""Run declare.py."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hpw.state import declare

if __name__ == "__main__":
    sys.exit(declare.main())
