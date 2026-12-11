#!/usr/bin/env python3
"""Explicitly close the five SCTP associations and stop the simulator daemon."""
import sys

from uesim.control.client import main

if __name__ == "__main__":
    sys.argv = [sys.argv[0], "close"] + sys.argv[1:]
    main()
