"""AskBluestaq: one question, one freshly authorized evidence set, one answer.

The use case is the only place the four stages meet, and it keeps them in this
order on purpose:

1. **Retrieve and authorize.** :class:`EvidenceDiscovery` loads candidates through
   the same repository query the note list uses and puts every one of them through
   the same authorization provider ``GET /notes/{id}`` uses. Nothing downstream can
   widen that set.
2. **Advise.** A judgment service may be asked a *closed* question about each
   evidence item. Its answer is attached as advice and used only to reorder and to
   adjust a confidence; it cannot add evidence, remove evidence, or change a fact.
   When note text is not allowed to leave the process (the default), the provider
   is not called at all and the answer says so.
3. **Compose.** A :class:`AnswerComposer` turns the evidence into prose. It only
   ever sees the authorized evidence, so a composer cannot become a second
   retrieval path.
4. **Disclose.** The answer states which provider was asked, in which mode, what
   it was allowed to see, and how many of its opinions were actually used.

A follow-up repeats **all four** stages from scratch. Prior turns contribute their
*wording* to the retrieval terms and nothing else: they are not evidence, they are
not cached context, and they are never re-used as authorization. That is why a
permission revoked between two turns takes effect on the second one, and why a
client cannot smuggle a fabricated prior answer into the evidence set — the worst
it can do is change the search.

Conversations are ephemeral. ``conversation_id`` is a correlation label minted by
this use case (or echoed by the client) and nothing is persisted: there is no
transcript to retain, to leak, or to authorize against. The UI keeps the turns it
renders; the server keeps nothing.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from notes_service.application.errors import InvalidInput
from notes_service.application.ports.answer_composition import (
    AnswerComposer,
    ComposedAnswer,
    CompositionBrief,
    EvidenceRef,
    composition_violations,
)
from notes_service.application.ports.authorization import AuthorizationProvider
from notes_service.application.ports.clock import Clock
from notes_service.application.use_cases.ask_evidence import (
    DiscoveryResult,
    EvidenceDiscovery,
)
from notes_service.application.use_cases.base import UnitOfWorkFactory, UseCase
from notes_service.application.use_cases.decisioning import EvaluateDecision
from notes_service.domain.agent.context import (
    MAX_FIELD_VALUE_LENGTH,
    ContextEnvelope,
    DataClassification,
)
from notes_service.domain.agent.decisioning import DecisionKind, DecisionRequest
from notes_service.domain.ask.answer import (
    MAX_CAVEATS,
    AdvisoryState,
    AnswerMode,
    AskAnswer,
    AskDiagnostics,
    Finding,
    ProviderDisclosure,
    Source,
)
from notes_service.domain.ask.evidence import EvidenceItem
from notes_service.domain.ask.question import AskQuestion
from notes_service.domain.ask.text import terms
from notes_service.domain.identity.principal import Principal

_LOGGER = logging.getLogger("notes_service.ask")

#: How many evidence items a judgment service is asked about per turn. Each is a
#: provider call, so this is a cost and latency bound as much as a scope one.
MAX_JUDGMENT_EVIDENCE = 6

#: The judgment scope that permits note text to leave the process. ``none`` is the
#: default: the provider is not called, because asking it about facts it cannot
#: see would produce an opinion about nothing.
JUDGMENT_SCOPE_NONE = "none"
JUDGMENT_SCOPE_EXCERPTS = "excerpts"

#: Reason recorded when excerpts were withheld by configuration rather than by the
#: provider failing. Distinguishing the two matters: one is a deployment decision,
#: the other is an outage.
REASON_EXCERPTS_WITHHELD = "excerpts_withheld"


def _new_conversation_id() -> str:
    return str(uuid.uuid4())


class AskBluestaq(UseCase):
    """Answer a question from the notes the caller is allowed to read."""

    def __init__(
        self,
        *,
        uow_factory: UnitOfWorkFactory,
        authorization: AuthorizationProvider,
        clock: Clock,
        discovery: EvidenceDiscovery,
        evaluate_decision: EvaluateDecision,
        composer: AnswerComposer,
        fallback_composer: AnswerComposer,
        judgment_scope: str = JUDGMENT_SCOPE_NONE,
        provider_mode: str = "stub",
        provider_model: str | None = None,
        conversation_id_factory: Callable[[], str] = _new_conversation_id,
        timer: Callable[[], float] = time.perf_counter,
    ) -> None:
        super().__init__(uow_factory=uow_factory, authorization=authorization, clock=clock)
        if judgment_scope not in {JUDGMENT_SCOPE_NONE, JUDGMENT_SCOPE_EXCERPTS}:
            raise ValueError(f"unknown judgment scope: {judgment_scope!r}")
        self._discovery = discovery
        self._evaluate_decision = evaluate_decision
        self._composer = composer
        self._fallback_composer = fallback_composer
        self._judgment_scope = judgment_scope
        self._provider_mode = provider_mode
        self._provider_model = provider_model
        self._conversation_id_factory = conversation_id_factory
        self._timer = timer

    # -- entry point ------------------------------------------------------

    def run(
        self,
        principal: Principal,
        *,
        question: AskQuestion,
        history: tuple[AskQuestion, ...] = (),
        conversation_id: str | None = None,
    ) -> AskAnswer:
        started = self._timer()
        conversation = _conversation(conversation_id, self._conversation_id_factory)
        turn = len(history) + 1

        query_terms = terms(str(question))
        prior_terms: frozenset[str] = (
            frozenset().union(*(terms(str(prior)) for prior in history)) if history else frozenset()
        )

        retrieval_started = self._timer()
        discovery = self._discover(
            principal,
            question=str(question),
            query_terms=query_terms,
            prior_terms=prior_terms,
        )
        retrieval_ms = self._elapsed_ms(retrieval_started)

        advisory_started = self._timer()
        evidence, disclosure = self._advise(
            principal, discovery=discovery, question=question, correlation=conversation
        )
        advisory_ms = self._elapsed_ms(advisory_started)

        refs = tuple(
            EvidenceRef(source_id=f"s{index + 1}", item=item) for index, item in enumerate(evidence)
        )

        composition_started = self._timer()
        composed, fell_back, composer = self._compose(
            CompositionBrief(
                question=str(question),
                prior_questions=tuple(str(prior) for prior in history),
                evidence=refs,
                conflicts=discovery.conflicts,
                advisory_available=disclosure.advisory is AdvisoryState.APPLIED,
                newest_evidence_at=(
                    max(item.updated_at for item in evidence) if evidence else None
                ),
                now=self._clock.now(),
            )
        )
        composition_ms = self._elapsed_ms(composition_started)

        mode = AnswerMode.GROUNDED if composed.findings else AnswerMode.NO_EVIDENCE
        sources = _sources_for(composed.findings, refs)
        diagnostics = AskDiagnostics(
            correlation_id=conversation,
            turn=turn,
            history_turns=len(history),
            candidate_count=discovery.candidate_count,
            authorized_count=discovery.authorized_count,
            evidence_count=len(evidence),
            citation_count=sum(len(finding.citations) for finding in composed.findings),
            retrieval_ms=retrieval_ms,
            advisory_ms=advisory_ms,
            composition_ms=composition_ms,
            total_ms=self._elapsed_ms(started),
            scan_truncated=discovery.scan_truncated,
            composition_fallback=fell_back,
            composer=composer,
        )

        answer = AskAnswer(
            conversation_id=conversation,
            turn=turn,
            question=str(question),
            mode=mode,
            headline=composed.headline,
            findings=composed.findings,
            sources=sources,
            caveats=_answer_caveats(composed, discovery=discovery),
            provider=disclosure,
            diagnostics=diagnostics,
        )
        self._log(answer)
        return answer

    # -- stages -----------------------------------------------------------

    def _discover(
        self,
        principal: Principal,
        *,
        question: str,
        query_terms: frozenset[str],
        prior_terms: frozenset[str],
    ) -> DiscoveryResult:
        with self._uow_factory() as uow:
            result = self._discovery.discover(
                uow,
                principal=principal,
                question=question,
                query_terms=query_terms,
                prior_terms=prior_terms,
            )
            # Nothing is written, but the transaction is closed explicitly so the
            # read cannot be left open across the provider call below.
            uow.commit()
        return result

    def _advise(
        self,
        principal: Principal,
        *,
        discovery: DiscoveryResult,
        question: AskQuestion,
        correlation: str,
    ) -> tuple[tuple[EvidenceItem, ...], ProviderDisclosure]:
        evidence = discovery.evidence
        if not self._evaluate_decision.enabled:
            return evidence, self._disclosure(
                advisory=AdvisoryState.DISABLED, decided=0, abstained=0
            )
        if self._judgment_scope != JUDGMENT_SCOPE_EXCERPTS:
            return evidence, self._disclosure(
                advisory=AdvisoryState.UNAVAILABLE,
                decided=0,
                abstained=0,
                reasons=(REASON_EXCERPTS_WITHHELD,),
            )
        if not evidence:
            return evidence, self._disclosure(
                advisory=AdvisoryState.UNAVAILABLE, decided=0, abstained=0
            )

        now = self._clock.now()
        decided = 0
        abstained = 0
        reasons: set[str] = set()
        advised: list[EvidenceItem] = []
        for index, item in enumerate(evidence):
            if index >= MAX_JUDGMENT_EVIDENCE:
                advised.append(item)
                continue
            envelope = _envelope_for(item, question=question, now=now)
            evaluation = self._evaluate_decision.run(
                DecisionRequest.from_context(
                    DecisionKind.RELEVANCE, envelope, correlation_id=correlation
                )
            )
            score = evaluation.score
            if score is None:
                abstained += 1
                reason = evaluation.abstention_reason
                reasons.add(reason.value if reason is not None else "unknown")
                advised.append(item)
                continue
            decided += 1
            advised.append(
                item.with_advisory(
                    score=score,
                    confidence=evaluation.decision.confidence,
                    provider=evaluation.provider_name,
                )
            )

        state = AdvisoryState.APPLIED if decided else AdvisoryState.UNAVAILABLE
        return tuple(advised), self._disclosure(
            advisory=state,
            decided=decided,
            abstained=abstained,
            reasons=tuple(sorted(reasons)),
        )

    def _disclosure(
        self,
        *,
        advisory: AdvisoryState,
        decided: int,
        abstained: int,
        reasons: tuple[str, ...] = (),
    ) -> ProviderDisclosure:
        return ProviderDisclosure(
            name=self._evaluate_decision.provider_name,
            mode=self._provider_mode,
            model=self._provider_model,
            enabled=self._evaluate_decision.enabled,
            advisory=advisory,
            decided_count=decided,
            abstained_count=abstained,
            abstention_reasons=reasons,
            scope=(
                JUDGMENT_SCOPE_EXCERPTS
                if self._judgment_scope == JUDGMENT_SCOPE_EXCERPTS
                else JUDGMENT_SCOPE_NONE
            ),
        )

    def _compose(self, brief: CompositionBrief) -> tuple[ComposedAnswer, bool, str]:
        """Compose, falling back to the deterministic composer on any failure.

        A composer is a port, so its output is third-party shaped until proven
        otherwise. Validating it here — rather than letting a malformed finding
        reach the answer constructor — is what lets the fallback produce a good
        answer instead of a 500.

        Returns the composition, whether the fallback ran, and the name of the
        composer that produced it. The name is returned rather than inferred from
        "did it fall back" because a deployment may wire a composer whose name is
        not ``deterministic`` and which still succeeded.
        """
        chain: list[AnswerComposer] = [self._composer]
        if self._fallback_composer is not self._composer:
            chain.append(self._fallback_composer)

        last: Exception | None = None
        for index, composer in enumerate(chain):
            try:
                composed = composer.compose(brief)
                _validate_composed(composed, brief)
                return composed, index > 0, _composer_name(composer)
            except Exception as exc:
                last = exc
                _LOGGER.warning(
                    "answer composition failed; falling back",
                    extra={
                        "composer": _composer_name(composer),
                        "attempt": index + 1,
                        "error_type": type(exc).__name__,
                        "evidence_count": len(brief.evidence),
                    },
                )
        assert last is not None
        raise last

    def _elapsed_ms(self, started: float) -> float:
        return round((self._timer() - started) * 1000, 2)

    def _log(self, answer: AskAnswer) -> None:
        """One structured line per turn, with no note content in any field.

        The fields are chosen so an operator can answer the operational questions
        — how much evidence, how slow, which provider, how many abstentions —
        without a log line ever holding a note body, an excerpt, a title, or a
        credential.
        """
        diagnostics = answer.diagnostics
        disclosure = answer.provider
        _LOGGER.info(
            "ask turn answered",
            extra={
                "correlation_id": diagnostics.correlation_id,
                "turn": diagnostics.turn,
                "history_turns": diagnostics.history_turns,
                "mode": answer.mode.value,
                "findings": len(answer.findings),
                "citations": diagnostics.citation_count,
                "candidate_count": diagnostics.candidate_count,
                "authorized_count": diagnostics.authorized_count,
                "evidence_count": diagnostics.evidence_count,
                "scan_truncated": diagnostics.scan_truncated,
                "composition_fallback": diagnostics.composition_fallback,
                "composer": diagnostics.composer,
                "provider_name": disclosure.name,
                "provider_mode": disclosure.mode,
                "provider_scope": disclosure.scope,
                "advisory": disclosure.advisory.value,
                "decided_count": disclosure.decided_count,
                "abstained_count": disclosure.abstained_count,
                "retrieval_ms": diagnostics.retrieval_ms,
                "advisory_ms": diagnostics.advisory_ms,
                "composition_ms": diagnostics.composition_ms,
                "total_ms": diagnostics.total_ms,
            },
        )


def _conversation(raw: str | None, factory: Callable[[], str]) -> str:
    """Validate an echoed conversation id, or mint one.

    The id is a correlation label, never a credential: it is echoed so a client can
    group its turns, and it authorizes nothing. A malformed value is rejected
    rather than replaced, because silently minting a new id would split a
    conversation without telling the caller.
    """
    if raw is None:
        return factory()
    try:
        return str(uuid.UUID(raw))
    except (ValueError, AttributeError, TypeError) as exc:
        raise InvalidInput("conversation_id must be a UUID") from exc


def _envelope_for(item: EvidenceItem, *, question: AskQuestion, now: datetime) -> ContextEnvelope:
    """The approved facts a judgment service may be shown about one excerpt.

    Everything here is either a reference or a bounded rendering: the question
    (bounded), the theme label, the age in days, whether the caller owns the note,
    the section heading, and at most
    :data:`~notes_service.domain.ask.evidence.MAX_PROVIDER_EXCERPT_LENGTH`
    characters of the excerpt itself. Nothing is classified above ``INTERNAL``,
    and the envelope's ceiling is the default, so the classification and the
    selection agree by construction.
    """
    candidates: list[tuple[str, DataClassification, str]] = [
        ("question", DataClassification.INTERNAL, _bounded(str(question))),
        ("topic", DataClassification.PUBLIC, item.topic.value),
        ("note_age_days", DataClassification.INTERNAL, str(_age_days(item.updated_at, now))),
        ("owner_is_caller", DataClassification.PUBLIC, "true" if item.owner_is_caller else "false"),
        ("excerpt", DataClassification.INTERNAL, item.provider_excerpt()),
    ]
    if item.section:
        candidates.append(("section", DataClassification.INTERNAL, _bounded(item.section)))
    return ContextEnvelope.from_candidates(candidates)


def _bounded(text: str) -> str:
    """Bound a value to the context field cap on a word boundary."""
    if len(text) <= MAX_FIELD_VALUE_LENGTH:
        return text
    window = text[:MAX_FIELD_VALUE_LENGTH]
    space = window.rfind(" ")
    if space > 0:
        window = window[:space]
    return window.rstrip(" ,;:-")


def _age_days(when: datetime, now: datetime) -> int:
    """Whole days between two timestamps, never negative."""
    return max(0, int((now - when).total_seconds() // 86_400))


def _validate_composed(composed: object, brief: CompositionBrief) -> None:
    """Refuse a composition that could not be honestly presented.

    The rules live in the port (:func:`composition_violations`) so that "what a
    valid composition is" has one definition, and are applied *here* rather than
    only in ``AskAnswer`` so that a composer that breaks them falls back to the
    deterministic one instead of turning the request into a 500.
    """
    problems = composition_violations(composed, brief)
    if problems:
        raise InvalidInput(problems[0])


def _sources_for(
    findings: tuple[Finding, ...], refs: tuple[EvidenceRef, ...]
) -> tuple[Source, ...]:
    """The sources the answer actually cites, in first-citation order.

    Only cited evidence becomes a source. Listing everything retrieved would tell
    the reader the answer used notes it never mentions, and would widen the
    disclosure surface for no benefit.
    """
    by_id = {ref.source_id: ref.item for ref in refs}
    ordered: list[str] = []
    seen: set[str] = set()
    for finding in findings:
        for citation in finding.citations:
            if citation.source_id in seen:
                continue
            seen.add(citation.source_id)
            ordered.append(citation.source_id)

    sources: list[Source] = []
    for source_id in ordered:
        item = by_id.get(source_id)
        if item is None:  # pragma: no cover - validated by _validate_composed
            continue
        sources.append(
            Source(
                id=source_id,
                note_id=item.note_id,
                title=item.title,
                owner_display_name=item.owner_display_name,
                updated_at=item.updated_at,
                section=item.section,
                excerpt=item.excerpt,
                topic=item.topic,
            )
        )
    return tuple(sources)


def _answer_caveats(composed: ComposedAnswer, *, discovery: DiscoveryResult) -> tuple[str, ...]:
    """The composer's caveats plus the ones only the use case can know.

    The scan caveat is appended, not trusted to the composer, and a slot is
    reserved for it: a composer that fills the answer's caveat budget would
    otherwise push the answer over its own limit *after* the fallback check has
    passed, turning a presentable answer into a 500.
    """
    caveats = list(composed.caveats)
    if discovery.scan_truncated:
        caveats = caveats[: MAX_CAVEATS - 1]
        caveats.append(
            "Only the most recently updated notes you can read were examined, so an "
            "older note that bears on this question may not be represented."
        )
    return tuple(caveats)


def _composer_name(composer: AnswerComposer) -> str:
    try:
        return composer.name
    except Exception:  # pragma: no cover - a port property is third-party code
        return "unknown"


#: The opening question the showcase is built around. Kept server-side, beside the
#: theme catalogue, so the UI never hardcodes a prompt the catalogue cannot support.
SUGGESTED_QUESTIONS: tuple[str, ...] = (
    "What are the biggest unresolved issues across our engineering projects?",
)


@dataclass(frozen=True, slots=True)
class AskStatus:
    """How this process is configured to answer, before any question is asked."""

    enabled: bool
    judgment_enabled: bool
    provider_name: str
    provider_mode: str
    provider_model: str | None
    judgment_scope: str
    is_live: bool
    suggested_questions: tuple[str, ...]


class GetAskStatus(UseCase):
    """Report the Ask configuration without asking anything or reading a note.

    Deliberately trivial: a status call must not scan notes, because the UI polls
    it on load and because "is this available" is not a question that needs
    evidence. It reads settings only.
    """

    def __init__(
        self,
        *,
        uow_factory: UnitOfWorkFactory,
        authorization: AuthorizationProvider,
        clock: Clock,
        enabled: bool,
        judgment_enabled: bool,
        provider_name: str,
        provider_mode: str,
        provider_model: str | None,
        judgment_scope: str,
        suggested_questions: tuple[str, ...] = SUGGESTED_QUESTIONS,
    ) -> None:
        super().__init__(uow_factory=uow_factory, authorization=authorization, clock=clock)
        self._enabled = enabled
        self._judgment_enabled = judgment_enabled
        self._provider_name = provider_name
        self._provider_mode = provider_mode
        self._provider_model = provider_model
        self._judgment_scope = judgment_scope
        self._suggested_questions = suggested_questions

    def run(self, principal: Principal) -> AskStatus:
        # ``principal`` is unused by design: availability is a deployment property,
        # not a per-user one. It stays in the signature so every use case in this
        # layer takes the caller, and so a future per-user rollout has one place to
        # read it from.
        del principal
        live = (
            self._provider_mode != "stub"
            and self._judgment_enabled
            and self._judgment_scope == JUDGMENT_SCOPE_EXCERPTS
        )
        return AskStatus(
            enabled=self._enabled,
            judgment_enabled=self._judgment_enabled,
            provider_name=self._provider_name,
            provider_mode=self._provider_mode,
            provider_model=self._provider_model,
            judgment_scope=self._judgment_scope,
            is_live=live,
            suggested_questions=self._suggested_questions,
        )


__all__ = [
    "JUDGMENT_SCOPE_EXCERPTS",
    "JUDGMENT_SCOPE_NONE",
    "MAX_JUDGMENT_EVIDENCE",
    "REASON_EXCERPTS_WITHHELD",
    "SUGGESTED_QUESTIONS",
    "AskBluestaq",
    "AskStatus",
    "GetAskStatus",
]
