"""The application's own reading of an evidence set: status, confidence, rank.

These are the facts a composer must not be free to invent. Status ("does the
evidence say this work is finished?") and confidence ("how much does the
evidence support this?") are established by fixed rules over the authorized
evidence, so that a deterministic composer and a model-backed one produce the
*same* status and confidence for the same sources.

That separation is the point of this module. A model is good at wording and
grouping and bad at knowing whether "we met the target" means the work is done;
letting it write the prose while the application writes the status keeps the
honesty guarantee structural instead of prompt-dependent.
"""

from __future__ import annotations

from datetime import datetime

from notes_service.application.ports.answer_composition import CompositionBrief, EvidenceRef
from notes_service.domain.ask.answer import FindingStatus
from notes_service.domain.ask.metrics import Conflict

#: A source older than this may describe a world that has moved on. Thirty days
#: is a month of engineering: long enough that "documented open" stops being a
#: safe present tense, short enough that a quarterly document is not automatically
#: dismissed.
STALE_AFTER_DAYS = 30

#: Wording that marks work as *not finished*. Deliberately a fixed list: a model
#: deciding whether a paragraph "sounds open" is exactly the inference the product
#: must not present as a source fact.
#:
#: Every entry asserts non-completion on its own. Bare nouns were removed after
#: review: "target" and "risk" are not markers of anything, so "We met the target
#: and closed the risk" was being reported to the reader as "Documented open" —
#: the precise overstatement this feature exists to prevent.
OPEN_MARKERS = (
    "not reviewed",
    "not yet",
    "not met",
    "not started",
    "not starting",
    "in progress",
    "remaining work",
    "remains open",
    "still open",
    "remains unresolved",
    "unresolved",
    "missed the target",
    "missed its target",
    "misses the target",
    "misses its target",
    "behind target",
    "below target",
    "target not met",
    "at risk",
    "blind spot",
    "open question",
    "open questions",
    "pending",
    "needs sign-off",
    "needs a decision",
    "needs decision",
    "decision needed",
    "draft for review",
    "before we",
    "scoped for",
    "to do",
    "blocked",
    "observability gap",
    "revisit",
)

#: Confidence is bounded well below certainty on purpose. A note is a snapshot of
#: somebody's understanding on the day they wrote it; no arithmetic over snapshots
#: earns 1.0.
MAX_CONFIDENCE = 0.9
MIN_CONFIDENCE = 0.05


def age_days(when: datetime, now: datetime) -> int:
    """Whole days between two timestamps, never negative."""
    return max(0, int((now - when).total_seconds() // 86_400))


def rank_of(ref: EvidenceRef) -> float:
    """How strongly one source should lead: relevance, nudged by an advisory score.

    The advisory weight is under half so a judgment service can reorder close
    calls without being able to promote a barely-relevant note over a direct one.
    """
    item = ref.item
    advisory = item.advisory_score if item.advisory_score is not None else item.relevance
    return round(0.55 * item.relevance + 0.45 * advisory, 4)


def status_for(
    refs: tuple[EvidenceRef, ...],
    *,
    conflicts: tuple[Conflict, ...],
    now: datetime,
    newest: datetime,
) -> FindingStatus:
    """What the evidence supports saying about the *current* state of the work."""
    if conflicts:
        return FindingStatus.CONFLICTING
    if age_days(newest, now) > STALE_AFTER_DAYS:
        return FindingStatus.STALE
    # The section label is part of the passage a reader sees ("Open questions
    # for Legal" says something the body alone may not), and it is the note
    # author's own words, so reading it is still quoting the source.
    haystack = " ".join(f"{ref.item.section or ''} {ref.item.excerpt}".lower() for ref in refs)
    if any(marker in haystack for marker in OPEN_MARKERS):
        return FindingStatus.DOCUMENTED_OPEN
    return FindingStatus.UNKNOWN


def confidence_for(
    refs: tuple[EvidenceRef, ...],
    *,
    status: FindingStatus,
    newest: datetime,
    now: datetime,
    brief: CompositionBrief,
) -> float:
    """How much the evidence supports a finding, on a bounded scale."""
    breadth = min(1.0, (len(refs) - 1) / 3)
    relevance = sum(ref.item.relevance for ref in refs) / len(refs)
    recency = max(0.0, 1.0 - age_days(newest, now) / 120.0)
    advisories = [ref.item.advisory_score for ref in refs if ref.item.advisory_score is not None]
    advisory = sum(advisories) / len(advisories) if advisories else 0.0

    confidence = 0.30 + 0.25 * breadth + 0.20 * relevance + 0.15 * recency + 0.10 * advisory
    if status is FindingStatus.CONFLICTING:
        # A contradiction caps confidence: the reader must resolve it, so the
        # answer must not look more certain than the evidence allows.
        confidence = min(confidence, 0.55)
    elif status is FindingStatus.STALE:
        confidence = min(confidence, 0.65)
    elif status is FindingStatus.UNKNOWN:
        confidence = min(confidence, 0.5)
    if not brief.advisory_available:
        # No second opinion is not evidence against the finding, so this is a
        # small penalty rather than a disqualification.
        confidence -= 0.05
    return round(max(MIN_CONFIDENCE, min(MAX_CONFIDENCE, confidence)), 2)


__all__ = [
    "MAX_CONFIDENCE",
    "MIN_CONFIDENCE",
    "OPEN_MARKERS",
    "STALE_AFTER_DAYS",
    "age_days",
    "confidence_for",
    "rank_of",
    "status_for",
]
