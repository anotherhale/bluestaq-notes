"""Shared, deterministic seeding for demo agent identities and delegations.

The demo should show the governance surface — registered agents and the consent
records that narrow them — without shipping a live credential. This module
therefore never issues a token: a token is a bearer secret, and a demo database
is copied, screenshotted and handed around.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from notes_service.domain.agent.delegation import DelegatedAuthorization
from notes_service.domain.agent.entities import AgentIdentity
from notes_service.domain.agent.value_objects import (
    AgentId,
    Capability,
    DelegatedAuthorizationId,
)
from notes_service.domain.identity.value_objects import UserId
from notes_service.infrastructure.db.agent_repositories import (
    SqlAlchemyAgentRepository,
    SqlAlchemyDelegationRepository,
)


@dataclass(frozen=True, slots=True)
class AgentSpec:
    """One demo agent and the delegation its owner has already granted."""

    agent_id: str
    delegation_id: str
    owner_user_id: str
    display_name: str
    runtime_identity: str
    capabilities: frozenset[Capability]
    delegated: frozenset[Capability]


def seed_agent_specs(
    session: Session, specs: tuple[AgentSpec, ...], *, now: datetime | None = None
) -> int:
    """Insert the agents and delegations that do not exist yet.

    Idempotent by deterministic id: a second run finds the rows and writes
    nothing. Existing agents are never rewritten, so an operator's edit — or a
    revocation — survives a restart.
    """
    stamp = now or datetime.now(UTC)
    agents = SqlAlchemyAgentRepository(session)
    delegations = SqlAlchemyDelegationRepository(session)
    written = 0
    for spec in specs:
        agent_id = AgentId.parse(spec.agent_id)
        agent = agents.get(agent_id)
        if agent is None:
            agent = AgentIdentity.register(
                display_name=spec.display_name,
                owner_user_id=UserId(spec.owner_user_id),
                runtime_identity=spec.runtime_identity,
                capabilities=spec.capabilities,
                agent_id=agent_id,
            )
            agent.created_at = stamp
            agent.updated_at = stamp
            agents.add(agent)
            written += 1
        delegation_id = DelegatedAuthorizationId.parse(spec.delegation_id)
        if delegations.get(delegation_id) is None:
            delegation = DelegatedAuthorization.grant(
                agent=agent,
                delegator_user_id=UserId(spec.owner_user_id),
                capabilities=spec.delegated,
                authorization_id=delegation_id,
            )
            delegation.created_at = stamp
            delegations.add(delegation)
            written += 1
    session.flush()
    return written


__all__ = ["AgentSpec", "seed_agent_specs"]
