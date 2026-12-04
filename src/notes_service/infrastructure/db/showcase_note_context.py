"""Seed the showcase's projects, labels, teams and typed note relationships.

The multi-note demo needs a story, not a pile of notes: an architecture overview
that revises a strategy, two risk notes that bear on sharing, and a release
note that depends on the architecture. This module attaches that story to the
existing showcase dataset and organization, through the same application use
cases a future editor will call.

All associations are made by the note's **owner**. That is the real rule
(``Action.ORGANIZE`` is owner-only), so the seed cannot create an association
the product would refuse. The notes Alex asks about are owned by Alex, so the
default owner-only external-disclosure policy includes them; the deliberately
private ``cicd-improvements`` note belongs to Sarah and is never shared, which
is what proves that a project/team/label link is discovery, not read access.

Idempotent by organization-scoped slug for projects and labels and by the
application methods' own key checks for edges and associations: a second run
finds the same rows and writes nothing.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.orm import Session, sessionmaker

from notes_service.application.use_cases.authorization_policy import DefaultAuthorizationProvider
from notes_service.application.use_cases.note_context import OrganizeNoteContext
from notes_service.domain.identity.principal import Principal
from notes_service.domain.identity.value_objects import Email, UserId
from notes_service.domain.notes.project import ProjectStatus
from notes_service.domain.notes.relationship import RelationshipType
from notes_service.domain.organization.value_objects import OrganizationId, TeamId
from notes_service.infrastructure.db.showcase_content import SHOWCASE_USERS, showcase_note_id
from notes_service.infrastructure.db.showcase_organization import ORGANIZATION_ID
from notes_service.infrastructure.db.uow import SqlAlchemyUnitOfWork

#: The anchor the demo opens and asks about.
ANCHOR_KEY = "platform-architecture-overview"


@dataclass(frozen=True, slots=True)
class ShowcaseProjectSpec:
    slug: str
    name: str
    description: str
    status: ProjectStatus = ProjectStatus.ACTIVE


@dataclass(frozen=True, slots=True)
class ShowcaseLabelSpec:
    slug: str
    name: str


@dataclass(frozen=True, slots=True)
class ShowcaseNoteOrganization:
    """Associations for one note, named by showcase key."""

    key: str
    projects: tuple[str, ...] = ()
    teams: tuple[str, ...] = ()
    labels: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ShowcaseRelationshipSpec:
    from_key: str
    relationship_type: RelationshipType
    to_key: str


@dataclass(frozen=True, slots=True)
class SeededNoteContext:
    projects: int
    labels: int
    project_links: int
    team_links: int
    label_links: int
    relationships: int


SHOWCASE_PROJECTS: tuple[ShowcaseProjectSpec, ...] = (
    ShowcaseProjectSpec(
        slug="atlas-platform",
        name="Atlas Platform Modernization",
        description=(
            "The multi-tenant notes platform: architecture, security posture and release readiness."
        ),
    ),
    ShowcaseProjectSpec(
        slug="legacy-data-migration",
        name="Legacy Data Migration",
        description=(
            "Attachments, checksums, the 30-day read-only window and legacy-store decommission."
        ),
    ),
    ShowcaseProjectSpec(
        slug="beacon-rollout",
        name="Beacon Rollout",
        description="External delivery, observability and the partner-facing release.",
    ),
    ShowcaseProjectSpec(
        slug="squadron-operations",
        name="Squadron Operations",
        description=(
            "Runbooks, incident response and readiness for the 71st Space Operations Squadron."
        ),
    ),
)

SHOWCASE_LABELS: tuple[ShowcaseLabelSpec, ...] = (
    ShowcaseLabelSpec("architecture", "Architecture"),
    ShowcaseLabelSpec("decision", "Decision"),
    ShowcaseLabelSpec("risk", "Risk"),
    ShowcaseLabelSpec("meeting", "Meeting"),
    ShowcaseLabelSpec("action-item", "Action Item"),
    ShowcaseLabelSpec("release", "Release"),
    ShowcaseLabelSpec("runbook", "Runbook"),
    ShowcaseLabelSpec("incident", "Incident"),
    ShowcaseLabelSpec("performance", "Performance"),
    ShowcaseLabelSpec("security", "Security"),
    ShowcaseLabelSpec("migration", "Migration"),
    ShowcaseLabelSpec("customer", "Customer"),
    ShowcaseLabelSpec("historical", "Historical"),
)

#: Team ids are the ones ``showcase_organization`` creates.
_TEAMS = {
    "platform-engineering": TeamId("d0000000-0000-4000-8000-000000000001"),
    "architecture-infrastructure": TeamId("d0000000-0000-4000-8000-000000000002"),
    "product-management": TeamId("d0000000-0000-4000-8000-000000000003"),
    "security-compliance": TeamId("d0000000-0000-4000-8000-000000000004"),
    "executive-leadership": TeamId("d0000000-0000-4000-8000-000000000005"),
    "squadron-operations": TeamId("d0000000-0000-4000-8000-000000000006"),
    "design": TeamId("d0000000-0000-4000-8000-000000000007"),
    "operations": TeamId("d0000000-0000-4000-8000-000000000008"),
}

SHOWCASE_NOTE_ORGANIZATION: tuple[ShowcaseNoteOrganization, ...] = (
    ShowcaseNoteOrganization(
        key=ANCHOR_KEY,
        projects=("atlas-platform",),
        teams=("platform-engineering", "architecture-infrastructure"),
        labels=("architecture", "decision"),
    ),
    ShowcaseNoteOrganization(
        key="q4-engineering-strategy",
        projects=("atlas-platform",),
        teams=("executive-leadership",),
        labels=("decision",),
    ),
    ShowcaseNoteOrganization(
        key="system-reliability-goals",
        projects=("atlas-platform",),
        teams=("platform-engineering",),
        labels=("risk",),
    ),
    ShowcaseNoteOrganization(
        key="data-retention-policy",
        projects=("atlas-platform",),
        teams=("security-compliance",),
        labels=("risk",),
    ),
    ShowcaseNoteOrganization(
        key="observability-strategy",
        projects=("beacon-rollout",),
        teams=("architecture-infrastructure",),
        labels=("architecture", "release"),
    ),
    ShowcaseNoteOrganization(
        key="production-release-checklist",
        projects=("beacon-rollout",),
        teams=("platform-engineering",),
        labels=("release", "action-item"),
    ),
    ShowcaseNoteOrganization(
        key="weekly-leadership-sync",
        projects=("beacon-rollout",),
        teams=("executive-leadership",),
        labels=("meeting",),
    ),
    ShowcaseNoteOrganization(
        key="quarterly-goals",
        teams=("executive-leadership",),
        labels=("action-item",),
    ),
    # Deliberately private: Sarah owns it and shares it with nobody. It is linked
    # to the same project, team and label as the anchor so discovery *will* find
    # it; the read policy must then omit it without leaking its title.
    ShowcaseNoteOrganization(
        key="cicd-improvements",
        projects=("atlas-platform",),
        teams=("platform-engineering",),
        labels=("risk",),
    ),
    # A second JEV scenario in the squadron: a current runbook, the version it
    # supersedes, and a retrospective derived from it. These share no project,
    # team or label with the architecture anchor, so the anchor's discovery set
    # stays stable.
    ShowcaseNoteOrganization(
        key="incident-response-runbook-v1",
        projects=("squadron-operations",),
        teams=("squadron-operations",),
        labels=("runbook", "incident"),
    ),
    ShowcaseNoteOrganization(
        key="incident-response-runbook-v2",
        projects=("squadron-operations",),
        teams=("squadron-operations",),
        labels=("runbook", "incident"),
    ),
    ShowcaseNoteOrganization(
        key="incident-response-retrospective",
        projects=("squadron-operations",),
        teams=("squadron-operations",),
        labels=("incident", "meeting"),
    ),
    # --- Atlas Platform Modernization ---------------------------------------
    ShowcaseNoteOrganization(
        key="atlas-project-charter",
        projects=("atlas-platform",),
        teams=("executive-leadership",),
        labels=("decision", "release"),
    ),
    ShowcaseNoteOrganization(
        key="q4-release-readiness-review",
        projects=("atlas-platform",),
        teams=(
            "executive-leadership",
            "platform-engineering",
            "product-management",
            "security-compliance",
            "operations",
        ),
        labels=("release", "risk"),
    ),
    ShowcaseNoteOrganization(
        key="write-performance-test-results",
        projects=("atlas-platform",),
        teams=("platform-engineering",),
        labels=("performance", "risk"),
    ),
    ShowcaseNoteOrganization(
        key="notes-list-performance-baseline",
        projects=("atlas-platform",),
        teams=("platform-engineering",),
        labels=("performance",),
    ),
    ShowcaseNoteOrganization(
        key="legacy-store-migration-plan",
        projects=("legacy-data-migration",),
        teams=("operations",),
        labels=("migration", "risk"),
    ),
    ShowcaseNoteOrganization(
        key="attachment-scope-verification",
        projects=("legacy-data-migration",),
        teams=("operations",),
        labels=("migration", "risk"),
    ),
    ShowcaseNoteOrganization(
        key="checksum-job-results",
        projects=("legacy-data-migration",),
        teams=("platform-engineering",),
        labels=("migration", "action-item"),
    ),
    ShowcaseNoteOrganization(
        key="thirty-day-read-only-signoff",
        projects=("legacy-data-migration",),
        teams=("security-compliance",),
        labels=("migration", "security", "release"),
    ),
    ShowcaseNoteOrganization(
        key="legacy-store-decommission-runbook",
        projects=("legacy-data-migration",),
        teams=("operations",),
        labels=("runbook", "migration"),
    ),
    ShowcaseNoteOrganization(
        key="observability-gap-assessment",
        projects=("atlas-platform",),
        teams=("platform-engineering",),
        labels=("performance", "risk", "release"),
    ),
    # Private to Emily and associated with the security team. Sarah is a member
    # of that team, so this is the association-without-access probe: discovery
    # can find it, and the read policy must still refuse it.
    ShowcaseNoteOrganization(
        key="security-control-assessment",
        projects=("atlas-platform",),
        teams=("security-compliance",),
        labels=("security", "risk"),
    ),
    ShowcaseNoteOrganization(
        key="data-retention-decision",
        projects=("atlas-platform",),
        teams=("security-compliance",),
        labels=("security", "decision"),
    ),
    ShowcaseNoteOrganization(
        key="customer-impact-brief",
        projects=("atlas-platform",),
        teams=("product-management",),
        labels=("customer", "release"),
    ),
    ShowcaseNoteOrganization(
        key="atlas-architecture-decision-record",
        projects=("atlas-platform",),
        teams=("architecture-infrastructure",),
        labels=("architecture", "decision"),
    ),
    ShowcaseNoteOrganization(
        key="migration-rehearsal-retrospective",
        projects=("legacy-data-migration",),
        teams=("operations",),
        labels=("migration", "meeting", "action-item"),
    ),
    ShowcaseNoteOrganization(
        key="historical-release-review",
        projects=("atlas-platform",),
        teams=("executive-leadership",),
        labels=("historical", "release"),
    ),
    ShowcaseNoteOrganization(
        key="release-open-questions",
        projects=("atlas-platform",),
        teams=("product-management",),
        labels=("risk", "action-item"),
    ),
    ShowcaseNoteOrganization(
        key="identity-control-evidence",
        projects=("atlas-platform",),
        teams=("security-compliance",),
        labels=("security", "risk"),
    ),
)

#: The anchor edges are authored by Alex, who owns the anchor; the final edge is
#: authored by Sarah, who owns the private note. Each author passes the
#: owner-only ``ORGANIZE`` rule rather than bypassing it.
SHOWCASE_RELATIONSHIPS: tuple[ShowcaseRelationshipSpec, ...] = (
    ShowcaseRelationshipSpec(ANCHOR_KEY, RelationshipType.UPDATES, "q4-engineering-strategy"),
    ShowcaseRelationshipSpec(ANCHOR_KEY, RelationshipType.REFERENCES, "system-reliability-goals"),
    ShowcaseRelationshipSpec(ANCHOR_KEY, RelationshipType.REFERENCES, "data-retention-policy"),
    # Readable by Alex (Emily shared it READ) but not owned by Alex, so the
    # owner-only disclosure policy withholds it from Jev while the note-context
    # view still lists it as a related note. That is the read/disclose split made
    # visible rather than merely asserted.
    ShowcaseRelationshipSpec(
        ANCHOR_KEY, RelationshipType.REFERENCES, "security-review-authentication"
    ),
    ShowcaseRelationshipSpec(ANCHOR_KEY, RelationshipType.RELATES_TO, "observability-strategy"),
    ShowcaseRelationshipSpec(
        ANCHOR_KEY, RelationshipType.RELATES_TO, "production-release-checklist"
    ),
    ShowcaseRelationshipSpec(ANCHOR_KEY, RelationshipType.RELATES_TO, "weekly-leadership-sync"),
    ShowcaseRelationshipSpec(ANCHOR_KEY, RelationshipType.RELATES_TO, "quarterly-goals"),
    # Sarah links her private CI/CD note to the overview. Alex can read the
    # overview but not the CI/CD note, so the edge is discovered and then silently
    # dropped by the read policy -- never named in the context response.
    ShowcaseRelationshipSpec("cicd-improvements", RelationshipType.REFERENCES, ANCHOR_KEY),
    # The remaining two relationship types, in the squadron scenario: v2
    # supersedes v1 (so v1 is historical), and the retrospective was derived
    # from v2. All three notes belong to Sarah, who passes the owner-only
    # ``ORGANIZE`` rule for each edge.
    ShowcaseRelationshipSpec(
        "incident-response-runbook-v2",
        RelationshipType.SUPERSEDES,
        "incident-response-runbook-v1",
    ),
    ShowcaseRelationshipSpec(
        "incident-response-retrospective",
        RelationshipType.DERIVED_FROM,
        "incident-response-runbook-v2",
    ),
    # --- Atlas Platform Modernization ---------------------------------------
    # The Q4 review is the current hub. Every edge is authored by the owner of
    # the ``from`` note, so it passes the owner-only ORGANIZE rule; targets the
    # author cannot read are dropped by the read policy rather than leaked.
    ShowcaseRelationshipSpec(
        "q4-release-readiness-review",
        RelationshipType.REFERENCES,
        "atlas-project-charter",
    ),
    ShowcaseRelationshipSpec(
        "q4-release-readiness-review",
        RelationshipType.REFERENCES,
        "write-performance-test-results",
    ),
    ShowcaseRelationshipSpec(
        "q4-release-readiness-review",
        RelationshipType.REFERENCES,
        "notes-list-performance-baseline",
    ),
    ShowcaseRelationshipSpec(
        "q4-release-readiness-review",
        RelationshipType.REFERENCES,
        "legacy-store-migration-plan",
    ),
    ShowcaseRelationshipSpec(
        "q4-release-readiness-review",
        RelationshipType.REFERENCES,
        "attachment-scope-verification",
    ),
    ShowcaseRelationshipSpec(
        "q4-release-readiness-review",
        RelationshipType.REFERENCES,
        "checksum-job-results",
    ),
    ShowcaseRelationshipSpec(
        "q4-release-readiness-review",
        RelationshipType.REFERENCES,
        "thirty-day-read-only-signoff",
    ),
    ShowcaseRelationshipSpec(
        "q4-release-readiness-review",
        RelationshipType.REFERENCES,
        "legacy-store-decommission-runbook",
    ),
    ShowcaseRelationshipSpec(
        "q4-release-readiness-review",
        RelationshipType.REFERENCES,
        "observability-gap-assessment",
    ),
    ShowcaseRelationshipSpec(
        "q4-release-readiness-review",
        RelationshipType.REFERENCES,
        "data-retention-decision",
    ),
    ShowcaseRelationshipSpec(
        "q4-release-readiness-review",
        RelationshipType.REFERENCES,
        "customer-impact-brief",
    ),
    ShowcaseRelationshipSpec(
        "q4-release-readiness-review",
        RelationshipType.REFERENCES,
        "atlas-architecture-decision-record",
    ),
    ShowcaseRelationshipSpec(
        "q4-release-readiness-review",
        RelationshipType.REFERENCES,
        "migration-rehearsal-retrospective",
    ),
    ShowcaseRelationshipSpec(
        "q4-release-readiness-review",
        RelationshipType.REFERENCES,
        "release-open-questions",
    ),
    # The older review is kept for comparison and marked historical by the edge.
    ShowcaseRelationshipSpec(
        "q4-release-readiness-review",
        RelationshipType.SUPERSEDES,
        "historical-release-review",
    ),
    # Technical evidence links its own history.
    ShowcaseRelationshipSpec(
        "write-performance-test-results",
        RelationshipType.UPDATES,
        "performance-testing-results",
    ),
    ShowcaseRelationshipSpec(
        "write-performance-test-results",
        RelationshipType.RELATES_TO,
        "notes-list-performance-baseline",
    ),
    ShowcaseRelationshipSpec(
        "observability-gap-assessment",
        RelationshipType.UPDATES,
        "observability-strategy",
    ),
    ShowcaseRelationshipSpec(
        "atlas-architecture-decision-record",
        RelationshipType.UPDATES,
        "adr-event-driven-architecture",
    ),
    # Migration chain: plan -> runbook -> rehearsal retrospective.
    ShowcaseRelationshipSpec(
        "legacy-store-migration-plan",
        RelationshipType.REFERENCES,
        "attachment-scope-verification",
    ),
    ShowcaseRelationshipSpec(
        "legacy-store-migration-plan",
        RelationshipType.REFERENCES,
        "checksum-job-results",
    ),
    ShowcaseRelationshipSpec(
        "legacy-store-migration-plan",
        RelationshipType.REFERENCES,
        "legacy-store-decommission-runbook",
    ),
    ShowcaseRelationshipSpec(
        "legacy-store-decommission-runbook",
        RelationshipType.DERIVED_FROM,
        "legacy-store-migration-plan",
    ),
    ShowcaseRelationshipSpec(
        "migration-rehearsal-retrospective",
        RelationshipType.DERIVED_FROM,
        "legacy-store-decommission-runbook",
    ),
    # Product and security evidence, authored by their owners.
    ShowcaseRelationshipSpec(
        "customer-impact-brief",
        RelationshipType.UPDATES,
        "customer-feedback-summary",
    ),
    ShowcaseRelationshipSpec(
        "security-control-assessment",
        RelationshipType.REFERENCES,
        "q4-release-readiness-review",
    ),
    ShowcaseRelationshipSpec(
        "identity-control-evidence",
        RelationshipType.REFERENCES,
        "security-control-assessment",
    ),
    ShowcaseRelationshipSpec(
        "data-retention-decision",
        RelationshipType.SUPERSEDES,
        "data-retention-policy",
    ),
)


class _FixedClock:
    def __init__(self, now: datetime) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now


def _load_principals(session_factory: sessionmaker[Session]) -> dict[str, Principal]:
    principals: dict[str, Principal] = {}
    with SqlAlchemyUnitOfWork(session_factory) as uow:
        for spec in SHOWCASE_USERS:
            user = uow.users.get(UserId(spec.id))
            if user is None:
                raise RuntimeError(
                    "showcase users are missing: seed the showcase dataset before its note context"
                )
            principals[spec.key] = Principal(
                user_id=UserId(spec.id),
                email=Email(str(user.email)),
                display_name=user.display_name,
                provider="demo",
                subject=spec.id,
            )
    return principals


def seed_showcase_note_context(
    session_factory: sessionmaker[Session], *, now: datetime | None = None
) -> SeededNoteContext:
    """Create the demo's projects, labels and associations; return the totals."""
    reference = now or datetime.now(UTC)
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=UTC)

    principals = _load_principals(session_factory)
    owner = principals["alex"]
    organization_id = OrganizationId(ORGANIZATION_ID)
    organize = OrganizeNoteContext(
        uow_factory=lambda: SqlAlchemyUnitOfWork(session_factory),
        authorization=DefaultAuthorizationProvider(),
        clock=_FixedClock(reference),
    )

    projects = {}
    for spec in SHOWCASE_PROJECTS:
        projects[spec.slug] = organize.create_project(
            owner,
            organization_id=organization_id,
            name=spec.name,
            slug=spec.slug,
            description=spec.description,
            status=spec.status,
        )
    labels = {}
    for label_spec in SHOWCASE_LABELS:
        labels[label_spec.slug] = organize.create_label(
            owner,
            organization_id=organization_id,
            name=label_spec.name,
            slug=label_spec.slug,
        )

    # A note's owner is the only principal allowed to organize it.
    owner_by_note: dict[str, Principal] = {}
    with SqlAlchemyUnitOfWork(session_factory) as uow:
        for association in SHOWCASE_NOTE_ORGANIZATION:
            note = uow.notes.get(showcase_note_id(association.key))
            if note is None:
                raise RuntimeError(
                    f"showcase note {association.key!r} is missing: seed the showcase dataset first"
                )
            owner_spec = next(
                (spec for spec in SHOWCASE_USERS if UserId(spec.id) == note.owner_id),
                None,
            )
            if owner_spec is None:
                raise RuntimeError(f"showcase note {association.key!r} has an unknown owner")
            owner_by_note[association.key] = principals[owner_spec.key]

    project_links = 0
    team_links = 0
    label_links = 0
    for association in SHOWCASE_NOTE_ORGANIZATION:
        note_id = showcase_note_id(association.key)
        note_owner = owner_by_note[association.key]
        for slug in association.projects:
            organize.attach_project(note_owner, note_id=note_id, project_id=projects[slug].id)
            project_links += 1
        for slug in association.teams:
            organize.attach_team(note_owner, note_id=note_id, team_id=_TEAMS[slug])
            team_links += 1
        for slug in association.labels:
            organize.attach_label(note_owner, note_id=note_id, label_id=labels[slug].id)
            label_links += 1

    for relationship in SHOWCASE_RELATIONSHIPS:
        organize.link_notes(
            owner_by_note[relationship.from_key],
            from_note_id=showcase_note_id(relationship.from_key),
            to_note_id=showcase_note_id(relationship.to_key),
            relationship_type=relationship.relationship_type,
        )

    return SeededNoteContext(
        projects=len(projects),
        labels=len(labels),
        project_links=project_links,
        team_links=team_links,
        label_links=label_links,
        relationships=len(SHOWCASE_RELATIONSHIPS),
    )


__all__ = [
    "ANCHOR_KEY",
    "SHOWCASE_LABELS",
    "SHOWCASE_NOTE_ORGANIZATION",
    "SHOWCASE_PROJECTS",
    "SHOWCASE_RELATIONSHIPS",
    "SeededNoteContext",
    "seed_showcase_note_context",
]
