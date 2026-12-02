"""Provider selection: which adapter a process uses, and what it refuses to boot with.

Selection is a security boundary, not a convenience. The System One adapter is the
only one shown approved context facts instead of a digest, so a deployment must
*name* it; inferring it from "an endpoint happened to be set" would let a
configuration change quietly widen what leaves the process. These tests pin that
rule, the boot-time refusals around it, and the fact that the historical
endpoint-inferred selection still behaves exactly as before.
"""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import Engine

from notes_service.bootstrap.config import DatabaseProvider, Environment, Settings
from notes_service.bootstrap.container import build_container
from notes_service.infrastructure.decisioning.http_provider import HttpDecisionProvider
from notes_service.infrastructure.decisioning.mcp_provider import McpDecisionProvider
from notes_service.infrastructure.decisioning.stub import StubDecisionProvider
from notes_service.infrastructure.decisioning.systemone_provider import (
    SystemOneDecisionProvider,
)

_HTTP = "https://judge.example.test/decide"
_MCP = "https://jev.example.test/mcp"
_KEY = "sk-selection-test"


def _settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "environment": Environment.TESTING,
        "database_provider": DatabaseProvider.SQLITE,
        "database_url": "sqlite://",
        "auth_demo_enabled": True,
        "rate_limit_enabled": False,
        "log_json": False,
        "log_level": "WARNING",
    }
    base.update(overrides)
    return Settings(**base)


def _provider(engine: Engine, **overrides: Any) -> Any:
    return build_container(_settings(**overrides), engine=engine).decision_provider


# --------------------------------------------------------------------------
# The default and the historical inference are unchanged.
# --------------------------------------------------------------------------


def test_no_configuration_selects_the_stub(engine: Engine) -> None:
    assert isinstance(_provider(engine), StubDecisionProvider)


def test_legacy_http_endpoint_still_selects_http(engine: Engine) -> None:
    provider = _provider(engine, decisioning_http_endpoint=_HTTP)
    assert isinstance(provider, HttpDecisionProvider)


def test_legacy_mcp_endpoint_still_selects_mcp(engine: Engine) -> None:
    provider = _provider(engine, decisioning_mcp_endpoint=_MCP, decisioning_mcp_tool_name="judge")
    assert isinstance(provider, McpDecisionProvider)


def test_explicit_stub_wins_over_a_configured_endpoint(engine: Engine) -> None:
    provider = _provider(engine, decisioning_provider="stub", decisioning_http_endpoint=_HTTP)
    assert isinstance(provider, StubDecisionProvider)


def test_explicit_http_wins_over_a_configured_mcp_endpoint(engine: Engine) -> None:
    provider = _provider(
        engine,
        decisioning_provider="http",
        decisioning_http_endpoint=_HTTP,
        decisioning_mcp_endpoint=_MCP,
        decisioning_mcp_tool_name="judge",
    )
    assert isinstance(provider, HttpDecisionProvider)


# --------------------------------------------------------------------------
# System One is explicit, and carries its own configuration.
# --------------------------------------------------------------------------


def test_explicit_systemone_builds_the_adapter_with_its_configuration(engine: Engine) -> None:
    provider = _provider(
        engine,
        decisioning_provider="systemone",
        decisioning_systemone_api_key=_KEY,
        decisioning_systemone_model="jev-1.13-free",
    )
    assert isinstance(provider, SystemOneDecisionProvider)
    assert provider.name == "systemone"
    assert provider.model == "jev-1.13-free"


def test_systemone_is_not_selected_by_an_endpoint_alone(engine: Engine) -> None:
    """An endpoint without the provider name must not silently widen disclosure."""
    with pytest.raises(PydanticValidationError, match="must be selected explicitly"):
        _settings(decisioning_systemone_endpoint="https://opencode.example.test/v1/systemone")


def test_systemone_without_a_key_refuses_to_boot() -> None:
    with pytest.raises(PydanticValidationError, match="requires decisioning_systemone_api_key"):
        _settings(decisioning_provider="systemone")


@pytest.mark.parametrize("provider", ["http", "mcp"])
def test_a_named_provider_without_its_endpoint_refuses_to_boot(provider: str) -> None:
    with pytest.raises(PydanticValidationError, match="requires decisioning_"):
        _settings(decisioning_provider=provider)


@pytest.mark.parametrize("bad", ["system-one", "Jev", "type safe", "systemone2"])
def test_an_unknown_provider_name_refuses_to_boot(bad: str) -> None:
    with pytest.raises(PydanticValidationError, match="decisioning_provider must be one of"):
        _settings(decisioning_provider=bad)


@pytest.mark.parametrize("endpoint", ["http://opencode.example.test", "ftp://x", "opencode"])
def test_a_non_https_systemone_endpoint_refuses_to_boot(endpoint: str) -> None:
    with pytest.raises(PydanticValidationError, match="must be an https"):
        _settings(
            decisioning_provider="systemone",
            decisioning_systemone_api_key=_KEY,
            decisioning_systemone_endpoint=endpoint,
        )


@pytest.mark.parametrize("model", ["", "two words", "a" * 81])
def test_an_invalid_model_refuses_to_boot(model: str) -> None:
    with pytest.raises(PydanticValidationError, match="decisioning_systemone_model"):
        _settings(
            decisioning_provider="systemone",
            decisioning_systemone_api_key=_KEY,
            decisioning_systemone_model=model,
        )


@pytest.mark.parametrize("timeout", [0, -1, 61])
def test_an_invalid_timeout_refuses_to_boot(timeout: float) -> None:
    with pytest.raises(PydanticValidationError, match="decisioning_systemone_timeout_seconds"):
        _settings(
            decisioning_provider="systemone",
            decisioning_systemone_api_key=_KEY,
            decisioning_systemone_timeout_seconds=timeout,
        )


# --------------------------------------------------------------------------
# The model id is exposed, and the key is not.
# --------------------------------------------------------------------------


def test_container_exposes_the_model_for_a_systemone_process(engine: Engine) -> None:
    container = build_container(
        _settings(decisioning_provider="systemone", decisioning_systemone_api_key=_KEY),
        engine=engine,
    )
    assert container.decision_model == "jev-1.13-free"


def test_container_exposes_no_model_for_other_providers(engine: Engine) -> None:
    assert build_container(_settings(), engine=engine).decision_model is None


def test_settings_repr_never_contains_the_key() -> None:
    settings = _settings(decisioning_provider="systemone", decisioning_systemone_api_key=_KEY)
    assert _KEY not in repr(settings)
    assert _KEY not in str(settings)
