import { useCallback, useEffect, useRef, useState } from "react";

import type { NotesApi } from "../api/client";
import { ApiError } from "../api/errors";
import type { AuditAction, AuditEvent, AuditQuery, AuditResult } from "../api/types";
import { Banner } from "../components/Banner";
import { EmptyState } from "../components/EmptyState";
import {
  AUDIT_ACTION_LABELS,
  AUDIT_ACTION_ORDER,
  AUDIT_RESULT_LABELS,
  describeMetadata,
} from "./helpers";
import { downloadBlob } from "./download";

interface AdminAuditLogProps {
  api: NotesApi;
  organizationId: string;
  /** Resolve a user id to a display name (falls back to a short id). */
  userLabel: (userId: string) => string;
  /**
   * Whether the caller may export the trail. Passed in from the console, which
   * reads it from the caller's server-computed `export_audit` capability — the
   * server refuses the request regardless, but hiding the control for an
   * auditor keeps the UI from offering an action it knows will be denied.
   */
  canExport: boolean;
}

const PAGE_SIZE = 50;

/**
 * The organization's administrative audit trail.
 *
 * Every event is written server-side inside the mutation's own transaction, so
 * what this shows is exactly the set of changes that committed. Filtering and
 * paging are **server-side** (the endpoint applies them to the caller's
 * authorized set); the component never receives events it did not ask for, and
 * it never filters client-side to hide data.
 *
 * `meta.total` is the size of the *filtered set*, not the page, so the footer
 * can never present a page as the whole trail.
 *
 * The caller reaches this view only when they hold `view_audit`; the console
 * gates the tab, and the server enforces it regardless (403 for a member who
 * lacks it, 404 for a non-member).
 */
