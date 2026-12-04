"""Command-line entry point.

Subcommands:

* ``serve``     — run the API with uvicorn (default).
* ``init-db``   — create the schema (dev convenience) and optionally seed demo
                  users. Production should use Alembic migrations instead.
* ``seed``      — seed the demo dataset (users + folders/notes/shares/stars)
                  into an existing schema. Idempotent.
* ``showcase``  — seed the hand-authored showcase dataset (seven personas, a
                  fixed folder structure, thirty-six written notes). ``--reset``
                  clears all application data first. Development only.

``--users-only`` on ``init-db``/``seed`` restricts seeding to the demo users,
skipping the generated content (useful for a minimal environment or tests).
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from notes_service.bootstrap.config import Environment, load_settings
from notes_service.infrastructure.db.base import Base
from notes_service.infrastructure.db.engine import create_db_engine, create_session_factory
from notes_service.infrastructure.db.models import UserRow
from notes_service.infrastructure.db.seed import seed_demo_data, seed_demo_users
from notes_service.infrastructure.db.showcase_agents import seed_showcase_agents
from notes_service.infrastructure.db.showcase_content import SHOWCASE_USERS
from notes_service.infrastructure.db.showcase_note_context import (
    seed_showcase_note_context,
)
from notes_service.infrastructure.db.showcase_organization import (
    ORGANIZATION_NAME,
    seed_showcase_organization,
)
from notes_service.infrastructure.db.showcase_seed import (
    SHOWCASE_TABLES,
    count_rows,
    reset_demo_data,
    row_delta,
    seed_showcase_data,
)


def _cmd_init_db(args: argparse.Namespace) -> int:
    settings = load_settings()
    engine = create_db_engine(settings)
    Base.metadata.create_all(engine)
    print(f"schema created for {settings.database_provider.value}")
    if args.seed:
        factory = create_session_factory(engine)
        with factory() as session:
            _seed(session, users_only=args.users_only)
            session.commit()
    return 0


def _cmd_seed(args: argparse.Namespace) -> int:
    settings = load_settings()
    engine = create_db_engine(settings)
    factory = create_session_factory(engine)
    with factory() as session:
        _seed(session, users_only=args.users_only)
        session.commit()
    return 0


def _seed(session: object, *, users_only: bool) -> None:
    if users_only:
        users = seed_demo_users(session)  # type: ignore[arg-type]
        print(f"seeded {len(users)} demo users")
        return
    dataset = seed_demo_data(session)  # type: ignore[arg-type]
    print(
        f"seeded demo dataset: {len(dataset.notes)} notes, "
        f"{len(dataset.folders)} folders, {len(dataset.permissions)} shares, "
        f"{len(dataset.stars)} stars"
    )


def _showcase_roster_compatible(session: Session) -> bool:
    """True when the database is empty or already holds only showcase users.

    The two demo datasets have different rosters. Adding the showcase on top of
    the generated set would show twenty identities in a seven-person demo, so
    the non-destructive path refuses instead of mixing. ``--reset`` is the
    explicit replacement.
    """
    existing = {str(user_id) for (user_id,) in session.execute(select(UserRow.id))}
    showcase = {spec.id for spec in SHOWCASE_USERS}
    return not existing or existing <= showcase


def _cmd_showcase(args: argparse.Namespace) -> int:
    settings = load_settings()
    if settings.environment is not Environment.DEVELOPMENT:
        # Refused rather than confirmed: a production database must never be
        # wiped by a flag, and no interactive prompt makes that safe.
        print(
            f"refusing to seed showcase data with ENVIRONMENT={settings.environment.value}; "
            "this command is development-only",
            file=sys.stderr,
        )
        return 2

    engine = create_db_engine(settings)
    factory = create_session_factory(engine)
    now = datetime.fromisoformat(args.now) if args.now else None
    with factory() as session:
        if args.reset:
            deleted = reset_demo_data(session)
            removed = {name: count for name, count in deleted.items() if count}
            print(f"cleared {sum(removed.values())} rows: {removed}")
        elif not _showcase_roster_compatible(session):
            print(
                "refusing to mix the showcase roster with an existing non-showcase dataset; "
                "rerun with --reset to replace it",
                file=sys.stderr,
            )
            return 0
        before = count_rows(session)
        seed_showcase_data(session, now=now)
        # Committed before the organization is built: that seeding runs through
        # use cases, which open their own sessions, so the users must be visible
        # to a second connection (Postgres) and not only to this one.
        session.commit()
        written = row_delta(before, count_rows(session))

    organization = seed_showcase_organization(factory, now=now)
    with factory() as session:
        context_before = count_rows(session)
    seed_showcase_note_context(factory, now=now)
    with factory() as session:
        context_added = row_delta(context_before, count_rows(session))

    # Counted, not read off the dataset: seeding is idempotent, so the authored
    # dataset describes rows a second run never inserted.
    added = {name: written.get(name, 0) for name in SHOWCASE_TABLES}
    if any(added.values()):
        print(
            f"wrote {added['users']} users, {added['folders']} folders, "
            f"{added['notes']} notes, {added['note_permissions']} shares, "
            f"{added['note_stars']} stars"
        )
    else:
        print("added nothing: the showcase dataset is already present")
    state = "created" if organization.organization_created else "already present"
    print(
        f"showcase organization ({state}): {ORGANIZATION_NAME}, "
        f"{organization.units} units, {organization.teams} teams, "
        f"{organization.members} members, {organization.team_memberships} team memberships, "
        f"{organization.audit_events} audit events written"
    )
    context_written = {
        "projects": context_added.get("projects", 0),
        "labels": context_added.get("labels", 0),
        "project_links": context_added.get("note_projects", 0),
        "team_links": context_added.get("note_teams", 0),
        "label_links": context_added.get("note_labels", 0),
        "relationships": context_added.get("note_relationships", 0),
    }
    if any(context_written.values()):
        print(
            f"showcase note context: wrote {context_written['projects']} projects, "
            f"{context_written['labels']} labels, "
            f"{context_written['project_links']} project links, "
            f"{context_written['team_links']} team links, "
            f"{context_written['label_links']} label links, "
            f"{context_written['relationships']} typed relationships"
        )
    else:
        print("added nothing: the showcase note context is already present")
    with factory() as session:
        agents_before = count_rows(session)
        agent_rows = seed_showcase_agents(session, now=now)
        session.commit()
        agents_added = row_delta(agents_before, count_rows(session))
    print(
        f"showcase agents: wrote {agent_rows} rows "
        f"({agents_added.get('agents', 0)} agents, "
        f"{agents_added.get('agent_delegations', 0)} delegations)"
    )
    return 0


def _cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    uvicorn.run(
        "notes_service.bootstrap.app:create_app",
        factory=True,
        host=args.host,
        port=args.port,
        reload=args.reload,
        log_config=None,  # our logging config is applied in create_app
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="notes-service", description="Bluestaq notes service")
    sub = parser.add_subparsers(dest="command")

    serve = sub.add_parser("serve", help="run the API server")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--reload", action="store_true")
    serve.set_defaults(func=_cmd_serve)

    init_db = sub.add_parser("init-db", help="create the schema (dev) and optionally seed")
    init_db.add_argument("--seed", action="store_true", help="also seed demo users")
    init_db.add_argument(
        "--users-only",
        action="store_true",
        help="seed only the demo users, not the generated demo content",
    )
    init_db.set_defaults(func=_cmd_init_db)

    seed = sub.add_parser("seed", help="seed the demo dataset into an existing schema")
    seed.add_argument(
        "--users-only",
        action="store_true",
        help="seed only the demo users, not the generated demo content",
    )
    seed.set_defaults(func=_cmd_seed)

    showcase = sub.add_parser(
        "showcase",
        help="seed the hand-authored showcase dataset (development only)",
    )
    showcase.add_argument(
        "--reset",
        action="store_true",
        help="delete every application row first (schema and migrations are preserved)",
    )
    showcase.add_argument(
        "--now",
        default=None,
        help="ISO-8601 reference time for the dataset's relative timestamps",
    )
    showcase.set_defaults(func=_cmd_showcase)

    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        # Default to serving when invoked with no subcommand.
        args = parser.parse_args(["serve"])
    return int(args.func(args))


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
