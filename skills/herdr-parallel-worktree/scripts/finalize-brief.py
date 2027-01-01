#!/usr/bin/env python3
"""Run finalize-brief.py."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hpw.state import finalize_brief

if __name__ == "__main__":
    sys.exit(finalize_brief.main())
