#!/usr/bin/env python3
"""Run worker-pane.py."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hpw.start import worker_pane

if __name__ == "__main__":
    sys.exit(worker_pane.main())
