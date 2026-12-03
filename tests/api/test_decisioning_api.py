"""The ``/api/v1/decisioning`` demonstration surface, end to end.

Three things are worth proving at the HTTP boundary that a unit test cannot:

* the route exists and is wired through the container;
* a *real* System One adapter, reached over a fake socket, produces a structured
  decision that the response schema carries intact — this is the "live" path
  minus the network;
* the response never becomes something a client could act on as authority.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from notes_service.bootstrap.config import DatabaseProvider, Environment, Settings
from tests.conftest import ALICE, BOB, auth_headers

ADMIN = "/api/v1/decisioning/scenarios/admin_access_review"
SHARING = "/api/v1/decisioning/scenarios/note_share_risk"


def _decisioning_settings() -> Settings:
    return Settings(
        environment=Environment.TESTING,
        database_provider=DatabaseProvider.SQLITE,
        database_url="sqlite://",
        auth_demo_enabled=True,
        rate_limit_enabled=False,
        log_json=False,
        log_level="WARNING",
        decisioning_enabled=True,
        decisioning_min_confidence=0.5,
    )


@pytest.fixture
def decisioning_client(engine: Any, seeded: None, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """An app whose container selects the stub provider, with judgment enabled."""
    from notes_service.bootstrap import app as app_module
    from notes_service.bootstrap.container import build_container as real_build

    settings = _decisioning_settings()
    monkeypatch.setattr(
        app_module, "build_container", lambda _settings: real_build(settings, engine=engine)
    )
    application = app_module.create_app(settings)
    with TestClient(application) as test_client:
        yield test_client


def test_status_reports_the_provider_without_asking_it(decisioning_client: TestClient) -> None:
    response = decisioning_client.get("/api/v1/decisioning/status", headers=auth_headers(ALICE))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["enabled"] is True
    assert body["provider_name"] == "stub"
    assert body["model"] is None
    assert body["advisory_only"] is True
    assert set(body["scenarios"]) == {"admin_access_review", "note_share_risk"}


def test_scenario_returns_structured_questions_with_an_abstention_reason(
    decisioning_client: TestClient,
) -> None:
    """The stub has no opinion, and the response says *why* rather than just "no"."""
    response = decisioning_client.post(ADMIN, headers=auth_headers(ALICE))
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["advisory_only"] is True
    assert body["scenario"] == "admin_access_review"
    assert body["provider_name"] == "stub"
    assert len(body["questions"]) == 3
    for question in body["questions"]:
        assert question["outcome"] == "abstained"
        assert question["accepted"] is False
        assert question["abstention_reason"] in {
            "provider_error",
            "malformed_output",
            "low_confidence",
        }
        assert question["explanation"]
        assert question["context_hash"]


def test_scenario_discloses_only_approved_state(decisioning_client: TestClient) -> None:
    body = decisioning_client.post(SHARING, headers=auth_headers(ALICE)).json()
    # The scenario's own facts are present...
    assert "internal" in body["state"]
    # ...and nothing that identifies a tenant object or a person is.
    assert "@" not in body["state"]
    assert "note_id" not in body["state"]


def test_unknown_scenario_is_404(decisioning_client: TestClient) -> None:
    response = decisioning_client.post(
        "/api/v1/decisioning/scenarios/free_text_prompt", headers=auth_headers(ALICE)
    )
    assert response.status_code == 404


def test_scenario_requires_authentication(decisioning_client: TestClient) -> None:
    assert decisioning_client.post(ADMIN).status_code == 401


def test_disabled_decisioning_still_answers_with_an_explanation(client: TestClient) -> None:
    """The default test settings leave judgment off; the route must still explain."""
    body = client.post(ADMIN, headers=auth_headers(ALICE)).json()
    assert body["enabled"] is False
    assert {q["abstention_reason"] for q in body["questions"]} == {"disabled"}


# --------------------------------------------------------------------------
# The real adapter, end to end through HTTP with a fake socket.
# --------------------------------------------------------------------------


def _fake_systemone(request: httpx.Request) -> httpx.Response:
    """Answer each typed question the way System One does."""
    body = json.loads(request.content)
    question = body["questions"]["decision"]
    if question["type"] == "choice":
        first = sorted(question["criteria"])[0]
        answer: dict[str, Any] = {
            "type": "choice",
            "choice": first,
            "confidence": 0.82,
            "probabilities": {first: 0.82},
        }
    elif question["type"] == "noul":
        answer = {"type": "noul", "noul": 0.88}
    else:
        answer = {
            "type": "score",
            "score": 2.0,
            "confidence": 0.71,
            "probabilities": {"0": 0.05, "1": 0.2, "2": 0.55, "3": 0.15, "4": 0.05},
        }
    return httpx.Response(
        200,
        json={
            "model": "jev-1.13-free",
            "answers": {"decision": answer},
            "usage": {"input_tokens": 120, "output_tokens": 40},
        },
    )


@pytest.fixture
def systemone_client(engine: Any, seeded: None, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """An app whose container selects System One, with the socket faked.

    Built without a scope override, so these tests exercise the default an
    operator gets by saying nothing — the setting that must keep text in-process.
    """
    with _systemone_test_client(engine, monkeypatch) as test_client:
        yield test_client


@pytest.fixture
def systemone_excerpts_client(
    engine: Any, seeded: None, monkeypatch: pytest.MonkeyPatch
) -> TestClient:
    """The same app with the operator's disclosure switch on."""
    with _systemone_test_client(engine, monkeypatch, scope="excerpts") as test_client:
        yield test_client


