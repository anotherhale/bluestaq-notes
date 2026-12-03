"""PostgreSQL schema parity — a migrated database must match the models.

The rest of the suite runs on SQLite, where a column's declared type barely
matters. That is why three migrations could declare ``DateTime(timezone=True)``
while the models declared ``UTCDateTime`` and nothing noticed: on PostgreSQL the
migrated schema held ``TIMESTAMP WITH TIME ZONE`` while a fresh ``create_all``
held ``TIMESTAMP``, and ``UTCDateTime`` binds naive UTC values that a
timezone-aware column reinterprets in the session's timezone.

These tests build the schema the way a deployment builds it — with Alembic, not
with ``create_all`` — and then ask two questions a deployment cares about: are
the UTC columns timezone-naive, and does the migrated schema agree with the
models that will read it? Both were false before revision ``e6b3d7f21a48``.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import CheckConstraint, Engine, create_engine, text

from notes_service.infrastructure.db.base import Base

pytestmark = pytest.mark.postgresql

_ROOT = Path(__file__).resolve().parents[2]

#: Columns whose migration once disagreed with the model. Each is a UTC instant
#: the model stores through ``UTCDateTime``.
_UTC_COLUMNS = (
    ("agent_approval_requests", "second_decided_at"),
    ("operator_grants", "revoked_at"),
    ("policy_versions", "approved_at"),
)


@pytest.fixture
def migrated_engine(monkeypatch: pytest.MonkeyPatch) -> Iterator[Engine]:
    url = os.environ.get("TEST_POSTGRESQL_URL")
    if not url:
        pytest.skip("TEST_POSTGRESQL_URL is not set; skipping PostgreSQL integration test")

    engine = create_engine(url, future=True)

    def reset() -> None:
        # Only the tables this schema owns, so a mis-set TEST_POSTGRESQL_URL
        # cannot take an unrelated database with it.
        Base.metadata.drop_all(engine)
        with engine.begin() as connection:
            connection.execute(text("DROP TABLE IF EXISTS alembic_version"))

    reset()
    # ``migrations/env.py`` reads the target database from application settings.
    monkeypatch.setenv("DATABASE_PROVIDER", "postgresql")
    monkeypatch.setenv("DATABASE_URL", url)
    # No ``alembic.ini``: its ``fileConfig`` call would reconfigure logging for
    # the rest of the session.
    config = Config()
    config.set_main_option("script_location", str(_ROOT / "migrations"))
    command.upgrade(config, "head")

    yield engine

    reset()
    engine.dispose()


def test_utc_columns_are_timezone_naive_on_postgres(migrated_engine: Engine) -> None:
    with migrated_engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT table_name, column_name, data_type "
                "FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name IN "
                "('agent_approval_requests', 'operator_grants', 'policy_versions')"
            )
        ).all()

    types = {(table, column): data_type for table, column, data_type in rows}
    for table, column in _UTC_COLUMNS:
        assert types[(table, column)] == "timestamp without time zone", (
            f"{table}.{column} is {types[(table, column)]!r}: a timezone-aware "
            "column reinterprets the naive UTC value UTCDateTime binds"
        )


def test_migrated_schema_matches_the_models(migrated_engine: Engine) -> None:
    with migrated_engine.connect() as connection:
        context = MigrationContext.configure(connection, opts={"compare_type": True})
        assert compare_metadata(context, Base.metadata) == []


def test_check_constraint_names_match_the_models(migrated_engine: Engine) -> None:
    """Alembic's autogenerate does not compare CHECK constraints, so name them here.

    The comparison is by name, not by expression: PostgreSQL rewrites a check's
    expression on the way in (``status = 'active'`` becomes
    ``status::text = 'active'::character varying``), so text comparison would
    fail on formatting rather than on meaning. Names are what the models and the
    migrations must agree on — NEX-124 was exactly a migration that hard-coded
    ``ck_organization_audit_events_*`` while the model used ``audit_*``, which
    no gate caught.
    """
    declared: dict[str, set[str]] = {
        table.name: {c.name for c in table.constraints if isinstance(c, CheckConstraint) and c.name}
        for table in Base.metadata.tables.values()
    }
    declared = {table: names for table, names in declared.items() if names}

    with migrated_engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT c.relname AS table_name, con.conname "
                "FROM pg_constraint AS con "
                "JOIN pg_class AS c ON c.oid = con.conrelid "
                "JOIN pg_namespace AS n ON n.oid = c.relnamespace "
                "WHERE con.contype = 'c' AND n.nspname = current_schema()"
            )
        ).all()
    present: dict[str, set[str]] = {}
    for table_name, name in rows:
        present.setdefault(table_name, set()).add(name)

    assert declared, "no model declares a named CHECK constraint; this test would prove nothing"
    for table, names in sorted(declared.items()):
        assert present.get(table, set()) == names, (
            f"{table}: the migrated schema and the model disagree on CHECK constraints"
        )
