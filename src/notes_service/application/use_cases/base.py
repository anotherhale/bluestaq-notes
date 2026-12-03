"""Shared plumbing for use cases."""

from __future__ import annotations

from collections.abc import Callable

from notes_service.application.errors import AccessDenied, ResourceNotFound
from notes_service.application.ports.authorization import Action, AuthorizationProvider
from notes_service.application.ports.clock import Clock
from notes_service.application.ports.repositories import UnitOfWork
from notes_service.domain.identity.principal import Principal
from notes_service.domain.identity.value_objects import UserId
from notes_service.domain.notes.note import Note
from notes_service.domain.notes.value_objects import NoteId
from notes_service.domain.organization.value_objects import MembershipStatus, OrganizationId

UnitOfWorkFactory = Callable[[], UnitOfWork]


class UseCase:
    """Base class holding the dependencies every use case shares."""

    def __init__(
        self,
        *,
        uow_factory: UnitOfWorkFactory,
        authorization: AuthorizationProvider,
        clock: Clock,
    ) -> None:
        self._uow_factory = uow_factory
        self._authorization = authorization
        self._clock = clock

    def _can_read_note(self, *, principal: Principal, note: Note) -> bool:
        """Whether the caller may read this note, without raising.

        The bulk form of :meth:`_load_note_for_read`, for callers that filter a
        whole candidate set rather than load one note by id — Ask's evidence
        discovery is the first. It exists so the readability question is still
        answered in exactly one place: a second module calling
        ``authorization.decide(note=...)`` for itself would be a second chance to
        ask it differently, and ``tests/architecture`` fails the build for that.
        """
        return self._authorization.decide(
            principal=principal, action=Action.READ, note=note
        ).allowed

    def _load_note_for_read(
        self, uow: UnitOfWork, *, principal: Principal, note_id: NoteId
    ) -> Note:
        """Load a note the caller is allowed to read, else 404.

        A missing note and a note the caller cannot read are indistinguishable
        to the client, which prevents probing for the existence of other users'
        private notes.
        """
        note = uow.notes.get(note_id)
        if note is None:
            raise ResourceNotFound("note not found")
        if not self._can_read_note(principal=principal, note=note):
            raise ResourceNotFound("note not found")
        return note

    def _find_readable_note(
        self, uow: UnitOfWork, *, principal: Principal, note_id: NoteId
    ) -> Note | None:
        """Return a note only if the caller may read it, else ``None``.

        The silent counterpart to :meth:`_load_note_for_read`, for candidate sets
        where an unreadable note is *omitted* rather than refused: context
        assembly and a note's related-note list must not turn a relationship into
        a 404 oracle. The readability decision still happens here, so there is
        one policy call site rather than a second, subtly different one.
        """
        note = uow.notes.get(note_id)
        if note is None:
            return None
        if not self._can_read_note(principal=principal, note=note):
            return None
        return note

    @staticmethod
    def _active_organization_ids(uow: UnitOfWork, user_id: UserId) -> set[OrganizationId]:
        """The organizations a user may currently act in.

        Suspended and archived memberships, and suspended or archived
        organizations, are excluded here so tenant checks and context discovery
        agree on what "same tenant" means.
        """
        organization_ids: set[OrganizationId] = set()
        for membership in uow.organization_memberships.list_for_user(user_id):
            if membership.status is not MembershipStatus.ACTIVE:
                continue
            organization = uow.organizations.get(membership.organization_id)
            if organization is not None and organization.is_operational:
                organization_ids.add(membership.organization_id)
        return organization_ids

    def _load_note_for_action(
        self,
        uow: UnitOfWork,
        *,
        principal: Principal,
        note_id: NoteId,
        action: Action,
        denied_message: str,
    ) -> Note:
        """Load a note for a mutating action, splitting 404 from 403 (ADR-008).

        The whole non-enumeration rule lives here so each call site states only
        its intent. A caller who cannot *read* the note gets 404 -- identical to
        an absent note -- so a denied action never confirms existence. A caller
        who can read but not perform ``action`` gets 403, because it already
        knows the note exists.
        """
        note = self._load_note_for_read(uow, principal=principal, note_id=note_id)
        decision = self._authorization.decide(principal=principal, action=action, note=note)
        if not decision.allowed:
            raise AccessDenied(denied_message)
        return note
