"""Choosing and bounding the passage a citation quotes.

An answer that cites a whole note is not checkable: the reader has to re-read the
document to find the sentence that supports the claim. So every citation names a
*single* passage — the best-matching section of the note — and the exact text of
that passage.

The selection is deterministic and explainable:

1. A section scores on how many of the question's terms it contains.
2. A term that appears in the section's *heading* counts double, because a
   heading states the subject while a body mentions it in passing.
3. Ties break toward the earlier section, so the same note always yields the
   same excerpt for the same question.

When nothing matches, the first non-empty section is used rather than nothing:
a note selected by its title is still worth quoting, and "no excerpt" would turn
a weak match into a silent omission.

The excerpt is bounded on a sentence boundary where one exists, so a quote does
not end mid-word and a reader can see the claim in its own context.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from notes_service.domain.ask.text import Section, section_text, terms

#: The longest passage a citation may quote. Long enough for a paragraph of
#: rationale, short enough that a citation stays a citation.
MAX_EXCERPT_LENGTH = 400

#: Below this, a "sentence boundary" is more likely to be an abbreviation or a
#: bullet marker than the end of the thought, so truncation falls back to a word
#: boundary instead of returning a fragment.
MIN_EXCERPT_LENGTH = 80

_SENTENCE_ENDINGS = (". ", "! ", "? ", "; ")


def truncate_on_boundary(text: str, limit: int = MAX_EXCERPT_LENGTH) -> str:
    """Bound ``text`` without cutting a word in half.

    Prefers the last sentence end inside the window, then the last space. The
    ellipsis marks that the passage continues, so a reader never mistakes a
    truncated quote for a complete one.
    """
    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text
    window = text[:limit]
    for ending in _SENTENCE_ENDINGS:
        index = window.rfind(ending)
        if index >= MIN_EXCERPT_LENGTH:
            return window[: index + len(ending)].strip()
    space = window.rfind(" ")
    if space >= MIN_EXCERPT_LENGTH:
        window = window[:space]
    return window.rstrip(" ,;:-") + "\u2026"


@dataclass(frozen=True, slots=True)
class Excerpt:
    """One quoted passage and the section it came from."""

    heading: str | None
    text: str

    @property
    def is_usable(self) -> bool:
        return bool(self.text)


def _score(
    section: Section,
    query_terms: frozenset[str],
    topic_scorer: Callable[[str], int] | None,
) -> float:
    heading_terms = terms(section.heading or "")
    body_terms = terms(section.text)
    heading_hits = len(heading_terms & query_terms)
    body_hits = len(body_terms & query_terms)
    score = float(heading_hits * 2 + body_hits)
    if topic_scorer is not None:
        # A survey question contributes almost no terms of its own, so the theme a
        # passage evidences is what makes it worth quoting. Weighted above the
        # heading bonus: a section that states a theme's subject is a better quote
        # than one that merely repeats a question word.
        score += float(topic_scorer(section_text(section))) * 3
    return score


def select_excerpt(
    sections: tuple[Section, ...],
    query_terms: frozenset[str],
    *,
    limit: int = MAX_EXCERPT_LENGTH,
    topic_scorer: Callable[[str], int] | None = None,
) -> Excerpt | None:
    """Pick the best passage for ``query_terms``, or the first usable one.

    ``topic_scorer`` is supplied when the question is a survey (see
    :mod:`notes_service.domain.ask.intent`): it scores a passage by how strongly it
    evidences a known theme, which is what makes a survey quote the paragraph that
    states the problem rather than the note's opening pleasantry.

    Returns ``None`` only when the note has no text at all, which is a real state
    (an empty note) and must not be confused with a weak match.
    """
    usable = tuple(section for section in sections if not section.is_empty)
    if not usable:
        return None

    best = usable[0]
    best_score = -1.0
    for section in usable:
        score = _score(section, query_terms, topic_scorer)
        # ``>`` (not ``>=``) keeps the earlier section on a tie, so the same note
        # and question always produce the same excerpt.
        if score > best_score:
            best = section
            best_score = score
    # The heading is provenance, not part of the quote: repeating it inside the
    # excerpt would show the same words twice in the UI.
    return Excerpt(heading=best.heading, text=truncate_on_boundary(best.text, limit))


def terms_for_note(title: str, sections: tuple[Section, ...]) -> frozenset[str]:
    """Every term a note contains, title included.

    Used for the *note-level* relevance gate: a note qualifies as a candidate
    when it shares a term with the question anywhere, and the section-level
    selection then decides what to quote.
    """
    collected = set(terms(title))
    for section in sections:
        collected |= terms(section_text(section))
    return frozenset(collected)


__all__ = [
    "MAX_EXCERPT_LENGTH",
    "MIN_EXCERPT_LENGTH",
    "Excerpt",
    "select_excerpt",
    "terms_for_note",
    "truncate_on_boundary",
]
