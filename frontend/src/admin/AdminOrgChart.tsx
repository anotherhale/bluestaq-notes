import type { OrgUnit, Team } from "../api/types";
import { EmptyState } from "../components/EmptyState";

interface AdminOrgChartProps {
  units: OrgUnit[];
  teams: Team[];
}

/**
 * The organizational structure: units (divisions/departments/...) with their
 * teams nested underneath.
 *
 * This view is read-only. Structure editing (create/move units and teams) is a
 * separate capability (`manage_units` / `manage_teams`) whose endpoints exist,
 * but this slice deliberately renders the structure before offering edits —
 * adding write controls for structure is a follow-up, and the console must not
 * imply editing that is not wired.
 */
export function AdminOrgChart({ units, teams }: AdminOrgChartProps) {
  if (units.length === 0 && teams.length === 0) {
    return (
      <EmptyState title="No structure">
        This organization has no units or teams yet.
      </EmptyState>
    );
  }

  return (
    <div className="admin__chart">
      {units.map((unit) => {
        const unitTeams = teams.filter((team) => team.unit_id === unit.id);
        return (
          <section key={unit.id} className="admin__unit" aria-label={unit.name}>
            <h3 className="admin__unit-name">
              {unit.name}
              <span className="admin__unit-type">{unit.unit_type}</span>
            </h3>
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
