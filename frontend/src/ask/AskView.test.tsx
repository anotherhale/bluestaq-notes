import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "../App";
import { ApiError } from "../api/errors";
import { FakeApiClient, FAKE_ALICE, FAKE_BOB } from "../test/fakeApiClient";

/**
 * Ask Bluestaq, end to end through the real App.
 *
 * These are the claims worth pinning:
 *
 *  * the entry point, the suggested question, and the composer are reachable and
 *    keyboard-operable;
 *  * an answer renders findings whose citations open the actual note through the
 *    normal note route;
 *  * evidence never includes a note the caller cannot read — before or after a
 *    share is revoked between turns;
 *  * a failed turn is retryable without retyping, and an abstention is not
 *    rendered as an error;
 *  * switching identity clears the transcript, because an answer names notes.
 */

const SHOWCASE_QUESTION =
  "What are the biggest unresolved issues across our engineering projects?";

beforeEach(() => {
  window.localStorage.clear();
});

async function boot(api: FakeApiClient) {
  const user = userEvent.setup();
  render(<App api={api} />);
  await screen.findByText("Alice Anderson");
  await user.click(screen.getByRole("button", { name: /^Ask$/ }));
  return user;
}

/** The most recent answered turn. */
function latestTurn(): HTMLElement {
  const turns = screen.getAllByRole("article");
  const last = turns.at(-1);
  if (!last) throw new Error("no answer has been rendered yet");
  return last;
}

async function ask(user: ReturnType<typeof userEvent.setup>, question: string) {
  const composer = screen.getByLabelText(/Your question|Ask a follow-up/);
  await user.clear(composer);
  await user.type(composer, question);
  await user.click(screen.getByRole("button", { name: /^(Ask question|Ask follow-up)$/ }));
}

describe("Ask Bluestaq — entry point and answer", () => {
  it("suggests the showcase question and answers it with cited findings", async () => {
    const api = new FakeApiClient();
    api.seedNote(
      FAKE_ALICE,
      "Legacy note-store migration status",
      "<p>The legacy note-store migration is still unresolved; closure depends on the backfill.</p>",
    );
    const user = await boot(api);

    // The suggested question is offered, not hardcoded into the UI.
    const suggestion = await screen.findByRole("button", { name: SHOWCASE_QUESTION });
    await user.click(suggestion);
    expect(screen.getByLabelText("Your question")).toHaveValue(SHOWCASE_QUESTION);

    await user.click(screen.getByRole("button", { name: "Ask question" }));

    await waitFor(() =>
      expect(
        within(latestTurn()).getByRole("heading", { name: "Legacy note-store migration status" }),
      ).toBeInTheDocument(),
    );
    // The citation is a real link to the source, and the source list carries provenance.
    expect(
      within(latestTurn()).getByRole("button", {
        name: "Citation 1: Legacy note-store migration status",
      }),
    ).toBeInTheDocument();
    expect(
      within(latestTurn()).getByRole("button", {
        name: "Open source 1: Legacy note-store migration status",
      }),
    ).toBeInTheDocument();
    expect(within(latestTurn()).getByText(/Alice Anderson · updated/)).toBeInTheDocument();
    expect(api.askCalls).toHaveLength(1);
    expect(api.askCalls[0]?.question).toBe(SHOWCASE_QUESTION);
  });

  it("opens the cited note through the normal note route when a citation is clicked", async () => {
    const api = new FakeApiClient();
    const note = api.seedNote(
      FAKE_ALICE,
      "Write performance against target",
      "<p>Write latency is still above the stated target under load.</p>",
    );
    const user = await boot(api);

    await ask(user, "What is the write performance against target?");
    const citation = await screen.findByRole("button", {
      name: "Citation 1: Write performance against target",
    });
    await user.click(citation);

    // Back in the list view with the note selected, not a privileged preview.
    await waitFor(() => expect(screen.getByRole("button", { name: "List" })).toBeInTheDocument());
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: /^Citation 1:/ })).not.toBeInTheDocument(),
    );
    expect(api.getNoteSync(note.id)?.title).toBe("Write performance against target");
    expect(await screen.findByDisplayValue("Write performance against target")).toBeInTheDocument();
  });

  it("discloses that no judgment service was consulted", async () => {
    const api = new FakeApiClient();
    api.seedNote(FAKE_ALICE, "Observability gaps", "<p>Tracing is missing across services.</p>");
    const user = await boot(api);

    await ask(user, "What are the observability gaps?");

    expect(
      await screen.findByText(/No judgment service was consulted for this answer/),
    ).toBeInTheDocument();
    expect(screen.getByTestId("ask-judgment")).toHaveTextContent(/not in use/);
  });

  it("names the composer that worded the answer", async () => {
    const api = new FakeApiClient();
    api.seedNote(FAKE_ALICE, "Observability gaps", "<p>Tracing is missing across services.</p>");
    api.nextComposer = { composer: "http-composer", composition_fallback: false };
    const user = await boot(api);

    await ask(user, "What are the observability gaps?");

    // A model wrote the prose; the application still established the facts, and
    // the answer has to say both rather than claim a fixed procedure worded it.
    expect(
      await screen.findByText(/wording of this answer was composed by http-composer/),
    ).toBeInTheDocument();
    expect(screen.queryByText(/ranked and worded by a fixed procedure/)).not.toBeInTheDocument();
  });

  it("says so when the configured composer failed and the fixed procedure worded the answer", async () => {
    const api = new FakeApiClient();
    api.seedNote(FAKE_ALICE, "Observability gaps", "<p>Tracing is missing across services.</p>");
    api.nextComposer = { composer: "deterministic", composition_fallback: true };
    const user = await boot(api);

    await ask(user, "What are the observability gaps?");

    expect(
      await screen.findByText(/did not return a usable answer, so this answer was worded/),
    ).toBeInTheDocument();
  });
});

