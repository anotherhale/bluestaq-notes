"""External-disclosure policy for note content.

Reading a note and sending that note to a third-party judgment service are two
different decisions. The first is the note-read policy, enforced everywhere. The
second is this port: a caller may be allowed to read a note without being allowed
to disclose it to a vendor.

The default adapter is intentionally conservative — only the note's owner may
disclose its content — and context assembly fails closed when the policy denies a
candidate. An implementation that needs a richer rule (an explicit sharing
approval, a data-handling agreement, an organization policy) replaces the adapter
without touching the assembler.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from notes_service.domain.identity.principal import Principal
from notes_service.domain.notes.note import Note


@dataclass(frozen=True, slots=True)
class DisclosureDecision:
    allowed: bool
    reason: str

    @classmethod
    def allow(cls, reason: str = "owner_approved") -> DisclosureDecision:
        return cls(allowed=True, reason=reason)

    @classmethod
    def deny(cls, reason: str) -> DisclosureDecision:
        return cls(allowed=False, reason=reason)


@runtime_checkable
class ExternalDisclosurePolicy(Protocol):
    """Decides whether a note's content may be sent to an external provider."""

    @property
    def name(self) -> str: ...

    def may_disclose(self, *, principal: Principal, note: Note) -> DisclosureDecision: ...
