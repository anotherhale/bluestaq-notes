"""Deterministic text extraction from note HTML.

The Ask experience quotes note content, so "what the note says" must be produced
by code a test can pin, not by a model. This module turns sanitised note HTML into
ordered sections, each carrying the nearest heading, and derives the search terms
a question is matched on. It is pure: no I/O, no clock, no configuration.

Two properties are load-bearing:

* **A heading is provenance.** An excerpt is attributed to the section it came
  from, so a citation can say "Q4 Engineering Strategy / Cut p95 write latency"
  rather than pointing at a whole document. Attribution is what lets a reader
  check a claim instead of trusting the summary of it.
* **Only character data leaves.** The parser emits text, never markup, so a
  ``<script>`` body or an attribute cannot survive into a quote. Note content is
  already sanitised by :class:`~notes_service.domain.notes.value_objects.NoteContent`;
  this module is a second, narrower guarantee for the specific strings that will be
  displayed next to a claim and (in bounded form) shown to a judgment service.

Terms are normalised (lowercased, stopwords dropped, a light plural fold) so
"issues" in a question matches "issue" in a note. The fold is applied to *both*
sides of every comparison, so it cannot make two different words collide in one
direction only.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from html.parser import HTMLParser

#: A section is quoted, not reproduced. The cap keeps one pathological note from
#: dominating the memory a single question costs.
MAX_SECTION_TEXT_LENGTH = 8_000

#: A heading becomes a source's provenance label, and that label is bounded by the
#: answer contract. Bounding it here rather than trusting the note is a security
#: property, not tidiness: without it any user who can write a note can make Ask
#: fail for a *different* user whose question matches it, with an error that
#: blames the caller's perfectly valid question.
MAX_SECTION_HEADING_LENGTH = 200

_HEADING_TAGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
_BLOCK_TAGS = frozenset(
    {
        "p",
        "li",
        "ul",
        "ol",
        "div",
        "br",
        "tr",
        "td",
        "th",
        "table",
        "blockquote",
        "pre",
        "section",
        "article",
        "hr",
        *_HEADING_TAGS,
    }
)
#: Content that is never prose. ``nh3`` already removes these, so this is a
#: defence against a note that predates sanitisation or a future sanitiser change.
_SKIP_TAGS = frozenset({"script", "style", "noscript", "template"})

_WHITESPACE = re.compile(r"\s+")
_WORD = re.compile(r"[a-z0-9]+")

#: Short function words carry no retrieval signal and would make every section
#: look relevant to every question.
_STOPWORDS = frozenset(
    {
        "a",
        "about",
        "across",
        "after",
        "all",
        "also",
        "an",
        "and",
        "any",
        "are",
        "as",
        "at",
        "be",
        "been",
        "before",
        "being",
        "between",
        "both",
        "but",
        "by",
        "can",
        "could",
        "did",
        "do",
        "does",
        "doing",
        "done",
        "during",
        "each",
        "few",
        "for",
        "from",
        "further",
        "had",
        "has",
        "have",
        "having",
        "how",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "just",
        "me",
        "more",
        "most",
        "my",
        "no",
        "nor",
        "not",
        "now",
        "of",
        "off",
        "on",
        "once",
        "only",
        "or",
        "other",
        "our",
        "out",
        "over",
        "own",
        "same",
        "she",
        "should",
        "so",
        "some",
        "such",
        "than",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "those",
        "through",
        "to",
        "too",
        "under",
        "until",
        "up",
        "very",
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "while",
        "who",
        "whom",
        "why",
        "will",
        "with",
        "would",
        "you",
        "your",
    }
)

MIN_TERM_LENGTH = 3


def _fold(word: str) -> str:
    """A deterministic, symmetric plural fold.

    Deliberately not a stemmer: a real stemmer is a dependency and a source of
    surprises, and retrieval here only needs "issues" to find "issue". Both the
    question and the note text pass through this function, so a fold that is
    linguistically wrong is still *consistent*.
    """
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and word.endswith("ses"):
        return word[:-2]
    if len(word) > 4 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def terms(text: str) -> frozenset[str]:
    """The retrieval terms of a piece of text.

    Returns a set, so a word repeated for emphasis does not outrank a word that
    is merely present.
    """
    return frozenset(
        _fold(word)
        for word in _WORD.findall(text.lower())
        if len(word) >= MIN_TERM_LENGTH and word not in _STOPWORDS
    )


@dataclass(frozen=True, slots=True)
class Section:
    """One heading-delimited region of a note, as plain text.

    ``heading`` is ``None`` for content that precedes the first heading, which is
    the shape of a plain-text note.
    """

    heading: str | None
    text: str

    @property
    def is_empty(self) -> bool:
        return not self.text


class _SectionParser(HTMLParser):
    """Collect ``(heading, text)`` regions from sanitised note HTML.

    The parser is intentionally narrow: it recognises block boundaries and
    headings, ignores everything inside a skip tag, and never re-emits markup.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._sections: list[tuple[str | None, list[str]]] = [(None, [])]
        self._heading_buffer: list[str] | None = None
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if tag in _HEADING_TAGS:
            self._heading_buffer = []
            return
        if tag in _BLOCK_TAGS:
            self._sections[-1][1].append(" ")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._skip_depth:
            return
        if tag in _BLOCK_TAGS:
            self._sections[-1][1].append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if self._skip_depth:
            return
        if tag in _HEADING_TAGS and self._heading_buffer is not None:
            heading = _collapse("".join(self._heading_buffer))
            self._heading_buffer = None
            self._sections.append((heading or None, []))
            return
        if tag in _BLOCK_TAGS:
            self._sections[-1][1].append(" ")

    def handle_data(self, data: str) -> None:
        if self._skip_depth:
            return
        if self._heading_buffer is not None:
            self._heading_buffer.append(data)
            return
        self._sections[-1][1].append(data)

    def sections(self) -> tuple[Section, ...]:
        materialised: list[Section] = []
        for heading, chunks in self._sections:
            text = _collapse("".join(chunks))
            if not text:
                continue
            if len(text) > MAX_SECTION_TEXT_LENGTH:
                text = text[:MAX_SECTION_TEXT_LENGTH].rstrip()
            materialised.append(Section(heading=_bounded_heading(heading), text=text))
        return tuple(materialised)


