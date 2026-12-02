"""The default answer composer: deterministic, offline, and auditable.

This is the composer a deployment gets unless it wires another one. It makes no
external call, so the Ask experience works with the stub judgment provider, with
no network, and in a test — which is what makes it a safe baseline rather than a
fallback.

Its output is built from three things, and only three things:

* the excerpts it was handed (quoted verbatim, with their provenance),
* arithmetic over those excerpts (how many sources support a theme, how recent
  they are, whether they contradict each other), and
* fixed connective wording in this file.

There is no template that asserts a fact the evidence did not state. A finding's
summary is a quotation list, not a paraphrase, because a paraphrase is where a
composer starts inventing. The judgement — "this is the most significant item" —
is expressed as a *ranking rationale* that names the measurements behind it, so a
reader can disagree with the ranking without having to doubt the facts.

Ordering is by evidence strength, not by the catalogue's order. The catalogue
order breaks ties, and the rationale says which of the two decided the position.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from notes_service.application.ports.answer_composition import (
    ComposedAnswer,
    CompositionBrief,
    EvidenceRef,
)
from notes_service.domain.ask.answer import (
    MAX_CAVEAT_LENGTH,
    MAX_CAVEATS,
    MAX_FINDINGS,
    Citation,
    Finding,
    FindingStatus,
)
from notes_service.domain.ask.evidence import MAX_CITATIONS_PER_FINDING
from notes_service.domain.ask.metrics import Conflict, ConflictKind
from notes_service.domain.ask.topics import Topic, classify, label_for, priority_for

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
_OPEN_MARKERS = (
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
_MAX_CONFIDENCE = 0.9
_MIN_CONFIDENCE = 0.05


@dataclass(frozen=True, slots=True)
class _Group:
    topic: Topic
    refs: tuple[EvidenceRef, ...]
    confidence: float
    newest: datetime
    status: FindingStatus
    conflicts: tuple[Conflict, ...]

    @property
    def strength(self) -> float:
        """Evidence breadth as a *dampener* on confidence, never a substitute for it.

        Breadth multiplies rather than adds. An added breadth term let six notes
        that merely mention a subject outrank two that document a specific open gap,
        which reads as "more sources means more important" — the opposite of what a
        reader wants from a prioritised list.
        """
        breadth = min(1.0, (len(self.refs) - 1) / 3)
        return round(self.confidence * (0.75 + 0.25 * breadth), 4)


class DeterministicAnswerComposer:
    """Composes a prioritised, quoted answer from an authorized evidence set."""

    name = "deterministic"

    def compose(self, brief: CompositionBrief) -> ComposedAnswer:
        if not brief.evidence:
            return ComposedAnswer(
                headline=(
                    "I could not find anything in the notes you can read that addresses "
                    "this question."
                ),
                findings=(),
                caveats=(
                    "No note you can currently read matched the question, so no answer was "
                    "composed. Notes you cannot read are not searched and are not counted here.",
                ),
            )

        groups = self._group(brief)
        if not groups:
            return ComposedAnswer(
                headline=(
                    "I found notes you can read that match the question, but they do not "
                    "support a citable finding."
                ),
                findings=(),
                caveats=(
                    "Evidence was retrieved but could not be grouped under a theme with a "
                    "quotable passage, so no finding is presented.",
                ),
            )

        ordered = sorted(
            groups,
            key=lambda group: (
                self._asked_first(group.topic, brief.question),
                -group.strength,
                priority_for(group.topic),
            ),
        )[:MAX_FINDINGS]
        findings = tuple(
            self._finding(group, position=index + 1, brief=brief)
            for index, group in enumerate(ordered)
        )
        return ComposedAnswer(
            headline=self._headline(findings),
            findings=findings,
            caveats=self._answer_caveats(findings=findings, brief=brief),
        )

    # -- grouping ---------------------------------------------------------

    @staticmethod
    def _asked_first(topic: Topic, question: str) -> int:
        """Whether ``topic`` is the theme the question itself names (0) or not (1).

        A follow-up like "which team owns the observability work?" must lead with
        observability even when the conversation history has pulled in themes with
        more sources behind them: the reader asked about one thing. A question that
        names no theme (the showcase survey, "what is at risk?") leaves the order
        untouched, so this cannot reorder a broad answer.
        """
        named = classify(question)
        return 0 if named is not Topic.OTHER and topic is named else 1

    def _group(self, brief: CompositionBrief) -> list[_Group]:
        by_topic: dict[Topic, list[EvidenceRef]] = {}
        for ref in brief.evidence:
            by_topic.setdefault(ref.item.topic, []).append(ref)

        conflicts_by_topic = {entry.topic: entry.conflicts for entry in brief.conflicts}

        groups: list[_Group] = []
        for topic, refs in by_topic.items():
            ordered = tuple(sorted(refs, key=lambda ref: (-self._rank(ref), ref.source_id)))
            newest = max(ref.item.updated_at for ref in ordered)
            conflicts = conflicts_by_topic.get(topic, ())
            status = self._status(ordered, conflicts=conflicts, now=brief.now, newest=newest)
            confidence = self._confidence(
                ordered, status=status, newest=newest, now=brief.now, brief=brief
            )
            groups.append(
                _Group(
                    topic=topic,
                    refs=ordered,
                    confidence=confidence,
                    newest=newest,
                    status=status,
                    conflicts=conflicts,
                )
            )

        # ``OTHER`` is not a theme. It is kept only when it is the *only* thing the
        # evidence supports, because presenting an unthemed bucket beside named
        # themes invites a reader to compare them as if they were peers.
        if len(groups) > 1:
            groups = [group for group in groups if group.topic is not Topic.OTHER]
        return groups

    def _rank(self, ref: EvidenceRef) -> float:
        item = ref.item
        advisory = item.advisory_score if item.advisory_score is not None else item.relevance
        return round(0.55 * item.relevance + 0.45 * advisory, 4)

    def _status(
        self,
        refs: tuple[EvidenceRef, ...],
        *,
        conflicts: tuple[Conflict, ...],
        now: datetime,
        newest: datetime,
    ) -> FindingStatus:
        if conflicts:
            return FindingStatus.CONFLICTING
        if _age_days(newest, now) > STALE_AFTER_DAYS:
            return FindingStatus.STALE
        # The section label is part of the passage a reader sees ("Open questions
        # for Legal" says something the body alone may not), and it is the note
        # author's own words, so reading it is still quoting the source.
        haystack = " ".join(f"{ref.item.section or ''} {ref.item.excerpt}".lower() for ref in refs)
        if any(marker in haystack for marker in _OPEN_MARKERS):
            return FindingStatus.DOCUMENTED_OPEN
        return FindingStatus.UNKNOWN

    def _confidence(
        self,
        refs: tuple[EvidenceRef, ...],
        *,
        status: FindingStatus,
        newest: datetime,
        now: datetime,
        brief: CompositionBrief,
    ) -> float:
        breadth = min(1.0, (len(refs) - 1) / 3)
        relevance = sum(ref.item.relevance for ref in refs) / len(refs)
        recency = max(0.0, 1.0 - _age_days(newest, now) / 120.0)
        advisories = [
            ref.item.advisory_score for ref in refs if ref.item.advisory_score is not None
        ]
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
        return round(max(_MIN_CONFIDENCE, min(_MAX_CONFIDENCE, confidence)), 2)

    # -- rendering --------------------------------------------------------

    def _finding(self, group: _Group, *, position: int, brief: CompositionBrief) -> Finding:
        citations = tuple(
            Citation(source_id=ref.source_id, quote=ref.item.excerpt)
            for ref in group.refs[:MAX_CITATIONS_PER_FINDING]
        )
        return Finding(
            priority=position,
            topic=group.topic,
            title=label_for(group.topic),
            summary=self._summary(group, now=brief.now),
            status=group.status,
            confidence=group.confidence,
            rationale=self._rationale(group, position=position, brief=brief),
            citations=citations,
            caveats=self._finding_caveats(group, brief=brief),
        )

    def _summary(self, group: _Group, *, now: datetime) -> str:
        """A short, computed statement — not a paraphrase, and not a quote dump.

        The full quotations live in the citations, where the reader can expand them
        next to the note they came from. Repeating them here made the summary the
        longest part of the answer while adding nothing checkable, so it states only
        what the application counted plus the single most relevant sentence.
        """
        count = len(group.refs)
        cited = min(count, MAX_CITATIONS_PER_FINDING)
        parts = [
            f"{_note_count(count)} you can read {_support_verb(count)} this; "
            f"the most recent is {_age_phrase(group.newest, now)}."
        ]
        top = group.refs[0].item
        parts.append(
            f"Most directly: \u201c{_clip(top.excerpt, 200)}\u201d ({top.citation_label})."
        )
        if count > cited:
            parts.append(f"{count - cited} further note(s) support it but are not quoted here.")
        return " ".join(parts)

    def _rationale(self, group: _Group, *, position: int, brief: CompositionBrief) -> str:
        advisory = (
            "a judgment service scored its relevance"
            if any(ref.item.has_advisory for ref in group.refs)
            else (
                "no judgment-service opinion was available, so it is ranked on term "
                "overlap and recency"
            )
        )
        count = len(group.refs)
        return (
            f"Ranked {position}: {_note_count(count)} {_support_verb(count)} it, "
            f"the newest is {_age_phrase(group.newest, brief.now)}, and {advisory}."
        )

    def _finding_caveats(self, group: _Group, *, brief: CompositionBrief) -> tuple[str, ...]:
        caveats: list[str] = [_conflict_caveat(conflict) for conflict in group.conflicts]
        age = _age_days(group.newest, brief.now)
        if age > STALE_AFTER_DAYS:
            caveats.append(
                f"The most recent source here is {age} days old, so it describes the "
                "position when it was written, not necessarily today's."
            )
        if group.status is FindingStatus.UNKNOWN:
            caveats.append(
                "The sources describe this area but do not say whether the work is still "
                "open, so its current status is unknown."
            )
        return tuple(caveats[:MAX_CAVEATS])

    def _answer_caveats(
        self, *, findings: tuple[Finding, ...], brief: CompositionBrief
    ) -> tuple[str, ...]:
        caveats: list[str] = [
            "These are documented statements from notes you can read. They are not a "
            "live issue-tracker status, and no owner or due date is inferred from them.",
        ]
        if not brief.advisory_available:
            caveats.append(
                "No judgment-service opinion was applied to this answer; it was ranked by "
                "the application's deterministic rules alone."
            )
        contested = [finding for finding in findings if finding.status is FindingStatus.CONFLICTING]
        if contested:
            caveats.append(
                f"{len(contested)} finding(s) rest on sources that disagree; each says where."
            )
        single = [finding for finding in findings if len(finding.citations) == 1]
        if single:
            caveats.append(
                f"{len(single)} finding(s) rest on a single source and should be treated as "
                "a lead to verify, not a settled conclusion."
            )
        return tuple(caveats[:MAX_CAVEATS])

    def _headline(self, findings: tuple[Finding, ...]) -> str:
        lead = findings[0]
        source_total = len(
            {citation.source_id for finding in findings for citation in finding.citations}
        )
        if len(findings) == 1:
            return (
                f"The strongest documented item is \u201c{lead.title}\u201d, supported by "
                f"{_note_count(source_total)} you can read."
            )
        second = findings[1]
        return (
            f"{len(findings)} documented themes stand out across {_note_count(source_total)} "
            f"you can read. The strongest is \u201c{lead.title}\u201d, followed by "
            f"\u201c{second.title}\u201d. Every claim below cites the note it came from."
        )


def _conflict_caveat(conflict: Conflict) -> str:
    if conflict.kind is ConflictKind.MISATTRIBUTED:
        # Deduplicate by (direction, value): one note can state the same figure
        # twice, and repeating it makes the caveat look like more sources than it
        # has. Order is first appearance, so the caveat reads in the order the
        # evidence was ranked.
        seen: dict[tuple[str | None, float], None] = {}
        for reading in conflict.readings:
            seen.setdefault((reading.direction, reading.value_ms), None)
        readings = "; ".join(
            f"{value:g} ms attributed to {direction or 'an unnamed path'}"
            for direction, value in seen
        )
        directions = [direction for direction, _ in seen if direction is not None]
        text = (
            f"The same {conflict.percentile} figure is attributed to "
            f"{_join_words(directions)} in different notes ({readings}). Treat the number "
            "as measuring whichever path its source names."
        )
    else:
        readings = "; ".join(
            f"{reading.value_ms:g} ms ({reading.environment or 'environment not stated'}, "
            f"in {_clip(reading.quote, 70)})"
            for reading in conflict.readings
        )
        text = (
            f"Sources give different {conflict.percentile} values for the same measurement: "
            f"{readings}."
        )
    return _clip(text, MAX_CAVEAT_LENGTH)


def _join_words(words: list[str]) -> str:
    if not words:
        return "several paths"
    if len(words) == 1:
        return words[0]
    return f"{', '.join(words[:-1])} and {words[-1]}"


def _clip(text: str, limit: int) -> str:
    """Bound a sentence, marking the cut so it is not read as complete."""
    if len(text) <= limit:
        return text
    window = text[: limit - 1]
    space = window.rfind(" ")
    if space > 0:
        window = window[:space]
    return window.rstrip(" ,;:-") + "\u2026"


def _age_days(when: datetime, now: datetime) -> int:
    return max(0, int((now - when).total_seconds() // 86_400))


def _age_phrase(when: datetime, now: datetime) -> str:
    days = _age_days(when, now)
    if days == 0:
        return "updated today"
    if days == 1:
        return "updated 1 day ago"
    return f"updated {days} days ago"


def _support_verb(count: int) -> str:
    return "supports" if count == 1 else "support"


def _note_count(count: int) -> str:
    return "1 note" if count == 1 else f"{count} notes"


__all__ = ["STALE_AFTER_DAYS", "DeterministicAnswerComposer"]
