"""X.509 validation for CAC client certificates.

The trusted ingress validates the browser's client certificate during the TLS
handshake, but this adapter validates it again. Two independent checks are
deliberate: a proxy misconfiguration or a spoofed forwarded header must not be
enough to authenticate, and the backend must be able to explain *why* a
certificate was refused (expired, untrusted issuer, wrong purpose, revoked).

Nothing here logs the certificate, the subject DN, or the EDIPI. A rejected
certificate is reported as a short reason the presentation layer maps to a
generic ``401``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, ed448, ed25519, rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from cryptography.x509.verification import PolicyBuilder, Store, VerificationError

from notes_service.domain.errors import ValidationError
from notes_service.infrastructure.identity.cac.subject import extract_identity_reference

_LOGGER = logging.getLogger("notes_service.identity.cac")

#: Key types a CA can use to sign a CRL. ``public_key()`` also admits key-exchange
#: keys, which cannot have signed anything.
_SigningPublicKey = (
    rsa.RSAPublicKey | ec.EllipticCurvePublicKey | ed25519.Ed25519PublicKey | ed448.Ed448PublicKey
)

#: Microsoft UPN ``otherName`` OID, used by DoD certificates to carry the
#: principal name in the subject alternative name extension.
_UPN_OID = "1.3.6.1.4.1.311.20.2.3"

IdentitySource = Literal["subject_cn", "san_other_name", "san_upn", "subject_dn"]


class CacCertificateError(Exception):
    """A client certificate failed validation.

    The message is safe to show to an operator: it names the *reason class* and
    never includes certificate contents, subject details, or key material.
    """


@dataclass(frozen=True, slots=True)
class VerifiedClientCertificate:
    """The verified facts the identity adapter needs from a certificate.

    ``identity_reference`` is the stable person identifier (normally the EDIPI).
    It is deliberately not part of any response or log line; the provider hashes
    it before it reaches storage.
    """

    identity_reference: str
    serial_number: int
    fingerprint_sha256: str
    not_valid_before: datetime
    not_valid_after: datetime


class CacCertificateValidator:
    """Validate a PEM client certificate against the configured PKI policy."""

    def __init__(
        self,
        *,
        trusted_ca_bundle_path: str | None,
        identity_source: IdentitySource,
        edipi_pattern: str,
        clock_skew_seconds: int = 60,
        require_client_auth_eku: bool = True,
        revocation_mode: Literal["none", "crl"] = "none",
        revocation_failure_mode: Literal["fail_open", "fail_closed"] = "fail_closed",
        crl_path: str | None = None,
        revoked_serials: list[str] | None = None,
        allow_development_certificate: bool = False,
    ) -> None:
        if revocation_mode == "crl" and not crl_path:
            raise ValueError("revocation_mode=crl requires crl_path")
        self._identity_source = identity_source
        self._edipi_pattern = edipi_pattern
        self._clock_skew = timedelta(seconds=clock_skew_seconds)
        self._require_client_auth_eku = require_client_auth_eku
        self._revocation_mode = revocation_mode
        self._revocation_failure_mode = revocation_failure_mode
        self._allow_development_certificate = allow_development_certificate
        self._revoked_serials = {
            _parse_serial(value) for value in (revoked_serials or []) if value.strip()
        }

        self._trusted_cas = _load_certificates(trusted_ca_bundle_path)
        self._chain_check_enabled = bool(self._trusted_cas)
        if not self._chain_check_enabled:
            if not allow_development_certificate:
                raise ValueError(
                    "a trusted CA bundle is required unless development certificates are enabled"
                )
            _LOGGER.warning(
                "CAC chain verification is disabled; development certificates are trusted"
            )

        self._crl = _load_crl(crl_path) if revocation_mode == "crl" else None

    def validate(
        self, certificate_pem: str, *, now: datetime | None = None
    ) -> VerifiedClientCertificate:
        """Validate one PEM chain and return its identity, or raise.

        ``certificate_pem`` may contain the leaf followed by intermediates; the
        ingress forwards the chain it validated. Anything that cannot be parsed
        is rejected, never treated as "no certificate".
        """
        moment = now or datetime.now(UTC)
        chain = _parse_chain(certificate_pem)
        if not chain:
            raise CacCertificateError("no client certificate was presented")
        leaf, intermediates = chain[0], chain[1:]

        self._assert_validity(leaf, moment)
        self._assert_purpose(leaf)

        if self._chain_check_enabled:
            store = Store(self._trusted_cas)
            verifier = PolicyBuilder().store(store).time(moment).build_client_verifier()
            try:
                verifier.verify(leaf, intermediates)
            except VerificationError as exc:
                raise CacCertificateError("certificate chain is not trusted or is invalid") from exc
        elif not self._allow_development_certificate:
            # Defence in depth: construction already refuses this combination.
            raise CacCertificateError("no trusted certificate authorities are configured")

        # Revocation runs after chain verification because the check needs the
        # issuing certificate: a CRL is only meaningful for the authority that
        # issued this certificate, and its signature must verify against it.
        self._assert_not_revoked(leaf, intermediates, moment)

        identity = self._extract_identity(leaf)
        return VerifiedClientCertificate(
            identity_reference=identity,
            serial_number=leaf.serial_number,
            fingerprint_sha256=leaf.fingerprint(hashes.SHA256()).hex(),
            not_valid_before=leaf.not_valid_before_utc,
            not_valid_after=leaf.not_valid_after_utc,
        )

    def _assert_validity(self, leaf: x509.Certificate, now: datetime) -> None:
        if now < leaf.not_valid_before_utc - self._clock_skew:
            raise CacCertificateError("certificate is not yet valid")
        if now > leaf.not_valid_after_utc + self._clock_skew:
            raise CacCertificateError("certificate has expired")

    def _assert_purpose(self, leaf: x509.Certificate) -> None:
        if not self._require_client_auth_eku:
            return
        try:
            usage = leaf.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
        except x509.ExtensionNotFound as exc:
            raise CacCertificateError(
                "certificate does not assert the client authentication purpose"
            ) from exc
        if ExtendedKeyUsageOID.CLIENT_AUTH not in usage:
            raise CacCertificateError(
                "certificate does not assert the client authentication purpose"
            )
        try:
            key_usage = leaf.extensions.get_extension_for_class(x509.KeyUsage).value
        except x509.ExtensionNotFound:
            # KeyUsage is optional in practice; the EKU above is the decisive
            # purpose check. A present KeyUsage that forbids signing is refused.
            return
        if not key_usage.digital_signature:
            raise CacCertificateError("certificate key usage does not permit client authentication")

    def _assert_not_revoked(
        self,
        leaf: x509.Certificate,
        intermediates: list[x509.Certificate],
        now: datetime,
    ) -> None:
        if leaf.serial_number in self._revoked_serials:
            raise CacCertificateError("certificate has been revoked")

        if self._revocation_mode != "crl":
            return

        crl = self._crl
        if crl is None:
            self._revocation_unavailable("revocation data is unavailable")
            return

        next_update = crl.next_update_utc
        if next_update is not None and now > next_update + self._clock_skew:
            self._revocation_unavailable("revocation data is stale")
            return

        if crl.issuer != leaf.issuer:
            # One file cannot cover every authority in a multi-CA bundle. A CRL
            # from another issuer says nothing about this certificate, so treating
            # it as "not revoked" would silently under-check the deployment.
            self._revocation_unavailable("revocation data does not cover this certificate's issuer")
            return

        issuer = self._issuer_certificate(leaf, intermediates)
        if issuer is None:
            self._revocation_unavailable("revocation data cannot be attributed to a trusted issuer")
            return
        if not crl.is_signature_valid(self._signing_key(issuer)):
            # A CRL whose signature does not verify is not revocation data.
            raise CacCertificateError("revocation data is not signed by the certificate issuer")

        revoked = crl.get_revoked_certificate_by_serial_number(leaf.serial_number)
        if revoked is not None:
            raise CacCertificateError("certificate has been revoked")

    def _signing_key(self, issuer: x509.Certificate) -> _SigningPublicKey:
        """Return the issuer's key, refusing one that cannot have signed a CRL."""
        key = issuer.public_key()
        if not isinstance(
            key,
            (
                rsa.RSAPublicKey,
                ec.EllipticCurvePublicKey,
                ed25519.Ed25519PublicKey,
                ed448.Ed448PublicKey,
            ),
        ):
            raise CacCertificateError("revocation data is signed with an unsupported key type")
        return key

    def _issuer_certificate(
        self, leaf: x509.Certificate, intermediates: list[x509.Certificate]
    ) -> x509.Certificate | None:
        candidates = [*intermediates, *self._trusted_cas]
        if leaf.issuer == leaf.subject:
            candidates.insert(0, leaf)
        for candidate in candidates:
            if candidate.subject == leaf.issuer:
                return candidate
        return None

    def _revocation_unavailable(self, reason: str) -> None:
        if self._revocation_failure_mode == "fail_closed":
            raise CacCertificateError(reason)
        _LOGGER.warning("CAC revocation could not be determined (%s); failing open", reason)

    def _extract_identity(self, leaf: x509.Certificate) -> str:
        candidates = self._identity_candidates(leaf)
        for candidate in candidates:
            try:
                return extract_identity_reference(candidate, pattern=self._edipi_pattern)
            except ValidationError:
                continue
        raise CacCertificateError("certificate carries no usable identity")

    def _identity_candidates(self, leaf: x509.Certificate) -> list[str]:
        if self._identity_source == "subject_cn":
            attributes = leaf.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
            return [str(attribute.value) for attribute in attributes]
        if self._identity_source == "subject_dn":
            return [leaf.subject.rfc4514_string()]

        try:
            san = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        except x509.ExtensionNotFound:
            return []

        values: list[str] = []
        for name in san:
            if not isinstance(name, x509.OtherName):
                continue
            if self._identity_source == "san_upn" and name.type_id.dotted_string != _UPN_OID:
                continue
            decoded = _decode_other_name(name.value)
            if decoded is not None:
                values.append(decoded)
        return values


