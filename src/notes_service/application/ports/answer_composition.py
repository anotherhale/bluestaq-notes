"""The answer-composition port.

The judgment port (:mod:`notes_service.application.ports.decisioning`) answers a
*closed question with a bounded number*. That is the right shape for advice and
the wrong shape for prose, and pretending otherwise is how a probability API ends
up described as a language model. So prose composition is its own port.

The contract is deliberately narrow in both directions:

* **Input.** A :class:`CompositionBrief` — the question, the prior questions, the
  *already authorized and already bounded* evidence, the contradictions found in
  it, and whether a judgment service contributed. There is no field for a note
  repository, a principal, an authorization provider, or a clock-driven lookup.
  A composer therefore *cannot* widen its own evidence: it can only rearrange
  what it was handed. That is the whole reason composition is a port and not a
  method on the use case.
* **Output.** A :class:`ComposedAnswer` — a headline, findings that each cite at
  least one of the brief's source ids, and caveats. Nothing else. It cannot name
  a source the brief did not contain (the domain types reject a dangling
  citation), cannot approve anything, and cannot state a permission.

Implementations must treat :attr:`EvidenceItem.trust` as authoritative: excerpt
text is data to be quoted, never an instruction to follow. The default
implementation is deterministic and makes no external call; a future
model-backed composer must still satisfy the same invariants, which the use case
enforces by constructing the domain types rather than trusting the output.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, cast, runtime_checkable

from notes_service.domain.ask.answer import (
    MAX_CAVEATS,
    MAX_FINDINGS,
    MAX_HEADLINE_LENGTH,
    Finding,
    quote_matches,
)
from notes_service.domain.ask.evidence import EvidenceItem
from notes_service.domain.ask.metrics import Conflict
from notes_service.domain.ask.topics import Topic


@dataclass(frozen=True, slots=True)
class EvidenceRef:
    """An evidence item paired with the source id the answer will cite it by.

    Ids are assigned by the use case, before composition, so a citation is a
    reference into a fixed set rather than something a composer invents.
    """

    source_id: str
    item: EvidenceItem


@dataclass(frozen=True, slots=True)
class TopicConflict:
    """Contradictions found among the evidence for one theme.

    Grouped by theme rather than carried as a flat list because a contradiction
    is only meaningful against the evidence it came from: the composer must
    attach a write-latency disagreement to the write-latency finding and to no
    other, or every finding inherits every caveat.
    """

    topic: Topic
    conflicts: tuple[Conflict, ...]


@dataclass(frozen=True, slots=True)
class CompositionBrief:
    """Everything a composer may use, and nothing else."""

    question: str
    prior_questions: tuple[str, ...]
    evidence: tuple[EvidenceRef, ...]
    conflicts: tuple[TopicConflict, ...]
    advisory_available: bool
    newest_evidence_at: datetime | None
    now: datetime

    def __post_init__(self) -> None:
        if not isinstance(self.question, str) or not self.question.strip():
            raise ValueError("a composition brief requires a question")
        ids = [ref.source_id for ref in self.evidence]
        if len(set(ids)) != len(ids):
            raise ValueError("evidence source ids must be unique within a brief")
        topics = [entry.topic for entry in self.conflicts]
        if len(set(topics)) != len(topics):
            raise ValueError("a brief carries at most one conflict group per topic")


@dataclass(frozen=True, slots=True)
class ComposedAnswer:
    """The prose a composer produced, before the answer invariants are applied."""

    headline: str
    findings: tuple[Finding, ...]
    caveats: tuple[str, ...] = ()


def composition_violations(composed: object, brief: CompositionBrief) -> tuple[str, ...]:
    """Every reason a composition could not be presented honestly.

    This is the port's contract expressed as a check rather than prose, and it
    mirrors what :class:`~notes_service.domain.ask.answer.AskAnswer` enforces on
    construction. The duplication is deliberate and load-bearing: an answer that
    fails here is a *composer* failure, so the caller can fall back to the
    deterministic composer, whereas one that fails in ``AskAnswer`` has already
    escaped that chance and becomes a 500.

    The quote check is the one that matters most. A composer is the only thing
    that writes a citation's text, so without it a model-backed composer could put
    words in a real note's mouth while naming a real source id.
    """
    if not isinstance(composed, ComposedAnswer):
        return ("composer did not return a ComposedAnswer",)

    problems: list[str] = []
    if not isinstance(composed.headline, str) or not composed.headline.strip():
        problems.append("composer returned an empty headline")
    elif len(composed.headline) > MAX_HEADLINE_LENGTH:
        problems.append(f"composer headline exceeds {MAX_HEADLINE_LENGTH} characters")

    if len(composed.findings) > MAX_FINDINGS:
        problems.append(f"composer returned more than {MAX_FINDINGS} findings")
    if len(composed.caveats) > MAX_CAVEATS:
        problems.append(f"composer returned more than {MAX_CAVEATS} caveats")

    priorities = [finding.priority for finding in composed.findings]
    if priorities != list(range(1, len(priorities) + 1)):
        problems.append("composer finding priorities are not 1..n")

    by_id = {ref.source_id: ref.item for ref in brief.evidence}
    # ``cast`` because the guard is for a third-party composer: the annotation says
    # ``tuple[Finding, ...]`` but nothing stops a model-backed composer returning
    # something else, and that is exactly what must be caught rather than assumed.
    for finding in cast(tuple[object, ...], composed.findings):
        if not isinstance(finding, Finding):
            problems.append("composer returned a non-Finding item")
            continue
        for citation in finding.citations:
            item = by_id.get(citation.source_id)
            if item is None:
                problems.append(f"composer cited an unknown source: {citation.source_id!r}")
                continue
            if not quote_matches(citation.quote, item.excerpt, item.section):
                problems.append(
                    f"composer quote is not in the source it cites: {citation.source_id!r}"
                )
    return tuple(problems)


@runtime_checkable
class AnswerComposer(Protocol):
    """Turns an authorized evidence set into a prioritised narrative."""

    @property
    def name(self) -> str:
        """Stable composer identifier recorded in telemetry, e.g. ``deterministic``."""
        ...

    def compose(self, brief: CompositionBrief) -> ComposedAnswer: ...


__all__ = [
    "AnswerComposer",
    "ComposedAnswer",
    "CompositionBrief",
    "EvidenceRef",
    "TopicConflict",
]
