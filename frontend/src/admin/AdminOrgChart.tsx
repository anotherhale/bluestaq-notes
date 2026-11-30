import { useState } from "react";

import type { OrgUnit, OrgUnitCreateInput, OrgUnitType, Team, TeamCreateInput } from "../api/types";
import { EmptyState } from "../components/EmptyState";
import { UNIT_TYPE_LABELS, UNIT_TYPE_ORDER } from "./helpers";

interface AdminOrgChartProps {
  units: OrgUnit[];
  teams: Team[];
  /** Caller may create/move units (`manage_units`). */
  canManageUnits: boolean;
  /** Caller may create teams (`manage_teams`). */
  canManageTeams: boolean;
  onCreateUnit: (input: OrgUnitCreateInput) => Promise<void>;
  onMoveUnit: (unitId: string, parentId: string | null) => Promise<void>;
  onCreateTeam: (input: TeamCreateInput) => Promise<void>;
}

/**
 * The organizational structure: units (divisions/departments/...) with their
 * teams nested underneath, plus structure editing.
 *
 * Every write is gated by the caller's *server-computed* capability
 * (`manage_units` / `manage_teams`); the server remains the sole authority and
 * the console only avoids offering controls guaranteed to be rejected. The
 * re-parent control deliberately excludes the unit itself and its descendants,
 * mirroring the server's cycle refusal, so the UI never invites a move the
 * server would reject.
 */
export function AdminOrgChart({
  units,
  teams,
  canManageUnits,
  canManageTeams,
  onCreateUnit,
  onMoveUnit,
  onCreateTeam,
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
                  <li key={team.id} className="admin__team">
                    {team.name}
                    {team.status !== "active" ? (
                      <span className={`admin__status admin__status--${team.status}`}>
                        {team.status}
                      </span>
                    ) : null}
                  </li>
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
                <li key={team.id} className="admin__team">
                  {team.name}
                </li>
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
