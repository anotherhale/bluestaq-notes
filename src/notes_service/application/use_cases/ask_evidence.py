"""Evidence discovery: which notes may inform an answer, and which may not.

This is the security boundary of Ask Bluestaq, so it is a separate, separately
tested collaborator rather than a private method of the use case.

Three rules, in order, and each one is load-bearing:

1. **The repository decides what exists.** Candidates come from
   :meth:`NoteRepository.list_accessible`, the same query the note list uses. It
   is filtered by the caller's own id in SQL, so an unauthorized note is not
   merely dropped later — it is never loaded.
2. **The authorization provider decides what may be read.** Every candidate is
   put through ``authorization.decide(READ)``, the same policy path as
   ``GET /notes/{id}``. This is deliberate duplication: the repository query is an
   optimisation and a policy implementation is the rule, and a future change to
   either must not be able to widen the other silently. A note that fails here is
   skipped with no error and no count in the response.
3. **The caller's words decide what is relevant.** Term overlap is arithmetic over
   the caller's question and the note's own text. No model, no ranking service, and
   no role or title is consulted — a job title is not a permission and is not a
   relevance signal either.

What is *not* here is just as deliberate: no `owner_id` filter, no folder walk, no
"shared with me" shortcut. Shared notes are eligible precisely because the
authorization provider says so, and private notes stay invisible because it says
no.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from functools import partial

from notes_service.application.ports.answer_composition import TopicConflict
from notes_service.application.ports.authorization import AuthorizationProvider
from notes_service.application.ports.clock import Clock
from notes_service.application.ports.repositories import UnitOfWork
from notes_service.application.use_cases.base import UnitOfWorkFactory, UseCase
from notes_service.domain.ask.evidence import MAX_EVIDENCE_ITEMS, EvidenceItem
from notes_service.domain.ask.excerpt import select_excerpt, terms_for_note
from notes_service.domain.ask.intent import is_survey
from notes_service.domain.ask.metrics import find_conflicts, read_measurements
from notes_service.domain.ask.text import Section, sections_from_html
from notes_service.domain.ask.topics import Topic, classify, matches_for
from notes_service.domain.identity.principal import Principal
from notes_service.domain.identity.value_objects import UserId
from notes_service.domain.notes.note import Note

#: How many of the caller's newest notes are examined per question.
#:
#: Bounded because an unbounded scan is a cheap denial of service, and
#: newest-first because an answer about "current" work should prefer recent
#: evidence. When the scan is truncated the result says so, and the answer
#: carries that fact rather than implying the whole corpus was searched.
MAX_SCAN_LIMIT = 200

#: A note must share at least this many question terms to be considered. One is
#: enough: a single distinctive term ("observability") is a strong signal, and
#: raising the floor would silently drop a one-word follow-up.
MIN_TERM_HITS = 1

#: How many catalogue phrases a note must match before a survey treats it as
#: documenting that theme. One phrase is a passing mention ("the release checklist
#: says to check p95"); two is a subject.
MIN_TOPIC_SCORE = 2

#: How many catalogue phrases a passage must match to count as fully evidencing a
#: theme. Three is a low bar on purpose: a note that names a theme three times is
#: about that theme, and requiring more would rank by verbosity.
FULL_TOPIC_EVIDENCE = 3.0

#: How much of a note's own text is classified. Bounded so a pathological document
#: cannot make classification cost more than the retrieval it is part of.
MAX_CLASSIFICATION_CHARS = 8_000

#: How much a prior turn's terms count relative to the current question's. A
#: follow-up like "and who owns that?" carries almost no terms of its own, so the
#: conversation has to supply context — but it must never outweigh the question.
PRIOR_TURN_WEIGHT = 0.5


@dataclass(frozen=True, slots=True)
class DiscoveryResult:
    """Authorized evidence, the contradictions in it, and how it was found.

    ``candidate_count`` is how many of the caller's own accessible notes were
    examined; ``authorized_count`` is how many of those the policy allowed. They
    differ only if the two layers disagree, which is a defect worth seeing — so
    the numbers are carried rather than collapsed into one.
    """

    evidence: tuple[EvidenceItem, ...]
    conflicts: tuple[TopicConflict, ...]
    candidate_count: int
    authorized_count: int
    scan_truncated: bool


class EvidenceDiscovery(UseCase):
    """Turns a question into a bounded set of authorized, quoted evidence.

    A ``UseCase`` rather than a free function so that the readability question is
    answered by the shared helper, not by a second copy of the policy call. It
    takes a ``uow`` per call instead of opening one: the caller owns the
    transaction, and discovery must finish before any provider is asked.
    """

    def __init__(
        self,
        *,
        uow_factory: UnitOfWorkFactory,
        authorization: AuthorizationProvider,
        clock: Clock,
        max_scan: int = MAX_SCAN_LIMIT,
        evidence_limit: int = MAX_EVIDENCE_ITEMS,
    ) -> None:
        super().__init__(uow_factory=uow_factory, authorization=authorization, clock=clock)
        if max_scan < 1:
            raise ValueError("max_scan must be positive")
        if not 1 <= evidence_limit <= MAX_EVIDENCE_ITEMS:
            raise ValueError(f"evidence_limit must be between 1 and {MAX_EVIDENCE_ITEMS}")
        self._max_scan = max_scan
        self._evidence_limit = evidence_limit

    def discover(
        self,
        uow: UnitOfWork,
        *,
        principal: Principal,
        question: str,
        query_terms: frozenset[str],
        prior_terms: frozenset[str] = frozenset(),
    ) -> DiscoveryResult:
        survey = is_survey(question)
        # Team grants are resolved from current membership once per question and
        # fed to both the candidate query and the read decision. Without this an
        # authorized team member's team-shared note is never a candidate (a
        # false negative), and even a candidate would fail the policy because
        # ``Note.active_team_ids`` was never hydrated.
        active_team_ids = self._active_team_ids(uow, principal)
        candidates = uow.notes.list_accessible(
            principal.user_id,
            limit=self._max_scan + 1,
            offset=0,
            sort="-updated_at",
            view="all",
            team_ids=active_team_ids,
        )
        truncated = len(candidates) > self._max_scan
        if truncated:
            candidates = candidates[: self._max_scan]

        authorized: list[Note] = []
        for note in candidates:
            if self._can_read_note(
                uow=uow,
                principal=principal,
                note=note,
                active_team_ids=active_team_ids,
            ):
                authorized.append(note)

        owners: dict[UserId, str] = {}
        scored: list[EvidenceItem] = []
        for note in authorized:
            item = self._evidence_for(
                note,
                principal=principal,
                uow=uow,
                owners=owners,
                query_terms=query_terms,
                prior_terms=prior_terms,
                survey=survey,
            )
            if item is not None:
                scored.append(item)

        scored.sort(key=lambda item: (-item.relevance, -_epoch(item.updated_at), item.note_id))
        evidence = tuple(scored[: self._evidence_limit])

        return DiscoveryResult(
            evidence=evidence,
            conflicts=_conflicts_by_topic(evidence),
            candidate_count=len(candidates),
            authorized_count=len(authorized),
            scan_truncated=truncated,
        )

    # -- one note ---------------------------------------------------------

    def _evidence_for(
        self,
        note: Note,
        *,
        principal: Principal,
        uow: UnitOfWork,
        owners: dict[UserId, str],
        query_terms: frozenset[str],
        prior_terms: frozenset[str],
        survey: bool,
    ) -> EvidenceItem | None:
        sections = sections_from_html(str(note.content))
        if not sections:
            return None

        title = str(note.title)
        whole_text = _note_text(title, sections)
        # Classify the *note*, not the paragraph: a note is about its subject even
        # when one section mentions something else, and picking the theme first
        # means the quote can be chosen to support that theme.
        topic = classify(whole_text)
        topic_hits = matches_for(topic, whole_text)

        excerpt = select_excerpt(
            sections,
            query_terms | prior_terms,
            topic_scorer=partial(matches_for, topic) if survey else None,
        )
        if excerpt is None or not excerpt.is_usable:
            return None

        note_terms = terms_for_note(title, sections)
        current_hits = len(note_terms & query_terms)
        prior_hits = len(note_terms & prior_terms)
        term_relevance = _relevance(
            current_hits=current_hits,
            prior_hits=prior_hits,
            query_terms=query_terms,
            prior_terms=prior_terms,
        )

        if survey:
            # A survey is answered by the themes the notes document, not by whether
            # they repeat the question's words. A note that shares no term and
            # documents no theme is not evidence of anything the caller asked about.
            if topic is Topic.OTHER:
                if current_hits + prior_hits < MIN_TERM_HITS:
                    return None
                relevance = term_relevance
            else:
                if topic_hits < MIN_TOPIC_SCORE and current_hits + prior_hits < MIN_TERM_HITS:
                    return None
                relevance = max(term_relevance, min(1.0, topic_hits / FULL_TOPIC_EVIDENCE))
        else:
            if current_hits + prior_hits < MIN_TERM_HITS:
                return None
            relevance = term_relevance

        if relevance <= 0.0:
            return None

        return EvidenceItem(
            note_id=str(note.id),
            title=title,
            owner_display_name=self._owner_name(uow, note.owner_id, owners=owners),
            owner_is_caller=note.owner_id == principal.user_id,
            updated_at=note.updated_at,
            section=excerpt.heading,
            excerpt=excerpt.text,
            topic=topic,
            relevance=round(relevance, 4),
        )

    def _owner_name(self, uow: UnitOfWork, owner_id: UserId, *, owners: dict[UserId, str]) -> str:
        """The owner's display name, resolved once per answer.

        A missing user record yields a stable placeholder rather than an error: an
        answer about the notes is not the place to fail because a user row was
        removed, and inventing a name would be worse than admitting we have none.
        """
        cached = owners.get(owner_id)
        if cached is not None:
            return cached
        user = uow.users.get(owner_id)
        name = user.display_name if user is not None else "Unknown owner"
        owners[owner_id] = name
        return name


def _relevance(
    *,
    current_hits: int,
    prior_hits: int,
    query_terms: frozenset[str],
    prior_terms: frozenset[str],
) -> float:
    """Term-overlap relevance in ``[0.0, 1.0]``.

    The denominator is the question's own term count (plus the discounted history),
    so "matches most of what was asked" scores higher than "mentions one word of
    it". Capped at 1.0 because a note cannot be more than fully relevant.
    """
    denominator = len(query_terms) + PRIOR_TURN_WEIGHT * len(prior_terms)
    if denominator <= 0:
        return 0.0
    weighted = current_hits + PRIOR_TURN_WEIGHT * prior_hits
    return round(min(1.0, weighted / denominator), 4)


def _conflicts_by_topic(evidence: tuple[EvidenceItem, ...]) -> tuple[TopicConflict, ...]:
    """Contradictions per theme, computed only over the evidence that survived.

    Grouping by theme first is what lets the composer attach a disagreement to the
    finding it belongs to. Measurements are read from the *excerpt* rather than the
    whole note, so the numbers shown in a caveat are numbers the reader can see
    quoted in the citation.
    """
    by_topic: dict[Topic, list[EvidenceItem]] = {}
    for item in evidence:
        by_topic.setdefault(item.topic, []).append(item)

    groups: list[TopicConflict] = []
    for topic, items in by_topic.items():
        readings = tuple(reading for item in items for reading in read_measurements(item.excerpt))
        conflicts = find_conflicts(readings)
        if conflicts:
            groups.append(TopicConflict(topic=topic, conflicts=conflicts))
    return tuple(groups)


def _note_text(title: str, sections: tuple[Section, ...]) -> str:
    """The bounded text a note is classified on: its title and every section."""
    parts = [title]
    remaining = MAX_CLASSIFICATION_CHARS - len(title)
    for section in sections:
        if remaining <= 0:
            break
        chunk = section.heading or ""
        if section.text:
            chunk = f"{chunk} {section.text}" if chunk else section.text
        parts.append(chunk[:remaining])
        remaining -= len(chunk)
    return " ".join(parts)


def _epoch(when: datetime) -> float:
    return when.timestamp()


__all__ = [
    "FULL_TOPIC_EVIDENCE",
    "MAX_CLASSIFICATION_CHARS",
    "MAX_SCAN_LIMIT",
    "MIN_TERM_HITS",
    "MIN_TOPIC_SCORE",
    "PRIOR_TURN_WEIGHT",
    "DiscoveryResult",
    "EvidenceDiscovery",
]
