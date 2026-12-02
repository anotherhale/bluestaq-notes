"""Turn a certificate identity into an opaque, protected mapping key.

A CAC carries an EDIPI (the DoD's ten-digit electronic data interchange personal
identifier). That value is stable across certificate renewals, which is exactly
why it is the right association key -- and exactly why it must not be stored or
returned in the clear. An operator who can read the database or an admin API
should not be able to enumerate service members' identifiers.

The stored subject is therefore ``cac:v1:<HMAC-SHA256(pepper, EDIPI)>``. The
pepper is deployment configuration, so the digest is not reversible from the
database alone and two deployments cannot correlate their users by comparing
rows. The same derivation is used when an administrator associates a CAC with an
existing account, so the login path and the association path cannot drift.
"""

from __future__ import annotations

import hashlib
import hmac
import re

from notes_service.domain.errors import ValidationError

#: Bumped if the derivation ever changes; it is part of the stored subject so a
#: migration can distinguish old and new rows.
SUBJECT_VERSION = "v1"


def extract_identity_reference(raw: str, *, pattern: str) -> str:
    """Select the stable identity from a certificate field.

    ``pattern`` is deployment configuration with exactly one capture group (the
    config validator enforces that). The pattern is searched inside the value, so
    a subject CN such as ``"DOE.JOHN.1234567890"`` yields the EDIPI, while a value
    with no match is rejected.
    """
    match = re.search(pattern, raw.strip())
    if match is None:
        raise ValidationError("certificate identity does not match the configured pattern")
    value = match.group(1).strip()
    if not value:
        raise ValidationError("certificate identity is empty")
    return value


class CacIdentityHasher:
    """Derive the opaque subject stored in ``external_identities``.

    The pepper is required and must be long enough to be a real secret; a short
    or default value would make the ten-digit EDIPI space cheap to brute-force.
    """

    MIN_PEPPER_LENGTH = 32

    def __init__(self, *, pepper: str) -> None:
        if not pepper or len(pepper) < self.MIN_PEPPER_LENGTH:
            raise ValueError(
                f"CAC identity pepper must be at least {self.MIN_PEPPER_LENGTH} characters"
            )
        self._key = pepper.encode("utf-8")

    def opaque_subject(self, identity_reference: str) -> str:
        """Return the stable subject for one verified identity."""
        value = identity_reference.strip()
        if not value:
            raise ValidationError("certificate identity is empty")
        digest = hmac.new(
            self._key,
            f"cac:{SUBJECT_VERSION}:{value}".encode(),
            hashlib.sha256,
        ).hexdigest()
        return f"cac:{SUBJECT_VERSION}:{digest}"


__all__ = ["SUBJECT_VERSION", "CacIdentityHasher", "extract_identity_reference"]
