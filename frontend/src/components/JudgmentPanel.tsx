import { useState } from "react";

import type { NotesApi } from "../api/client";
import type { NoteJudgment, NoteJudgmentQuestion } from "../api/types";
import { Banner } from "./Banner";

interface JudgmentPanelProps {
  api: NotesApi;
  noteId: string;
  noteTitle: string;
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
export function JudgmentPanel({ api, noteId, noteTitle }: JudgmentPanelProps) {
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
            {judgment.provider_name}
            {judgment.model ? ` · ${judgment.model}` : ""} · confidence{" "}
            {judgment.confidence.toFixed(2)} · threshold {judgment.threshold.toFixed(2)} ·{" "}
            {Math.round(judgment.latency_ms)} ms · note v{judgment.note_version}
          </p>
          <p className="judgment__explanation">{judgment.explanation}</p>
          {judgment.excerpt_truncated && judgment.abstention_reason !== "disabled" ? (
            <p className="judgment__truncated">
              The excerpt sent was cut at the disclosure limit — it was the opening passage of the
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
