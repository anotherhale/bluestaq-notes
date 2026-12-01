import { useState } from "react";

import type {
  Membership,
  OrgUnit,
  OrgUnitCreateInput,
  OrgUnitRenameInput,
  OrgUnitType,
  Team,
  TeamCreateInput,
  TeamMembership,
  TeamRenameInput,
  TeamRole,
} from "../api/types";
import { EmptyState } from "../components/EmptyState";
import { UNIT_TYPE_LABELS, UNIT_TYPE_ORDER } from "./helpers";

interface AdminOrgChartProps {
  units: OrgUnit[];
  teams: Team[];
  /** Active rosters keyed by team id (only active team memberships). */
  teamMembers: Record<string, TeamMembership[]>;
  /**
   * Whether the rosters could be read. When `false` a team's roster is
   * *unknown*, which is not the same claim as "this team has no members".
   */
  rostersLoaded: boolean;
  /** The organization's members, used to offer add-to-team candidates. */
  members: Membership[];
  /** Resolve a user id to a display name. */
  userLabel: (userId: string) => string;
  /**
   * Caller may create/move units (`manage_units`).
   */
  canManageUnits: boolean;
  /**
   * Caller may create teams and add/remove team members (`manage_teams`).
   */
  canManageTeams: boolean;
  onCreateUnit: (input: OrgUnitCreateInput) => Promise<void>;
  onMoveUnit: (unitId: string, parentId: string | null) => Promise<void>;
  onRenameUnit: (unitId: string, input: OrgUnitRenameInput) => Promise<void>;
  onCreateTeam: (input: TeamCreateInput) => Promise<void>;
  onRenameTeam: (teamId: string, input: TeamRenameInput) => Promise<void>;
  onAddTeamMember: (teamId: string, userId: string, role: TeamRole) => Promise<void>;
  onRemoveTeamMember: (teamId: string, userId: string) => Promise<void>;
}

/**
 * The organizational structure: units (divisions/departments/...) with their
 * teams nested underneath, each team showing its roster, plus structure editing.
 *
 * Every write is gated by the caller's *server-computed* capability
 * (`manage_units` for units, `manage_teams` for teams and team membership); the
 * server remains the sole authority and the console only avoids offering
 * controls guaranteed to be rejected. Reading a roster needs only
 * `view_organization`, so a non-manager still sees who is on a team. The
 * re-parent control deliberately excludes the unit itself and its descendants,
 * mirroring the server's cycle refusal, so the UI never invites a move the
 * server would reject.
 */
