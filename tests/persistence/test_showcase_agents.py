"""The demo agents: visible governance, no live credentials.

The Agents view is part of the product. A fresh demo used to leave it empty, so
a visitor could not see registration, delegation or the attenuation rule at all.
These tests pin the seeded shape and, more importantly, that seeding never
issues a token.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from notes_service.domain.agent.value_objects import (
    AgentId,
    DelegatedAuthorizationId,
)
from notes_service.domain.identity.value_objects import UserId
from notes_service.infrastructure.db.agent_repositories import (
    SqlAlchemyAgentRepository,
    SqlAlchemyDelegationRepository,
)
from notes_service.infrastructure.db.demo_agents import DEMO_AGENTS
from notes_service.infrastructure.db.models import AgentRow, AgentTokenRow, DelegationRow
from notes_service.infrastructure.db.seed import seed_demo_data
from notes_service.infrastructure.db.showcase_agents import (
    SHOWCASE_AGENTS,
    seed_showcase_agents,
)
from notes_service.infrastructure.db.showcase_seed import seed_showcase_data

_REFERENCE = datetime(2026, 1, 15, 9, 0, tzinfo=UTC)


def _count(session: Session, model: type) -> int:
    return session.execute(select(func.count()).select_from(model)).scalar_one()


@pytest.fixture
def showcase_users(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        seed_showcase_data(session, now=_REFERENCE)
        session.commit()


class TestShowcaseAgents:
    def test_the_agents_and_their_delegations_are_seeded(
        self, session_factory: sessionmaker[Session], showcase_users: None
    ) -> None:
        with session_factory() as session:
            written = seed_showcase_agents(session, now=_REFERENCE)
            session.commit()

            assert written == 2 * len(SHOWCASE_AGENTS)
            assert _count(session, AgentRow) == len(SHOWCASE_AGENTS)
            assert _count(session, DelegationRow) == len(SHOWCASE_AGENTS)
            # A token is a bearer secret; a demo database must never carry one.
            assert _count(session, AgentTokenRow) == 0

    def test_each_delegation_is_narrower_than_its_agent(
        self, session_factory: sessionmaker[Session], showcase_users: None
    ) -> None:
        with session_factory() as session:
            seed_showcase_agents(session, now=_REFERENCE)
            session.commit()
            agents = SqlAlchemyAgentRepository(session)
            delegations = SqlAlchemyDelegationRepository(session)
            for spec in SHOWCASE_AGENTS:
                agent = agents.get(AgentId.parse(spec.agent_id))
                assert agent is not None
                assert agent.capabilities == spec.capabilities
                assert agent.owner_user_id == UserId(spec.owner_user_id)
                delegation = delegations.get(DelegatedAuthorizationId.parse(spec.delegation_id))
                assert delegation is not None
                assert delegation.capabilities == spec.delegated
                assert delegation.capabilities < agent.capabilities
                assert delegation.delegator_user_id == UserId(spec.owner_user_id)

    def test_a_second_run_writes_nothing(
        self, session_factory: sessionmaker[Session], showcase_users: None
    ) -> None:
        with session_factory() as session:
            seed_showcase_agents(session, now=_REFERENCE)
            session.commit()
        with session_factory() as session:
            assert seed_showcase_agents(session, now=_REFERENCE) == 0
            session.commit()
            assert _count(session, AgentRow) == len(SHOWCASE_AGENTS)
            assert _count(session, DelegationRow) == len(SHOWCASE_AGENTS)

    def test_timestamps_are_the_seed_reference(
        self, session_factory: sessionmaker[Session], showcase_users: None
    ) -> None:
        with session_factory() as session:
            seed_showcase_agents(session, now=_REFERENCE)
            session.commit()
            agents = SqlAlchemyAgentRepository(session)
            for spec in SHOWCASE_AGENTS:
                agent = agents.get(AgentId.parse(spec.agent_id))
                assert agent is not None
                assert agent.created_at == _REFERENCE
                assert agent.updated_at == _REFERENCE


def test_the_generated_demo_also_has_agents(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        seed_demo_data(session, now=_REFERENCE)
        session.commit()
        assert _count(session, AgentRow) == len(DEMO_AGENTS)
        assert _count(session, DelegationRow) == len(DEMO_AGENTS)
        assert _count(session, AgentTokenRow) == 0
