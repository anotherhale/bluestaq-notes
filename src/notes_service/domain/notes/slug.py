"""Normalisation for organization-scoped slugs.

Projects and labels are tenant-wide, reusable classification. A slug is the
stable identity a client or a seed can name them by, so the rule has to live in
one place: two normalisers that disagree would let ``Security & Compliance`` and
``security-compliance`` become two labels in the same organization.
"""

from __future__ import annotations

import re

from notes_service.domain.errors import ValidationError

MAX_SLUG_LENGTH = 63

_NON_SLUG = re.compile(r"[^a-z0-9]+")


def normalize_slug(raw: str) -> str:
    """Lowercase, hyphenate, collapse, and bound a human name into a slug.

    A slug is an identifier, not a display string: it is ASCII, lowercase, and
    free of runs of separators. An empty result is rejected rather than stored,
    because an organization could then hold two labels whose only difference was
    punctuation.
    """
    if not isinstance(raw, str):
        raise ValidationError("a slug must be a string")
    slug = _NON_SLUG.sub("-", raw.strip().lower()).strip("-")
    slug = slug[:MAX_SLUG_LENGTH].strip("-")
    if not slug:
        raise ValidationError("a slug must contain at least one letter or digit")
    return slug
