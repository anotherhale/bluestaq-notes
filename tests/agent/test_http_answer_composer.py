"""The model-backed composer: what it may write, and what it may not.

The adapter's contract is narrower than "ask a model for an answer", and the
tests are organised around the narrowness:

* **Prose in, prose out.** The model writes a headline, titles, summaries,
  rationales and caveats. Each is bounded, and over-long prose is clipped rather
  than used to deny an answer.
* **Structure is derived, not trusted.** Citations are copied from the evidence,
  status and confidence come from the application's rules, priority is list order,
  and the theme comes from the cited sources. A model that says "still open" over
  evidence that says "we met the target" changes nothing but the wording.
* **Evidence cannot widen.** An unknown, empty, duplicated or oversized citation
  set is rejected outright, and rejection means the deterministic composer runs.
* **Transport failures degrade.** Every failure mode of the call itself is one
  outcome: the caller falls back.

A fake transport stands in for the network, so each assertion is about real
adapter behaviour against real bytes.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest

from notes_service.application.ports.answer_composition import (
    CompositionBrief,
    EvidenceRef,
)
from notes_service.bootstrap.config import Settings
from notes_service.domain.ask.answer import FindingStatus
from notes_service.domain.ask.evidence import EvidenceItem
from notes_service.domain.ask.topics import Topic
from notes_service.infrastructure.composition.composition_wire import (
    CompositionRejected,
    composition_from_payload,
    request_body,
)
from notes_service.infrastructure.composition.http_composer import (
    CompositionUnavailable,
    HttpAnswerComposer,
)

_ENDPOINT = "https://composer.example.test/v1/answer"
NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def _item(
    note_id: str,
    *,
    topic: Topic = Topic.MIGRATION_CLOSURE,
    excerpt: str = "The legacy note-store migration remains open.",
    relevance: float = 0.8,
    age_days: int = 1,
) -> EvidenceItem:
    return EvidenceItem(
        note_id=note_id,
        title=f"Note {note_id}",
        owner_display_name="Alex Morgan",
        owner_is_caller=True,
        updated_at=NOW - timedelta(days=age_days),
        section="Findings",
        excerpt=excerpt,
        topic=topic,
        relevance=relevance,
    )


def _brief(*items: EvidenceItem) -> CompositionBrief:
    refs = tuple(
        EvidenceRef(source_id=f"s{index + 1}", item=item) for index, item in enumerate(items)
    )
    return CompositionBrief(
        question="What are the biggest unresolved issues across our engineering projects?",
        prior_questions=(),
        evidence=refs,
        conflicts=(),
        advisory_available=False,
        newest_evidence_at=max((ref.item.updated_at for ref in refs), default=None),
        now=NOW,
    )


def _payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "headline": "One migration item is documented as unfinished.",
        "findings": [
            {
                "source_ids": ["s1"],
                "title": "Migration closure",
                "summary": "One note you can read describes the migration as unfinished.",
                "rationale": "It is the only source that speaks to the theme.",
            }
        ],
        "caveats": ["These are documented statements, not live tracker state."],
    }
    payload.update(overrides)
    return payload


# --------------------------------------------------------------------------
# What the model may write
# --------------------------------------------------------------------------


def test_a_legal_composition_becomes_a_composed_answer() -> None:
    brief = _brief(_item("note-1"))

    composed = composition_from_payload(_payload(), brief)

    assert composed.headline == "One migration item is documented as unfinished."
    assert len(composed.findings) == 1
    finding = composed.findings[0]
    assert finding.priority == 1
    assert finding.topic is Topic.MIGRATION_CLOSURE
    assert finding.citations[0].source_id == "s1"
    assert composed.caveats == ("These are documented statements, not live tracker state.",)


def test_the_citation_quote_is_copied_from_the_evidence_not_from_the_model() -> None:
    """A model cannot put words in a note's mouth: it never writes the quote."""
    brief = _brief(_item("note-1", excerpt="The migration remains open."))

    composed = composition_from_payload(
        _payload(
            findings=[
                {
                    "source_ids": ["s1"],
                    "title": "Migration",
                    "summary": 'The note says "we shipped it on Friday".',
                    "rationale": "Direct statement.",
                    "quote": "we shipped it on Friday",
                }
            ]
        ),
        brief,
    )

    assert composed.findings[0].citations[0].quote == "The migration remains open."


def test_a_model_cannot_report_completed_work_as_open() -> None:
    """Status is the application's reading of the source, not the model's."""
    brief = _brief(_item("note-1", excerpt="We met the target and closed the risk this quarter."))

    composed = composition_from_payload(
        _payload(
            findings=[
                {
                    "source_ids": ["s1"],
                    "title": "Still open",
                    "summary": "This work is blocked and still open.",
                    "rationale": "The model says so.",
                }
            ]
        ),
        brief,
    )

    assert composed.findings[0].status is FindingStatus.UNKNOWN


def test_status_is_documented_open_when_the_source_says_so() -> None:
    brief = _brief(_item("note-1", excerpt="The migration is not yet complete."))

    composed = composition_from_payload(_payload(), brief)

    assert composed.findings[0].status is FindingStatus.DOCUMENTED_OPEN