describe("Ask Bluestaq — permission boundaries", () => {
  it("never cites a note the caller cannot read", async () => {
    const api = new FakeApiClient();
    api.seedNote(FAKE_ALICE, "Observability gaps", "<p>Alice's own tracing notes.</p>");
    api.seedNote(FAKE_BOB, "Observability private register", "<p>Bob's private register.</p>");
    const user = await boot(api);

    await ask(user, "What are the observability gaps?");

    await waitFor(() =>
      expect(
        within(latestTurn()).getByRole("button", { name: /^Open source 1: Observability gaps$/ }),
      ).toBeInTheDocument(),
    );
    expect(within(latestTurn()).queryByText(/private register/i)).not.toBeInTheDocument();
  });

  it("drops a source when its share is revoked before the follow-up", async () => {
    const api = new FakeApiClient();
    api.seedNote(FAKE_ALICE, "Observability gaps", "<p>Alice's own tracing notes.</p>");
    const shared = api.seedNote(
      FAKE_BOB,
      "Shared observability findings",
      "<p>Bob shared his observability findings.</p>",
    );
    await api.selectIdentity(FAKE_BOB);
    const grant = await api.grantPermission(shared.id, { user_id: FAKE_ALICE, permission: "read" });
    expect(grant.permission).toBe("read");
    await api.selectIdentity(FAKE_ALICE);

    const user = await boot(api);
    await ask(user, "What are the observability findings?");

    // Turn 1 may use the shared note.
    await waitFor(() =>
      expect(
        within(latestTurn()).getByRole("button", {
          name: /^Open source \d: Shared observability findings$/,
        }),
      ).toBeInTheDocument(),
    );

    // Bob revokes between turns.
    await api.selectIdentity(FAKE_BOB);
    await api.revokePermission(shared.id, FAKE_ALICE);
    await api.selectIdentity(FAKE_ALICE);

    await ask(user, "What else are the observability findings?");

    await waitFor(() => expect(api.askCalls).toHaveLength(2));
    // The follow-up's own answer must not cite the revoked note. The first turn's
    // transcript entry legitimately still shows what was true when it was asked,
    // so assert against the *last* turn only.
    expect(
      within(latestTurn()).queryByText(/Shared observability findings/),
    ).not.toBeInTheDocument();
    expect(
      within(latestTurn()).getByRole("button", { name: /^Open source \d: Observability gaps$/ }),
    ).toBeInTheDocument();
  });

  it("clears the transcript when the identity changes", async () => {
    const api = new FakeApiClient();
    api.seedNote(FAKE_ALICE, "Observability gaps", "<p>Alice's own tracing notes.</p>");
    const user = await boot(api);

    await ask(user, "What are the observability gaps?");
    await waitFor(() =>
      expect(
        within(latestTurn()).getByRole("heading", { name: "Observability gaps" }),
      ).toBeInTheDocument(),
    );

    await user.selectOptions(screen.getByLabelText(/identity|user/i), FAKE_BOB);

    await waitFor(() => expect(screen.queryAllByRole("article")).toHaveLength(0));
  });
});

