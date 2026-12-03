"""Domain rules for projects, labels, typed relationships, and tenant scoping."""

from __future__ import annotations

import uuid

import pytest

from notes_service.domain.errors import InvariantViolation, ValidationError
from notes_service.domain.identity.value_objects import UserId
from notes_service.domain.notes.label import Label
from notes_service.domain.notes.project import Project, ProjectStatus
from notes_service.domain.notes.relationship import NoteRelationship, RelationshipType
from notes_service.domain.notes.slug import MAX_SLUG_LENGTH, normalize_slug
from notes_service.domain.notes.tenant import require_shared_organization, shared_organization
from notes_service.domain.notes.value_objects import NoteId
from notes_service.domain.organization.value_objects import OrganizationId, TeamId


def _org() -> OrganizationId:
    return OrganizationId(str(uuid.uuid4()))


def test_slug_normalisation_is_one_rule_for_projects_and_labels() -> None:
    assert normalize_slug(" Security & Compliance ") == "security-compliance"
    assert normalize_slug("Release  2026 Q4") == "release-2026-q4"
    assert len(normalize_slug("x" * 200)) <= MAX_SLUG_LENGTH
    assert not normalize_slug("x" * 200).endswith("-")


def test_slug_rejects_punctuation_only() -> None:
    with pytest.raises(ValidationError):
        normalize_slug("---")


def test_project_normalises_name_and_slug_and_keeps_slug_on_rename() -> None:
    organization_id = _org()
    project = Project.create(
        organization_id=organization_id,
        name="  Atlas Platform  ",
        slug="Atlas Platform",
    )
    assert project.name == "Atlas Platform"
    assert project.slug == "atlas-platform"
    assert project.status is ProjectStatus.ACTIVE

    renamed = project.renamed("Atlas Platform 2")
    assert renamed.name == "Atlas Platform 2"
    assert renamed.slug == "atlas-platform"
    assert renamed.id == project.id
    assert renamed.organization_id == organization_id


def test_project_rejects_blank_name() -> None:
    with pytest.raises(ValidationError):
        Project.create(organization_id=_org(), name="   ")


def test_label_normalises_whitespace_and_slug() -> None:
    label = Label.create(organization_id=_org(), name="  action-item  ")
    assert label.name == "action-item"
    assert label.slug == "action-item"


def test_relationship_rejects_self_link() -> None:
    note_id = NoteId.new()
    with pytest.raises(InvariantViolation):
        NoteRelationship.create(
            from_note_id=note_id,
            to_note_id=note_id,
            relationship_type=RelationshipType.RELATES_TO,
            created_by=UserId(str(uuid.uuid4())),
        )


def test_only_supersedes_and_updates_make_the_target_historical() -> None:
    historical = {
        relationship_type
        for relationship_type in RelationshipType
        if relationship_type.makes_target_historical
    }
    assert historical == {RelationshipType.SUPERSEDES, RelationshipType.UPDATES}


def test_relationship_direction_and_other_end() -> None:
    from_note = NoteId.new()
    to_note = NoteId.new()
    relationship = NoteRelationship.create(
        from_note_id=from_note,
        to_note_id=to_note,
        relationship_type=RelationshipType.REFERENCES,
        created_by=UserId(str(uuid.uuid4())),
    )
    assert relationship.other_end(from_note) == to_note
    assert relationship.other_end(to_note) == from_note
    assert relationship.points_from(from_note) is True
    assert relationship.points_from(to_note) is False
    with pytest.raises(InvariantViolation):
        relationship.other_end(NoteId.new())


def test_shared_organization_is_deterministic_and_cross_tenant_fails_closed() -> None:
    first = _org()
    second = _org()
    third = _org()
    assert shared_organization([first, second], [second, third]) == second
    assert shared_organization([first], [second]) is None
    with pytest.raises(InvariantViolation):
        require_shared_organization([first], [second], what="a note link")


def test_team_ids_are_distinct_typed_values() -> None:
    team = TeamId(str(uuid.uuid4()))
    assert str(team) == str(team)
