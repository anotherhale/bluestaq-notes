import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import type { ShareableTeam, TeamPermission } from "../api/types";
import { ShareDialog } from "./ShareDialog";

const team: ShareableTeam = {
  id: "team-1",
  organization_id: "org-1",
  name: "Engineering",
  organization_name: "Acme",
  status: "active",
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
});
