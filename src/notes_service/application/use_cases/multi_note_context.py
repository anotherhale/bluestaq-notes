"""Bounded, permission-aware context assembly for a multi-note judgment.

The single-note review asks a provider about the note the caller selected. That
note is often not the whole story: an architecture decision references the
platform overview, a current note supersedes a historical one, and a project or
label links several notes that only make sense together. This module assembles a
small, explainable set of *authorized* notes around an anchor note.

Two rules dominate the design:

* **Associations are discovery, never authorization.** A relationship, project,
  team or label can put a note on the candidate list. It cannot keep it there:
  every candidate is loaded fresh and checked against the same note-read policy as
  ``GET /notes/{id}``, and then against the separate external-disclosure policy.
* **Provenance is bounded and honest.** A source is included with the reasons it
  was found, its modification time, whether it is historical, and whether an
  excerpt was sent or cut. Nothing about a candidate that failed either check is
  returned, logged, or hashed.

The provider still receives only a :class:`ContextEnvelope` through the
provider-neutral :class:`DecisionProvider` port; this module never touches a
provider.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime

from notes_service.application.errors import AccessDenied
from notes_service.application.ports.disclosure import ExternalDisclosurePolicy
from notes_service.application.ports.repositories import UnitOfWork
from notes_service.application.use_cases.base import UseCase
from notes_service.domain.agent.context import (
    MAX_FIELD_VALUE_LENGTH,
    SCOPE_EXCERPTS,
    DataClassification,
    plain_text,
    plain_text_is_truncated,
)
from notes_service.domain.agent.decisioning import DecisionQuestion
from notes_service.domain.identity.principal import Principal
from notes_service.domain.notes.note import Note
from notes_service.domain.notes.value_objects import NoteId
from notes_service.domain.organization.value_objects import OrganizationId, TeamId

#: A judgment is about one question, not a corpus. Five sources plus the anchor
#: is enough to show a project's shape while keeping the envelope below the
#: ``MAX_FIELDS`` ceiling (6 anchor fields + 5 fields per source = 31).
MAX_SOURCES = 5

#: Per-note excerpt bound. It is the shared context-field bound, so a multi-note
#: review and a single-note review disclose the same amount of any one note.
MAX_EXCERPT_CHARS = MAX_FIELD_VALUE_LENGTH

#: Aggregate excerpt bound across the anchor and every included source.
MAX_TOTAL_EXCERPT_CHARS = 1_000

#: Search is the weakest signal, so it may contribute only a few candidates.
MAX_SEARCH_RESULTS = 5

#: Notes shared with the caller are a fallback signal, bounded like search.
MAX_SHARED_CANDIDATES = 5

#: Discovery is bounded before any note is loaded, so a project with thousands of
#: notes cannot turn one review into an unbounded scan.
MAX_DISCOVERY_CANDIDATES = 60

_REASON_ORDER = {
    "relationship": 0,
    "project": 1,
    "team": 2,
    "label": 3,
    "history": 4,
    "search": 5,
    "shared": 6,
}

_WORD = re.compile(r"[a-z0-9]{4,}")
_STOPWORDS = frozenset(
    {
        "this",
        "that",
        "with",
        "from",
        "into",
        "about",
        "note",
        "notes",
        "does",
        "which",
        "what",
        "when",
        "where",
        "have",
        "been",
        "will",
        "your",
        "their",
        "more",
        "than",
        "also",
        "such",
        "some",
        "only",
    }
)


@dataclass(frozen=True, slots=True)
class ContextSource:
    """One note that was actually included, with safe provenance."""

    note_id: str
    title: str
    updated_at: datetime
    reasons: tuple[str, ...]
    historical: bool
    excerpt_included: bool
    excerpt_truncated: bool


@dataclass(frozen=True, slots=True)
class AssembledContext:
    """The anchor, the included sources, and the classified facts to send.

    ``considered_count`` is diagnostic only and is deliberately not exposed by the
    API: it can count candidates the caller could not read, and a count of
    inaccessible notes is still a disclosure about their existence.
    """

    anchor: ContextSource
    sources: tuple[ContextSource, ...]
    facts: tuple[tuple[str, DataClassification, str], ...]
    truncated: bool
    considered_count: int


@dataclass(slots=True)
class _Candidate:
    note_id: NoteId
    reasons: set[str] = field(default_factory=set)
    score: int = 0
    historical: bool = False


class MultiNoteContextAssembler(UseCase):
    """Assemble a bounded, authorized, disclosure-checked context around a note."""

    def __init__(
        self,
        *,
        disclosure: ExternalDisclosurePolicy,
        max_sources: int = MAX_SOURCES,
        max_excerpt_chars: int = MAX_EXCERPT_CHARS,
        max_total_excerpt_chars: int = MAX_TOTAL_EXCERPT_CHARS,
        max_search_results: int = MAX_SEARCH_RESULTS,
        **base: object,
    ) -> None:
        super().__init__(**base)  # type: ignore[arg-type]
        if not 1 <= max_sources <= MAX_SOURCES:
            raise ValueError(f"max_sources must be between 1 and {MAX_SOURCES}")
        if max_excerpt_chars < 1 or max_total_excerpt_chars < 1:
            raise ValueError("excerpt bounds must be positive")
        self._disclosure = disclosure
        self._max_sources = max_sources
        self._max_excerpt_chars = max_excerpt_chars
        self._max_total_excerpt_chars = max_total_excerpt_chars
        self._max_search_results = max_search_results

    def assemble(
        self,
        uow: UnitOfWork,
        *,
        principal: Principal,
        anchor: Note,
        question: DecisionQuestion,
        scope: str,
    ) -> AssembledContext:
        active_team_ids = self._active_team_ids(uow, principal)
        if not self._can_read_note(
            uow=uow, principal=principal, note=anchor, active_team_ids=active_team_ids
        ):
            raise AccessDenied("note not found")
        if not self._disclosure.may_disclose(principal=principal, note=anchor).allowed:
            # The caller may read the note but may not send it outside the tenant.
            # This is the one place where an explicit anchor is refused rather
            # than silently omitted: a judgment about no note is not a judgment.
            raise AccessDenied("external disclosure is not approved for this note")

        tenant_orgs = self._active_organization_ids(
            uow, principal.user_id
        ) & self._active_organization_ids(uow, anchor.owner_id)

        candidates, anchor_historical = self._discover(
            uow,
            principal=principal,
            anchor=anchor,
            question=question,
            tenant_orgs=tenant_orgs,
            active_team_ids=active_team_ids,
        )
        selected, considered = self._select(
            uow,
            principal=principal,
            anchor=anchor,
            question=question,
            candidates=candidates,
            tenant_orgs=tenant_orgs,
            active_team_ids=active_team_ids,
        )

        facts, anchor_source, sources, truncated = self._facts(
            anchor=anchor,
            anchor_historical=anchor_historical,
            selected=selected,
            scope=scope,
            caller_is_owner=anchor.is_owned_by(principal.user_id),
            now=self._clock.now(),
        )
        return AssembledContext(
            anchor=anchor_source,
            sources=sources,
            facts=facts,
            truncated=truncated,
            considered_count=considered,
        )

    # -- discovery --------------------------------------------------------

    def _discover(
        self,
        uow: UnitOfWork,
        *,
        principal: Principal,
        anchor: Note,
        question: DecisionQuestion,
        tenant_orgs: set[OrganizationId],
        active_team_ids: set[TeamId],
    ) -> tuple[dict[NoteId, _Candidate], bool]:
        candidates: dict[NoteId, _Candidate] = {}
        anchor_historical = False

        for relationship in uow.note_context.list_relationships_for_note(anchor.id):
            other_id = relationship.other_end(anchor.id)
            outgoing = relationship.points_from(anchor.id)
            historical = outgoing and relationship.relationship_type.makes_target_historical
            if (
                not outgoing
                and relationship.relationship_type.makes_target_historical
                and self._find_readable_note(
                    uow,
                    principal=principal,
                    note_id=other_id,
                    active_team_ids=active_team_ids,
                )
                is not None
            ):
                # Marking the anchor historical says another note supersedes it.
                # Only do that when the caller may read the other note; otherwise
                # the flag leaks the existence of an inaccessible note.
                anchor_historical = True
            self._add(
                candidates,
                other_id,
                reason=f"relationship:{relationship.relationship_type.value}",
                score=100,
                historical=historical,
            )
            if historical:
                self._add(candidates, other_id, reason="history", score=30)

        for project in uow.note_context.list_projects_for_note(anchor.id):
            if project.organization_id not in tenant_orgs:
                continue
            for note_id in uow.note_context.list_note_ids_for_projects([project.id]):
                self._add(candidates, note_id, reason=f"project:{project.slug}", score=80)

        for team_id in uow.note_context.list_team_ids_for_note(anchor.id):
            team = uow.teams.get(team_id)
            if team is None or team.organization_id not in tenant_orgs:
                continue
            for note_id in uow.note_context.list_note_ids_for_teams([team_id]):
                self._add(candidates, note_id, reason=f"team:{team.slug}", score=60)

        for label in uow.note_context.list_labels_for_note(anchor.id):
            if label.organization_id not in tenant_orgs:
                continue
            for note_id in uow.note_context.list_note_ids_for_labels([label.id]):
                self._add(candidates, note_id, reason=f"label:{label.slug}", score=40)

        term = _search_term(str(anchor.title))
        if term is not None:
            for note in uow.notes.list_accessible(
                principal.user_id,
                limit=self._max_search_results,
                offset=0,
                sort="-updated_at",
                query=term,
                team_ids=active_team_ids,
            ):
                self._add(candidates, note.id, reason="search", score=10)

        # A note explicitly shared with the caller is a legal candidate, but
        # sharing is not relevance: only add one whose title already shares
        # vocabulary with the anchor or the question.
        for note in uow.notes.list_accessible(
            principal.user_id,
            limit=MAX_SHARED_CANDIDATES,
            offset=0,
            sort="-updated_at",
            view="shared",
            team_ids=active_team_ids,
        ):
            if _relevance(note, anchor=anchor, question=question) > 0:
                self._add(candidates, note.id, reason="shared", score=5)

        candidates.pop(anchor.id, None)
        return candidates, anchor_historical

    @staticmethod
    def _add(
        candidates: dict[NoteId, _Candidate],
        note_id: NoteId,
        *,
        reason: str,
        score: int,
        historical: bool = False,
    ) -> None:
        candidate = candidates.get(note_id)
        if candidate is None:
            if len(candidates) >= MAX_DISCOVERY_CANDIDATES:
                # Bound the candidate set before any note is loaded. Discovery
                # order is relationship, project, team, label, search, so the
                # strongest signals survive a crowded tenant.
                return
            candidate = _Candidate(note_id=note_id)
            candidates[note_id] = candidate
        candidate.reasons.add(reason)
        candidate.score = max(candidate.score, score)
        candidate.historical = candidate.historical or historical

    # -- selection --------------------------------------------------------

    def _select(
        self,
        uow: UnitOfWork,
        *,
        principal: Principal,
        anchor: Note,
        question: DecisionQuestion,
        candidates: dict[NoteId, _Candidate],
        tenant_orgs: set[OrganizationId],
        active_team_ids: set[TeamId],
    ) -> tuple[list[tuple[_Candidate, Note]], int]:
        loaded: list[tuple[_Candidate, Note]] = []
        for candidate in candidates.values():
            note = self._find_readable_note(
                uow,
                principal=principal,
                note_id=candidate.note_id,
                active_team_ids=active_team_ids,
            )
            if note is not None:
                loaded.append((candidate, note))
        loaded.sort(
            key=lambda pair: (
                -pair[0].score,
                -_relevance(pair[1], anchor=anchor, question=question),
                -pair[1].updated_at.timestamp(),
                str(pair[1].id),
            )
        )

        selected: list[tuple[_Candidate, Note]] = []
        for candidate, note in loaded:
            if len(selected) >= self._max_sources:
                break
            if not self._in_tenant(uow, note, tenant_orgs):
                continue
            if not self._disclosure.may_disclose(principal=principal, note=note).allowed:
                continue
            selected.append((candidate, note))
        return selected, len(loaded)

    def _in_tenant(self, uow: UnitOfWork, note: Note, tenant_orgs: set[OrganizationId]) -> bool:
        if not tenant_orgs:
            return False
        return bool(self._active_organization_ids(uow, note.owner_id) & tenant_orgs)

    # -- facts ------------------------------------------------------------

    def _facts(
        self,
        *,
        anchor: Note,
        anchor_historical: bool,
        selected: list[tuple[_Candidate, Note]],
        scope: str,
        caller_is_owner: bool,
        now: datetime,
    ) -> tuple[
        tuple[tuple[str, DataClassification, str], ...],
        ContextSource,
        tuple[ContextSource, ...],
        bool,
    ]:
        # ``truncated`` is the *aggregate* budget signal: it says the total cap,
        # not a per-note cap, shortened or withheld text. Per-note cuts are
        # reported on the anchor and each source, so a caller can tell the two
        # apart. A flag that fired on every per-note cut would be true for almost
        # every review and would tell a reader nothing.
        truncated = False
        remaining = self._max_total_excerpt_chars
        anchor_excerpt: str | None = None
        anchor_truncated = False
        if scope == SCOPE_EXCERPTS:
            # The anchor is subject to the aggregate budget too; a small total
            # must not be exceeded just because the anchor is mandatory.
            anchor_limit = min(self._max_excerpt_chars, self._max_total_excerpt_chars)
            anchor_excerpt = plain_text(str(anchor.content), anchor_limit)
            anchor_truncated = plain_text_is_truncated(str(anchor.content), anchor_limit)
            remaining = max(0, remaining - len(anchor_excerpt))
            if anchor_truncated and anchor_limit < self._max_excerpt_chars:
                truncated = True

        facts: list[tuple[str, DataClassification, str]] = [
            ("note_title", DataClassification.INTERNAL, str(anchor.title)),
            ("note_age_days", DataClassification.INTERNAL, str(_age_days(anchor, now))),
            (
                "sharing_scope",
                DataClassification.PUBLIC,
                "owner_only" if not anchor.permissions else "shared",
            ),
            (
                "caller_is_owner",
                DataClassification.PUBLIC,
                "true" if caller_is_owner else "false",
            ),
            ("context_source_count", DataClassification.PUBLIC, str(len(selected))),
        ]
        if anchor_excerpt is not None:
            facts.append(("content_excerpt", DataClassification.INTERNAL, anchor_excerpt))

        sources: list[ContextSource] = []
        for index, (candidate, note) in enumerate(selected, start=1):
            reasons = _ordered_reasons(candidate.reasons)
            excerpt_included = False
            excerpt_truncated = False
            if scope == SCOPE_EXCERPTS:
                # Spend whatever is left of the aggregate budget rather than
                # dropping a source's text whole. The source is already
                # authorized and disclosed; a shorter excerpt is still evidence.
                limit = min(self._max_excerpt_chars, remaining)
                if limit > 0:
                    excerpt = plain_text(str(note.content), limit)
                    excerpt_truncated = plain_text_is_truncated(str(note.content), limit)
                    facts.append((f"source_{index}_excerpt", DataClassification.INTERNAL, excerpt))
                    remaining -= len(excerpt)
                    excerpt_included = True
                    if excerpt_truncated and limit < self._max_excerpt_chars:
                        truncated = True
                else:
                    # The aggregate budget is spent, so this source contributes
                    # metadata only. Nothing was sent, so nothing was truncated:
                    # ``context_truncated`` records the withheld text, and only
                    # when the note actually had a body to withhold.
                    if plain_text(str(note.content)).strip():
                        truncated = True

            facts.extend(
                (
                    (f"source_{index}_title", DataClassification.INTERNAL, str(note.title)),
                    (
                        f"source_{index}_modified_days",
                        DataClassification.INTERNAL,
                        str(_age_days(note, now)),
                    ),
                    (
                        f"source_{index}_reasons",
                        DataClassification.INTERNAL,
                        ", ".join(reasons),
                    ),
                    (
                        f"source_{index}_historical",
                        DataClassification.PUBLIC,
                        "true" if candidate.historical else "false",
                    ),
                )
            )
            sources.append(
                ContextSource(
                    note_id=str(note.id),
                    title=str(note.title),
                    updated_at=note.updated_at,
                    reasons=reasons,
                    historical=candidate.historical,
                    excerpt_included=excerpt_included,
                    excerpt_truncated=excerpt_truncated,
                )
            )

        anchor_source = ContextSource(
            note_id=str(anchor.id),
            title=str(anchor.title),
            updated_at=anchor.updated_at,
            reasons=("anchor",),
            historical=anchor_historical,
            excerpt_included=anchor_excerpt is not None,
            excerpt_truncated=anchor_truncated,
        )
        return tuple(facts), anchor_source, tuple(sources), truncated


def _ordered_reasons(reasons: set[str]) -> tuple[str, ...]:
    return tuple(
        sorted(
            reasons,
            key=lambda reason: (_REASON_ORDER.get(reason.split(":", 1)[0], 99), reason),
        )
    )


def _age_days(note: Note, now: datetime) -> int:
    return max(0, (now - note.updated_at).days)


def _search_term(title: str) -> str | None:
    words = [word for word in _WORD.findall(title.lower()) if word not in _STOPWORDS]
    if not words:
        return None
    return str(max(words, key=len))


def _terms(text: str) -> set[str]:
    return {word for word in _WORD.findall(text.lower()) if word not in _STOPWORDS}


def _relevance(note: Note, *, anchor: Note, question: DecisionQuestion) -> int:
    """A small deterministic relevance component used only for ordering.

    The association score says *how* a candidate was found; this says how much of
    the anchor's and the question's vocabulary the candidate's title shares. It
    never promotes a candidate past authorization or disclosure, and it is not
    exposed as a reason.
    """
    title_terms = _terms(str(note.title))
    anchor_terms = _terms(f"{anchor.title} {plain_text(str(anchor.content), 400)}")
    question_terms = _terms(question.instruction)
    return 2 * len(title_terms & anchor_terms) + len(title_terms & question_terms)


__all__ = [
    "MAX_EXCERPT_CHARS",
    "MAX_SEARCH_RESULTS",
    "MAX_SOURCES",
    "MAX_TOTAL_EXCERPT_CHARS",
    "AssembledContext",
    "ContextSource",
    "MultiNoteContextAssembler",
]
