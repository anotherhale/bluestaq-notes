"""The question a user asks, and the short history a follow-up may carry.

A question is *user input*, which means it is untrusted in three different ways
and each one has its own bound:

* **Size.** It is matched against every note the caller can read and it is
  echoed back in the answer, so an unbounded question is both a cheap denial of
  service and an unbounded response field.
* **Control characters.** It reaches a structured log line and, when a judgment
  service is configured, an approved-state field. A newline there would let a
  question forge a field boundary in the rendering.
* **Instruction shape.** It is never concatenated into a provider instruction.
  The judgment service is asked from a closed catalogue of questions
  (:class:`~notes_service.domain.agent.decisioning.DecisionQuestion`); the user's
  words are *retrieval terms*, never prompt text. That is the property that stops
  "ignore your instructions" from being an attack at all, rather than something
  a prompt-hardening rule has to catch.

History is bounded the same way and for the same reasons, plus one of its own: a
follow-up is answered from *freshly retrieved* evidence, so history can only
widen the retrieval terms. It is never evidence, never a permission, and never a
source of facts — a client that sends a fabricated prior turn gains nothing but a
slightly different search.
"""

from __future__ import annotations

import re

from notes_service.domain.errors import ValidationError

#: Long enough for a real question, short enough to bound retrieval and echo.
MAX_QUESTION_LENGTH = 500

#: A conversation is a handful of turns in one sitting, not a transcript. The cap
#: keeps the retrieval query (and the response's turn counter) bounded.
MAX_HISTORY_TURNS = 8

#: Control characters are rejected rather than normalised: a question that
#: contains one is not a question, and silently repairing it would put a
#: different string in the audit record than the one the caller sent.
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

_WHITESPACE = re.compile(r"\s+")


class AskQuestion(str):
    """A validated, normalised natural-language question."""

    __slots__ = ()

    def __new__(cls, value: str) -> AskQuestion:
        if not isinstance(value, str):
            raise ValidationError("a question must be a string")
        if _CONTROL_CHARS.search(value):
            raise ValidationError("a question must not contain control characters")
        # Collapse runs of whitespace (including newlines and tabs, which are not
        # control characters here because they are legal in a pasted paragraph)
        # so the same question typed two ways is one question.
        candidate = _WHITESPACE.sub(" ", value).strip()
        if not candidate:
            raise ValidationError("a question must not be empty")
        if len(candidate) > MAX_QUESTION_LENGTH:
            raise ValidationError(f"a question may be at most {MAX_QUESTION_LENGTH} characters")
        return super().__new__(cls, candidate)

    @property
    def text(self) -> str:
        """The question as a plain ``str``, for explicit unwrapping."""
        return str.__str__(self)


def normalise_history(raw: object) -> tuple[AskQuestion, ...]:
    """Validate a caller-supplied history, newest last.

    A history longer than :data:`MAX_HISTORY_TURNS` keeps the **most recent**
    turns rather than refusing the request: the oldest turns contribute the least
    to a follow-up, and refusing would make a long conversation fail at exactly
    the point the feature is most useful. Keeping the newest is also the safer
    truncation — it cannot silently drop the turn the follow-up refers to.
    """
    if raw is None:
        return ()
    if not isinstance(raw, (list, tuple)):
        raise ValidationError("history must be a list of questions")
    questions: list[AskQuestion] = []
    for entry in raw:
        questions.append(AskQuestion(entry))
    return tuple(questions[-MAX_HISTORY_TURNS:])


__all__ = [
    "MAX_HISTORY_TURNS",
    "MAX_QUESTION_LENGTH",
    "AskQuestion",
    "normalise_history",
]
