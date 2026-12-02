"""Ask Bluestaq: evidence-backed answers over notes the caller may read.

The package is split by responsibility, and the split is the design:

``question``
    What a user may ask, and the bounds on a follow-up history.
``text``
    Deterministic HTML-to-sections extraction and retrieval terms.
``excerpt``
    Choosing and bounding the passage a citation quotes.
``topics``
    The closed catalogue of themes an answer may be organised under.
``metrics``
    Reading stated measurements and detecting contradictions between sources.
``evidence``
    One authorized passage, its provenance, and how far it may travel.
``answer``
    The response shape, with the anti-fabrication invariants enforced in the
    constructor.

Nothing here performs I/O, knows a transport, or can reach an authorization
provider: the whole package is pure, so retrieval, authorization, provider calls,
and composition are all visible to a reader of the application layer instead of
buried in a domain object.
"""

from notes_service.domain.ask.answer import (
    MAX_CAVEATS,
    MAX_FINDINGS,
    AdvisoryState,
    AnswerMode,
    AskAnswer,
    AskDiagnostics,
    Citation,
    Finding,
    FindingStatus,
    ProviderDisclosure,
    Source,
)
from notes_service.domain.ask.evidence import (
    MAX_CITATIONS_PER_FINDING,
    MAX_EVIDENCE_ITEMS,
    MAX_PROVIDER_EXCERPT_LENGTH,
    EvidenceItem,
    Trust,
)
from notes_service.domain.ask.excerpt import (
    MAX_EXCERPT_LENGTH,
    Excerpt,
    select_excerpt,
    terms_for_note,
    truncate_on_boundary,
)
from notes_service.domain.ask.metrics import (
    Conflict,
    ConflictKind,
    Measurement,
    find_conflicts,
    read_measurements,
)
from notes_service.domain.ask.question import (
    MAX_HISTORY_TURNS,
    MAX_QUESTION_LENGTH,
    AskQuestion,
    normalise_history,
)
from notes_service.domain.ask.text import Section, sections_from_html, terms
from notes_service.domain.ask.topics import (
    TOPICS,
    Topic,
    TopicDefinition,
    classify,
    label_for,
    priority_for,
    scores,
)

__all__ = [
    "MAX_CAVEATS",
    "MAX_CITATIONS_PER_FINDING",
    "MAX_EVIDENCE_ITEMS",
    "MAX_EXCERPT_LENGTH",
    "MAX_FINDINGS",
    "MAX_HISTORY_TURNS",
    "MAX_PROVIDER_EXCERPT_LENGTH",
    "MAX_QUESTION_LENGTH",
    "TOPICS",
    "AdvisoryState",
    "AnswerMode",
    "AskAnswer",
    "AskDiagnostics",
    "AskQuestion",
    "Citation",
    "Conflict",
    "ConflictKind",
    "EvidenceItem",
    "Excerpt",
    "Finding",
    "FindingStatus",
    "Measurement",
    "ProviderDisclosure",
    "Section",
    "Source",
    "Topic",
    "TopicDefinition",
    "Trust",
    "classify",
    "find_conflicts",
    "label_for",
    "normalise_history",
    "priority_for",
    "read_measurements",
    "scores",
    "sections_from_html",
    "select_excerpt",
    "terms",
    "terms_for_note",
    "truncate_on_boundary",
]
