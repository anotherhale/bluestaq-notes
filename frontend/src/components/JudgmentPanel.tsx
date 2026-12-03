import { useState } from "react";

import type { NotesApi } from "../api/client";
import type { ContextSource, NoteJudgment, NoteJudgmentQuestion } from "../api/types";
import { Banner } from "./Banner";

interface JudgmentPanelProps {
  api: NotesApi;
  noteId: string;
  noteTitle: string;
  /** Open an included source through the normal authorized note route. */
  onOpenNote?: (noteId: string) => void;
}

const REASON_LABELS: Record<string, string> = {
  relationship: "related",
  project: "project",
  team: "team",
  label: "label",
  history: "history",
  search: "search",
  shared: "shared with you",
};

function describeReason(reason: string): string {
  const [kind = "", detail] = reason.split(":", 2);
  const label = REASON_LABELS[kind] ?? kind;
  return detail ? `${label} ${detail}` : label;
}

function SourceRow({
  source,
  onOpenNote,
}: {
  source: ContextSource;
  onOpenNote?: ((noteId: string) => void) | undefined;
}) {
  const disclosure = !source.excerpt_included
    ? "metadata only"
    : source.excerpt_truncated
      ? "excerpt cut"
      : "excerpt sent";
  return (
    <li className="judgment__source">
      {onOpenNote ? (
        <button
          type="button"
          className="judgment__source-link"
          onClick={() => onOpenNote(source.note_id)}
        >
          {source.title}
        </button>
      ) : (
        <span className="judgment__source-title">{source.title}</span>
      )}
      <span className="judgment__source-meta">
        {source.reasons.map(describeReason).join(", ")} · {disclosure} · updated{" "}
        {new Date(source.updated_at).toLocaleDateString()}
      </span>
      {source.historical ? <span className="judgment__badge">historical</span> : null}
    </li>
  );
}

const QUESTIONS: { value: NoteJudgmentQuestion; label: string }[] = [
  { value: "sharing_risk_category", label: "How risky is sharing this note?" },
  { value: "scrutiny_required", label: "Does this need extra human scrutiny?" },
];

/**
 * A second opinion about one note, from the configured judgment provider.
 *
 * Deliberately small: one button, one closed question, and the evidence the
 * server says it sent. It shows the provider's answer *and* the application's
 * decision to accept or withhold it, because "the model said low risk" and "we
 * acted on it" are different claims. It never writes anything: the panel only
 * calls `reviewNote`, and the note's content is unchanged by a review.
 */
export function JudgmentPanel({ api, noteId, noteTitle, onOpenNote }: JudgmentPanelProps) {
  const [question, setQuestion] = useState<NoteJudgmentQuestion>("sharing_risk_category");
  // The result carries the note it was computed for. Rendering it under a
  // different note would attribute one note's opinion to another, so the panel
  // compares before it shows anything.
  const [result, setResult] = useState<{ noteId: string; judgment: NoteJudgment } | null>(null);
  const [loading, setLoading] = useState(false);
  // Scoped to the note for the same reason the result is: a failure from one
  // note's review is not a statement about the note on screen now.
  const [failure, setFailure] = useState<{ noteId: string; message: string } | null>(null);

  const judgment = result?.noteId === noteId ? result.judgment : null;
  const error = failure?.noteId === noteId ? failure.message : null;

  const run = async () => {
    setLoading(true);
    setFailure(null);
    try {
      setResult({ noteId, judgment: await api.reviewNote(noteId, question) });
    } catch (caught) {
      setFailure({
        noteId,
        message: caught instanceof Error ? caught.message : "The review failed.",
      });
    } finally {
      setLoading(false);
    }
  };

  return (
    <section className="judgment" aria-label="Second opinion">
      <div className="judgment__controls">
        <label className="judgment__question">
          <span className="judgment__label">Second opinion</span>
          <select
            value={question}
            disabled={loading}
            onChange={(event) => setQuestion(event.target.value as NoteJudgmentQuestion)}
          >
            {QUESTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </label>
        <button type="button" className="button" disabled={loading} onClick={() => void run()}>
          {loading ? "Asking…" : "Get a second opinion"}
        </button>
      </div>

      {error ? <Banner tone="error">{error}</Banner> : null}

      {judgment ? (
        <div className="judgment__result" aria-live="polite">
          <p className="judgment__headline">
            {judgment.accepted
              ? judgment.choice
                ? `Suggests: ${judgment.choice.replace(/_/g, " ")}`
                : `Score: ${judgment.score?.toFixed(2) ?? "—"}`
              : "No opinion"}
          </p>
          <p className="judgment__meta">
            {judgment.provider_name} ({judgment.provider_mode})
            {judgment.model ? ` · ${judgment.model}` : ""} · confidence{" "}
            {judgment.confidence.toFixed(2)} · threshold {judgment.threshold.toFixed(2)} ·{" "}
            {Math.round(judgment.latency_ms)} ms · note v{judgment.note_version}
          </p>
          <p className="judgment__explanation">{judgment.explanation}</p>
          <p className="judgment__scope">
            {judgment.multi_note
              ? `Context: ${judgment.sources.length} related note${
                  judgment.sources.length === 1 ? "" : "s"
                } · ${judgment.scope === "excerpts" ? "bounded excerpts" : "metadata only"}`
              : `Context: this note only · ${
                  judgment.scope === "excerpts" ? "bounded excerpt" : "metadata only"
                }`}
          </p>
          {judgment.multi_note && judgment.sources.length > 0 ? (
            <div className="judgment__sources">
              <h3 className="judgment__sources-heading">Notes included in the judgment</h3>
              <ul>
                {judgment.sources.map((source) => (
                  <SourceRow key={source.note_id} source={source} onOpenNote={onOpenNote} />
                ))}
              </ul>
            </div>
          ) : null}
          {judgment.context_truncated ? (
            <p className="judgment__truncated">
              The assembled context was cut at the size limit — some text was not sent. The
              sources above say which excerpts were sent, cut, or metadata-only.
            </p>
          ) : null}
          {judgment.excerpt_truncated ? (
            <p className="judgment__truncated">
              The excerpt was cut at the disclosure limit — it was the opening passage of the
              note, not all of it.
            </p>
          ) : null}
          <p className="judgment__advisory">
            Advisory only — “{noteTitle}” is unchanged and nothing was granted.
          </p>
          <details className="judgment__evidence">
            <summary>What was sent ({judgment.state_fields.length} fields)</summary>
            <pre>{judgment.state}</pre>
          </details>
        </div>
      ) : null}
    </section>
  );
}
