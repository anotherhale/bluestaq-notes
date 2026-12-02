/**
 * Ask Bluestaq: a question box, a transcript, and the sources behind every claim.
 *
 * The presentation rules that are not obvious:
 *
 *  * **A citation is a button, not a link.** It opens the note through
 *    `onOpenNote`, which routes through the application's normal note view. If the
 *    caller has lost access since the answer was composed, the note route answers
 *    404 and the user sees the ordinary "not found" state — never a second,
 *    privileged read path invented for citations.
 *  * **The disclosure is part of the answer, not a footnote.** Every turn states
 *    which judgment service was asked and whether it contributed anything. A demo
 *    that looks like a live model and is not one is a misrepresentation, so the
 *    difference is rendered in the same block as the answer.
 *  * **Status words come from the notes.** A finding's `status` is what the source
 *    documents say ("open", "in progress", …), and `unknown` is rendered as
 *    unknown rather than smoothed into a confident claim.
 */

import { useEffect, useId, useRef, useState, type FormEvent, type KeyboardEvent } from "react";

import type { AskAnswer, AskFinding, AskProviderStatus, AskSource } from "../api/types";
import { formatDate } from "../lib/formatDate";
import type { AskConversation } from "./useAskConversation";

interface AskViewProps {
  conversation: AskConversation;
  /** Open a note by id through the normal note route (re-checks authorization). */
  onOpenNote: (noteId: string) => void;
}

/**
 * Human labels for the backend's topic keys.
 *
 * The keys come from `domain/ask/topics.py`; anything unknown is de-slugged
 * rather than hidden, because a new topic must not render as a blank chip.
 */
const TOPIC_LABELS: Record<string, string> = {
  migration_closure: "Migration closure",
  write_performance: "Write performance",
  observability: "Observability",
  security_retention: "Security and retention",
  other: "Other",
};

/**
 * How a finding's status is worded.
 *
 * These are the backend's `FindingStatus` values, and the wording matters more
 * than it looks: "documented_open" is evidence that a note *said* the work was
 * unfinished when it was written, not proof that it is unfinished now. The label
 * says "documented" so a reader cannot mistake it for live issue-tracker state.
 */
const STATUS_LABELS: Record<string, string> = {
  documented_open: "Documented open",
  conflicting: "Sources disagree",
  stale: "May be stale",
  unknown: "Status unclear",
};

function topicLabel(topic: string): string {
  return TOPIC_LABELS[topic] ?? topic.replace(/_/g, " ");
}

function statusLabel(status: string): string {
  return STATUS_LABELS[status] ?? status;
}

/** How the answer was produced, in words a non-specialist can act on. */
function disclosure(answer: AskAnswer, configured: AskProviderStatus | undefined): string {
  const provider = answer.provider;
  const parts: string[] = [];

  // Who wrote the prose is a separate claim from who advised on the ranking, and
  // the answer carries both. Saying "a fixed procedure worded this" when a model
  // did would be the same kind of misrepresentation the judgment disclosure
  // exists to prevent.
  const composer = answer.diagnostics.composer;
  if (answer.diagnostics.composition_fallback) {
    parts.push(
      "The configured answer composer did not return a usable answer, so this answer was " +
        "worded by the fixed procedure instead.",
    );
  } else if (composer !== "deterministic") {
    parts.push(
      `The wording of this answer was composed by ${composer}. The findings, their status ` +
        "and every quotation are established by the application from the notes below, not " +
        "by that service.",
    );
  } else {
    parts.push(
      "Findings were ranked and worded by a fixed procedure over the notes below, so every " +
        "claim can be checked against its citation.",
    );
  }

  if (provider.advisory === "disabled" || provider.scope === "none") {
    parts.push("No judgment service was consulted for this answer.");
    return parts.join(" ");
  }
  const used = provider.decided_count;
  const abstained = provider.abstained_count;
  parts.push(
    `${provider.name} was consulted in ${provider.mode} mode and advised on ${used} of the ` +
      "sources below. Its opinion can change how sources are ranked; it cannot change " +
      "what a note says, who may read it, or whether a finding is open.",
  );
  if (abstained > 0) {
    parts.push(`It abstained on ${abstained} source${abstained === 1 ? "" : "s"}.`);
  }
  if (!provider.is_live) {
    parts.push("It is not a live vendor deployment in this environment.");
  } else if (configured && !configured.is_live) {
    parts.push("This deployment reports the integration as configured but not live.");
  }
  return parts.join(" ");
}

interface CitationListProps {
  finding: AskFinding;
  sources: Map<string, { source: AskSource; index: number }>;
  onOpenNote: (noteId: string) => void;
}

