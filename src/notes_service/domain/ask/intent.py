"""Whether a question is asking for a survey, or about one specific thing.

The difference decides how evidence is retrieved, and getting it wrong in either
direction produces a bad answer:

* Treat "what are the biggest unresolved issues across our projects?" as a keyword
  query and it finds only notes that literally contain "issue" or "project" —
  which is almost nothing, because engineering notes are titled after their
  subject, not after the question.
* Treat "what is the p95 write latency?" as a survey and it answers with a list of
  every themed note, burying the one number that was asked for.

So the two modes are explicit and the test for them is a closed list of words,
not a model's judgement. A survey question is one that asks *across* work —
"issues", "risks", "gaps", "what is outstanding" — rather than after a named
subject.

This is intentionally coarse. A misclassification degrades the answer to "a
broader or narrower set of notes", never to a wrong fact: every retrieved item is
still authorized, still quoted, and still cited.
"""

from __future__ import annotations

import re

#: Words that mark a question as asking across work rather than about one subject.
#: Matched on word boundaries against the lowercased question, so "printer" does
#: not match "priorities".
SURVEY_MARKERS: tuple[str, ...] = (
    "issue",
    "issues",
    "problem",
    "problems",
    "risk",
    "risks",
    "concern",
    "concerns",
    "gap",
    "gaps",
    "unresolved",
    "outstanding",
    "blocker",
    "blockers",
    "open work",
    "priorities",
    "priority",
    "themes",
    "biggest",
    "largest",
    "greatest",
    "major",
    "across",
)

_MARKER_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(rf"(?<![a-z]){re.escape(marker)}(?![a-z])") for marker in SURVEY_MARKERS
)


def is_survey(question: str) -> bool:
    """Whether ``question`` asks for a survey rather than a specific fact."""
    haystack = question.lower()
    return any(pattern.search(haystack) for pattern in _MARKER_PATTERNS)


__all__ = ["SURVEY_MARKERS", "is_survey"]
