"""merge team note sharing and note context heads

Revision ID: c23c383c8c20
Revises: a4f1c2d3e4b5, d8f2a6c1e903
Create Date: 2026-12-04 10:38:17.776747
"""

from __future__ import annotations

from collections.abc import Sequence

revision: str = "c23c383c8c20"
down_revision: str | None = ("a4f1c2d3e4b5", "d8f2a6c1e903")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
