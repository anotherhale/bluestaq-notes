"""Unit tests for the audit CSV serializer (NEX-127).

Pure domain, no HTTP and no database: these pin the two things an export must
get right that a "join with commas" would silently get wrong -- RFC 4180 quoting
of attacker-influenced metadata, and neutralising spreadsheet formula prefixes.
"""

from __future__ import annotations

import csv
import io
from datetime import UTC, datetime

from notes_service.domain.identity.value_objects import UserId
from notes_service.domain.organization.audit import (
    AuditAction,
    AuditResult,
    OrganizationAuditEvent,
)
from notes_service.domain.organization.audit_export import COLUMNS, to_csv
from notes_service.domain.organization.value_objects import OrganizationId

ORG = OrganizationId("00000000-0000-0000-0000-0000000000aa")
ACTOR = UserId("11111111-1111-1111-1111-111111111111")
AT = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)


def _event(**overrides: object) -> OrganizationAuditEvent:
    base: dict[str, object] = {
        "organization_id": ORG,
        "actor_user_id": ACTOR,
        "action": AuditAction.MEMBER_INVITED,
        "resource_type": "member",
        "resource_id": str(ACTOR),
        "occurred_at": AT,
        "metadata": {},
    }
    base.update(overrides)
    return OrganizationAuditEvent.create(**base)  # type: ignore[arg-type]


def _rows(text: str) -> list[list[str]]:
    return list(csv.reader(io.StringIO(text)))


def test_header_is_the_documented_columns() -> None:
    text = to_csv([])
    assert _rows(text) == [list(COLUMNS)]


def test_one_event_round_trips_through_a_parser() -> None:
    event = _event(correlation_id="corr-1", metadata={"slug": "acme"})
    rows = _rows(to_csv([event]))
    header, row = rows[0], rows[1]
    record = dict(zip(header, row, strict=True))
    assert record["action"] == "member.invited"
    assert record["result"] == "success"
    assert record["actor_user_id"] == str(ACTOR)
    assert record["resource_type"] == "member"
    assert record["correlation_id"] == "corr-1"
    assert record["metadata"] == "slug=acme"
    assert record["occurred_at"] == AT.isoformat()


def test_missing_correlation_id_is_an_empty_cell_not_the_string_none() -> None:
    text = to_csv([_event()])
    header, row = _rows(text)[0], _rows(text)[1]
    record = dict(zip(header, row, strict=True))
    assert record["correlation_id"] == ""


def test_metadata_with_comma_quote_and_newline_survives_as_one_field() -> None:
    """A crafted metadata value must not break the file's column structure.

    This is the whole reason the serializer delegates to ``csv`` instead of
    ``",".join``: a value containing a comma, a quote and a newline is exactly
    what an admin can type into a slug or title, and a naive join would split it
    into extra columns and extra rows.
    """
    nasty = 'a,b"c\nd'
    event = _event(metadata={"note": nasty})
    rows = _rows(to_csv([event]))
    assert len(rows) == 2, "a newline inside a field must not create a new record"
    record = dict(zip(rows[0], rows[1], strict=True))
    assert record["metadata"] == f"note={nasty}"


def test_leading_equals_is_neutralised() -> None:
    event = _event(correlation_id="=HYPERLINK('http://evil','x')")
    rows = _rows(to_csv([event]))
    record = dict(zip(rows[0], rows[1], strict=True))
    assert record["correlation_id"].startswith("'"), "a '=' cell must be neutralised"
    assert record["correlation_id"].startswith("'=")


def test_all_formula_prefixes_are_neutralised() -> None:
    for prefix in ("=", "+", "-", "@"):
        event = _event(resource_type=f"{prefix}SUM(A1)")
        rows = _rows(to_csv([event]))
        record = dict(zip(rows[0], rows[1], strict=True))
        assert record["resource_type"].startswith("'"), f"{prefix!r} not neutralised"


def test_control_character_prefixes_are_neutralised() -> None:
    """Tab and carriage return are formula prefixes too.

    Excel treats a leading tab or CR as the start of a formula just as it does
    ``=``/``+``/``-``/``@``, so these two must be neutralised for the same
    reason. They are easy to drop from the prefix set without any of the
    symbolic-prefix tests noticing, so they get their own case.
    """
    for prefix in ("\t", "\r"):
        event = _event(resource_type=f"{prefix}cmd")
        rows = _rows(to_csv([event]))
        record = dict(zip(rows[0], rows[1], strict=True))
        assert record["resource_type"].startswith("'"), f"{prefix!r} not neutralised"
        assert record["resource_type"].startswith("'" + prefix)


def test_ordering_is_preserved_as_given() -> None:
    older = _event(action=AuditAction.ORGANIZATION_CREATED)
    newer = _event(action=AuditAction.MEMBER_INVITED)
    actions = [
        dict(zip(COLUMNS, row, strict=True))["action"] for row in _rows(to_csv([older, newer]))[1:]
    ]
    assert actions == ["organization.created", "member.invited"]


def test_result_denied_renders_as_its_value() -> None:
    event = _event(result=AuditResult.DENIED)
    rows = _rows(to_csv([event]))
    record = dict(zip(rows[0], rows[1], strict=True))
    assert record["result"] == "denied"
