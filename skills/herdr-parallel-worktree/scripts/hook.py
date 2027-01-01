#!/usr/bin/env python3
import sys

from hpw.hooks import entry

if __name__ == "__main__":
    sys.exit(entry.main(sys.argv[1:]))
