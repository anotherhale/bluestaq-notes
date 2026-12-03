"""add projects, labels, note-team links and typed note relationships

The note organization that a multi-note judgment discovers through: an
organization-scoped project and label catalogue, an explicit note-team
association that reuses the existing team hierarchy, and a normalized typed edge
between two notes.

None of these tables grants read access. They are discovery metadata, and every
candidate they surface is authorized again through the note-read policy at
assembly time. Folder ownership is untouched; a folder is still personal
organization, never a project or a label.

No backfill: existing notes simply have no project, label, team or relationship
rows until the showcase seed (or a future editor) adds them.

Revision ID: a4f1c2d3e4b5
Revises: f2c8a91d6e07
Create Date: 2026-12-03 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from notes_service.infrastructure.db.base import UTCDateTime, UUIDType

revision: str = "a4f1c2d3e4b5"
down_revision: str | None = "f2c8a91d6e07"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "projects",
        sa.Column("id", UUIDType, nullable=False),
        sa.Column("organization_id", UUIDType, nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("slug", sa.String(length=63), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.Column("updated_at", UTCDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_projects")),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_projects_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint(
            "organization_id", "slug", name=op.f("uq_projects_organization_id_slug")
        ),
        sa.CheckConstraint(
            "status IN ('planned','active','archived')",
            name=op.f("ck_projects_status_valid"),
        ),
        sa.CheckConstraint("length(name) >= 1", name=op.f("ck_projects_name_not_empty")),
    )
    op.create_index(op.f("ix_projects_organization_id"), "projects", ["organization_id"])
    op.create_index(op.f("ix_projects_org_status"), "projects", ["organization_id", "status"])

    op.create_table(
        "labels",
        sa.Column("id", UUIDType, nullable=False),
        sa.Column("organization_id", UUIDType, nullable=False),
        sa.Column("name", sa.String(length=60), nullable=False),
        sa.Column("slug", sa.String(length=63), nullable=False),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.Column("updated_at", UTCDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_labels")),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_labels_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("organization_id", "slug", name=op.f("uq_labels_organization_id_slug")),
        sa.CheckConstraint("length(name) >= 1", name=op.f("ck_labels_name_not_empty")),
    )
    op.create_index(op.f("ix_labels_organization_id"), "labels", ["organization_id"])

    op.create_table(
        "note_projects",
        sa.Column("note_id", UUIDType, nullable=False),
        sa.Column("project_id", UUIDType, nullable=False),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("note_id", "project_id", name=op.f("pk_note_projects")),
        sa.ForeignKeyConstraint(
            ["note_id"],
            ["notes.id"],
            name=op.f("fk_note_projects_note_id_notes"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_note_projects_project_id_projects"),
            ondelete="CASCADE",
        ),
    )
    op.create_index(op.f("ix_note_projects_project_id"), "note_projects", ["project_id"])

    op.create_table(
        "note_labels",
        sa.Column("note_id", UUIDType, nullable=False),
        sa.Column("label_id", UUIDType, nullable=False),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("note_id", "label_id", name=op.f("pk_note_labels")),
        sa.ForeignKeyConstraint(
            ["note_id"],
            ["notes.id"],
            name=op.f("fk_note_labels_note_id_notes"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["label_id"],
            ["labels.id"],
            name=op.f("fk_note_labels_label_id_labels"),
            ondelete="CASCADE",
        ),
    )
    op.create_index(op.f("ix_note_labels_label_id"), "note_labels", ["label_id"])

    op.create_table(
        "note_teams",
        sa.Column("note_id", UUIDType, nullable=False),
        sa.Column("team_id", UUIDType, nullable=False),
        sa.Column("organization_id", UUIDType, nullable=False),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("note_id", "team_id", name=op.f("pk_note_teams")),
        sa.ForeignKeyConstraint(
            ["note_id"],
            ["notes.id"],
            name=op.f("fk_note_teams_note_id_notes"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["team_id"],
            ["teams.id"],
            name=op.f("fk_note_teams_team_id_teams"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_note_teams_organization_id_organizations"),
            ondelete="CASCADE",
        ),
    )
    op.create_index(op.f("ix_note_teams_team_id"), "note_teams", ["team_id"])
    op.create_index(op.f("ix_note_teams_organization_id"), "note_teams", ["organization_id"])

    op.create_table(
        "note_relationships",
        sa.Column("id", UUIDType, nullable=False),
        sa.Column("from_note_id", UUIDType, nullable=False),
        sa.Column("to_note_id", UUIDType, nullable=False),
        sa.Column("relationship_type", sa.String(length=16), nullable=False),
        sa.Column("created_by", UUIDType, nullable=False),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_note_relationships")),
        sa.ForeignKeyConstraint(
            ["from_note_id"],
            ["notes.id"],
            name=op.f("fk_note_relationships_from_note_id_notes"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["to_note_id"],
            ["notes.id"],
            name=op.f("fk_note_relationships_to_note_id_notes"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_note_relationships_created_by_users"),
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint(
            "from_note_id",
            "to_note_id",
            "relationship_type",
            name=op.f("uq_note_relationships_edge"),
        ),
        sa.CheckConstraint(
            "from_note_id <> to_note_id",
            name=op.f("ck_note_relationships_relationship_not_self"),
        ),
        sa.CheckConstraint(
            "relationship_type IN "
            "('relates_to','references','supersedes','updates','derived_from')",
            name=op.f("ck_note_relationships_relationship_type_valid"),
        ),
    )
    op.create_index(
        op.f("ix_note_relationships_from_note_id"), "note_relationships", ["from_note_id"]
    )
    op.create_index(op.f("ix_note_relationships_to_note_id"), "note_relationships", ["to_note_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_note_relationships_to_note_id"), table_name="note_relationships")
    op.drop_index(op.f("ix_note_relationships_from_note_id"), table_name="note_relationships")
    op.drop_table("note_relationships")

    op.drop_index(op.f("ix_note_teams_organization_id"), table_name="note_teams")
    op.drop_index(op.f("ix_note_teams_team_id"), table_name="note_teams")
    op.drop_table("note_teams")

    op.drop_index(op.f("ix_note_labels_label_id"), table_name="note_labels")
    op.drop_table("note_labels")

    op.drop_index(op.f("ix_note_projects_project_id"), table_name="note_projects")
    op.drop_table("note_projects")

    op.drop_index(op.f("ix_labels_organization_id"), table_name="labels")
    op.drop_table("labels")

    op.drop_index(op.f("ix_projects_org_status"), table_name="projects")
    op.drop_index(op.f("ix_projects_organization_id"), table_name="projects")
    op.drop_table("projects")
