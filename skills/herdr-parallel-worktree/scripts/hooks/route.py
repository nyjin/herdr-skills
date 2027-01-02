#!/usr/bin/env python3
# A missing hook script exits 2 and blocks the call.
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from entry import main

if __name__ == "__main__":
    main()