export function AdminAuditLog({ api, organizationId, userLabel, canExport }: AdminAuditLogProps) {
  const [events, setEvents] = useState<AuditEvent[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [action, setAction] = useState<AuditAction | "">("");
  const [result, setResult] = useState<AuditResult | "">("");
  const [actor, setActor] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState<string | null>(null);
  const [exportNotice, setExportNotice] = useState<string | null>(null);
  // Monotonic request token: a stale response (an earlier load that resolves
  // after a newer one) must not overwrite the newer page. Both the debounced
  // actor filter and rapid filter changes can overlap in flight.
  const requestRef = useRef(0);

  const load = useCallback(
    async (targetOffset: number) => {
      const token = requestRef.current + 1;
      requestRef.current = token;
      setLoading(true);
      setError(null);
      const query: AuditQuery = { limit: PAGE_SIZE, offset: targetOffset };
      if (action) query.action = action;
      if (result) query.result = result;
      if (actor.trim()) query.actor_user_id = actor.trim();
      try {
        const page = await api.listAuditEvents(organizationId, query);
        if (requestRef.current !== token) return;
        setEvents(page.items);
        setTotal(page.meta.total);
        setOffset(targetOffset);
      } catch (err) {
        if (requestRef.current !== token) return;
        setEvents([]);
        setTotal(0);
        setError(describe(err));
      } finally {
        if (requestRef.current === token) setLoading(false);
      }
    },
    [api, organizationId, action, result, actor],
  );

  // Re-query from the first page whenever the organization or a filter changes.
  // Debounced so typing an actor id does not fire a request per keystroke.
  useEffect(() => {
    const handle = setTimeout(() => void load(0), actor ? 250 : 0);
    return () => clearTimeout(handle);
  }, [load, actor]);

  const handleExport = useCallback(async () => {
    setExporting(true);
    setExportError(null);
    setExportNotice(null);
    // Export exactly what the viewer is showing: the same filter dimensions, so
    // the file matches the rows on screen. Paging is intentionally not sent —
    // the server caps the whole result and reports truncation.
    const query: AuditQuery = {};
    if (action) query.action = action;
    if (result) query.result = result;
    if (actor.trim()) query.actor_user_id = actor.trim();
    try {
      const file = await api.exportAuditEvents(organizationId, query);
      downloadBlob(file.blob, file.filename ?? defaultExportFilename(organizationId));
      setExportNotice(describeExport(file.rowCount, file.truncated));
    } catch (err) {
      setExportError(describeExportError(err));
    } finally {
      setExporting(false);
    }
  }, [api, organizationId, action, result, actor]);

  const hasPrev = offset > 0;
  const hasNext = offset + events.length < total;

  return (
    <section className="audit">
      {canExport ? (
        <div className="audit__toolbar">
          <button
            type="button"
            className="button"
            onClick={() => void handleExport()}
            disabled={exporting || loading}
          >
            {exporting ? "Exporting…" : "Export CSV"}
          </button>
        </div>
      ) : null}

      {exportError ? (
        <Banner tone="error" onDismiss={() => setExportError(null)}>
          {exportError}
        </Banner>
      ) : null}
      {exportNotice ? (
        <Banner tone="notice" onDismiss={() => setExportNotice(null)}>
          {exportNotice}
        </Banner>
      ) : null}

      <div className="audit__filters">
        <label className="audit__filter">
          <span>Action</span>
          <select
            value={action}
            onChange={(event) => setAction(event.target.value as AuditAction | "")}
          >
            <option value="">All actions</option>
            {AUDIT_ACTION_ORDER.map((value) => (
              <option key={value} value={value}>
                {AUDIT_ACTION_LABELS[value]}
              </option>
            ))}
          </select>
        </label>
        <label className="audit__filter">
          <span>Result</span>
          <select
            value={result}
            onChange={(event) => setResult(event.target.value as AuditResult | "")}
          >
            <option value="">Any result</option>
            {(Object.keys(AUDIT_RESULT_LABELS) as AuditResult[]).map((value) => (
              <option key={value} value={value}>
                {AUDIT_RESULT_LABELS[value]}
              </option>
            ))}
          </select>
        </label>
        <label className="audit__filter audit__filter--grow">
          <span>Actor user id</span>
          <input
            type="text"
            className="admin__input"
            value={actor}
            placeholder="Filter by the user who acted"
            onChange={(event) => setActor(event.target.value)}
          />
        </label>
      </div>

      {error ? (
        // Dismiss re-runs the query instead of merely hiding the banner: hiding
        // it would fall through to the "No audit events" state and describe a
        // failed read as an empty trail. A retry either recovers the data or
        // shows the error again.
        <Banner tone="error" onDismiss={() => void load(offset)}>
          {error}
        </Banner>
      ) : null}

      {loading ? (
        <p className="admin__loading">Loading audit trail…</p>
      ) : error ? null : events.length === 0 ? (
        <EmptyState title="No audit events">
          No administrative actions match the current filters.
        </EmptyState>
      ) : (
        <table className="admin__table">
          <thead>
            <tr>
              <th scope="col">When</th>
              <th scope="col">Action</th>
              <th scope="col">Actor</th>
              <th scope="col">Resource</th>
              <th scope="col">Result</th>
            </tr>
          </thead>
          <tbody>
            {events.map((event) => {
              const detail = describeMetadata(event.metadata);
              return (
                <tr key={event.id} className="admin__row">
                  <td>
                    <time dateTime={event.occurred_at}>{formatInstant(event.occurred_at)}</time>
                  </td>
                  <td>{AUDIT_ACTION_LABELS[event.action] ?? event.action}</td>
                  <td>{userLabel(event.actor_user_id)}</td>
                  <td>
                    <span className="admin__member-name">{event.resource_type}</span>
                    <span className="admin__member-title">{event.resource_id}</span>
                    {detail ? <span className="admin__member-title">{detail}</span> : null}
                  </td>
                  <td>
                    <span className={`audit__result audit__result--${event.result}`}>
                      {AUDIT_RESULT_LABELS[event.result] ?? event.result}
                    </span>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}

      {!loading && total > 0 ? (
        <div className="audit__pager">
          <button
            type="button"
            className="button"
            onClick={() => void load(Math.max(0, offset - PAGE_SIZE))}
            disabled={!hasPrev}
          >
            Previous
          </button>
          <span className="audit__range">
            {offset + 1}–{offset + events.length} of {total}
          </span>
          <button
            type="button"
            className="button"
            onClick={() => void load(offset + PAGE_SIZE)}
            disabled={!hasNext}
          >
            Next
          </button>
        </div>
      ) : null}
    </section>
  );
}

/** Format an ISO instant for display, falling back to the raw value. */
function formatInstant(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString();
}

function describe(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 403) return "You do not have permission to view the audit trail.";
    if (error.status === 404) return "This organization could not be found.";
    return error.message;
  }
  return "Could not load the audit trail.";
}

function describeExportError(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 403) return "You do not have permission to export the audit trail.";
    if (error.status === 404) return "This organization could not be found.";
    return error.message;
  }
  return "Could not export the audit trail.";
}

/**
 * Confirm what was exported. When the trail exceeded the server's cap the file
 * is the newest slice, not the whole thing — saying so is the difference between
 * an honest export and one that silently misrepresents its own completeness.
 */
function describeExport(rowCount: number, truncated: boolean): string {
  const rows = `${rowCount.toLocaleString()} ${rowCount === 1 ? "event" : "events"}`;
  return truncated
    ? `Exported the newest ${rows}. The trail is larger than the export limit; narrow the filters to capture more.`
    : `Exported ${rows}.`;
}

function defaultExportFilename(organizationId: string): string {
  return `audit-events-${organizationId}.csv`;
}
