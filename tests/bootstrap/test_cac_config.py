"""Configuration tests for CAC/PKI authentication.

CAC is disabled by default and must fail at boot -- not at login -- when it is
enabled without the trust material it cannot run safely without.
"""

from __future__ import annotations

import pytest

from notes_service.bootstrap.config import DatabaseProvider, Environment, Settings

VALID = {
    "auth_cac_enabled": True,
    "cac_trusted_ca_bundle_path": "/tmp/cas.pem",
    "cac_trusted_ingress_addresses": ["10.0.0.5"],
    "cac_ingress_shared_secret": "s" * 40,
    "cac_identity_pepper": "p" * 40,
}


def make(**overrides: object) -> Settings:
    values = {
        "environment": Environment.TESTING,
        "database_provider": DatabaseProvider.SQLITE,
        "database_url": "sqlite://",
        "auth_demo_enabled": True,
        "rate_limit_enabled": False,
        **VALID,
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


class TestCacDefaults:
    def test_disabled_by_default(self) -> None:
        settings = Settings(
            environment=Environment.TESTING,
            database_provider=DatabaseProvider.SQLITE,
            database_url="sqlite://",
            auth_demo_enabled=True,
        )
        assert settings.auth_cac_enabled is False

    def test_partial_values_are_inert_when_disabled(self) -> None:
        # A template may carry values; they must not make an unenabled
        # deployment fail to boot.
        settings = Settings(
            environment=Environment.TESTING,
            database_provider=DatabaseProvider.SQLITE,
            database_url="sqlite://",
            auth_demo_enabled=True,
            cac_trusted_ingress_addresses=["10.0.0.5"],
        )
        assert settings.auth_cac_enabled is False


class TestCacRequiredConfiguration:
    @pytest.mark.parametrize(
        "missing",
        [
            "cac_trusted_ca_bundle_path",
            "cac_trusted_ingress_addresses",
            "cac_ingress_shared_secret",
            "cac_identity_pepper",
        ],
    )
    def test_enabling_without_a_required_setting_fails(self, missing: str) -> None:
        overrides = dict(VALID)
        overrides[missing] = None if missing != "cac_trusted_ingress_addresses" else []
        with pytest.raises(ValueError, match=missing):
            make(**overrides)

    def test_short_ingress_secret_is_refused(self) -> None:
        with pytest.raises(ValueError, match="cac_ingress_shared_secret"):
            make(cac_ingress_shared_secret="short")

    def test_short_pepper_is_refused(self) -> None:
        with pytest.raises(ValueError, match="cac_identity_pepper"):
            make(cac_identity_pepper="short")

    @pytest.mark.parametrize("value", [-1, 301])
    def test_clock_skew_is_bounded(self, value: int) -> None:
        # A large tolerance silently extends every certificate's validity.
        with pytest.raises(ValueError, match="cac_clock_skew_seconds"):
            make(cac_clock_skew_seconds=value)

    def test_crl_mode_requires_a_crl_path(self) -> None:
        with pytest.raises(ValueError, match="cac_crl_path"):
            make(cac_revocation_mode="crl")

    def test_invalid_edipi_pattern_is_refused(self) -> None:
        with pytest.raises(ValueError, match="cac_edipi_pattern"):
            make(cac_edipi_pattern="(")

    def test_edipi_pattern_needs_exactly_one_group(self) -> None:
        with pytest.raises(ValueError, match="exactly one capture group"):
            make(cac_edipi_pattern=r"\d{10}")

    def test_provider_name_cannot_collide_with_a_builtin(self) -> None:
        with pytest.raises(ValueError, match="collides"):
            make(cac_provider_name="demo")


class TestCacProductionSafety:
    def test_development_certificates_are_refused_in_production(self) -> None:
        with pytest.raises(ValueError, match="production"):
            make(
                environment=Environment.PRODUCTION,
                auth_demo_enabled=False,
                cors_allow_origins=["https://app.example.com"],
                cac_allow_development_certificate=True,
            )

    def test_wildcard_ingress_is_refused_in_production(self) -> None:
        with pytest.raises(ValueError, match="explicit ingress addresses"):
            make(
                environment=Environment.PRODUCTION,
                auth_demo_enabled=False,
                cors_allow_origins=["https://app.example.com"],
                cac_trusted_ingress_addresses=["0.0.0.0/0"],
            )

    def test_valid_production_configuration_is_accepted(self) -> None:
        settings = make(
            environment=Environment.PRODUCTION,
            auth_demo_enabled=False,
            cors_allow_origins=["https://app.example.com"],
            session_cookie_secure=True,
        )
        assert settings.auth_cac_enabled is True