describe("Ask Bluestaq — conversation", () => {
  it("sends the prior questions and conversation id on a follow-up", async () => {
    const api = new FakeApiClient();
    api.seedNote(FAKE_ALICE, "Observability gaps", "<p>Tracing is missing.</p>");
    const user = await boot(api);

    await ask(user, "What are the observability gaps?");
    await waitFor(() => expect(api.askCalls).toHaveLength(1));
    await ask(user, "Which team owns that?");

    await waitFor(() => expect(api.askCalls).toHaveLength(2));
    expect(api.askCalls[1]?.history).toEqual(["What are the observability gaps?"]);
    // Two turns in one transcript.
    expect(screen.getAllByRole("article")).toHaveLength(2);
  });

  it("keeps the composer available for a follow-up after the first answer", async () => {
    const api = new FakeApiClient();
    api.seedNote(FAKE_ALICE, "Observability gaps", "<p>Tracing is missing.</p>");
    const user = await boot(api);

    await ask(user, "What are the observability gaps?");
    await waitFor(() => expect(api.askCalls).toHaveLength(1));

    expect(screen.getByLabelText("Ask a follow-up")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Ask follow-up" })).toBeDisabled();
  });

  it("scrolls a newly answered turn into view", async () => {
    const api = new FakeApiClient();
    api.seedNote(FAKE_ALICE, "Observability gaps", "<p>Tracing is missing.</p>");
    // jsdom has no layout, so record the calls rather than observing a scroll.
    const scrollIntoView = vi.fn();
    Element.prototype.scrollIntoView = scrollIntoView;
    try {
      const user = await boot(api);
      await ask(user, "What are the observability gaps?");
      await waitFor(() => expect(scrollIntoView).toHaveBeenCalledTimes(1));
      // The newest turn is the one scrolled to, and to its start, not its end.
      expect(scrollIntoView.mock.instances[0]).toBe(latestTurn());
      expect(scrollIntoView).toHaveBeenCalledWith({ block: "start" });
    } finally {
      // @ts-expect-error — restoring the jsdom default, which is "not defined".
      delete Element.prototype.scrollIntoView;
    }
  });

  it("submits on Enter", async () => {
    const api = new FakeApiClient();
    api.seedNote(FAKE_ALICE, "Observability gaps", "<p>Tracing is missing.</p>");
    await boot(api);

    const composer = screen.getByLabelText("Your question");
    await userEvent.type(composer, "What are the observability gaps?{Enter}");

    await waitFor(() => expect(api.askCalls).toHaveLength(1));
    expect(await screen.findByRole("heading", { name: "Observability gaps" })).toBeInTheDocument();
  });
});

describe("Ask Bluestaq — failure and abstention", () => {
  it("shows a retryable error and recovers on retry", async () => {
    const api = new FakeApiClient();
    api.seedNote(FAKE_ALICE, "Observability gaps", "<p>Tracing is missing.</p>");
    const user = await boot(api);

    api.failAskWith = new ApiError({ message: "Judgment service timed out", status: 504 });
    await ask(user, "What are the observability gaps?");

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Judgment service timed out");
    // A failed turn must not appear as an answered turn.
    expect(screen.queryAllByRole("article")).toHaveLength(0);

    api.failAskWith = null;
    await user.click(within(alert).getByRole("button", { name: "Try again" }));

    await waitFor(() =>
      expect(
        within(latestTurn()).getByRole("heading", { name: "Observability gaps" }),
      ).toBeInTheDocument(),
    );
    expect(api.askCalls).toHaveLength(1);
  });

  it("renders an abstention, not an error, when nothing supports the question", async () => {
    const api = new FakeApiClient();
    api.seedNote(FAKE_ALICE, "Observability gaps", "<p>Tracing is missing.</p>");
    const user = await boot(api);

    await ask(user, "zzzqqq");

    expect(await screen.findByText(/No notes you can open support an answer/)).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("hides the composer when the backend serves no Ask endpoint", async () => {
    const api = new FakeApiClient();
    api.askAvailable = false;
    await boot(api);

    expect(await screen.findByText(/This server does not provide Ask Bluestaq/)).toBeInTheDocument();
    expect(screen.queryByLabelText("Your question")).not.toBeInTheDocument();
  });

  it("says so when a finding's citations cannot be matched, instead of dropping them", async () => {
    // A citation naming a source the answer does not carry cannot be opened. It
    // must not become a button that goes nowhere, and it must not vanish either:
    // a finding that reads as supported with nothing to check is the failure mode
    // the whole feature exists to prevent.
    const api = new FakeApiClient();
    api.seedNote(FAKE_ALICE, "Observability gaps", "<p>Tracing is missing.</p>");
    const user = await boot(api);

    api.nextAskAnswer = {
      conversation_id: "conv-poisoned",
      turn: 1,
      question: SHOWCASE_QUESTION,
      mode: "grounded",
      headline: "One finding.",
      findings: [
        {
          priority: 1,
          topic: "observability",
          title: "Observability gaps",
          summary: "Tracing is missing.",
          status: "documented_open",
          confidence: 0.6,
          rationale: "A note says so.",
          citations: [{ source_id: "s99", quote: "words no source carries" }],
          caveats: [],
        },
      ],
      sources: [],
      caveats: [],
      provider: {
        name: "stub",
        mode: "stub",
        model: null,
        enabled: false,
        advisory: "disabled",
        scope: "none",
        decided_count: 0,
        abstained_count: 0,
        abstention_reasons: [],
        is_live: false,
      },
      diagnostics: {
        correlation_id: "corr-1",
        turn: 1,
        history_turns: 0,
        candidate_count: 1,
        authorized_count: 1,
        evidence_count: 1,
        citation_count: 1,
        retrieval_ms: 1,
        advisory_ms: 0,
        composition_ms: 0,
        total_ms: 1,
        scan_truncated: false,
        composition_fallback: false,
        composer: "deterministic",
      },
    };

    await ask(user, SHOWCASE_QUESTION);

    const turn = latestTurn();
    expect(await within(turn).findByText(/not part of this answer/i)).toBeInTheDocument();
    expect(within(turn).queryAllByRole("button", { name: /^Citation/ })).toHaveLength(0);
  });
});
