"""Aggregates the versioned API routers under a single prefix."""

from __future__ import annotations

from fastapi import APIRouter

from notes_service.presentation.api.routers import (
    agent_runs,
    agents,
    ask,
    auth,
    decisioning,
    demo,
    folders,
    identity,
    notes,
    ops,
    organizations,
    permissions,
    policies,
    tools,
    users,
)

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(auth.router)
api_router.include_router(demo.router)
api_router.include_router(identity.router)
api_router.include_router(users.router)
api_router.include_router(folders.router)
api_router.include_router(notes.router)
api_router.include_router(permissions.router)
api_router.include_router(organizations.router)
api_router.include_router(agents.router)
api_router.include_router(tools.router)
api_router.include_router(agent_runs.router)
api_router.include_router(decisioning.router)
api_router.include_router(ask.router)
api_router.include_router(ops.router)
api_router.include_router(policies.router)

__all__ = ["api_router"]