def _parse_chain(pem_text: str) -> list[x509.Certificate]:
    if not pem_text or "-----BEGIN CERTIFICATE-----" not in pem_text:
        raise CacCertificateError("no client certificate was presented")
    try:
        return list(x509.load_pem_x509_certificates(pem_text.encode("utf-8")))
    except ValueError as exc:
        raise CacCertificateError("client certificate could not be parsed") from exc


def _load_certificates(path: str | None) -> list[x509.Certificate]:
    if not path:
        return []
    data = Path(path).read_bytes()
    try:
        certificates = list(x509.load_pem_x509_certificates(data))
    except ValueError as exc:
        raise ValueError(f"trusted CA bundle {path!r} is not a PEM certificate bundle") from exc
    if not certificates:
        raise ValueError(f"trusted CA bundle {path!r} contains no certificates")
    return certificates


def _load_crl(path: str | None) -> x509.CertificateRevocationList:
    if not path:
        raise ValueError("a CRL path is required for CRL revocation checking")
    data = Path(path).read_bytes()
    try:
        if b"-----BEGIN X509 CRL-----" in data:
            return x509.load_pem_x509_crl(data)
        return x509.load_der_x509_crl(data)
    except ValueError as exc:
        raise ValueError(f"CRL {path!r} could not be parsed") from exc


def _parse_serial(value: str) -> int:
    text = value.strip().lower().removeprefix("0x")
    try:
        return int(text, 16)
    except ValueError as exc:
        raise ValueError(f"revoked serial {value!r} is not hexadecimal") from exc


def _decode_other_name(value: bytes) -> str | None:
    # ``otherName`` values are DER-encoded. The common string tags are
    # UTF8String (0x0C), PrintableString (0x13) and IA5String (0x16); strip a
    # short-form tag/length before decoding. A value that is not one of these is
    # still attempted as raw text so a vendor-specific encoding can be matched.
    if len(value) >= 2 and value[0] in (0x0C, 0x13, 0x16):
        length = value[1]
        if length < 0x80 and len(value) >= 2 + length:
            value = value[2 : 2 + length]
    for encoding in ("utf-8", "utf-16-be"):
        try:
            return value.decode(encoding)
        except UnicodeDecodeError:
            continue
    return None


__all__ = [
    "CacCertificateError",
    "CacCertificateValidator",
    "IdentitySource",
    "VerifiedClientCertificate",
]
