/**
 * State for one Ask Bluestaq conversation.
 *
 * Feature-local, in the same spirit as `useBoards`: the workspace hook owns the
 * notes application (list, selection, editor), and this hook owns a transcript
 * that is not a note. It is deliberately NOT a second workspace store — it reads
 * the API and the current user id, and hands the result to one view.
 *
 * Two rules matter more than the plumbing:
 *
 *  * **The conversation is cleared when the identity changes.** An answer names
 *    the notes it drew on. Leaving Alex's answer on screen after switching to Bob
 *    would show Bob titles of notes he cannot open — not a server leak, but a
 *    disclosure all the same, and a citation click would then fail confusingly.
 *  * **A failed turn keeps the question.** The user must be able to retry the
 *    exact wording without retyping it, and the transcript must not gain a turn
 *    that never produced an answer.
 */

import { useCallback, useEffect, useRef, useState } from "react";

import type { NotesApi } from "../api/client";
import { ApiError } from "../api/errors";
import type { AskAnswer, AskStatus } from "../api/types";

/** One completed exchange. */
export interface AskTurn {
  question: string;
  answer: AskAnswer;
}

export interface AskConversation {
  status: AskStatus | null;
  statusLoading: boolean;
  /** True when the backend serves no Ask endpoint at all. */
  unavailable: boolean;
  turns: AskTurn[];
  pending: boolean;
  /** The error from the last failed turn, if any. */
  error: ApiError | null;
  /** The question that failed, so the composer can offer it back. */
  failedQuestion: string | null;
  ask: (question: string) => Promise<void>;
  retry: () => Promise<void>;
  reset: () => void;
}

/** The prior questions for the next turn, oldest first, bounded by the server. */
function historyFor(turns: AskTurn[], maxHistoryTurns: number): string[] {
  const questions = turns.map((turn) => turn.question);
  return maxHistoryTurns > 0 ? questions.slice(-maxHistoryTurns) : [];
}

export function useAskConversation(api: NotesApi, userKey: string | null): AskConversation {
  const [status, setStatus] = useState<AskStatus | null>(null);
  const [statusLoading, setStatusLoading] = useState(false);
  const [unavailable, setUnavailable] = useState(false);
  const [turns, setTurns] = useState<AskTurn[]>([]);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [failedQuestion, setFailedQuestion] = useState<string | null>(null);

  // A turn in flight must not be joined by a second one: two POSTs would race
  // for the same conversation label and could land out of order.
  const inFlight = useRef(false);

  const reset = useCallback(() => {
    setTurns([]);
    setError(null);
    setFailedQuestion(null);
  }, []);

  useEffect(() => {
    reset();
  }, [userKey, reset]);

  useEffect(() => {
    if (!userKey) {
      setStatus(null);
      setUnavailable(false);
      return;
    }
    let cancelled = false;
    setStatusLoading(true);
    api
      .getAskStatus()
      .then((result) => {
        if (cancelled) return;
        setStatus(result);
        setUnavailable(result === null);
      })
      .catch(() => {
        if (!cancelled) setStatus(null);
      })
      .finally(() => {
        if (!cancelled) setStatusLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [api, userKey]);

  const ask = useCallback(
    async (question: string) => {
      const trimmed = question.trim();
      if (!trimmed || inFlight.current) return;

      inFlight.current = true;
      setPending(true);
      setError(null);
      setFailedQuestion(null);
      try {
        const answer = await api.askQuestion({
          question: trimmed,
          conversation_id: turns.at(-1)?.answer.conversation_id ?? null,
          history: historyFor(turns, status?.max_history_turns ?? 0),
        });
        setTurns((current) => [...current, { question: trimmed, answer }]);
      } catch (caught) {
        const failure =
          caught instanceof ApiError
            ? caught
            : new ApiError({
                message: caught instanceof Error ? caught.message : "Ask failed",
                status: 0,
              });
        setError(failure);
        setFailedQuestion(trimmed);
      } finally {
        inFlight.current = false;
        setPending(false);
      }
    },
    [api, status?.max_history_turns, turns],
  );

  const retry = useCallback(async () => {
    if (!failedQuestion) return;
    await ask(failedQuestion);
  }, [ask, failedQuestion]);

  return {
    status,
    statusLoading,
    unavailable,
    turns,
    pending,
    error,
    failedQuestion,
    ask,
    retry,
    reset,
  };
}