function CitationList({ finding, sources, onOpenNote }: CitationListProps) {
  const resolved = finding.citations.flatMap((citation) => {
    const entry = sources.get(citation.source_id);
    return entry ? [{ citation, entry }] : [];
  });

  // A citation that names a source this answer does not carry cannot be opened,
  // so it is dropped rather than rendered as a button that goes nowhere. Dropping
  // it silently would leave a finding that reads as supported with nothing to
  // check, so the absence is stated instead.
  if (resolved.length === 0 && finding.citations.length > 0) {
    return (
      <p className="ask-citation__unattributed">
        This finding cites sources that are not part of this answer. Treat it as unverified
        and ask again.
      </p>
    );
  }

  return (
    <ul className="ask-citations" aria-label={`Sources for ${finding.title}`}>
      {resolved.map(({ citation, entry }) => (
        <li key={citation.source_id}>
          <button
            type="button"
            className="ask-citation"
            title={citation.quote}
            aria-label={`Citation ${entry.index}: ${entry.source.title}`}
            onClick={() => onOpenNote(entry.source.note_id)}
          >
            <span className="ask-citation__index" aria-hidden="true">
              {entry.index}
            </span>
            <span className="ask-citation__title">{entry.source.title}</span>
          </button>
        </li>
      ))}
    </ul>
  );
}

function SourceList({
  answer,
  onOpenNote,
}: {
  answer: AskAnswer;
  onOpenNote: (noteId: string) => void;
}) {
  return (
    <section className="ask-sources" aria-label="Sources used in this answer">
      <h4 className="ask-sources__heading">Sources ({answer.sources.length})</h4>
      <ol className="ask-sources__list">
        {answer.sources.map((source, index) => (
          <li key={source.id} className="ask-source">
            <button
              type="button"
              className="ask-source__title"
              aria-label={`Open source ${index + 1}: ${source.title}`}
              onClick={() => onOpenNote(source.note_id)}
            >
              <span className="ask-citation__index" aria-hidden="true">
                {index + 1}
              </span>
              {source.title}
            </button>
            <p className="ask-source__meta">
              {source.owner_display_name} · updated {formatDate(source.updated_at)}
              {source.section ? ` · ${source.section}` : ""}
            </p>
            <blockquote className="ask-source__excerpt">{source.excerpt}</blockquote>
          </li>
        ))}
      </ol>
    </section>
  );
}

function AnswerBlock({
  answer,
  configured,
  onOpenNote,
}: {
  answer: AskAnswer;
  configured: AskProviderStatus | undefined;
  onOpenNote: (noteId: string) => void;
}) {
  const sources = new Map(
    answer.sources.map((source, index) => [source.id, { source, index: index + 1 }]),
  );

  return (
    <div className="ask-answer">
      <p className="ask-answer__headline">{answer.headline}</p>

      {answer.findings.length > 0 ? (
        <ol className="ask-findings">
          {answer.findings.map((finding) => (
            <li key={`${finding.priority}-${finding.topic}`} className="ask-finding">
              <div className="ask-finding__header">
                <span className="ask-finding__priority">Priority {finding.priority}</span>
                <h4 className="ask-finding__title">{finding.title}</h4>
                <span className={`ask-finding__status ask-finding__status--${finding.status}`}>
                  {statusLabel(finding.status)}
                </span>
                <span className="ask-finding__topic">{topicLabel(finding.topic)}</span>
              </div>
              <p className="ask-finding__summary">{finding.summary}</p>
              <p className="ask-finding__rationale">{finding.rationale}</p>
              <CitationList finding={finding} sources={sources} onOpenNote={onOpenNote} />
              {finding.caveats.length > 0 ? (
                <ul className="ask-finding__caveats">
                  {finding.caveats.map((caveat) => (
                    <li key={caveat}>{caveat}</li>
                  ))}
                </ul>
              ) : null}
            </li>
          ))}
        </ol>
      ) : (
        <p className="ask-answer__abstention">
          No notes you can open support an answer to this question. That is an abstention,
          not a negative finding: nothing here says the work does not exist, only that no
          accessible note documents it.
        </p>
      )}

      {answer.caveats.length > 0 ? (
        <ul className="ask-answer__caveats" aria-label="Limits of this answer">
          {answer.caveats.map((caveat) => (
            <li key={caveat}>{caveat}</li>
          ))}
        </ul>
      ) : null}

      {answer.sources.length > 0 ? (
        <SourceList answer={answer} onOpenNote={onOpenNote} />
      ) : null}

      <p className="ask-answer__disclosure">{disclosure(answer, configured)}</p>
      <p className="ask-answer__diagnostics">
        {answer.diagnostics.authorized_count} of {answer.diagnostics.candidate_count} readable
        notes were relevant · {answer.diagnostics.evidence_count} passages cited ·{" "}
        {Math.round(answer.diagnostics.total_ms)} ms · turn {answer.diagnostics.turn} ·{" "}
        <span title="Correlation id for support">{answer.diagnostics.correlation_id}</span>
      </p>
    </div>
  );
}

