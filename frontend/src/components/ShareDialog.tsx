import { useEffect, useMemo, useState } from "react";

import type {
  Permission,
  PermissionLevel,
  ShareableTeam,
  TeamPermission,
  User,
} from "../api/types";
import { Modal } from "./Modal";

interface ShareDialogProps {
  open: boolean;
  noteTitle: string;
  ownerId: string;
  permissions: Permission[];
  candidates: User[];
  teamPermissions: TeamPermission[];
  teams: ShareableTeam[];
  busy: boolean;
  onClose: () => void;
  onGrant: (userId: string, level: PermissionLevel) => Promise<boolean>;
  onRevoke: (userId: string) => Promise<boolean>;
  onGrantTeam: (teamId: string, level: PermissionLevel) => Promise<boolean>;
  onRevokeTeam: (teamId: string) => Promise<boolean>;
}

/**
 * Owner-only sharing dialog for direct users and explicit team grants.
 * Team grants apply only to current active members; membership by itself never
 * grants access. The backend remains authoritative for every permission check.
 */
export function ShareDialog({
  open,
  noteTitle,
  ownerId,
  permissions,
  candidates,
  teamPermissions,
  teams,
  busy,
  onClose,
  onGrant,
  onRevoke,
  onGrantTeam,
  onRevokeTeam,
}: ShareDialogProps) {
  const [selectedUserId, setSelectedUserId] = useState("");
  const [selectedLevel, setSelectedLevel] = useState<PermissionLevel>("read");
  const [confirmRevoke, setConfirmRevoke] = useState<string | null>(null);
  const [selectedTeamId, setSelectedTeamId] = useState("");
  const [selectedTeamLevel, setSelectedTeamLevel] = useState<PermissionLevel>("read");
  const [confirmTeamRevoke, setConfirmTeamRevoke] = useState<string | null>(null);

  const usersById = useMemo(() => {
    const map = new Map<string, User>();
    for (const user of candidates) map.set(user.id, user);
    return map;
  }, [candidates]);

  const teamsById = useMemo(() => {
    const map = new Map<string, ShareableTeam>();
    for (const team of teams) map.set(team.id, team);
    return map;
  }, [teams]);

  const sharedIds = useMemo(
    () => new Set(permissions.map((permission) => permission.user_id)),
    [permissions],
  );
  const sharedTeamIds = useMemo(
    () => new Set(teamPermissions.map((permission) => permission.team_id)),
    [teamPermissions],
  );

  const grantable = useMemo(
    () => candidates.filter((user) => user.id !== ownerId && !sharedIds.has(user.id)),
    [candidates, ownerId, sharedIds],
  );
  const boundOrganizationId =
    teamPermissions.length > 0
      ? teamsById.get(teamPermissions[0]?.team_id ?? "")?.organization_id ?? null
      : null;
  const grantableTeams = useMemo(
    () =>
      teams.filter(
        (team) =>
          team.status === "active" &&
          !sharedTeamIds.has(team.id) &&
          (teamPermissions.length === 0 || team.organization_id === boundOrganizationId),
      ),
    [teams, sharedTeamIds, teamPermissions.length, boundOrganizationId],
  );

  useEffect(() => {
    if (!open) {
      setSelectedUserId("");
      setSelectedLevel("read");
      setConfirmRevoke(null);
      setSelectedTeamId("");
      setSelectedTeamLevel("read");
      setConfirmTeamRevoke(null);
      return;
    }
    setSelectedUserId(grantable[0]?.id ?? "");
    setSelectedTeamId(grantableTeams[0]?.id ?? "");
  }, [open, grantable, grantableTeams]);

  const labelForUser = (userId: string): string => {
    const user = usersById.get(userId);
    return user ? `${user.display_name} (${user.email})` : userId;
  };

  const labelForTeam = (teamId: string): string => {
    const team = teamsById.get(teamId);
    return team ? `${team.name} · ${team.organization_name}` : `Unavailable team (${teamId})`;
  };

  return (
    <Modal
      open={open}
      title="Share this note"
      onClose={onClose}
      footer={
        <button type="button" className="button" onClick={onClose}>
          Done
        </button>
      }
    >
      <p className="modal__subtitle">{noteTitle}</p>

      <section className="modal__section">
        <h3 className="modal__section-title">People with access</h3>
        {permissions.length === 0 ? (
          <p className="modal__empty">Not shared directly with anyone yet.</p>
        ) : (
          <ul className="share-list" role="list">
            {permissions.map((permission) => (
              <li key={permission.user_id} className="share-list__row">
                <span className="share-list__user">{labelForUser(permission.user_id)}</span>
                <span className="share-list__controls">
                  <select
                    className="share-list__level"
                    value={permission.permission}
                    disabled={busy}
                    aria-label={`Access level for ${labelForUser(permission.user_id)}`}
                    onChange={(event) =>
                      void onGrant(permission.user_id, event.target.value as PermissionLevel)
                    }
                  >
                    <option value="read">Read</option>
                    <option value="write">Write</option>
                  </select>
                  {confirmRevoke === permission.user_id ? (
                    <>
                      <button
                        type="button"
                        className="button button--danger"
                        disabled={busy}
                        onClick={() => {
                          void onRevoke(permission.user_id).then(() => setConfirmRevoke(null));
                        }}
                      >
                        Confirm revoke
                      </button>
                      <button
                        type="button"
                        className="button button--ghost"
                        onClick={() => setConfirmRevoke(null)}
                      >
                        Cancel
                      </button>
                    </>
                  ) : (
                    <button
                      type="button"
                      className="button button--ghost"
                      disabled={busy}
                      onClick={() => setConfirmRevoke(permission.user_id)}
                    >
                      Revoke
                    </button>
                  )}
                </span>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className="modal__section">
        <h3 className="modal__section-title">Teams with access</h3>
        {teamPermissions.length === 0 ? (
          <p className="modal__empty">This note has no team grants.</p>
        ) : (
          <ul className="share-list" role="list">
            {teamPermissions.map((permission) => (
              <li key={permission.team_id} className="share-list__row">
                <span className="share-list__user">{labelForTeam(permission.team_id)}</span>
                <span className="share-list__controls">
                  <select
                    className="share-list__level"
                    value={permission.permission}
                    disabled={busy || teamsById.get(permission.team_id)?.status !== "active"}
                    aria-label={`Access level for ${labelForTeam(permission.team_id)}`}
                    title={teamsById.get(permission.team_id)?.status === "active" ? undefined : "This team is no longer active"}
                    onChange={(event) =>
                      void onGrantTeam(permission.team_id, event.target.value as PermissionLevel)
                    }
                  >
                    <option value="read">Read</option>
                    <option value="write">Write</option>
                  </select>
                  {confirmTeamRevoke === permission.team_id ? (
                    <>
                      <button
                        type="button"
                        className="button button--danger"
                        disabled={busy}
                        onClick={() => {
                          void onRevokeTeam(permission.team_id).then(() =>
                            setConfirmTeamRevoke(null),
                          );
                        }}
                      >
                        Confirm revoke
                      </button>
                      <button
                        type="button"
                        className="button button--ghost"
                        onClick={() => setConfirmTeamRevoke(null)}
                      >
                        Cancel
                      </button>
                    </>
                  ) : (
                    <button
                      type="button"
                      className="button button--ghost"
                      disabled={busy}
                      onClick={() => setConfirmTeamRevoke(permission.team_id)}
                    >
                      Revoke
                    </button>
                  )}
                </span>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className="modal__section">
        <h3 className="modal__section-title">Add a collaborator</h3>
        {grantable.length === 0 ? (
          <p className="modal__empty">Everyone available already has direct access.</p>
        ) : (
          <div className="share-add">
            <select
              className="share-add__user"
              value={selectedUserId}
              disabled={busy}
              aria-label="Choose a user to share with"
              onChange={(event) => setSelectedUserId(event.target.value)}
            >
              {grantable.map((user) => (
                <option key={user.id} value={user.id}>
                  {user.display_name} ({user.email})
                </option>
              ))}
            </select>
            <select
              className="share-add__level"
              value={selectedLevel}
              disabled={busy}
              aria-label="Choose an access level"
              onChange={(event) => setSelectedLevel(event.target.value as PermissionLevel)}
            >
              <option value="read">Read</option>
              <option value="write">Write</option>
            </select>
            <button
              type="button"
              className="button button--primary"
              disabled={busy || selectedUserId === ""}
              onClick={() => void onGrant(selectedUserId, selectedLevel)}
            >
              Grant access
            </button>
          </div>
        )}
      </section>

      <section className="modal__section">
        <h3 className="modal__section-title">Share with a team</h3>
        <p className="modal__hint">
          Only active members of the selected team receive access. Membership alone does not grant
          access to this note.
        </p>
        {grantableTeams.length === 0 ? (
          <p className="modal__empty">
            No eligible teams found in your active organizations, or all eligible teams already
            have access.
          </p>
        ) : (
          <div className="share-add">
            <select
              className="share-add__user"
              value={selectedTeamId}
              disabled={busy}
              aria-label="Choose a team to share with"
              onChange={(event) => setSelectedTeamId(event.target.value)}
            >
              {grantableTeams.map((team) => (
                <option key={team.id} value={team.id}>
                  {team.name} · {team.organization_name}
                </option>
              ))}
            </select>
            <select
              className="share-add__level"
              value={selectedTeamLevel}
              disabled={busy}
              aria-label="Choose team access level"
              onChange={(event) => setSelectedTeamLevel(event.target.value as PermissionLevel)}
            >
              <option value="read">Read</option>
              <option value="write">Write</option>
            </select>
            <button
              type="button"
              className="button button--primary"
              disabled={busy || selectedTeamId === ""}
              onClick={() => void onGrantTeam(selectedTeamId, selectedTeamLevel)}
            >
              Share with team
            </button>
          </div>
        )}
      </section>
    </Modal>
  );
}