def test_the_theme_follows_the_cited_evidence() -> None:
    brief = _brief(
        _item("note-1", topic=Topic.OBSERVABILITY, excerpt="Observability gaps remain."),
        _item("note-2", topic=Topic.OBSERVABILITY, excerpt="Tracing is not yet in place."),
    )

    composed = composition_from_payload(
        _payload(
            findings=[
                {
                    "source_ids": ["s1", "s2"],
                    "title": "Security and retention",
                    "summary": "Two sources.",
                    "rationale": "Grouped.",
                }
            ]
        ),
        brief,
    )

    assert composed.findings[0].topic is Topic.OBSERVABILITY


def test_over_long_prose_is_clipped_not_rejected() -> None:
    brief = _brief(_item("note-1"))

    composed = composition_from_payload(
        _payload(
            findings=[
                {
                    "source_ids": ["s1"],
                    "title": "Migration",
                    "summary": "word " * 500,
                    "rationale": "because " * 200,
                }
            ]
        ),
        brief,
    )

    finding = composed.findings[0]
    assert len(finding.summary) <= 1_200
    assert len(finding.rationale) <= 600
    assert finding.summary.endswith("\u2026")


# --------------------------------------------------------------------------
# What the model may not write
# --------------------------------------------------------------------------


def test_an_unknown_source_id_is_rejected() -> None:
    brief = _brief(_item("note-1"))

    with pytest.raises(CompositionRejected):
        composition_from_payload(
            _payload(
                findings=[
                    {
                        "source_ids": ["s1", "s9"],
                        "title": "Migration",
                        "summary": "Two sources.",
                        "rationale": "Grouped.",
                    }
                ]
            ),
            brief,
        )


def test_a_finding_with_no_source_is_rejected() -> None:
    brief = _brief(_item("note-1"))

    with pytest.raises(CompositionRejected):
        composition_from_payload(
            _payload(findings=[{"source_ids": [], "title": "x", "summary": "y", "rationale": "z"}]),
            brief,
        )


def test_a_finding_with_no_summary_is_rejected() -> None:
    """A missing summary must be a rejection, not a domain crash.

    ``Finding`` refuses an empty summary, so a composer that omits it would raise
    ``ValidationError`` out of this module and break the "a rejection is the only
    failure mode" contract the caller relies on.
    """
    brief = _brief(_item("note-1"))

    with pytest.raises(CompositionRejected):
        composition_from_payload(
            _payload(findings=[{"source_ids": ["s1"], "title": "x", "rationale": "z"}]),
            brief,
        )


def test_a_single_unbroken_token_is_clipped_within_the_domain_limit() -> None:
    """The ellipsis counts against the bound, so clipping cannot overshoot it."""
    brief = _brief(_item("note-1"))

    composed = composition_from_payload(
        _payload(
            findings=[
                {
                    "source_ids": ["s1"],
                    "title": "x",
                    "summary": "z" * 5_000,
                    "rationale": "because",
                }
            ]
        ),
        brief,
    )

    assert len(composed.findings[0].summary) <= 1_200


def test_a_duplicate_source_is_rejected() -> None:
    brief = _brief(_item("note-1"))

    with pytest.raises(CompositionRejected):
        composition_from_payload(
            _payload(
                findings=[
                    {
                        "source_ids": ["s1", "s1"],
                        "title": "x",
                        "summary": "y",
                        "rationale": "z",
                    }
                ]
            ),
            brief,
        )


def test_no_findings_is_rejected_so_the_reviewed_no_evidence_wording_survives() -> None:
    brief = _brief(_item("note-1"))

    with pytest.raises(CompositionRejected):
        composition_from_payload(_payload(findings=[]), brief)


def test_too_many_findings_is_rejected() -> None:
    brief = _brief(*[_item(f"note-{index}") for index in range(1, 9)])
    finding = {"source_ids": ["s1"], "title": "x", "summary": "y", "rationale": "z"}

    with pytest.raises(CompositionRejected):
        composition_from_payload(_payload(findings=[finding] * 7), brief)


def test_a_non_string_field_is_rejected() -> None:
    brief = _brief(_item("note-1"))

    with pytest.raises(CompositionRejected):
        composition_from_payload(_payload(headline={"text": "nope"}), brief)


def test_an_empty_headline_is_rejected() -> None:
    brief = _brief(_item("note-1"))

    with pytest.raises(CompositionRejected):
        composition_from_payload(_payload(headline="   "), brief)


def test_too_many_caveats_is_rejected() -> None:
    brief = _brief(_item("note-1"))

    with pytest.raises(CompositionRejected):
        composition_from_payload(_payload(caveats=["caveat"] * 9), brief)


# --------------------------------------------------------------------------
# The request that leaves
# --------------------------------------------------------------------------


