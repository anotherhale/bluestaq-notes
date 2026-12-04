"""Owner-managed team sharing use cases."""

from __future__ import annotations

from notes_service.application.errors import InvalidInput, ResourceNotFound
from notes_service.application.ports.authorization import Action
from notes_service.application.use_cases.base import UseCase
from notes_service.domain.identity.principal import Principal
from notes_service.domain.identity.value_objects import UserId
from notes_service.domain.notes.team_permission import TeamNotePermission
from notes_service.domain.notes.value_objects import NoteId, PermissionLevel
from notes_service.domain.organization.value_objects import TeamId


class ShareNoteWithTeam(UseCase):
    """Grant or update a team's access; only the note owner may do so."""

    def run(
        self,
        principal: Principal,
        *,
        note_id: NoteId,
        target_team_id: TeamId,
        level: PermissionLevel,
    ) -> TeamNotePermission:
        with self._uow_factory() as uow:
            note = self._load_note_for_action(
                uow,
                principal=principal,
                note_id=note_id,
                action=Action.MANAGE_PERMISSIONS,
                denied_message="only the note owner may manage permissions",
            )
            team = uow.teams.get(target_team_id)
            if team is None or not team.is_operational:
                raise InvalidInput("target team does not exist or is not active")

            organization = uow.organizations.get(team.organization_id)
            if organization is None or not organization.is_operational:
                raise InvalidInput("target team's organization is not active")

            # The owner must have current standing in the target tenant. The
            # first team grant binds an unscoped note to that tenant; subsequent
            # grants must remain inside the same tenant.
            if note.organization_id is not None and note.organization_id != team.organization_id:
                raise InvalidInput("a note cannot be shared with teams across organizations")

            owner_membership = uow.organization_memberships.get_for_user(
                team.organization_id, UserId(str(note.owner_id))
            )
            owner = uow.users.get(note.owner_id)
            if (
                owner_membership is None
                or not owner_membership.grants_access
                or owner is None
                or not owner.is_active
            ):
                raise InvalidInput("note owner is not an active member of the target organization")

            note.bind_to_organization(
                actor_id=principal.user_id,
                organization_id=team.organization_id,
                now=self._clock.now(),
            )
            uow.notes.save_organization(note)
            permission = note.grant_team_permission(
                actor_id=principal.user_id,
                team_id=target_team_id,
                level=level,
                now=self._clock.now(),
            )
            uow.team_permissions.upsert(permission)
            uow.commit()
            return permission


class RevokeTeamNotePermission(UseCase):
    """Revoke one team's grant. Owner only."""

    def run(self, principal: Principal, *, note_id: NoteId, target_team_id: TeamId) -> None:
        with self._uow_factory() as uow:
            note = self._load_note_for_action(
                uow,
                principal=principal,
                note_id=note_id,
                action=Action.MANAGE_PERMISSIONS,
                denied_message="only the note owner may manage permissions",
            )
            removed = note.revoke_team_permission(
                actor_id=principal.user_id,
                team_id=target_team_id,
                now=self._clock.now(),
            )
            if not removed:
                raise ResourceNotFound("team permission not found")
            uow.team_permissions.remove(note_id, target_team_id)
            uow.commit()


class ListTeamNotePermissions(UseCase):
    """List team grants on a note. Owner only."""

    def run(self, principal: Principal, *, note_id: NoteId) -> list[TeamNotePermission]:
        with self._uow_factory() as uow:
            self._load_note_for_action(
                uow,
                principal=principal,
                note_id=note_id,
                action=Action.MANAGE_PERMISSIONS,
                denied_message="only the note owner may view permissions",
            )
            return uow.team_permissions.list_for_note(note_id)
