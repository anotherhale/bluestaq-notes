"""add the two hash-length checks the tool_invocations model declares

Revision ``5d0b71f8ac34`` created ``tool_invocations`` with checks on ``status``
and ``arguments_digest``; ``b2e5c81f4a07`` then added ``previous_hash`` and
``intent_hash`` columns but no check on either. The model declares
``previous_hash_sha256`` and ``intent_hash_sha256``, and every test builds its
schema from the model (``create_all`` on SQLite), so both constraints were
enforced throughout the suite and absent from every migrated database —
including production, which is PostgreSQL. Nothing caught it because Alembic's
autogenerate does not compare CHECK constraints (D-111).

Both columns are ``String(64)`` filled by the application's own SHA-256
computation, so the checks are defence in depth against a writer that bypasses
it; adding them cannot fail on existing data.

Revision ID: f2c8a91d6e07
Revises: e6b3d7f21a48
Create Date: 2026-12-02 15:40:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "f2c8a91d6e07"
down_revision: str | None = "e6b3d7f21a48"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CHECKS = (
    ("ck_tool_invocations_previous_hash_sha256", "length(previous_hash) = 64"),
    ("ck_tool_invocations_intent_hash_sha256", "length(intent_hash) = 64"),
)


def upgrade() -> None:
    with op.batch_alter_table("tool_invocations") as batch:
        for name, condition in _CHECKS:
            batch.create_check_constraint(op.f(name), condition)


def downgrade() -> None:
    with op.batch_alter_table("tool_invocations") as batch:
        for name, _condition in _CHECKS:
            batch.drop_constraint(op.f(name), type_="check")
