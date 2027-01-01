#!/usr/bin/env python3
"""Run entry.py."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from hpw.hooks import entry

if __name__ == "__main__":
    sys.exit(entry.main(sys.argv[1:]))
