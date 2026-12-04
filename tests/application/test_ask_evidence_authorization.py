"""The per-note authorization layer, tested where it can actually fail.

``EvidenceDiscovery`` asks the readability question twice over: the repository's
``list_accessible`` query is already caller-scoped, and every candidate then goes
through ``authorization.decide(READ)``. That duplication is deliberate — one is an
optimisation, the other is the policy — but over the seeded showcase data the two
agree on every row, so the API tests cannot tell them apart: forcing
``_can_read_note`` to return ``True`` changed nothing observable.

These tests supply the disagreement the showcase data never produces. The
repository returns a note, the policy denies it, and the note must not appear in
the evidence, must not be counted as authorized, and must not be quoted.
"""

from __future__ import annotations

from datetime import UTC, datetime

from notes_service.application.ports.authorization import Decision
from notes_service.application.use_cases.ask_evidence import EvidenceDiscovery
from notes_service.domain.identity.principal import Principal
from notes_service.domain.identity.value_objects import Email, UserId
from notes_service.domain.notes.note import Note

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)

CALLER = UserId("11111111-1111-1111-1111-111111111111")
OTHER = UserId("22222222-2222-2222-2222-222222222222")

QUESTION = "What are the unresolved observability gaps?"
QUERY_TERMS = frozenset({"unresolved", "observability", "gaps"})


class _FakeNotes:
    def __init__(self, notes: list[Note]) -> None:
        self._notes = notes
        self.calls: list[dict[str, object]] = []

    def list_accessible(self, user_id: UserId, **kwargs: object) -> list[Note]:
        self.calls.append({"user_id": user_id, **kwargs})
        return list(self._notes)


class _FakeUsers:
    def get(self, user_id: UserId) -> None:
        return None


class _FakeTeamMemberships:
    def list_active_team_ids_for_user(self, user_id: UserId) -> set[object]:
        return set()


class _FakeUow:
    def __init__(self, notes: list[Note]) -> None:
        self.notes = _FakeNotes(notes)
        self.users = _FakeUsers()
        self.team_memberships = _FakeTeamMemberships()


class _FakeClock:
    def now(self) -> datetime:
        return NOW


class _DenyingPolicy:
    """Allows everything except the note ids it was told to deny."""

    def __init__(self, denied: set[str]) -> None:
        self._denied = denied
        self.asked: list[str] = []

    def decide(self, *, principal: Principal, action: object, note: Note) -> object:
        self.asked.append(str(note.id))
        if str(note.id) in self._denied:
            return Decision.deny(reason="not_shared")
        return Decision.allow()


def _note(note_id: str, *, title: str, body: str) -> Note:
    note = Note.create(
        note_id=note_id,
        owner_id=CALLER,
        title=title,
        content=body,
    )
    object.__setattr__(note, "updated_at", NOW)
    return note


def _discovery(policy: _DenyingPolicy, notes: list[Note]) -> tuple[EvidenceDiscovery, _FakeUow]:
    uow = _FakeUow(notes)
    discovery = EvidenceDiscovery(
        uow_factory=lambda: uow,  # type: ignore[arg-type]
        authorization=policy,  # type: ignore[arg-type]
        clock=_FakeClock(),  # type: ignore[arg-type]
    )
    return discovery, uow


def _principal() -> Principal:
    return Principal(
        user_id=CALLER,
        email=Email("alex@example.com"),
        display_name="Alex Morgan",
        provider="demo",
        subject=str(CALLER),
    )


def test_a_candidate_the_policy_denies_is_not_evidence() -> None:
    """The policy layer, not the SQL query, is what decides readability.

    Without this test the layer could be deleted and every API assertion would
    still pass, because the showcase fixture never contains a note that
    ``list_accessible`` returns and the policy then refuses.
    """
    readable = _note(
        "n1", title="Observability", body="<p>We do not yet measure client errors.</p>"
    )
    denied = _note(
        "n2", title="Secret gaps", body="<p>Unresolved observability gaps everywhere.</p>"
    )
    policy = _DenyingPolicy(denied={"n2"})
    discovery, _ = _discovery(policy, [readable, denied])

    result = discovery.discover(
        _FakeUow([readable, denied]),  # type: ignore[arg-type]
        principal=_principal(),
        question=QUESTION,
        query_terms=QUERY_TERMS,
    )

    assert {item.note_id for item in result.evidence} == {"n1"}
    assert result.candidate_count == 2
    assert result.authorized_count == 1, "a note the policy denied was counted as authorized"
    assert result.authorized_count < result.candidate_count
    assert sorted(policy.asked) == ["n1", "n2"], (
        "every candidate must be put through the policy, not just the ones the "
        "query happened to return"
    )


def test_a_denied_note_is_never_quoted() -> None:
    """The exclusion has to happen before the excerpt is built, not after."""
    denied = _note(
        "n2",
        title="Secret gaps",
        body="<p>The observability gap is unresolved and the owner is Marcus.</p>",
    )
    policy = _DenyingPolicy(denied={"n2"})
    discovery, _ = _discovery(policy, [denied])

    result = discovery.discover(
        _FakeUow([denied]),  # type: ignore[arg-type]
        principal=_principal(),
        question=QUESTION,
        query_terms=QUERY_TERMS,
    )

    assert result.evidence == ()
    assert result.authorized_count == 0
    quoted = " ".join(item.excerpt for item in result.evidence)
    assert "Marcus" not in quoted


def test_the_repository_query_is_caller_scoped() -> None:
    """The other half of the pair: the scan is filtered by the caller's own id."""
    note = _note("n1", title="Observability", body="<p>We do not yet measure client errors.</p>")
    policy = _DenyingPolicy(denied=set())
    discovery, uow = _discovery(policy, [note])

    discovery.discover(
        uow,  # type: ignore[arg-type]
        principal=_principal(),
        question=QUESTION,
        query_terms=QUERY_TERMS,
    )

    assert uow.notes.calls, "discovery must ask the repository for candidates"
    assert uow.notes.calls[0]["user_id"] == CALLER
