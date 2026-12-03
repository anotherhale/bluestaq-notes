import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { JudgmentPanel } from "./JudgmentPanel";
import { FakeApiClient } from "../test/fakeApiClient";

const ALICE = "11111111-1111-1111-1111-111111111111";
const BOB = "22222222-2222-2222-2222-222222222222";

async function clientWithNote(): Promise<{ api: FakeApiClient; noteId: string }> {
  const api = new FakeApiClient();
  await api.getDemoIdentities();
  api.selectIdentity(ALICE);
  const note = await api.createNote({ title: "Vendor renewal", content: "<p>due in March</p>" });
  return { api, noteId: note.id };
}

/** The fields an `excerpts`-scope review adds: the text is echoed in `state`. */
function excerptsState(excerpt: string, overrides: Record<string, unknown> = {}) {
  return {
    scope: "excerpts",
    state: `caller_is_owner: true\ncollaborator_count: 0\ncontent_excerpt: ${excerpt}\nnote_age_days: 0\nnote_title: Vendor renewal\nsharing_scope: owner_only`,
    state_fields: [
      "caller_is_owner",
      "collaborator_count",
      "content_excerpt",
      "note_age_days",
      "note_title",
      "sharing_scope",
    ],
    ...overrides,
  };
}

describe("JudgmentPanel", () => {
  it("shows the provider's opinion with confidence, threshold, and evidence", async () => {
    const { api, noteId } = await clientWithNote();
    const user = userEvent.setup();
    render(<JudgmentPanel api={api} noteId={noteId} noteTitle="Vendor renewal" />);

    await user.click(screen.getByRole("button", { name: "Get a second opinion" }));

    expect(await screen.findByText(/Suggests: low risk/i)).toBeInTheDocument();
    expect(screen.getByText(/confidence 0\.80 · threshold 0\.50/)).toBeInTheDocument();
    expect(screen.getByText(/is unchanged and nothing was granted/)).toBeInTheDocument();
    expect(screen.getByText(/What was sent/)).toBeInTheDocument();
    expect(screen.queryByText(/cut at the disclosure limit/)).not.toBeInTheDocument();
  });

  it("says so when the excerpt it judged was cut", async () => {
    const { api, noteId } = await clientWithNote();
    const answer = api.reviewNote.bind(api);
    api.reviewNote = async (id, question) => ({
      ...(await answer(id, question)),
      ...excerptsState("…", { excerpt_truncated: true }),
    });
    const user = userEvent.setup();
    render(<JudgmentPanel api={api} noteId={noteId} noteTitle="Vendor renewal" />);

    await user.click(screen.getByRole("button", { name: "Get a second opinion" }));

    // An opinion about a passage is not an opinion about the note, and the panel
    // must not let the reader assume the whole note was considered.
    expect(await screen.findByText(/cut at the disclosure limit/)).toBeInTheDocument();
  });

  it("shows no cut notice on a disabled review", async () => {
    const { api, noteId } = await clientWithNote();
    const answer = api.reviewNote.bind(api);
    api.reviewNote = async (id, question) => ({
      ...(await answer(id, question)),
      // The shape a disabled review actually has: the scope allows text, the
      // switch is off, so nothing was sent and the server reports no cut. The
      // excerpt is still echoed (issue #78), which is why it is in state here.
      ...excerptsState("…", { excerpt_truncated: false }),
      enabled: false,
      outcome: "abstained",
      accepted: false,
      confidence: 0,
      latency_ms: 0,
      abstention_reason: "disabled",
      explanation: "Withheld: decisioning is disabled, so no provider was asked.",
    });
    const user = userEvent.setup();
    render(<JudgmentPanel api={api} noteId={noteId} noteTitle="Vendor renewal" />);

    await user.click(screen.getByRole("button", { name: "Get a second opinion" }));

    expect(await screen.findByText("No opinion")).toBeInTheDocument();
    expect(screen.queryByText(/cut at the disclosure limit/)).not.toBeInTheDocument();
  });

  it("asks the question the user selected", async () => {
    const { api, noteId } = await clientWithNote();
    const user = userEvent.setup();
    render(<JudgmentPanel api={api} noteId={noteId} noteTitle="Vendor renewal" />);

    await user.selectOptions(
      screen.getByRole("combobox"),
      "scrutiny_required",
    );
    await user.click(screen.getByRole("button", { name: "Get a second opinion" }));

    expect(await screen.findByText(/Score: 0\.80/)).toBeInTheDocument();
  });

  it("never shows one note's opinion under another note", async () => {
    const { api, noteId } = await clientWithNote();
    const other = await api.createNote({ title: "Second note", content: "<p>unrelated</p>" });
    const user = userEvent.setup();
    const { rerender } = render(
      <JudgmentPanel api={api} noteId={noteId} noteTitle="Vendor renewal" />,
    );

    await user.click(screen.getByRole("button", { name: "Get a second opinion" }));
    expect(await screen.findByText(/Suggests: low risk/i)).toBeInTheDocument();

    rerender(<JudgmentPanel api={api} noteId={other.id} noteTitle="Second note" />);

    expect(screen.queryByText(/Suggests:/)).not.toBeInTheDocument();
  });

  it("does not carry a failure from one note to the next", async () => {
    const { api, noteId } = await clientWithNote();
    api.selectIdentity(BOB);
    const user = userEvent.setup();
    const { rerender } = render(
      <JudgmentPanel api={api} noteId={noteId} noteTitle="Vendor renewal" />,
    );

    await user.click(screen.getByRole("button", { name: "Get a second opinion" }));
    expect(await screen.findByRole("alert")).toBeInTheDocument();

    rerender(<JudgmentPanel api={api} noteId="a-different-note" noteTitle="Other" />);

    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("reports a failure instead of showing a stale opinion", async () => {
    const { api, noteId } = await clientWithNote();
    // Another identity cannot read the note, so the server answers 404.
    api.selectIdentity(BOB);
    const user = userEvent.setup();
    render(<JudgmentPanel api={api} noteId={noteId} noteTitle="Vendor renewal" />);

    await user.click(screen.getByRole("button", { name: "Get a second opinion" }));

    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(screen.queryByText(/Suggests:/)).not.toBeInTheDocument();
  });
});