def _collapse(text: str) -> str:
    return _WHITESPACE.sub(" ", text).strip()


def _bounded_heading(heading: str | None) -> str | None:
    """Truncate a heading to the label cap, on a word boundary where possible."""
    if heading is None or len(heading) <= MAX_SECTION_HEADING_LENGTH:
        return heading
    window = heading[: MAX_SECTION_HEADING_LENGTH - 1]
    space = window.rfind(" ")
    if space > 0:
        window = window[:space]
    return window.rstrip(" ,;:-") + "\u2026"


def sections_from_html(html: str) -> tuple[Section, ...]:
    """Split note HTML into heading-delimited plain-text sections.

    An unparseable document yields no sections rather than raising: a note that
    cannot be read must degrade to "no evidence", never to a failed question.
    ``HTMLParser`` is built to consume malformed markup — it does not raise for
    an unbalanced tag or a stray ``<`` — so the only guard needed is the empty
    input case above.
    """
    if not isinstance(html, str) or not html.strip():
        return ()
    parser = _SectionParser()
    parser.feed(html)
    parser.close()
    return parser.sections()


def section_text(section: Section) -> str:
    """Heading and body together, which is what a term is matched against."""
    if section.heading is None:
        return section.text
    return f"{section.heading} {section.text}"


__all__ = [
    "MAX_SECTION_TEXT_LENGTH",
    "MIN_TERM_LENGTH",
    "Section",
    "section_text",
    "sections_from_html",
    "terms",
]