export function AskView({ conversation, onOpenNote }: AskViewProps) {
  const [draft, setDraft] = useState("");
  const composerId = useId();
  const transcriptRef = useRef<HTMLDivElement>(null);
  const { status, statusLoading, unavailable, turns, pending, error, failedQuestion, ask, retry } =
    conversation;

  // An answer is long, so a new turn is scrolled to its *start* rather than to the
  // bottom of the transcript: the headline is what a reader needs first.
  useEffect(() => {
    if (turns.length === 0) return;
    const latest = transcriptRef.current?.querySelector("article:last-of-type");
    // jsdom has no layout, so `scrollIntoView` may not exist at all under test.
    if (latest instanceof HTMLElement && typeof latest.scrollIntoView === "function") {
      latest.scrollIntoView({ block: "start" });
    }
  }, [turns.length]);

  const suggested = status?.suggested_questions ?? [];
  const hasTurns = turns.length > 0;
  const canSubmit = draft.trim().length > 0 && !pending;
  const maxLength = status?.max_question_length ?? 500;

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!canSubmit) return;
    const question = draft;
    setDraft("");
    void ask(question);
  };

  const onComposerKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    // Enter sends, Shift+Enter starts a new line: the composer behaves like a
    // message box, and a keyboard-only user never has to reach for the mouse.
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      if (canSubmit) {
        const question = draft;
        setDraft("");
        void ask(question);
      }
    }
  };

  return (
    <div className="ask">
      <header className="ask__header">
        <div>
          <h2 className="ask__title">Ask Bluestaq</h2>
          <p className="ask__subtitle">
            Ask a question in plain language. Answers are built only from notes you can
            open, and every claim links to the passage it came from.
          </p>
        </div>
        {status ? (
          <p className="ask__judgment" data-testid="ask-judgment">
            {status.provider.is_live
              ? `Judgment: ${status.provider.name} (${status.provider.mode})`
              : "Judgment: not in use — answers are composed deterministically"}
          </p>
        ) : null}
      </header>

      {unavailable ? (
        <p className="ask__unavailable">
          This server does not provide Ask Bluestaq. Nothing is wrong with your notes.
        </p>
      ) : null}

      {statusLoading && !status ? <p className="ask__loading">Checking availability…</p> : null}

      <div className="ask__transcript" aria-live="polite" aria-busy={pending} ref={transcriptRef}>
        {!hasTurns && !pending && !unavailable && status?.enabled ? (
          <div className="ask__intro">
            <p>Try one of these to get started:</p>
            <ul className="ask__suggestions">
              {suggested.map((question) => (
                <li key={question}>
                  <button
                    type="button"
                    className="ask__suggestion"
                    onClick={() => setDraft(question)}
                  >
                    {question}
                  </button>
                </li>
              ))}
            </ul>
          </div>
        ) : null}

        {turns.map((turn, index) => (
          <article className="ask-turn" key={`${index}-${turn.answer.conversation_id}`}>
            <h3 className="ask-turn__question">
              <span className="ask-turn__label">You asked</span> {turn.question}
            </h3>
            <AnswerBlock
              answer={turn.answer}
              configured={status?.provider}
              onOpenNote={onOpenNote}
            />
          </article>
        ))}

        {pending ? (
          <p className="ask__thinking" role="status">
            Searching the notes you can open and assembling an answer…
          </p>
        ) : null}
      </div>

      {error ? (
        <div className="ask__error" role="alert">
          <p>{error.message}</p>
          {failedQuestion ? (
            <button
              type="button"
              className="button button--ghost"
              onClick={() => void retry()}
              disabled={pending}
            >
              Try again
            </button>
          ) : null}
        </div>
      ) : null}

      {status?.enabled && !unavailable ? (
        <form className="ask__composer" onSubmit={submit}>
          <label className="ask__composer-label" htmlFor={composerId}>
            {hasTurns ? "Ask a follow-up" : "Your question"}
          </label>
          <div className="ask__composer-row">
            <textarea
              id={composerId}
              className="ask__input"
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
              onKeyDown={onComposerKeyDown}
              placeholder={
                hasTurns
                  ? "Ask about these findings, or about something else in your notes"
                  : "What are the biggest unresolved issues across our engineering projects?"
              }
              rows={2}
              maxLength={maxLength}
              disabled={pending}
            />
            <button type="submit" className="button button--primary" disabled={!canSubmit}>
              {pending ? "Asking…" : hasTurns ? "Ask follow-up" : "Ask question"}
            </button>
          </div>
          <p className="ask__composer-hint">
            Enter sends · Shift+Enter adds a line · answers use only notes you can read
            {hasTurns ? " · follow-ups re-check access before answering" : ""}
          </p>
        </form>
      ) : null}
    </div>
  );
}
