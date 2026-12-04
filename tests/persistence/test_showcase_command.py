"""The ``showcase`` command reports what it wrote, not what its dataset describes.

``notes-service showcase`` printed the authored dataset (``len(dataset.users)``
and friends) under the heading "seeded showcase dataset". Seeding is idempotent,
so a second run inserted nothing and still claimed to have written seven users,
28 folders, 57 notes, 111 shares and 83 stars.

These tests drive the real command against a real SQLite file: no monkeypatched
seeding, because the defect lived in the *report* and a fake would have agreed
with it.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from notes_service import cli
from notes_service.infrastructure.db.showcase_seed import SHOWCASE_TABLES


@pytest.fixture
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    path = tmp_path / "showcase.db"
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("DATABASE_PROVIDER", "sqlite")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{path}")
    yield path


def test_a_first_run_reports_the_rows_it_wrote(
    database: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["init-db"]) == 0

    assert cli.main(["showcase", "--now", "2026-12-01T12:00:00+00:00"]) == 0

    out = capsys.readouterr().out
    assert "wrote 8 users, 28 folders, 57 notes, 111 shares, 83 stars" in out


def test_a_second_run_reports_that_it_added_nothing(
    database: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["init-db"]) == 0
    assert cli.main(["showcase", "--now", "2026-12-01T12:00:00+00:00"]) == 0
    capsys.readouterr()

    assert cli.main(["showcase", "--now", "2026-12-01T12:00:00+00:00"]) == 0

    out = capsys.readouterr().out
    assert "added nothing: the showcase dataset is already present" in out
    # The old report said the opposite, and a demo operator would believe it.
    assert "57 notes" not in out


def test_a_non_showcase_roster_is_not_polluted(
    database: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["init-db", "--seed", "--users-only"]) == 0
    capsys.readouterr()

    assert cli.main(["showcase"]) == 0

    assert "refusing to mix" in capsys.readouterr().err
    with sqlite3.connect(database) as connection:
        assert connection.execute("select count(*) from users").fetchone()[0] == 13
        assert connection.execute("select count(*) from notes").fetchone()[0] == 0


def test_a_reset_run_reports_the_whole_dataset_again(
    database: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["init-db"]) == 0
    assert cli.main(["showcase", "--now", "2026-12-01T12:00:00+00:00"]) == 0
    capsys.readouterr()

    assert cli.main(["showcase", "--reset", "--now", "2026-12-01T12:00:00+00:00"]) == 0

    # The snapshot must be taken after the reset: taken before it, a rebuild
    # would report "added nothing" for a database it had just wiped and refilled.
    out = capsys.readouterr().out
    assert "wrote 8 users, 28 folders, 57 notes, 111 shares, 83 stars" in out


def test_a_second_run_does_not_duplicate_rows(database: Path) -> None:
    assert cli.main(["init-db"]) == 0
    assert cli.main(["showcase", "--now", "2026-12-01T12:00:00+00:00"]) == 0
    assert cli.main(["showcase", "--now", "2026-12-01T12:00:00+00:00"]) == 0

    with sqlite3.connect(database) as connection:
        counted = {
            table: connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            for table in SHOWCASE_TABLES
        }

    assert counted == {
        "users": 8,
        "folders": 28,
        "notes": 57,
        "note_permissions": 111,
        "note_stars": 83,
    }
