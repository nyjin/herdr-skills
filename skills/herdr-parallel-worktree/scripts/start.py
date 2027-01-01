# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
"""Run start.py."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hpw.start import start

if __name__ == "__main__":
    sys.exit(start.main())
