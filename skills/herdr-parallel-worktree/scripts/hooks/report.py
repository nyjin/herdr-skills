#!/usr/bin/env python3
"""Run report.py."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from hpw.hooks import report

if __name__ == "__main__":
    sys.exit(report.main())