@contextmanager
def _systemone_test_client(
    engine: Any, monkeypatch: pytest.MonkeyPatch, *, scope: str | None = None
) -> Iterator[TestClient]:
    from notes_service.bootstrap import app as app_module
    from notes_service.bootstrap.container import build_container as real_build
    from notes_service.infrastructure.decisioning import stateful_factory

    real_provider = stateful_factory.SystemOneDecisionProvider

    def _provider(**kwargs: Any) -> Any:
        kwargs["http_client"] = httpx.Client(transport=httpx.MockTransport(_fake_systemone))
        return real_provider(**kwargs)

    monkeypatch.setattr(stateful_factory, "SystemOneDecisionProvider", _provider)

    overrides = {} if scope is None else {"ask_judgment_scope": scope}
    settings = Settings(
        environment=Environment.TESTING,
        database_provider=DatabaseProvider.SQLITE,
        database_url="sqlite://",
        auth_demo_enabled=True,
        rate_limit_enabled=False,
        log_json=False,
        log_level="WARNING",
        decisioning_enabled=True,
        decisioning_min_confidence=0.5,
        decisioning_provider="systemone",
        decisioning_systemone_api_key="sk-test",
        decisioning_systemone_model="jev-1.13-free",
        **overrides,
    )
    monkeypatch.setattr(
        app_module, "build_container", lambda _settings: real_build(settings, engine=engine)
    )
    application = app_module.create_app(settings)
    with TestClient(application) as test_client:
        yield test_client


def test_live_systemone_scenario_produces_structured_decisions(
    systemone_client: TestClient,
) -> None:
    response = systemone_client.post(ADMIN, headers=auth_headers(ALICE))
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["provider_name"] == "systemone"
    assert body["model"] == "jev-1.13-free"

    by_question = {q["question"]: q for q in body["questions"]}
    purpose = by_question["purpose_consistency"]
    path = by_question["review_path"]

    # noul -> score with TypeSafe's confidence formula.
    assert purpose["outcome"] == "decided"
    assert purpose["accepted"] is True
    assert purpose["score"] == pytest.approx(0.88)
    assert purpose["confidence"] == pytest.approx(0.76)
    assert {p["label"] for p in purpose["probabilities"]} == {"true", "false"}

    # choice -> the offered candidate, with its distribution intact.
    assert path["outcome"] == "decided"
    assert path["choice"] == "elevated_review"
    assert path["probabilities"] == [{"label": "elevated_review", "probability": 0.82}]
    assert path["threshold"] == 0.5