export function AdminOrgChart({
  units,
  teams,
  teamMembers,
  rostersLoaded,
  members,
  userLabel,
  canManageUnits,
  canManageTeams,
  onCreateUnit,
  onMoveUnit,
  onRenameUnit,
  onCreateTeam,
  onRenameTeam,
  onAddTeamMember,
  onRemoveTeamMember,
}: AdminOrgChartProps) {
  const [creatingUnit, setCreatingUnit] = useState(false);
  const [busy, setBusy] = useState(false);

  const descendantIds = (unitId: string): Set<string> => {
    const ids = new Set<string>();
    const stack = [unitId];
    while (stack.length > 0) {
      const current = stack.pop() as string;
      for (const unit of units) {
        if (unit.parent_id === current && !ids.has(unit.id)) {
          ids.add(unit.id);
          stack.push(unit.id);
        }
      }
    }
    return ids;
  };

  return (
    <div className="admin__chart">
      {canManageUnits ? (
        <div className="admin__structure-actions">
          <button
            type="button"
            className="button"
            onClick={() => setCreatingUnit((open) => !open)}
          >
            {creatingUnit ? "Cancel" : "New unit"}
          </button>
        </div>
      ) : null}

      {creatingUnit ? (
        <CreateUnitForm
          units={units}
          busy={busy}
          onSubmit={async (input) => {
            setBusy(true);
            try {
              await onCreateUnit(input);
              setCreatingUnit(false);
            } catch {
              // The console surfaces the error; keep the form open with its input.
            } finally {
              setBusy(false);
            }
          }}
          onCancel={() => setCreatingUnit(false)}
        />
      ) : null}

      {units.length === 0 && teams.length === 0 && !creatingUnit ? (
        <EmptyState title="No structure">
          This organization has no units or teams yet.
        </EmptyState>
      ) : null}

      {units.map((unit) => {
        const unitTeams = teams.filter((team) => team.unit_id === unit.id);
        const blocked = descendantIds(unit.id);
        blocked.add(unit.id);
        const parentOptions = units.filter((candidate) => !blocked.has(candidate.id));
        return (
          <section key={unit.id} className="admin__unit" aria-label={unit.name}>
            <h3 className="admin__unit-name">
              {unit.name}
              <span className="admin__unit-type">{UNIT_TYPE_LABELS[unit.unit_type]}</span>
            </h3>

            {canManageUnits ? (
              <RenameForm
                label={`Rename ${unit.name}`}
                fieldLabel={`New name for ${unit.name}`}
                currentName={unit.name}
                busy={busy}
                onSubmit={async (name) => {
                  setBusy(true);
                  try {
                    await onRenameUnit(unit.id, { name });
                  } finally {
                    setBusy(false);
                  }
                }}
              />
            ) : null}

            {canManageUnits ? (
              <label className="admin__unit-parent">
                Parent
                <select
                  className="admin__select"
                  aria-label={`Parent of ${unit.name}`}
                  value={unit.parent_id ?? ""}
                  disabled={busy}
                  onChange={(event) => {
                    const next = event.target.value === "" ? null : event.target.value;
                    if (next === unit.parent_id) return;
                    setBusy(true);
                    void onMoveUnit(unit.id, next).finally(() => setBusy(false));
                  }}
                >
                  <option value="">— Organization root —</option>
                  {parentOptions.map((candidate) => (
                    <option key={candidate.id} value={candidate.id}>
                      {candidate.name}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}

            {unitTeams.length === 0 ? (
              <p className="admin__unit-empty">No teams in this unit.</p>
            ) : (
              <ul className="admin__team-list">
                {unitTeams.map((team) => (
                  <TeamRow
                    key={team.id}
                    team={team}
                    roster={rostersLoaded ? (teamMembers[team.id] ?? []) : null}
                    members={members}
                    canManageTeams={canManageTeams}
                    userLabel={userLabel}
                    onRename={onRenameTeam}
                    onAddTeamMember={onAddTeamMember}
                    onRemoveTeamMember={onRemoveTeamMember}
                  />
                ))}
              </ul>
            )}

            {canManageTeams ? (
              <CreateTeamForm
                unitId={unit.id}
                busy={busy}
                onSubmit={async (input) => {
                  setBusy(true);
                  try {
                    await onCreateTeam(input);
                  } finally {
                    setBusy(false);
                  }
                }}
              />
            ) : null}
          </section>
        );
      })}

      {teams.filter((team) => !units.some((unit) => unit.id === team.unit_id)).length > 0 ? (
        <section className="admin__unit" aria-label="Unassigned teams">
          <h3 className="admin__unit-name">Other teams</h3>
          <ul className="admin__team-list">
            {teams
              .filter((team) => !units.some((unit) => unit.id === team.unit_id))
              .map((team) => (
                <TeamRow
                  key={team.id}
                  team={team}
                  roster={rostersLoaded ? (teamMembers[team.id] ?? []) : null}
                  members={members}
                  canManageTeams={canManageTeams}
                  userLabel={userLabel}
                  onRename={onRenameTeam}
                  onAddTeamMember={onAddTeamMember}
                  onRemoveTeamMember={onRemoveTeamMember}
                />
              ))}
          </ul>
        </section>
      ) : null}
    </div>
  );
}

/** Derive a URL-safe slug from a display name, matching the server's rule. */
function slugify(name: string): string {
  return name
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
}

interface TeamRowProps {
  team: Team;
  /** `null` means the roster could not be read (unknown, not empty). */
  roster: TeamMembership[] | null;
  members: Membership[];
  canManageTeams: boolean;
  userLabel: (userId: string) => string;
  onRename: (teamId: string, input: TeamRenameInput) => Promise<void>;
  onAddTeamMember: (teamId: string, userId: string, role: TeamRole) => Promise<void>;
  onRemoveTeamMember: (teamId: string, userId: string) => Promise<void>;
}

/**
 * One team with its roster. The roster is always shown (a member needs only
 * `view_organization` to read it); the add/remove controls appear only when the
 * caller holds `manage_teams`. Add candidates are the organization's *active*
 * members not already on the team, so the UI never offers an addition the server
 * would refuse (non-member or duplicate).
 */
function TeamRow({
  team,
  roster,
  members,
  canManageTeams,
  userLabel,
  onRename,
  onAddTeamMember,
  onRemoveTeamMember,
}: TeamRowProps) {
  const [busy, setBusy] = useState(false);
  const [candidate, setCandidate] = useState("");
  const [role, setRole] = useState<TeamRole>("team_member");

  const onTeam = new Set((roster ?? []).map((m) => m.user_id));
  const candidates = members.filter(
    (m) => m.status === "active" && !onTeam.has(m.user_id),
  );

  const add = () => {
    if (!candidate) return;
    setBusy(true);
    void onAddTeamMember(team.id, candidate, role)
      .then(() => {
        setCandidate("");
        setRole("team_member");
      })
      .catch(() => {
        // Error surfaced by the console; keep the chosen candidate for retry.
      })
      .finally(() => setBusy(false));
  };

  return (
    <li className="admin__team">
      <div className="admin__team-head">
        <span className="admin__team-name">{team.name}</span>
        {team.status !== "active" ? (
          <span className={`admin__status admin__status--${team.status}`}>{team.status}</span>
        ) : null}
      </div>

      {canManageTeams ? (
        <RenameForm
          label={`Rename ${team.name}`}
          fieldLabel={`New name for ${team.name}`}
          currentName={team.name}
          busy={busy}
          onSubmit={(name) => onRename(team.id, { name })}
        />
      ) : null}

      {roster === null ? (
        <p className="admin__team-empty">Roster unavailable.</p>
      ) : roster.length === 0 ? (
        <p className="admin__team-empty">No members on this team yet.</p>
      ) : (
        <ul className="admin__team-roster" aria-label={`Members of ${team.name}`}>
          {roster.map((membership) => (
            <li key={membership.id} className="admin__team-member">
              <span className="admin__team-member-name">{userLabel(membership.user_id)}</span>
              {membership.role === "team_lead" ? (
                <span className="admin__team-role">Lead</span>
              ) : null}
              {canManageTeams ? (
                <button
                  type="button"
                  className="admin__team-remove"
                  aria-label={`Remove ${userLabel(membership.user_id)} from ${team.name}`}
                  disabled={busy}
                  onClick={() => {
                    setBusy(true);
                    void onRemoveTeamMember(team.id, membership.user_id)
                      .catch(() => {
                        // Error surfaced by the console; the roster is unchanged.
                      })
                      .finally(() => setBusy(false));
                  }}
                >
                  Remove
                </button>
              ) : null}
            </li>
          ))}
        </ul>
      )}

      {canManageTeams && roster !== null && candidates.length > 0 ? (
        <form
          className="admin__team-form"
          aria-label={`Add a member to ${team.name}`}
          onSubmit={(event) => {
            event.preventDefault();
            add();
          }}
        >
          <select
            className="admin__select"
            aria-label={`Member to add to ${team.name}`}
            value={candidate}
            disabled={busy}
            onChange={(event) => setCandidate(event.target.value)}
          >
            <option value="">— Select a member —</option>
            {candidates.map((member) => (
              <option key={member.user_id} value={member.user_id}>
                {userLabel(member.user_id)}
              </option>
            ))}
          </select>
          <select
            className="admin__select"
            aria-label={`Role for new member of ${team.name}`}
            value={role}
            disabled={busy}
            onChange={(event) => setRole(event.target.value as TeamRole)}
          >
            <option value="team_member">Member</option>
            <option value="team_lead">Lead</option>
          </select>
          <button type="submit" className="button" disabled={busy || !candidate}>
            Add to team
          </button>
        </form>
      ) : null}
    </li>
  );
}

interface RenameFormProps {
  /** Accessible name for the form, e.g. "Rename Core". */
  label: string;
  /** Accessible name for the input, distinct from the form's. */
  fieldLabel: string;
  currentName: string;
  busy: boolean;
  onSubmit: (name: string) => Promise<void>;
}

/**
 * Inline rename for a unit or a team.
 *
 * The slug is not offered: it is the stable handle the API keeps across a
 * rename, and showing a field the server would ignore (or reject) would be a
 * lie. Submitting an unchanged or blank name is a no-op, so the control cannot
 * burn a version bump or blank a label. On failure the typed value is kept for
 * retry; the console surfaces the error.
 */
function RenameForm({ label, fieldLabel, currentName, busy, onSubmit }: RenameFormProps) {
  const [open, setOpen] = useState(false);
  const [name, setName] = useState(currentName);
  const [saving, setSaving] = useState(false);

  const trimmed = name.trim();
  const canSave = trimmed !== "" && trimmed !== currentName && !saving && !busy;

  const close = () => {
    setOpen(false);
    setName(currentName);
  };

  if (!open) {
    return (
      <button
        type="button"
        className="button admin__rename-toggle"
        aria-label={label}
        disabled={busy}
        onClick={() => {
          setName(currentName);
          setOpen(true);
        }}
      >
        Rename
      </button>
    );
  }

  return (
    <form
      className="admin__rename-form"
      aria-label={label}
      onSubmit={(event) => {
        event.preventDefault();
        if (!canSave) return;
        setSaving(true);
        void onSubmit(trimmed)
          .then(() => setOpen(false))
          .catch(() => {
            // Error surfaced by the console; keep the typed name for retry.
          })
          .finally(() => setSaving(false));
      }}
    >
      <input
        className="admin__input"
        aria-label={fieldLabel}
        value={name}
        disabled={saving}
        onChange={(event) => setName(event.target.value)}
      />
      <button type="submit" className="button" disabled={!canSave}>
        Save name
      </button>
      <button type="button" className="button" onClick={close} disabled={saving}>
        Cancel
      </button>
    </form>
  );
}

interface CreateUnitFormProps {
  units: OrgUnit[];
  busy: boolean;
  onSubmit: (input: OrgUnitCreateInput) => Promise<void>;
  onCancel: () => void;
}

function CreateUnitForm({ units, busy, onSubmit, onCancel }: CreateUnitFormProps) {
  const [name, setName] = useState("");
  const [slug, setSlug] = useState("");
  const [unitType, setUnitType] = useState<OrgUnitType>("department");
  const [parentId, setParentId] = useState<string>("");

  const submit = () => {
    if (!name.trim() || !slug.trim()) return;
    void onSubmit({
      name: name.trim(),
      slug: slug.trim(),
      unit_type: unitType,
      parent_id: parentId === "" ? null : parentId,
    });
  };

  return (
    <form
      className="admin__structure-form"
      aria-label="New unit"
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      <input
        className="admin__input"
        aria-label="Unit name"
        placeholder="Unit name"
        value={name}
        onChange={(event) => {
          setName(event.target.value);
          setSlug(slugify(event.target.value));
        }}
      />
      <input
        className="admin__input"
        aria-label="Unit slug"
        placeholder="slug"
        value={slug}
        onChange={(event) => setSlug(event.target.value)}
      />
      <select
        className="admin__select"
        aria-label="Unit type"
        value={unitType}
        onChange={(event) => setUnitType(event.target.value as OrgUnitType)}
      >
        {UNIT_TYPE_ORDER.map((type) => (
          <option key={type} value={type}>
            {UNIT_TYPE_LABELS[type]}
          </option>
        ))}
      </select>
      <select
        className="admin__select"
        aria-label="Unit parent"
        value={parentId}
        onChange={(event) => setParentId(event.target.value)}
      >
        <option value="">— Organization root —</option>
        {units.map((unit) => (
          <option key={unit.id} value={unit.id}>
            {unit.name}
          </option>
        ))}
      </select>
      <button type="submit" className="button" disabled={busy || !name.trim() || !slug.trim()}>
        Create unit
      </button>
      <button type="button" className="button" onClick={onCancel} disabled={busy}>
        Cancel
      </button>
    </form>
  );
}

interface CreateTeamFormProps {
  unitId: string;
  busy: boolean;
  onSubmit: (input: TeamCreateInput) => Promise<void>;
}

function CreateTeamForm({ unitId, busy, onSubmit }: CreateTeamFormProps) {
  const [name, setName] = useState("");

  return (
    <form
      className="admin__team-form"
      aria-label="New team in this unit"
      onSubmit={(event) => {
        event.preventDefault();
        const trimmed = name.trim();
        if (!trimmed) return;
        void onSubmit({ unit_id: unitId, name: trimmed, slug: slugify(trimmed) })
          .then(() => setName(""))
          .catch(() => {
            // Error surfaced by the console; keep the typed name for retry.
          });
      }}
    >
      <input
        className="admin__input"
        aria-label="Team name"
        placeholder="New team name"
        value={name}
        onChange={(event) => setName(event.target.value)}
      />
      <button type="submit" className="button" disabled={busy || !name.trim()}>
        Add team
      </button>
    </form>
  );
}
