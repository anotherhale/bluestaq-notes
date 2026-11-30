"""``python -m nexus_review`` -- the invocation the THEMIS skill documents."""

from __future__ import annotations

import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
