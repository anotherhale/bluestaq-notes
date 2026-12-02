"""Construction of the state-aware decision adapter.

The adapter package is the only place allowed to name a judgment vendor
(``tests/architecture/test_decision_provider_neutrality.py``). Bootstrap still has
to *build* that adapter, so this module is the seam: it knows which state-aware
vendors exist, and the rest of the platform asks for "the state-aware provider"
without learning whose it is. When a second state-aware vendor arrives, this
factory grows a discriminator — nothing outside this package changes.
"""

from __future__ import annotations

from dataclasses import dataclass

from notes_service.application.ports.decisioning import DecisionProvider
from notes_service.infrastructure.decisioning.systemone_provider import (
    DEFAULT_SYSTEMONE_ENDPOINT,
    DEFAULT_SYSTEMONE_MODEL,
    SystemOneDecisionProvider,
)

#: Re-exported so configuration can default to the documented values without
#: importing the vendor module itself.
DEFAULT_STATEFUL_ENDPOINT = DEFAULT_SYSTEMONE_ENDPOINT
DEFAULT_STATEFUL_MODEL = DEFAULT_SYSTEMONE_MODEL


@dataclass(frozen=True, slots=True)
class StatefulProviderConfig:
    """What bootstrap must supply. Plain values only: no settings object leaks in."""

    api_key: str | None
    endpoint: str | None = None
    model: str = DEFAULT_STATEFUL_MODEL
    name: str = "systemone"
    timeout_seconds: float = 10.0


def build_stateful_provider(config: StatefulProviderConfig) -> DecisionProvider:
    return SystemOneDecisionProvider(
        endpoint=config.endpoint or DEFAULT_STATEFUL_ENDPOINT,
        model=config.model,
        api_key=config.api_key,
        name=config.name,
        timeout_seconds=config.timeout_seconds,
    )


__all__ = [
    "DEFAULT_STATEFUL_ENDPOINT",
    "DEFAULT_STATEFUL_MODEL",
    "StatefulProviderConfig",
    "build_stateful_provider",
]
