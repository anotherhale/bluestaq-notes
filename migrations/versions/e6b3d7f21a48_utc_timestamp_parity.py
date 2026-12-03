"""align three approval and grant timestamps with the model's UTC storage

``agent_approval_requests.second_decided_at``, ``operator_grants.revoked_at`` and
``policy_versions.approved_at`` were added by three migrations that declared
``sa.DateTime(timezone=True)``. The models declare ``UTCDateTime``, whose
PostgreSQL column is ``TIMESTAMP WITHOUT TIME ZONE``. SQLite stores both the same
way, so nothing looked wrong there; on PostgreSQL the migrated schema and the
model disagreed, and ``alembic check`` reported drift on exactly these three
columns — after ADR-006 promised no drift on either provider.

The disagreement is not cosmetic. ``UTCDateTime`` binds a *naive* UTC value. Into
a ``TIMESTAMP WITH TIME ZONE`` column PostgreSQL interprets that naive value in
the session's ``TimeZone``, stores a different instant, and hands back an aware
value that ``UTCDateTime`` converts to UTC — so the row reads back shifted by the
server's offset whenever that offset is not zero. The decorator exists to prevent
exactly this (ADR-006); these three columns sat outside it.

``USING <column> AT TIME ZONE 'UTC'`` keeps the stored instant while dropping the
timezone: the values were written as UTC instants, so their UTC wall-clock reading
is what a naive UTC column should hold. A bare ``ALTER COLUMN ... TYPE timestamp``
would reinterpret them in the session timezone and move the data.

This does **not** repair rows already written through a non-UTC session. Such a
row's stored instant was shifted on the way in, and the value the application
originally bound is not recoverable from it. Converting by UTC keeps the instant
the application has been reading all along, so no row changes under the
application's eyes, and no new row can be shifted. A deployment that needs the
old values corrected has to know what wrote them; the schema cannot guess.

SQLite needs no work: its columns are typeless, and a batch rebuild would be pure
churn.

Revision ID: e6b3d7f21a48
Revises: a4d8e2f61c73
Create Date: 2026-12-03 00:45:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "e6b3d7f21a48"
down_revision: str | None = "a4d8e2f61c73"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_COLUMNS = (
    ("agent_approval_requests", "second_decided_at"),
    ("operator_grants", "revoked_at"),
    ("policy_versions", "approved_at"),
)


def _retarget(*, with_timezone: bool) -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    target = "timestamp WITH TIME ZONE" if with_timezone else "timestamp WITHOUT TIME ZONE"
    for table, column in _COLUMNS:
        op.execute(
            f"ALTER TABLE {table} ALTER COLUMN {column} TYPE {target} "
            f"USING {column} AT TIME ZONE 'UTC'"
        )


def upgrade() -> None:
    _retarget(with_timezone=False)


def downgrade() -> None:
    _retarget(with_timezone=True)
