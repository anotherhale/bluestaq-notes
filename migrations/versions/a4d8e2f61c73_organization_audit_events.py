"""organization audit trail: durable record of admin mutations (NEX-124)

``OrgPermission.VIEW_AUDIT`` existed and was granted to ORG_AUDITOR and
ORG_SECURITY_ADMIN, but nothing consumed it: there was no org-scoped record of
who reshaped a tenant. The only audit trail in the system was the agent-scoped
tool-invocation chain, which is owner-only and answers a different question.
This migration adds the table the audit viewer reads.

No backfill. There is no earlier table from which past administrative actions
could be reconstructed -- the mutations simply were not recorded -- so an
upgrading deployment starts with an empty trail. That is honest: a fabricated
history would be worse than a short one.

Revision ID: a4d8e2f61c73
Revises: f3a8c1d47e92
Create Date: 2026-11-29 20:20:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from notes_service.infrastructure.db.base import UTCDateTime, UUIDType

revision: str = "a4d8e2f61c73"
down_revision: str | None = "f3a8c1d47e92"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "organization_audit_events"


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("id", UUIDType, nullable=False),
        sa.Column("organization_id", UUIDType, nullable=False),
        # Not a foreign key: the record must outlive the account that made it, so
        # deleting a user cannot erase the evidence of what they changed.
        sa.Column("actor_user_id", UUIDType, nullable=False),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("resource_type", sa.String(length=32), nullable=False),
        sa.Column("resource_id", sa.String(length=128), nullable=False),
        sa.Column("result", sa.String(length=16), nullable=False, server_default="success"),
        sa.Column("occurred_at", UTCDateTime(), nullable=False),
        sa.Column("correlation_id", sa.String(length=128), nullable=True),
        sa.Column("metadata_json", sa.Text(), nullable=False, server_default="{}"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_organization_audit_events")),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_organization_audit_events_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "result IN ('success','denied')", name=op.f("ck_organization_audit_events_result_valid")
        ),
        sa.CheckConstraint(
            "length(action) >= 1", name=op.f("ck_organization_audit_events_action_not_empty")
        ),
        sa.CheckConstraint(
            "length(resource_type) >= 1",
            name=op.f("ck_organization_audit_events_resource_type_not_empty"),
        ),
        sa.CheckConstraint(
            "length(resource_id) >= 1",
            name=op.f("ck_organization_audit_events_resource_id_not_empty"),
        ),
    )
    op.create_index(
        op.f("ix_organization_audit_events_organization_id"),
        _TABLE,
        ["organization_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_organization_audit_events_actor_user_id"),
        _TABLE,
        ["actor_user_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_organization_audit_events_occurred_at"),
        _TABLE,
        ["occurred_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_organization_audit_events_correlation_id"),
        _TABLE,
        ["correlation_id"],
        unique=False,
    )
    op.create_index(
        "ix_organization_audit_events_org_occurred_at",
        _TABLE,
        ["organization_id", "occurred_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_organization_audit_events_org_occurred_at", table_name=_TABLE)
    op.drop_index(op.f("ix_organization_audit_events_correlation_id"), table_name=_TABLE)
    op.drop_index(op.f("ix_organization_audit_events_occurred_at"), table_name=_TABLE)
    op.drop_index(op.f("ix_organization_audit_events_actor_user_id"), table_name=_TABLE)
    op.drop_index(op.f("ix_organization_audit_events_organization_id"), table_name=_TABLE)
    op.drop_table(_TABLE)
