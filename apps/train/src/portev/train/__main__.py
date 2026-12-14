"""Module entrypoint for ``python -m portev.train``."""

from __future__ import annotations

import sys

from portev.train.cli import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
