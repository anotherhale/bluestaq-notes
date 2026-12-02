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
from typing import Protocol, runtime_checkable

from notes_service.domain.ask.answer import Finding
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
