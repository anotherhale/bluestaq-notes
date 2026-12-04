"""explicit team note sharing

Adds an optional tenant scope to notes and a separate relation for explicit
team-level note grants. Existing direct-user grants are untouched.

Revision ID: d8f2a6c1e903
Revises: f3a8c1d47e92
Create Date: 2026-12-03
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from notes_service.infrastructure.db.base import UTCDateTime

revision: str = "d8f2a6c1e903"
down_revision: str | None = "f3a8c1d47e92"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # A note is bound to one organization when it is first explicitly shared
    # with a team. This association is not itself an authorization grant.
    with op.batch_alter_table("notes", schema=None) as batch_op:
        batch_op.add_column(sa.Column("organization_id", sa.Uuid(), nullable=True))
        batch_op.create_foreign_key(
            "fk_notes_organization_id_organizations",
            "organizations",
            ["organization_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_index("ix_notes_organization_id", ["organization_id"], unique=False)

    op.create_table(
        "team_note_permissions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("note_id", sa.Uuid(), nullable=False),
        sa.Column("team_id", sa.Uuid(), nullable=False),
        sa.Column("permission", sa.String(length=16), nullable=False),
        sa.Column("granted_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.CheckConstraint(
            "permission IN ('read','write')",
            name=op.f("ck_team_note_permissions_permission_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["granted_by"],
            ["users.id"],
            name=op.f("fk_team_note_permissions_granted_by_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["note_id"],
            ["notes.id"],
            name=op.f("fk_team_note_permissions_note_id_notes"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["team_id"],
            ["teams.id"],
            name=op.f("fk_team_note_permissions_team_id_teams"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_team_note_permissions")),
        sa.UniqueConstraint("note_id", "team_id", name="uq_team_note_permissions_note_team"),
    )
    with op.batch_alter_table("team_note_permissions", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_team_note_permissions_note_id"), ["note_id"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_team_note_permissions_team_id"), ["team_id"], unique=False
        )
        batch_op.create_index(
            "ix_team_note_permissions_team_note", ["team_id", "note_id"], unique=False
        )


def downgrade() -> None:
    with op.batch_alter_table("team_note_permissions", schema=None) as batch_op:
        batch_op.drop_index("ix_team_note_permissions_team_note")
        batch_op.drop_index(batch_op.f("ix_team_note_permissions_team_id"))
        batch_op.drop_index(batch_op.f("ix_team_note_permissions_note_id"))
    op.drop_table("team_note_permissions")

    with op.batch_alter_table("notes", schema=None) as batch_op:
        batch_op.drop_index("ix_notes_organization_id")
        batch_op.drop_constraint("fk_notes_organization_id_organizations", type_="foreignkey")
        batch_op.drop_column("organization_id")
