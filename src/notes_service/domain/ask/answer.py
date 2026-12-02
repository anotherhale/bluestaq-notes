"""What an answer *is*, stated so it cannot be assembled dishonestly.

The response shape is a security control, not a convenience. Three of its
invariants are enforced in the constructor rather than checked by a caller:

* **A finding cites at least one source.** An uncited finding is an assertion
  with no evidence behind it, which is the failure mode this whole feature exists
  to avoid. There is no way to build one.
* **A citation names a source that is in the answer.** A dangling reference would
  either render as a dead chip or, worse, be resolved by the client against an
  endpoint the server never authorized. Source ids are unique and every citation
  is checked against them.
* **Findings are numbered from one, contiguously.** Priority is a position, not a
  free-form score: "the second item" must mean the same thing to the server, the
  UI, and a test.

The type also keeps the four kinds of statement apart, which the product requires:

* :class:`Source` is what the notes say — a verbatim excerpt and its provenance.
* :class:`Finding` is what the *application* established about those sources:
  which theme they support, how strong the support is, whether they conflict.
* :class:`ProviderDisclosure` is what a judgment service opined, and whether it
  opined at all.
* :attr:`Finding.caveats` and :attr:`AskAnswer.caveats` are what remains unknown.

Nothing in this module can hold a permission, a capability, or a principal, so an
answer cannot be mistaken for an authorization decision — the same structural
argument the decision domain makes.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from notes_service.domain.ask.topics import Topic
from notes_service.domain.errors import ValidationError

#: The most findings one answer may present. Beyond this the reader is being
#: handed a list, not a prioritised answer.
MAX_FINDINGS = 6

#: The most global caveats an answer may carry. Each is a sentence; more than a
#: handful means the answer should have abstained instead.
MAX_CAVEATS = 8

MAX_SUMMARY_LENGTH = 1_200
MAX_RATIONALE_LENGTH = 600
MAX_HEADLINE_LENGTH = 600
MAX_CAVEAT_LENGTH = 400
MAX_QUOTE_LENGTH = 600
MAX_SOURCE_TITLE_LENGTH = 200
MAX_SECTION_LABEL_LENGTH = 200
MAX_OWNER_NAME_LENGTH = 200


class FindingStatus(StrEnum):
    """How much the evidence supports a finding being a *current* open item.

    The distinction is the product's honesty requirement: a note describing an
    open item is evidence that it *was* open when written, not proof that it is
    open now.
    """

    #: The sources describe work that is explicitly not finished.
    DOCUMENTED_OPEN = "documented_open"
    #: The sources disagree, so no single reading of them is safe.
    CONFLICTING = "conflicting"
    #: The newest supporting source is old enough that the status may have moved.
    STALE = "stale"
    #: The evidence supports a theme but says nothing about whether it is open.
    UNKNOWN = "unknown"


class AnswerMode(StrEnum):
    """Whether the answer rests on evidence at all."""

    #: Findings were derived from authorized notes.
    GROUNDED = "grounded"
    #: Nothing the caller may read matched the question. Never a fabricated answer.
    NO_EVIDENCE = "no_evidence"


class AdvisoryState(StrEnum):
    """What the configured judgment service actually contributed."""

    #: At least one evidence item carried a provider opinion.
    APPLIED = "applied"
    #: The provider was asked and formed no usable opinion.
    UNAVAILABLE = "unavailable"
    #: Judgment is switched off in this deployment, so nothing was asked.
    DISABLED = "disabled"


def _normalise_for_quote(text: str) -> str:
    """Collapse whitespace and case so a quote is compared on its words alone.

    Case folding is deliberate: a composer that re-capitalises a sentence has not
    invented anything, while one that changes a word has. Punctuation is left
    alone, because dropping it would let "not open" match "open".
    """
    return " ".join(text.split()).casefold()


def quote_matches(quote: str, excerpt: str, section: str | None) -> bool:
    """Whether ``quote`` is contained in a passage, ignoring case and spacing."""
    candidate = _normalise_for_quote(quote).rstrip(". \u2026")
    if not candidate:
        return False
    haystack = _normalise_for_quote(excerpt)
    if section:
        haystack = f"{_normalise_for_quote(section)} {haystack}"
    return candidate in haystack


def quote_is_supported(quote: str, source: Source) -> bool:
    """Whether ``source`` actually contains ``quote``.

    The answer's central promise is that a citation points at words the note
    contains. ``Citation`` cannot check that alone — it knows only a source id —
    so the check lives here, where the sources are in scope, and every construction
    path goes through it.

    A trailing ellipsis is tolerated because a truncated quotation is still a
    quotation; the words before it must match exactly.
    """
    return quote_matches(quote, source.excerpt, source.section)


@dataclass(frozen=True, slots=True)
class Source:
    """A note passage the answer used, with the provenance to check it."""

    id: str
    note_id: str
    title: str
    owner_display_name: str
    updated_at: datetime
    section: str | None
    excerpt: str
    topic: Topic

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id:
            raise ValidationError("a source requires an id")
        if not isinstance(self.note_id, str) or not self.note_id:
            raise ValidationError("a source requires a note id")
        for name, value, limit in (
            ("title", self.title, MAX_SOURCE_TITLE_LENGTH),
            ("owner_display_name", self.owner_display_name, MAX_OWNER_NAME_LENGTH),
            ("excerpt", self.excerpt, MAX_QUOTE_LENGTH),
        ):
            if not isinstance(value, str) or not value.strip():
                raise ValidationError(f"a source requires a non-empty {name}")
            if len(value) > limit:
                raise ValidationError(f"a source {name} may be at most {limit} characters")
        if self.section is not None and len(self.section) > MAX_SECTION_LABEL_LENGTH:
            raise ValidationError(
                f"a source section may be at most {MAX_SECTION_LABEL_LENGTH} characters"
            )


@dataclass(frozen=True, slots=True)
class Citation:
    """A link from a claim to the passage that supports it."""

    source_id: str
    quote: str

    def __post_init__(self) -> None:
        if not isinstance(self.source_id, str) or not self.source_id:
            raise ValidationError("a citation requires a source id")
        if not isinstance(self.quote, str) or not self.quote.strip():
            raise ValidationError("a citation requires a non-empty quote")
        if len(self.quote) > MAX_QUOTE_LENGTH:
            raise ValidationError(f"a citation quote may be at most {MAX_QUOTE_LENGTH} characters")


@dataclass(frozen=True, slots=True)
class Finding:
    """One prioritised item, its evidence, and what is uncertain about it."""

    priority: int
    topic: Topic
    title: str
    summary: str
    status: FindingStatus
    confidence: float
    rationale: str
    citations: tuple[Citation, ...]
    caveats: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not 1 <= self.priority <= MAX_FINDINGS:
            raise ValidationError(f"a finding priority must be between 1 and {MAX_FINDINGS}")
        if not isinstance(self.topic, Topic):
            raise ValidationError("a finding requires a Topic")
        if not isinstance(self.status, FindingStatus):
            raise ValidationError("a finding requires a FindingStatus")
        if not isinstance(self.title, str) or not self.title.strip():
            raise ValidationError("a finding requires a title")
        if not isinstance(self.summary, str) or not self.summary.strip():
            raise ValidationError("a finding requires a summary")
        if len(self.summary) > MAX_SUMMARY_LENGTH:
            raise ValidationError(
                f"a finding summary may be at most {MAX_SUMMARY_LENGTH} characters"
            )
        if len(self.rationale) > MAX_RATIONALE_LENGTH:
            raise ValidationError(
                f"a finding rationale may be at most {MAX_RATIONALE_LENGTH} characters"
            )
        if not 0.0 <= self.confidence <= 1.0:
            raise ValidationError("confidence must be between 0.0 and 1.0")
        # The anti-fabrication invariant: no evidence, no finding.
        if not self.citations:
            raise ValidationError("a finding must cite at least one source")
        if len(self.caveats) > MAX_CAVEATS:
            raise ValidationError(f"a finding may carry at most {MAX_CAVEATS} caveats")
        for caveat in self.caveats:
            if not isinstance(caveat, str) or not caveat.strip():
                raise ValidationError("a finding caveat must be a non-empty string")
            if len(caveat) > MAX_CAVEAT_LENGTH:
                raise ValidationError(
                    f"a finding caveat may be at most {MAX_CAVEAT_LENGTH} characters"
                )


@dataclass(frozen=True, slots=True)
class ProviderDisclosure:
    """Which judgment service was asked, and what it actually contributed.

    ``mode`` is the adapter name the container wired, not an aspiration. A stub
    deployment says ``stub``; the UI is expected to render that verbatim, because
    a demo that looks like a live model and is not one is a misrepresentation.
    """

    name: str
    mode: str
    model: str | None
    enabled: bool
    advisory: AdvisoryState
    decided_count: int
    abstained_count: int
    abstention_reasons: tuple[str, ...] = ()
    #: What the provider was allowed to see. ``none`` means no note text was sent,
    #: which is the default and the reason a deployment can have judgment
    #: configured without any disclosure of note content.
    scope: str = "none"

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise ValidationError("a provider disclosure requires a name")
        if not isinstance(self.mode, str) or not self.mode:
            raise ValidationError("a provider disclosure requires a mode")
        if not isinstance(self.advisory, AdvisoryState):
            raise ValidationError("a provider disclosure requires an AdvisoryState")
        if self.decided_count < 0 or self.abstained_count < 0:
            raise ValidationError("provider counts must not be negative")
        if self.scope not in {"none", "excerpts"}:
            raise ValidationError("provider scope must be 'none' or 'excerpts'")

    @property
    def is_live(self) -> bool:
        """Whether a real vendor adapter answered — not merely that one is configured."""
        return self.enabled and self.mode != "stub" and self.decided_count > 0


@dataclass(frozen=True, slots=True)
class AskDiagnostics:
    """Operational facts about one turn, with no note content in any field."""

    correlation_id: str
    turn: int
    history_turns: int
    candidate_count: int
    authorized_count: int
    evidence_count: int
    citation_count: int
    retrieval_ms: float
    advisory_ms: float
    composition_ms: float
    total_ms: float
    #: True when the candidate scan hit its page bound, so older notes the caller
    #: can read were not examined. Surfaced rather than silent: a thinner scan is a
    #: thinner answer.
    scan_truncated: bool = False
    #: True when a composer failed validation and the deterministic composer was
    #: used instead. The answer is still grounded; only its prose is the fallback.
    composition_fallback: bool = False
    #: Which composer wrote the prose: the deterministic one, or the adapter a
    #: deployment wired. Recorded because "a model wrote this wording" and "a fixed
    #: procedure wrote this wording" are different claims, and a reader is owed the
    #: one that is true.
    composer: str = "deterministic"

    def __post_init__(self) -> None:
        for name, value in (
            ("turn", self.turn),
            ("history_turns", self.history_turns),
            ("candidate_count", self.candidate_count),
            ("authorized_count", self.authorized_count),
            ("evidence_count", self.evidence_count),
            ("citation_count", self.citation_count),
        ):
            if value < 0:
                raise ValidationError(f"{name} must not be negative")
        if self.authorized_count > self.candidate_count:
            raise ValidationError("authorized candidates cannot exceed candidates discovered")
        if self.evidence_count > self.authorized_count:
            raise ValidationError("evidence cannot exceed the authorized candidates")
        if not isinstance(self.composer, str) or not self.composer.strip():
            raise ValidationError("a composer name must be recorded for every turn")


@dataclass(frozen=True, slots=True)
class AskAnswer:
    """One turn's answer: a headline, prioritised findings, sources, and caveats."""

    conversation_id: str
    turn: int
    question: str
    mode: AnswerMode
    headline: str
    findings: tuple[Finding, ...]
    sources: tuple[Source, ...]
    caveats: tuple[str, ...]
    provider: ProviderDisclosure
    diagnostics: AskDiagnostics

    def __post_init__(self) -> None:
        if not isinstance(self.conversation_id, str) or not self.conversation_id:
            raise ValidationError("an answer requires a conversation id")
        if not isinstance(self.mode, AnswerMode):
            raise ValidationError("an answer requires an AnswerMode")
        if not isinstance(self.headline, str) or not self.headline.strip():
            raise ValidationError("an answer requires a headline")
        if len(self.headline) > MAX_HEADLINE_LENGTH:
            raise ValidationError(f"a headline may be at most {MAX_HEADLINE_LENGTH} characters")
        if len(self.findings) > MAX_FINDINGS:
            raise ValidationError(f"an answer may hold at most {MAX_FINDINGS} findings")
        if len(self.caveats) > MAX_CAVEATS:
            raise ValidationError(f"an answer may carry at most {MAX_CAVEATS} caveats")

        source_ids = [source.id for source in self.sources]
        if len(set(source_ids)) != len(source_ids):
            raise ValidationError("source ids must be unique within an answer")
        known = set(source_ids)
        by_id = {source.id: source for source in self.sources}

        priorities = [finding.priority for finding in self.findings]
        if priorities != list(range(1, len(priorities) + 1)):
            raise ValidationError("finding priorities must be 1..n with no gaps or repeats")

        for finding in self.findings:
            for citation in finding.citations:
                if citation.source_id not in known:
                    raise ValidationError(
                        f"citation references an unknown source: {citation.source_id!r}"
                    )
                if not quote_is_supported(citation.quote, by_id[citation.source_id]):
                    raise ValidationError(
                        "citation quote is not contained in the source it names: "
                        f"{citation.source_id!r}"
                    )

        # A grounded answer without findings is a contradiction: it would tell the
        # reader there is evidence and then show none. An abstention says so
        # explicitly instead, which is why the mode is part of the type.
        if self.mode is AnswerMode.GROUNDED and not self.findings:
            raise ValidationError("a grounded answer must contain at least one finding")
        if self.mode is AnswerMode.NO_EVIDENCE and self.findings:
            raise ValidationError("a no-evidence answer must not contain findings")

    @property
    def citation_count(self) -> int:
        return sum(len(finding.citations) for finding in self.findings)


__all__ = [
    "MAX_CAVEATS",
    "MAX_FINDINGS",
    "AdvisoryState",
    "AnswerMode",
    "AskAnswer",
    "AskDiagnostics",
    "Citation",
    "Finding",
    "FindingStatus",
    "ProviderDisclosure",
    "Source",
]
