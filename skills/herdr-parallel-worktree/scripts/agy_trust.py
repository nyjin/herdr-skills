#!/usr/bin/env python3
"""Run agy_trust.py."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hpw.state import agy_trust

if __name__ == "__main__":
    sys.exit(agy_trust.main(sys.argv[1:]))
