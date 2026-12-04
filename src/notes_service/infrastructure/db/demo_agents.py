"""Agents for the generated demo set (Alice and Bob).

The generated set exists for volume, but the Agents view is part of the product
and an empty view teaches a visitor nothing. Two agents — one read-only research
assistant, one drafting assistant — make the governance model legible without
issuing a token.
"""

from __future__ import annotations

from notes_service.domain.agent.value_objects import Capability
from notes_service.infrastructure.db.agent_seed import AgentSpec

DEMO_AGENTS: tuple[AgentSpec, ...] = (
    AgentSpec(
        agent_id="d1111111-1111-4111-8111-111111111111",
        delegation_id="d1111111-1111-4111-8111-111111111112",
        owner_user_id="11111111-1111-1111-1111-111111111111",
        display_name="Alice's research assistant",
        runtime_identity="demo.alice.research",
        capabilities=frozenset(
            {
                Capability.SEARCH_NOTES,
                Capability.READ_NOTE,
                Capability.LIST_SHARED_NOTES,
            }
        ),
        delegated=frozenset({Capability.SEARCH_NOTES, Capability.READ_NOTE}),
    ),
    AgentSpec(
        agent_id="d2222222-2222-4222-8222-222222222222",
        delegation_id="d2222222-2222-4222-8222-222222222223",
        owner_user_id="22222222-2222-2222-2222-222222222222",
        display_name="Bob's note drafter",
        runtime_identity="demo.bob.drafter",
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

__all__ = ["DEMO_AGENTS"]
