"""CAC/PKI authentication adapters.

Everything that understands X.509 lives here, behind the same
:class:`~notes_service.application.ports.identity.IdentityProvider` port as the
demo and OIDC providers. The application and domain layers never see a
certificate, a subject DN, or an EDIPI.
"""

from __future__ import annotations

from notes_service.infrastructure.identity.cac.certificate import (
    CacCertificateError,
    CacCertificateValidator,
    VerifiedClientCertificate,
)
from notes_service.infrastructure.identity.cac.provider import CacIdentityProvider
from notes_service.infrastructure.identity.cac.subject import CacIdentityHasher

__all__ = [
    "CacCertificateError",
    "CacCertificateValidator",
    "CacIdentityHasher",
    "CacIdentityProvider",
    "VerifiedClientCertificate",
]
