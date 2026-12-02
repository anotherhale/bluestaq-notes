"""Certificate fixtures for the CAC authentication tests.

Real CACs are issued by DoD CAs and carry EDIPIs in the subject CN (and often
the SAN). These helpers build a small, deterministic-enough PKI so every
security case -- trusted, expired, revoked, wrong issuer, wrong purpose, self-
signed development certificate -- can be exercised without hardware.

EC P-256 is used instead of RSA purely for test speed; the validation code is
algorithm-agnostic.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import quote

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID, ObjectIdentifier

#: Microsoft UPN ``otherName`` OID used by DoD certificates.
UPN_OID = ObjectIdentifier("1.3.6.1.4.1.311.20.2.3")


@dataclass(frozen=True, slots=True)
class IssuedCertificate:
    """One issued certificate plus the material needed to trust or revoke it."""

    certificate: x509.Certificate
    serial_number: int
    pem: str

    @property
    def encoded_for_header(self) -> str:
        """The PEM URL-encoded, as the ingress forwards it in a header."""
        return quote(self.pem, safe="")


class TestCA:
    """A minimal CA that can issue client certificates and CRLs."""

    def __init__(self, common_name: str = "Bluestaq Test CA") -> None:
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])
        self.certificate = self._build_self_signed_ca()

    @property
    def pem(self) -> str:
        return _pem(self.certificate)

    def _build_self_signed_ca(self) -> x509.Certificate:
        now = datetime.now(UTC)
        return (
            x509.CertificateBuilder()
            .subject_name(self.name)
            .issuer_name(self.name)
            .public_key(self.key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5))
            .not_valid_after(now + timedelta(days=3650))
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .add_extension(
                x509.KeyUsage(
                    digital_signature=False,
                    content_commitment=False,
                    key_encipherment=False,
                    data_encipherment=False,
                    key_agreement=False,
                    key_cert_sign=True,
                    crl_sign=True,
                    encipher_only=False,
                    decipher_only=False,
                ),
                critical=True,
            )
            .add_extension(
                x509.SubjectKeyIdentifier.from_public_key(self.key.public_key()),
                critical=False,
            )
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_public_key(self.key.public_key()),
                critical=False,
            )
            .sign(self.key, hashes.SHA256())
        )

    def issue(
        self,
        *,
        common_name: str,
        edipi: str | None = None,
        not_before: datetime | None = None,
        not_after: datetime | None = None,
        eku: list[ObjectIdentifier] | None = None,
        self_signed: bool = False,
        issuer: TestCA | None = None,
        san_other_name: str | None = None,
    ) -> IssuedCertificate:
        """Issue a leaf certificate.

        ``issuer`` lets a test sign with a CA that is *not* in the trust store;
        ``self_signed`` produces a development certificate that no CA vouches
        for. ``edipi`` is only a convenience for building the common name.
        """
        signing_ca = issuer or self
        key = ec.generate_private_key(ec.SECP256R1())
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])
        now = datetime.now(UTC)
        builder = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(subject if self_signed else signing_ca.name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(not_before or now - timedelta(minutes=5))
            .not_valid_after(not_after or now + timedelta(days=30))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(
                x509.KeyUsage(
                    digital_signature=True,
                    content_commitment=False,
                    key_encipherment=False,
                    data_encipherment=False,
                    key_agreement=False,
                    key_cert_sign=False,
                    crl_sign=False,
                    encipher_only=False,
                    decipher_only=False,
                ),
                critical=True,
            )
            .add_extension(
                x509.ExtendedKeyUsage(eku or [ExtendedKeyUsageOID.CLIENT_AUTH]),
                critical=False,
            )
            .add_extension(
                x509.SubjectKeyIdentifier.from_public_key(key.public_key()),
                critical=False,
            )
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_public_key(
                    key.public_key() if self_signed else signing_ca.key.public_key()
                ),
                critical=False,
            )
        )
        if san_other_name is not None:
            builder = builder.add_extension(
                x509.SubjectAlternativeName(
                    [x509.OtherName(UPN_OID, _der_utf8_string(san_other_name))]
                ),
                critical=False,
            )
        else:
            # The modern verifier requires a subjectAltName extension on the
            # leaf; real CACs carry one, so the fixture must too.
            builder = builder.add_extension(
                x509.SubjectAlternativeName([x509.RFC822Name("cac@example.invalid")]),
                critical=False,
            )
        signer_key = key if self_signed else signing_ca.key
        certificate = builder.sign(signer_key, hashes.SHA256())
        return IssuedCertificate(
            certificate=certificate,
            serial_number=certificate.serial_number,
            pem=_pem(certificate),
        )

    def crl(
        self,
        revoked_serials: list[int],
        *,
        next_update_in_days: int = 1,
        last_update_days_ago: int = 0,
        signer: TestCA | None = None,
    ) -> str:
        """Build a CRL. ``signer`` forges one with the right issuer and wrong key."""
        now = datetime.now(UTC)
        builder = (
            x509.CertificateRevocationListBuilder()
            .issuer_name(self.name)
            .last_update(now - timedelta(days=last_update_days_ago))
            .next_update(now + timedelta(days=next_update_in_days))
        )
        for serial in revoked_serials:
            revoked = (
                x509.RevokedCertificateBuilder().serial_number(serial).revocation_date(now).build()
            )
            builder = builder.add_revoked_certificate(revoked)
        return (
            builder.sign((signer or self).key, hashes.SHA256())
            .public_bytes(serialization.Encoding.PEM)
            .decode("ascii")
        )


def write_bundle(path: str, *cas: TestCA) -> str:
    """Write one or more CA certificates to a PEM bundle and return the path."""
    with open(path, "w", encoding="utf-8") as handle:
        for ca in cas:
            handle.write(ca.pem)
    return path


def write_text(path: str, content: str) -> str:
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(content)
    return path


def _pem(certificate: x509.Certificate) -> str:
    return certificate.public_bytes(serialization.Encoding.PEM).decode("ascii")


def _der_utf8_string(value: str) -> bytes:
    """Encode a short string as an ASN.1 UTF8String for an ``otherName``."""
    data = value.encode("utf-8")
    if len(data) > 127:
        raise ValueError("test otherName value is too long for the simple encoder")
    return bytes([0x0C, len(data)]) + data


__all__ = [
    "UPN_OID",
    "IssuedCertificate",
    "TestCA",
    "write_bundle",
    "write_text",
]
