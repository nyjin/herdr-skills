#!/usr/bin/env python3
"""Run place.py."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hpw.start import place

if __name__ == "__main__":
    sys.exit(place.main())
