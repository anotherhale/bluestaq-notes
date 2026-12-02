"""The closed catalogue of themes an answer may be organised under.

A finding needs a subject. Asking a model to invent one would make the structure
of the answer a model output, and the structure is what a reader uses to decide
whether the answer is plausible at all. So the subjects are a fixed, reviewable
list in code, each with the vocabulary that marks it.

Three consequences are deliberate:

* **The catalogue is closed.** An answer can only be organised under a theme
  somebody wrote down and reviewed. A new theme is a code change, exactly like a
  new decision kind.
* **Classification is deterministic and explainable.** A section scores one point
  per distinct catalogue phrase it contains. The same text always lands in the
  same theme, and a test can state why.
* **Order is priority.** The catalogue order is the product's default ranking
  when evidence strength ties, so "which of two equally supported themes comes
  first" is a decision made here rather than by a model's tie-breaking.

``OTHER`` is the honest bucket for evidence that matches the question but no
known theme. It is not a theme: it is the absence of one, and the composer uses
that fact to lower its confidence rather than to pretend it has a subject.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum


class Topic(StrEnum):
    """The themes an answer may be organised under."""

    MIGRATION_CLOSURE = "migration_closure"
    WRITE_PERFORMANCE = "write_performance"
    OBSERVABILITY = "observability"
    SECURITY_RETENTION = "security_retention"
    OTHER = "other"


@dataclass(frozen=True, slots=True)
class TopicDefinition:
    """A theme, its human label, and the phrases that mark it.

    Phrases are matched on word boundaries against lowercased text. A phrase is
    counted once however often it occurs: repetition in one note is emphasis, not
    a second source, and letting it score twice would let a single document
    outrank a theme supported by several.
    """

    topic: Topic
    label: str
    phrases: tuple[str, ...]

    def matches(self, text: str) -> int:
        """How many distinct catalogue phrases ``text`` contains."""
        haystack = text.lower()
        return sum(1 for phrase in self.phrases if _phrase_pattern(phrase).search(haystack))


#: Compiled phrase patterns, cached because the catalogue is fixed for the life of
#: the process. A ``re.Pattern`` is immutable and thread-safe, so sharing one is
#: safe; compiling per call would re-do the same work on every question.
_PATTERNS: dict[str, re.Pattern[str]] = {}


def _phrase_pattern(phrase: str) -> re.Pattern[str]:
    pattern = _PATTERNS.get(phrase)
    if pattern is None:
        # Boundaries are expressed as "not another word character" rather than
        # ``\b`` so a phrase that ends in punctuation-free text still matches
        # next to a hyphen or a digit, e.g. "p95" in "p95=380ms".
        pattern = re.compile(rf"(?<![a-z0-9]){re.escape(phrase)}(?![a-z0-9])")
        _PATTERNS[phrase] = pattern
    return pattern


#: Catalogue order is priority order. See the module docstring: ties are broken
#: here, not by a provider.
TOPICS: tuple[TopicDefinition, ...] = (
    TopicDefinition(
        topic=Topic.MIGRATION_CLOSURE,
        label="Legacy note-store migration closure",
        phrases=(
            "migration",
            "migrate",
            "decommission",
            "backfill",
            "checksum",
            "cutover",
            "dual-write",
            "legacy note store",
            "legacy store",
            "read-only window",
            "attachment scope",
            "attachments",
        ),
    ),
    TopicDefinition(
        topic=Topic.WRITE_PERFORMANCE,
        label="Write-path performance against target",
        phrases=(
            "p95",
            "p99",
            "latency",
            "throughput",
            "write path",
            "permission join",
            "slow query",
            "load test",
            "connection pool",
            "index-starved",
            "missed",
        ),
    ),
    TopicDefinition(
        topic=Topic.OBSERVABILITY,
        label="Observability gaps",
        phrases=(
            "observability",
            "tracing",
            "trace",
            "span",
            "spans",
            "telemetry",
            "error budget",
            "deploy marker",
            "per-tenant",
            "blind spot",
            "client-side",
            "beacon",
            "alert",
            "structured log",
        ),
    ),
    TopicDefinition(
        topic=Topic.SECURITY_RETENTION,
        label="Security and retention decisions",
        phrases=(
            "retention",
            "legal",
            "gdpr",
            "session lifetime",
            "demo identity",
            "sign-off",
            "audit window",
            "personal data",
            "backup",
            "account closure",
            "soc 2",
            "audit trail",
        ),
    ),
)

_BY_TOPIC: dict[Topic, TopicDefinition] = {definition.topic: definition for definition in TOPICS}
_PRIORITY: dict[Topic, int] = {
    definition.topic: index for index, definition in enumerate(TOPICS, start=1)
}

#: ``OTHER`` is last by definition: it is not a theme, so it can never outrank one.
OTHER_PRIORITY = len(TOPICS) + 1


def label_for(topic: Topic) -> str:
    """The human-readable label for a theme."""
    if topic is Topic.OTHER:
        return "Other relevant notes"
    return _BY_TOPIC[topic].label


def priority_for(topic: Topic) -> int:
    """The catalogue position of a theme; lower ranks first."""
    return _PRIORITY.get(topic, OTHER_PRIORITY)


def classify(text: str) -> Topic:
    """The best-supported theme for ``text``, or :attr:`Topic.OTHER`."""
    if not isinstance(text, str) or not text:
        return Topic.OTHER
    best = Topic.OTHER
    best_score = 0
    for definition in TOPICS:
        score = definition.matches(text)
        # ``>`` keeps catalogue order on a tie, which is the documented rule.
        if score > best_score:
            best = definition.topic
            best_score = score
    return best


def scores(text: str) -> tuple[tuple[Topic, int], ...]:
    """Every theme's match count, strongest first, ties in catalogue order.

    Exposed for diagnostics and tests: an answer that organises evidence under a
    theme should be able to say *why* that theme won.
    """
    counted = [(definition.topic, definition.matches(text)) for definition in TOPICS]
    return tuple(sorted(counted, key=lambda item: (-item[1], priority_for(item[0]))))


def best_score(text: str) -> int:
    """How strongly ``text`` matches *any* theme, ignoring which one.

    Used as a section-scoring signal when a question is a survey: the passage
    worth quoting is the one that best evidences a theme, not necessarily the one
    that repeats the question's words.
    """
    return max((definition.matches(text) for definition in TOPICS), default=0)


def matches_for(topic: Topic, text: str) -> int:
    """How strongly ``text`` matches one specific theme.

    Used to score sections *for the theme the note was classified into*, so a
    survey quotes the paragraph about that theme rather than whichever paragraph
    happens to mention a different one.
    """
    definition = _BY_TOPIC.get(topic)
    return definition.matches(text) if definition is not None else 0


__all__ = [
    "OTHER_PRIORITY",
    "TOPICS",
    "Topic",
    "TopicDefinition",
    "best_score",
    "classify",
    "label_for",
    "matches_for",
    "priority_for",
    "scores",
]
