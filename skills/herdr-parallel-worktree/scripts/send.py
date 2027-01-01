#!/usr/bin/env python3
"""Run send.py."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hpw.deliver import send

if __name__ == "__main__":
    sys.exit(send.main())
