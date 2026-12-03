"""The default external-disclosure policy.

Only the note's owner may disclose its content to a third-party judgment service.
A collaborator who can read (or even edit) a note is trusted with the note, not
with the decision to send it outside the tenant. Deployments that have a richer
approval mechanism replace this adapter behind the same port.
"""

from __future__ import annotations

from notes_service.application.ports.disclosure import DisclosureDecision
from notes_service.domain.identity.principal import Principal
from notes_service.domain.notes.note import Note


class OwnerOnlyExternalDisclosurePolicy:
    """Allow disclosure only to the note's owner."""

    @property
    def name(self) -> str:
        return "owner_only"

    def may_disclose(self, *, principal: Principal, note: Note) -> DisclosureDecision:
        if note.owner_id == principal.user_id:
            return DisclosureDecision.allow("owner")
        return DisclosureDecision.deny("not_owner")


__all__ = ["OwnerOnlyExternalDisclosurePolicy"]
