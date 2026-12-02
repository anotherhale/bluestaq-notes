"""``/api/v1/ask`` — evidence-backed answers over notes the caller may read.

Two endpoints, and the split between them is the security story:

* ``GET /ask/status`` reads settings and nothing else. It answers "is this
  available, what would judge it, what should I ask first" so the UI can render
  honestly without hardcoding a provider name or a prompt.
* ``POST /ask`` answers a question. It takes no identity, no owner, and no
  permission from the body: the caller is the authenticated principal, and every
  note the answer can quote is one that principal could already open through
  ``GET /notes/{id}``.

The response is the disclosure. Each answer says which provider was asked, in
which mode, what it was allowed to see, how many of its opinions were used, and
how long each stage took — because a demo that looks like a live model and is not
one is a misrepresentation, and the only defence is making the difference visible
in the same payload as the answer.

There is no endpoint here that reads a note for a citation. A citation carries a
``note_id`` and the client opens it through the normal note route, so a citation
cannot become a privileged read path that skips authorization.
"""

from __future__ import annotations

from fastapi import APIRouter

from notes_service.application.errors import ResourceNotFound
from notes_service.domain.ask.question import (
    MAX_HISTORY_TURNS,
    MAX_QUESTION_LENGTH,
    AskQuestion,
    normalise_history,
)
from notes_service.presentation.dependencies import (
    ContainerDep,
    PrincipalDep,
    RateLimitDep,
)
from notes_service.presentation.schemas import (
    AskAnswerResponse,
    AskProviderStatusResponse,
    AskRequest,
    AskStatusResponse,
)

router = APIRouter(prefix="/ask", tags=["ask"])


@router.get(
    "/status",
    response_model=AskStatusResponse,
    summary="Whether Ask is available, what would judge it, and how to use it",
    dependencies=[RateLimitDep],
)
def get_ask_status(principal: PrincipalDep, container: ContainerDep) -> AskStatusResponse:
    """Report the Ask configuration. Reads no note and asks no provider."""
    status = container.get_ask_status().run(principal)
    return AskStatusResponse(
        enabled=status.enabled,
        provider=AskProviderStatusResponse(
            name=status.provider_name,
            mode=status.provider_mode,
            model=status.provider_model,
            judgment_enabled=status.judgment_enabled,
            scope=status.judgment_scope,
            is_live=status.is_live,
        ),
        suggested_questions=list(status.suggested_questions),
        max_question_length=MAX_QUESTION_LENGTH,
        max_history_turns=MAX_HISTORY_TURNS,
    )


@router.post(
    "",
    response_model=AskAnswerResponse,
    summary="Answer a question from the notes the caller can read",
    dependencies=[RateLimitDep],
)
def ask(request: AskRequest, principal: PrincipalDep, container: ContainerDep) -> AskAnswerResponse:
    """Answer one turn, freshly authorized.

    A follow-up carries the conversation id and the prior questions. Neither is
    trusted: the id is only a label, and the prior questions only widen retrieval.
    Evidence is re-discovered and re-authorized on every turn, so a permission
    revoked between two questions takes effect on the second.

    When the feature is switched off the route is ``404``, not ``403``: the caller
    has no permission to gain and the feature's absence is not their business.
    """
    if not container.settings.ask_enabled:
        raise ResourceNotFound("ask is not enabled")
    answer = container.ask_bluestaq().run(
        principal,
        question=AskQuestion(request.question),
        history=normalise_history(request.history),
        conversation_id=request.conversation_id,
    )
    return AskAnswerResponse.from_domain(answer)
