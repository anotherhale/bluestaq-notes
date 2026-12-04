"""Agents for the hand-written showcase set (Alex and Sarah).

Alex's assistant is deliberately read-only; Sarah's may draft but not update.
The narrower delegation on each agent is the point: the view shows the ceiling
and the consent side by side, so a visitor can see that delegation attenuates
rather than widens authority. No token is ever issued.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import Session

from notes_service.domain.agent.value_objects import Capability
from notes_service.infrastructure.db.agent_seed import AgentSpec, seed_agent_specs

SHOWCASE_AGENTS: tuple[AgentSpec, ...] = (
    AgentSpec(
        agent_id="b1111111-1111-4111-8111-111111111111",
        delegation_id="b1111111-1111-4111-8111-111111111112",
        owner_user_id="a1111111-1111-4111-8111-111111111111",
        display_name="Atlas research assistant",
        runtime_identity="showcase.atlas.research",
        capabilities=frozenset(
            {
                Capability.SEARCH_NOTES,
                Capability.READ_NOTE,
                Capability.LIST_TEAMS,
            }
        ),
        delegated=frozenset({Capability.SEARCH_NOTES, Capability.READ_NOTE}),
    ),
    AgentSpec(
        agent_id="b2222222-2222-4222-8222-222222222222",
        delegation_id="b2222222-2222-4222-8222-222222222223",
        owner_user_id="a2222222-2222-4222-8222-222222222222",
        display_name="Release notes bot",
        runtime_identity="showcase.release.notes",
        capabilities=frozenset(
            {
                Capability.READ_NOTE,
                Capability.CREATE_NOTE,
                Capability.UPDATE_NOTE,
            }
        ),
        delegated=frozenset({Capability.READ_NOTE, Capability.CREATE_NOTE}),
    ),
)


def seed_showcase_agents(session: Session, *, now: datetime | None = None) -> int:
    """Seed the showcase agents after their owners exist."""
    return seed_agent_specs(session, SHOWCASE_AGENTS, now=now)


__all__ = ["SHOWCASE_AGENTS", "seed_showcase_agents"]