def test_live_systemone_choice_question_keeps_its_candidates(
    systemone_client: TestClient,
) -> None:
    body = systemone_client.post(SHARING, headers=auth_headers(ALICE)).json()
    risk = {q["question"]: q for q in body["questions"]}["sharing_risk_category"]
    assert risk["kind"] == "operation_classification"
    assert risk["choice"] in {"low_risk", "moderate_risk", "high_risk"}
    assert risk["probabilities"] == [{"label": risk["choice"], "probability": 0.82}]


def test_live_response_carries_no_authority_field(systemone_client: TestClient) -> None:
    body = systemone_client.post(ADMIN, headers=auth_headers(ALICE)).json()
    for forbidden in ("approved", "granted", "allowed", "capability", "permission"):
        assert forbidden not in json.dumps(body)


# --------------------------------------------------------------------------
# The evidence-backed note review: one authorized note, one closed question.
# --------------------------------------------------------------------------


def _create_note(client: TestClient, *, title: str, content: str) -> str:
    response = client.post(
        "/api/v1/notes",
        headers=auth_headers(ALICE),
        json={"title": title, "content": content},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_note_review_returns_an_advisory_with_its_evidence(systemone_client: TestClient) -> None:
    note_id = _create_note(
        systemone_client,
        title="Vendor renewal",
        content="<p>renewal due in March, 12% uplift</p>",
    )

    response = systemone_client.post(
        f"/api/v1/decisioning/notes/{note_id}/review", headers=auth_headers(ALICE)
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["note_id"] == note_id
    assert body["question"] == "sharing_risk_category"
    assert body["advisory_only"] is True
    assert body["provider_name"] == "systemone"
    assert body["model"] == "jev-1.13-free"
    assert body["outcome"] == "decided"
    assert body["choice"] in {"low_risk", "moderate_risk", "high_risk"}
    assert body["threshold"] == 0.5
    assert body["context_hash"]
    assert "note_title" in body["state_fields"]
    # Default scope: the note's text never leaves the process.
    assert "content_excerpt" not in body["state_fields"]
    assert "12%" not in body["state"]
    assert body["excerpt_truncated"] is False


def test_note_review_reports_when_the_excerpt_it_sent_was_cut(
    systemone_excerpts_client: TestClient,
) -> None:
    note_id = _create_note(
        systemone_excerpts_client, title="Long", content="<p>" + "a" * 5000 + "</p>"
    )

    response = systemone_excerpts_client.post(
        f"/api/v1/decisioning/notes/{note_id}/review", headers=auth_headers(ALICE)
    )

    assert response.status_code == 200, response.text
    body = response.json()
    # The excerpt travels, it is marked as cut, and the cut fits inside the cap —
    # otherwise the envelope would withhold the field and the provider would be
    # asked about a note whose text it never saw.
    assert "content_excerpt" in body["state_fields"]
    assert body["over_cap_context_fields"] == []
    assert "\u2026" in body["state"]
    assert body["excerpt_truncated"] is True


def test_note_review_asks_only_about_a_note_the_caller_can_read(
    systemone_client: TestClient,
) -> None:
    note_id = _create_note(systemone_client, title="Private", content="<p>alice only</p>")

    response = systemone_client.post(
        f"/api/v1/decisioning/notes/{note_id}/review", headers=auth_headers(BOB)
    )

    assert response.status_code == 404


def test_note_review_rejects_a_question_outside_the_closed_set(
    systemone_client: TestClient,
) -> None:
    note_id = _create_note(systemone_client, title="x", content="<p>y</p>")

    response = systemone_client.post(
        f"/api/v1/decisioning/notes/{note_id}/review",
        params={"question": "purpose_consistency"},
        headers=auth_headers(ALICE),
    )

    assert response.status_code == 422


def test_note_review_requires_authentication(systemone_client: TestClient) -> None:
    note_id = _create_note(systemone_client, title="x", content="<p>y</p>")
    assert systemone_client.post(f"/api/v1/decisioning/notes/{note_id}/review").status_code == 401
