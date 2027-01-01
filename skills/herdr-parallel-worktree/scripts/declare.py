#!/usr/bin/env python3
"""Run declare.py."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hpw.state import declare

if __name__ == "__main__":
    sys.exit(declare.main())
