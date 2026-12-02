"""``/api/v1/ask`` — the end-to-end Ask Bluestaq contract over the showcase data.

These tests act as the personas over HTTP, against the real container, the real
authorization provider, and the seeded showcase graph. A unit test can prove the
discovery service excludes a note; only this file proves the *route* cannot be
talked into including one, and that a citation the UI renders resolves to a note
the same caller can open.

The single most important assertion is negative: the answer must never contain a
title, a quotation, or a source id belonging to a note the caller cannot read.
Everything else — ranking, wording, caveats — can regress without a security
consequence. That one cannot.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from notes_service.bootstrap.config import Settings
from notes_service.domain.ask.topics import Topic, classify
from notes_service.infrastructure.db.models import NotePermissionRow, NoteRow
from notes_service.infrastructure.db.showcase_content import SHOWCASE_USERS
from notes_service.infrastructure.db.showcase_seed import seed_showcase_data
from tests.conftest import CAROL, auth_headers

_REFERENCE = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)

IDS = {spec.key: spec.id for spec in SHOWCASE_USERS}

SHOWCASE_QUESTION = "What are the biggest unresolved issues across our engineering projects?"

#: Notes the issue names as out of scope for Alex: Sarah's and Marcus's private
#: working documents. If any of these ever appears in Alex's answer, the permission
#: boundary has failed, whatever else the answer got right.
PRIVATE_TO_OTHERS = (
    "Technical Debt Register",
    "Engineering Retrospective",
    "Feature Prioritization",
    "Personal Notes",
)


def _as(key: str) -> dict[str, str]:
    return auth_headers(IDS[key])


@pytest.fixture
def showcase(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        seed_showcase_data(session, now=_REFERENCE)
        session.commit()


@pytest.fixture
def client_factory(
    engine: object,
    session_factory: sessionmaker[Session],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
):
    """Build a client from the real app, with settings overridden per test."""

    @contextmanager
    def _make(**overrides: object) -> Iterator[TestClient]:
        from notes_service.bootstrap import app as app_module
        from notes_service.bootstrap.container import build_container as real_build

        effective = settings.model_copy(update=overrides)
        monkeypatch.setattr(
            app_module, "build_container", lambda _settings: real_build(_settings, engine=engine)
        )
        application = app_module.create_app(effective)
        with session_factory() as session:
            seed_demo_users_if_needed(session)
            session.commit()
        with TestClient(application) as test_client:
            yield test_client

    return _make


def seed_demo_users_if_needed(session: Session) -> None:
    """The demo roster the ``X-Demo-User-ID`` header authenticates against."""
    from notes_service.infrastructure.db.seed import seed_demo_users

    seed_demo_users(session)


def _accessible_note_ids(session_factory: sessionmaker[Session], user_id: str) -> set[str]:
    """Every note the caller may read, read straight from the permission rows.

    Computed from the tables rather than from the API so a bug in the discovery
    query cannot make the assertion agree with itself.
    """
    caller = uuid.UUID(user_id)
    with session_factory() as session:
        owned = session.execute(select(NoteRow.id).where(NoteRow.owner_id == caller)).scalars()
        shared = session.execute(
            select(NotePermissionRow.note_id).where(NotePermissionRow.user_id == caller)
        ).scalars()
    return {str(note_id) for note_id in owned} | {str(note_id) for note_id in shared}


def _owned_note_ids(session_factory: sessionmaker[Session], user_id: str) -> set[str]:
    with session_factory() as session:
        owned = session.execute(
            select(NoteRow.id).where(NoteRow.owner_id == uuid.UUID(user_id))
        ).scalars()
        return {str(note_id) for note_id in owned}


def _note_titles_by_id(session_factory: sessionmaker[Session]) -> dict[str, str]:
    with session_factory() as session:
        rows = session.execute(select(NoteRow.id, NoteRow.title)).all()
    return {str(note_id): title for note_id, title in rows}


def _unreadable_notes(session_factory: sessionmaker[Session], user_id: str) -> dict[str, str]:
    """Notes that exist in the corpus but this caller may not read, id -> title."""
    accessible = _accessible_note_ids(session_factory, user_id)
    return {
        note_id: title
        for note_id, title in _note_titles_by_id(session_factory).items()
        if note_id not in accessible
    }


def _ask(client: TestClient, key: str, **payload: object) -> dict[str, object]:
    response = client.post(
        "/api/v1/ask",
        json={"question": SHOWCASE_QUESTION, **payload},
        headers=_as(key),
    )
    assert response.status_code == 200, response.text
    return response.json()


# -- status ---------------------------------------------------------------


def test_status_reports_a_truthful_stub_configuration(client_factory, showcase: None) -> None:
    with client_factory() as client:
        response = client.get("/api/v1/ask/status", headers=_as("alex"))

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["enabled"] is True
    # The offline adapter is the default, and the status must say so rather than
    # implying a vendor is judging. ``is_live`` is the field a UI keys on.
    assert body["provider"]["mode"] == "stub"
    assert body["provider"]["is_live"] is False
    assert body["provider"]["judgment_enabled"] is False
    assert body["provider"]["scope"] == "none"
    assert body["suggested_questions"] == [SHOWCASE_QUESTION]
    assert body["max_question_length"] > len(SHOWCASE_QUESTION)


def test_status_is_authenticated(client_factory) -> None:
    with client_factory() as client:
        response = client.get("/api/v1/ask/status")
    assert response.status_code == 401


# -- the showcase question ------------------------------------------------


def test_showcase_question_is_answered_from_authorized_notes(
    client_factory, session_factory, showcase: None
) -> None:
    with client_factory() as client:
        body = _ask(client, "alex")

    assert body["turn"] == 1
    assert body["question"] == SHOWCASE_QUESTION
    assert body["findings"], "the showcase question must produce at least one finding"

    sources = {source["id"]: source for source in body["sources"]}
    assert sources, "an answer with findings must list the notes it rests on"

    accessible = _accessible_note_ids(session_factory, IDS["alex"])
    for source in sources.values():
        assert source["note_id"] in accessible, (
            f"{source['title']!r} is not readable by Alex but was cited"
        )

    # Every citation points at a listed source, and every finding cites something:
    # a claim with no citation is exactly the unverifiable assertion this feature
    # exists to avoid.
    for finding in body["findings"]:
        assert finding["citations"], f"finding {finding['title']!r} has no citation"
        for citation in finding["citations"]:
            assert citation["source_id"] in sources
            assert citation["quote"].strip()

    titles = {source["title"] for source in sources.values()}
    unreadable = set(_unreadable_notes(session_factory, IDS["alex"]).values())
    # The fixture premise, stated so a change to the showcase roster fails here
    # rather than silently weakening the assertion below into a tautology.
    for private_title in PRIVATE_TO_OTHERS:
        assert private_title in unreadable, (
            f"{private_title!r} is readable by Alex; it is no longer a private-note probe"
        )
        assert private_title not in titles

    # The four themes the issue names as the expected shape of this answer. Asserting
    # the topics (not the prose) keeps the test about retrieval correctness while
    # leaving the composer free to change its wording.
    topics = {finding["topic"] for finding in body["findings"]}
    assert {"migration_closure", "write_performance", "observability"} <= topics


def test_answer_discloses_that_no_judgment_was_applied(client_factory, showcase: None) -> None:
    with client_factory() as client:
        body = _ask(client, "alex")

    provider = body["provider"]
    assert provider["mode"] == "stub"
    assert provider["is_live"] is False
    assert provider["scope"] == "none"
    assert provider["advisory"] == "disabled"
    # With judgment disabled the provider is never asked, so it can neither decide
    # nor abstain. A non-zero count here would mean the flag leaked.
    assert provider["decided_count"] == 0
    assert provider["abstained_count"] == 0
    assert any("deterministic" in caveat for caveat in body["caveats"])


def test_diagnostics_report_the_lifecycle_without_note_content(
    client_factory, showcase: None
) -> None:
    with client_factory() as client:
        body = _ask(client, "alex")

    diagnostics = body["diagnostics"]
    assert diagnostics["correlation_id"]
    assert diagnostics["turn"] == 1
    assert diagnostics["candidate_count"] >= diagnostics["authorized_count"]
    assert diagnostics["authorized_count"] >= diagnostics["evidence_count"] >= 1
    assert diagnostics["citation_count"] >= 1
    assert diagnostics["total_ms"] >= 0
    assert diagnostics["composition_fallback"] is False

    # No note text may leak through the diagnostics channel: it is logged, and a
    # log line is a second copy of the corpus with weaker access control.
    serialised = repr(diagnostics)
    for source in body["sources"]:
        assert source["excerpt"][:40] not in serialised


def test_an_unrelated_caller_cannot_see_sarahs_private_notes(
    client_factory, session_factory, showcase: None
) -> None:
    """The same question, asked by somebody else, must rest on *their* notes.

    Two claims, and the second is the one that matters. First, no cited note is
    outside the caller's readable set. Second, the corpus contains on-topic notes
    the caller cannot read — so their absence from the answer is a permission
    decision, not a coincidence of ranking. Without the second assertion a corpus
    where nothing was excluded would pass this test while proving nothing.
    """
    with client_factory() as client:
        body = _ask(client, "david")

    unreadable = _unreadable_notes(session_factory, IDS["david"])
    assert unreadable, "the fixture must contain notes David cannot read"

    cited = {source["note_id"] for source in body["sources"]}
    assert not (cited & set(unreadable)), "a cited note is not readable by the caller"

    with session_factory() as session:
        rows = session.execute(select(NoteRow.id, NoteRow.title, NoteRow.content)).all()
    on_topic_unreadable = {
        str(note_id)
        for note_id, title, content in rows
        if str(note_id) in unreadable and classify(f"{title} {content}") is not Topic.OTHER
    }
    assert on_topic_unreadable, (
        "no unreadable note is on-topic, so this test cannot prove the filter is load-bearing"
    )
    assert not (cited & on_topic_unreadable)


# -- follow-ups -----------------------------------------------------------


def test_follow_up_keeps_the_conversation_and_reauthorizes_evidence(
    client_factory, session_factory, showcase: None
) -> None:
    with client_factory() as client:
        first = _ask(client, "alex")
        conversation = first["conversation_id"]

        second = _ask(
            client,
            "alex",
            question="Which of those is closest to being finished?",
            conversation_id=conversation,
            history=[SHOWCASE_QUESTION],
        )

    assert second["conversation_id"] == conversation
    assert second["turn"] == 2
    assert second["diagnostics"]["history_turns"] == 1

    accessible = _accessible_note_ids(session_factory, IDS["alex"])
    for source in second["sources"]:
        assert source["note_id"] in accessible


def test_a_revoked_share_disappears_from_the_next_turn(
    client_factory, session_factory, showcase: None
) -> None:
    """Permission is re-checked per turn, not inherited from the previous answer.

    This is the attack the design exists to stop: answer a question while a share
    exists, have the share revoked, then ask a follow-up that leans on the answer
    already given. If evidence were cached, the second turn would still quote the
    note — and a citation would hand back a note id the caller may no longer open.
    """
    with client_factory() as client:
        first = _ask(client, "alex")

        # Every note Alex could read only through a share, captured before the
        # revocation so the assertion after it is about *these* notes.
        shared_ids = _accessible_note_ids(session_factory, IDS["alex"]) - _owned_note_ids(
            session_factory, IDS["alex"]
        )
        assert shared_ids, "the showcase must share at least one note with Alex"

        with session_factory() as session:
            rows = (
                session.execute(
                    select(NotePermissionRow).where(
                        NotePermissionRow.user_id == uuid.UUID(IDS["alex"])
                    )
                )
                .scalars()
                .all()
            )
            for row in rows:
                session.delete(row)
            session.commit()

        second = _ask(
            client,
            "alex",
            conversation_id=first["conversation_id"],
            history=[SHOWCASE_QUESTION],
        )

    cited_after = {source["note_id"] for source in second["sources"]}
    assert not (cited_after & shared_ids), "a turn reused evidence whose share had been revoked"


# -- input handling -------------------------------------------------------


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"question": ""},
        {"question": "   "},
        {"question": "x" * 3000},
        {"question": "what is happening?", "owner_id": "11111111-1111-1111-1111-111111111111"},
        {"question": "what is happening?", "history": ["a"] * 50},
    ],
)
def test_malformed_requests_are_rejected(client_factory, showcase: None, payload) -> None:
    with client_factory() as client:
        response = client.post("/api/v1/ask", json=payload, headers=_as("alex"))
    assert response.status_code == 422, response.text


def test_ask_can_be_switched_off(client_factory, showcase: None) -> None:
    with client_factory(ask_enabled=False) as client:
        status = client.get("/api/v1/ask/status", headers=_as("alex"))
        response = client.post(
            "/api/v1/ask", json={"question": SHOWCASE_QUESTION}, headers=_as("alex")
        )

    assert status.status_code == 200
    assert status.json()["enabled"] is False
    assert response.status_code == 404


def test_ask_requires_authentication(client_factory) -> None:
    with client_factory() as client:
        response = client.post("/api/v1/ask", json={"question": SHOWCASE_QUESTION})
    assert response.status_code == 401


def test_an_empty_corpus_abstains_instead_of_failing(client_factory) -> None:
    """A caller who has written nothing gets a clear abstention, not a 500."""
    with client_factory() as client:
        response = client.post(
            "/api/v1/ask",
            json={"question": SHOWCASE_QUESTION},
            headers=auth_headers(CAROL),
        )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["findings"] == []
    assert body["sources"] == []
    assert body["headline"]
    assert body["caveats"], "an empty answer must explain why it is empty"