def test_the_request_carries_only_the_brief() -> None:
    brief = _brief(_item("note-1"))

    body = request_body(brief, model="jev-1")

    assert set(body) == {
        "instruction",
        "question",
        "prior_questions",
        "advisory_available",
        "evidence",
        "conflicts",
        "output_schema",
        "model",
    }
    assert body["evidence"] == [
        {
            "source_id": "s1",
            "topic": "migration_closure",
            "section": "Findings",
            "excerpt": "The legacy note-store migration remains open.",
            "age_days": 1,
            "owner_is_caller": True,
        }
    ]
    # No principal, no note id, no owner name, no correlation id.
    serialised = json.dumps(body)
    assert "note-1" not in serialised
    assert "Alex Morgan" not in serialised


def test_prior_questions_are_bounded() -> None:
    brief = CompositionBrief(
        question="and the second one?",
        prior_questions=tuple(f"question {index}" for index in range(12)),
        evidence=(EvidenceRef(source_id="s1", item=_item("note-1")),),
        conflicts=(),
        advisory_available=False,
        newest_evidence_at=NOW,
        now=NOW,
    )

    assert len(request_body(brief)["prior_questions"]) == 5


# --------------------------------------------------------------------------
# Transport
# --------------------------------------------------------------------------


def _client(handler: Any) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def _composer(handler: Any, **kwargs: Any) -> HttpAnswerComposer:
    return HttpAnswerComposer(
        name="http-composer",
        endpoint=_ENDPOINT,
        http_client=_client(handler),
        **kwargs,
    )


def test_a_good_answer_is_composed_over_the_wire() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(200, json=_payload())

    composed = _composer(handler, api_key="secret-key").compose(_brief(_item("note-1")))

    assert composed.findings[0].citations[0].source_id == "s1"
    assert seen["auth"] == "Bearer secret-key"
    assert "secret-key" not in json.dumps(seen["body"])


def test_a_non_200_response_is_unavailable() -> None:
    composer = _composer(lambda request: httpx.Response(500, json={"error": "boom"}))

    with pytest.raises(CompositionUnavailable):
        composer.compose(_brief(_item("note-1")))


def test_an_oversized_declared_body_is_refused_before_reading() -> None:
    composer = _composer(
        lambda request: httpx.Response(
            200, json=_payload(), headers={"content-length": str(1024 * 1024)}
        )
    )

    with pytest.raises(CompositionUnavailable):
        composer.compose(_brief(_item("note-1")))


def test_a_non_json_body_is_unavailable() -> None:
    composer = _composer(lambda request: httpx.Response(200, text="not json"))

    with pytest.raises(CompositionUnavailable):
        composer.compose(_brief(_item("note-1")))


def test_a_transport_error_is_unavailable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("unreachable")

    with pytest.raises(CompositionUnavailable):
        _composer(handler).compose(_brief(_item("note-1")))


def test_an_empty_brief_is_unavailable_so_the_deterministic_wording_is_used() -> None:
    composer = _composer(lambda request: httpx.Response(200, json=_payload()))

    with pytest.raises(CompositionUnavailable):
        composer.compose(_brief())


@pytest.mark.parametrize(
    "kwargs",
    [
        {"endpoint": "http://composer.example.test/v1/answer"},
        {"endpoint": _ENDPOINT, "timeout_seconds": 0},
        {"endpoint": _ENDPOINT, "name": ""},
    ],
)
def test_an_unsafe_configuration_cannot_be_constructed(kwargs: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        HttpAnswerComposer(**kwargs)


# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------


@pytest.fixture
def isolated_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Settings read the process environment and a ``.env`` file.

    Without this, a developer who has exported ``ASK_COMPOSER_ENDPOINT`` to try the
    feature sees these tests fail for a reason that has nothing to do with the
    code.
    """
    for name in (
        "ASK_COMPOSER",
        "ASK_COMPOSER_ENDPOINT",
        "ASK_COMPOSER_API_KEY",
        "ASK_COMPOSER_MODEL",
        "ASK_COMPOSER_PROVIDER_NAME",
        "ASK_COMPOSER_TIMEOUT_SECONDS",
    ):
        monkeypatch.delenv(name, raising=False)


def _settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "environment": "development",
        "database_provider": "sqlite",
        "database_url": "sqlite:///./test.db",
    }
    base.update(overrides)
    return Settings(_env_file=None, **base)  # type: ignore[call-arg]


def test_the_default_composer_is_deterministic(isolated_env: None) -> None:
    assert _settings().ask_composer == "deterministic"


def test_selecting_the_model_composer_requires_an_endpoint(isolated_env: None) -> None:
    with pytest.raises(ValueError, match="requires ask_composer_endpoint"):
        _settings(ask_composer="model")


def test_an_endpoint_without_selection_is_refused(isolated_env: None) -> None:
    with pytest.raises(ValueError, match="must be selected explicitly"):
        _settings(ask_composer_endpoint=_ENDPOINT)


def test_an_unknown_composer_is_refused(isolated_env: None) -> None:
    with pytest.raises(ValueError, match="ask_composer must be one of"):
        _settings(ask_composer="llm")


def test_a_plaintext_composer_endpoint_is_refused(isolated_env: None) -> None:
    with pytest.raises(ValueError, match="https"):
        _settings(ask_composer="model", ask_composer_endpoint="http://composer.test/answer")
