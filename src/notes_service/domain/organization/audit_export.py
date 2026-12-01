"""Render audit events as CSV for the admin export (NEX-127).

Pure and framework-free: it takes domain events and returns a string, so it is
unit-testable without an HTTP client or a database, and it lives in the domain
layer beside the events it serialises.

Two correctness concerns beyond "join with commas":

* **RFC 4180 quoting.** A metadata *value* is attacker-influenced -- an
  organization slug, a member title, a resource id all reach the trail through
  admin input -- and may contain commas, quotes or newlines. The serializer never
  hand-rolls escaping; it delegates to :mod:`csv`, which quotes and doubles
  embedded quotes exactly as RFC 4180 requires, so a crafted value cannot break
  the column structure of the exported file.
* **Spreadsheet formula injection.** A cell beginning with ``=``, ``+``, ``-``,
  ``@``, a tab or a carriage return is interpreted as a formula by Excel and
  Sheets. An auditor who opens an export is precisely the person we must not
  hand a live formula to, so such a value is prefixed with a single quote, the
  conventional neutraliser. This is applied to every cell, not just metadata,
  because every column carries admin-supplied text (resource ids, correlation
  ids).
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable

from notes_service.domain.organization.audit import OrganizationAuditEvent

#: Column order is part of the exported contract; append, never reorder.
COLUMNS: tuple[str, ...] = (
    "occurred_at",
    "action",
    "result",
    "actor_user_id",
    "resource_type",
    "resource_id",
    "correlation_id",
    "metadata",
)

#: The characters that make a spreadsheet treat a cell as a formula.
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _neutralise(value: str) -> str:
    """Defuse a value a spreadsheet would otherwise evaluate as a formula."""
    if value.startswith(_FORMULA_PREFIXES):
        return "'" + value
    return value


def _row(event: OrganizationAuditEvent) -> list[str]:
    metadata = ";".join(f"{key}={event.metadata[key]}" for key in sorted(event.metadata))
    return [
        event.occurred_at.isoformat(),
        str(event.action),
        str(event.result),
        str(event.actor_user_id),
        event.resource_type,
        event.resource_id,
        event.correlation_id or "",
        metadata,
    ]


def to_csv(events: Iterable[OrganizationAuditEvent]) -> str:
    """Serialise ``events`` to an RFC 4180 CSV document with a header row.

    Returns a ``str`` with ``\\r\\n`` record separators (the CSV standard, and
    what Excel expects). The caller is responsible for turning it into bytes at
    the HTTP boundary; keeping the encoding decision there avoids a BOM question
    leaking into the domain.
    """
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow([_neutralise(cell) for cell in COLUMNS])
    for event in events:
        writer.writerow([_neutralise(cell) for cell in _row(event)])
    return buffer.getvalue()


__all__ = ["COLUMNS", "to_csv"]
