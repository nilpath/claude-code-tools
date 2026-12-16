#!/usr/bin/env python3
"""One-release forwarder for fetch commands in previously saved plans."""

import os
import sys
from pathlib import Path

if __name__ == "__main__":
    launcher = Path(__file__).resolve().parents[3] / "bin/nstack"
    os.execv(launcher, [str(launcher), "fetch-nstack-trunk", *sys.argv[1:]])
