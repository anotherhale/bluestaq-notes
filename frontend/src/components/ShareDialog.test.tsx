import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import type { ShareableTeam, TeamPermission } from "../api/types";
import { ShareDialog } from "./ShareDialog";

const team: ShareableTeam = {
  id: "team-1",
  organization_id: "org-1",
  unit_id: "unit-1",
  name: "Engineering",
  slug: "engineering",
  parent_team_id: null,
  organization_name: "Acme",
  status: "active",
  version: 1,
  created_at: "2026-12-04T00:00:00Z",
  updated_at: "2026-12-04T00:00:00Z",
};

const grant: TeamPermission = {
  team_id: "team-1",
  permission: "read",
  granted_by: "owner-1",
  created_at: "2026-12-04T00:00:00Z",
};

describe("ShareDialog team sharing", () => {
  it("grants a selected team READ or WRITE access", async () => {
    const user = userEvent.setup();
    const onGrantTeam = vi.fn().mockResolvedValue(true);
    render(
      <ShareDialog
        open
        noteTitle="Roadmap"
        ownerId="owner-1"
        permissions={[]}
        candidates={[]}
        teamPermissions={[]}
        teams={[team]}
        busy={false}
        onClose={() => {}}
        onGrant={vi.fn().mockResolvedValue(true)}
        onRevoke={vi.fn().mockResolvedValue(true)}
        onGrantTeam={onGrantTeam}
        onRevokeTeam={vi.fn().mockResolvedValue(true)}
      />,
    );

    await user.selectOptions(screen.getByLabelText("Choose team access level"), "write");
    await user.click(screen.getByRole("button", { name: "Share with team" }));

    expect(onGrantTeam).toHaveBeenCalledWith("team-1", "write");
  });

  it("shows existing team grants and requires confirmation before revoking", async () => {
    const user = userEvent.setup();
    const onRevokeTeam = vi.fn().mockResolvedValue(true);
    render(
      <ShareDialog
        open
        noteTitle="Roadmap"
        ownerId="owner-1"
        permissions={[]}
        candidates={[]}
        teamPermissions={[grant]}
        teams={[team]}
        busy={false}
        onClose={() => {}}
        onGrant={vi.fn().mockResolvedValue(true)}
        onRevoke={vi.fn().mockResolvedValue(true)}
        onGrantTeam={vi.fn().mockResolvedValue(true)}
        onRevokeTeam={onRevokeTeam}
      />,
    );

    expect(screen.getByText("Engineering · Acme")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Revoke" }));
    expect(onRevokeTeam).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Confirm revoke" }));

    expect(onRevokeTeam).toHaveBeenCalledWith("team-1");
  });

  it("keeps additional team grants inside the note's bound organization", () => {
    const sameOrgTeam: ShareableTeam = {
      ...team,
      id: "team-3",
      name: "Quality",
    };
    const otherTeam: ShareableTeam = {
      ...team,
      id: "team-2",
      organization_id: "org-2",
      name: "Operations",
      organization_name: "Other org",
    };
    render(
      <ShareDialog
        open
        noteTitle="Roadmap"
        ownerId="owner-1"
        permissions={[]}
        candidates={[]}
        teamPermissions={[grant]}
        teams={[team, sameOrgTeam, otherTeam]}
        busy={false}
        onClose={() => {}}
        onGrant={vi.fn().mockResolvedValue(true)}
        onRevoke={vi.fn().mockResolvedValue(true)}
        onGrantTeam={vi.fn().mockResolvedValue(true)}
        onRevokeTeam={vi.fn().mockResolvedValue(true)}
      />,
    );

    const select = screen.getByLabelText("Choose a team to share with");
    expect(screen.getByRole("option", { name: "Quality · Acme" })).toBeInTheDocument();
    expect(screen.queryByRole("option", { name: "Operations · Other org" })).not.toBeInTheDocument();
    expect(select).toHaveValue("team-3");
  });

  it("keeps archived team grants visible but does not allow changing their level", () => {
    const archivedTeam = { ...team, status: "archived" as const };
    render(
      <ShareDialog
        open
        noteTitle="Roadmap"
        ownerId="owner-1"
        permissions={[]}
        candidates={[]}
        teamPermissions={[grant]}
        teams={[archivedTeam]}
        busy={false}
        onClose={() => {}}
        onGrant={vi.fn().mockResolvedValue(true)}
        onRevoke={vi.fn().mockResolvedValue(true)}
        onGrantTeam={vi.fn().mockResolvedValue(true)}
        onRevokeTeam={vi.fn().mockResolvedValue(true)}
      />,
    );

    expect(screen.getByText("Engineering · Acme")).toBeInTheDocument();
    expect(screen.getByLabelText("Access level for Engineering · Acme")).toBeDisabled();
    expect(screen.getByRole("button", { name: "Revoke" })).toBeEnabled();
  });
});
