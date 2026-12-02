"""One authorized note's contribution to an answer, and how far it may travel.

An :class:`EvidenceItem` is the unit of everything downstream: it is what the
composer quotes, what a citation points at, and what a judgment service is shown.
It is therefore the one type that has to be honest about its own trust level.

**Trust.** Note content is data written by a user, which means it is also
attacker-controlled text in every deployment where a note can be shared into the
tenant. ``trust`` is a constant, not a field a caller sets: there is no
construction path that produces an evidence item labelled as trusted. A composer
that reads it cannot forget that a sentence in a note is a quotation, not an
instruction.

**Two lengths.** The reader sees an excerpt long enough to judge the claim
(:data:`MAX_EXCERPT_LENGTH`, applied when the excerpt is selected). A judgment
service sees a much shorter rendering bounded by the context-assembly cap, so the
two uses cannot drift into "we sent the whole note". The provider rendering is
derived here, in the type, rather than at each call site — a call site that
forgot to truncate would be a disclosure, and this is the module that must not
allow one to be written by accident.

**No storage paths.** ``note_id`` is the public identifier the note API already
uses. There is no field for a row id, a table name, or a filesystem path, so a
serialiser cannot leak one by accident.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum

from notes_service.domain.agent.context import MAX_FIELD_VALUE_LENGTH
from notes_service.domain.ask.topics import Topic
from notes_service.domain.errors import ValidationError

#: The most evidence one answer may rest on. A larger set stops being an answer
#: and starts being a search result page, and every item is a provider call.
MAX_EVIDENCE_ITEMS = 12

#: What a judgment service may be shown of one excerpt. Tied to the context
#: assembly cap rather than duplicated, so raising one cannot silently leave the
#: other behind.
MAX_PROVIDER_EXCERPT_LENGTH = MAX_FIELD_VALUE_LENGTH

#: How many excerpts may be quoted for one finding. Beyond this the citations
#: stop being checkable.
MAX_CITATIONS_PER_FINDING = 4


class Trust(StrEnum):
    """How a consumer must treat the text.

    One value, on purpose. A two-valued enum invites a caller to look for the
    "trusted" branch, and there is no such branch: every excerpt is user-written
    content.
    """

    UNTRUSTED = "untrusted"


@dataclass(frozen=True, slots=True)
class EvidenceItem:
    """A quoted, authorized passage and the provenance needed to check it."""

    note_id: str
    title: str
    owner_display_name: str
    owner_is_caller: bool
    updated_at: datetime
    section: str | None
    excerpt: str
    topic: Topic
    #: Deterministic relevance in ``[0.0, 1.0]``, computed from term overlap.
    relevance: float
    #: The judgment service's opinion, when one was formed. ``None`` means the
    #: provider abstained, which is not the same as "irrelevant" and must not be
    #: rendered as a zero.
    advisory_score: float | None = None
    advisory_confidence: float | None = None
    advisory_provider: str | None = None
    trust: Trust = Trust.UNTRUSTED

    def __post_init__(self) -> None:
        if not isinstance(self.note_id, str) or not self.note_id:
            raise ValidationError("an evidence item requires a note id")
        if not isinstance(self.title, str) or not self.title.strip():
            raise ValidationError("an evidence item requires a title")
        if not isinstance(self.excerpt, str) or not self.excerpt.strip():
            raise ValidationError("an evidence item requires a non-empty excerpt")
        if not isinstance(self.topic, Topic):
            raise ValidationError("an evidence item requires a Topic")
        if not 0.0 <= self.relevance <= 1.0:
            raise ValidationError("relevance must be between 0.0 and 1.0")
        for name, value in (
            ("advisory_score", self.advisory_score),
            ("advisory_confidence", self.advisory_confidence),
        ):
            if value is not None and not 0.0 <= value <= 1.0:
                raise ValidationError(f"{name} must be between 0.0 and 1.0 when present")
        if (self.advisory_score is None) != (self.advisory_confidence is None):
            raise ValidationError("an advisory score and confidence travel together")

    @property
    def has_advisory(self) -> bool:
        return self.advisory_score is not None

    def with_advisory(self, *, score: float, confidence: float, provider: str) -> EvidenceItem:
        """Return a copy carrying a judgment service's opinion."""
        return replace(
            self, advisory_score=score, advisory_confidence=confidence, advisory_provider=provider
        )

    def provider_excerpt(self) -> str:
        """The bounded rendering a state-aware judgment service may be shown.

        Truncation happens here rather than at the call site so that "we sent the
        whole note" is not a mistake a future adapter can make.
        """
        return _bounded(self.excerpt, MAX_PROVIDER_EXCERPT_LENGTH)

    @property
    def citation_label(self) -> str:
        """How the passage is described in a citation chip."""
        if self.section:
            return f"{self.title} / {self.section}"
        return self.title


def _bounded(text: str, limit: int) -> str:
    """Truncate on a word boundary, marking that the passage continues."""
    if len(text) <= limit:
        return text
    window = text[:limit]
    space = window.rfind(" ")
    if space > 0:
        window = window[:space]
    return window.rstrip(" ,;:-") + "\u2026"


__all__ = [
    "MAX_CITATIONS_PER_FINDING",
    "MAX_EVIDENCE_ITEMS",
    "MAX_PROVIDER_EXCERPT_LENGTH",
    "EvidenceItem",
    "Trust",
]
