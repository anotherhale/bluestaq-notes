"""``python -m nexus_resume`` -- the invocation the NEXUS skill documents."""

from __future__ import annotations

import sys

from .cli import main

if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
