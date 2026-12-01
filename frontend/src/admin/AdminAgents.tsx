import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import type { NotesApi } from "../api/client";
import { ApiError } from "../api/errors";
import type {
  Agent,
  AgentCapability,
  ApprovalRequest,
  ApprovalStatus,
} from "../api/types";
import { Banner } from "../components/Banner";
import { EmptyState } from "../components/EmptyState";
import {
  AGENT_CAPABILITY_LABELS,
  APPROVAL_STATUS_LABELS,
  APPROVAL_STATUS_ORDER,
  approvalProgressLabel,
  canDecide,
  canRevoke,
  isAwaitingSecondSignature,
  openableCapabilities,
  resolveOpenCapability,
} from "./helpers";

interface AdminAgentsProps {
  api: NotesApi;
  /** Resolve a user id to a display name (falls back to a short id). */
  userLabel: (userId: string) => string;
}

/**
 * The caller's own agents and their human approval queue.
 *
 * This is deliberately **owner-scoped**, not organization-scoped: every agent
 * route is scoped to the authenticated owner by the server, and a non-owner
 * receives 404 (never 403) so an agent or approval id cannot be used to probe
 * for another user's. The view therefore lists only the caller's agents and
 * never claims authority over another user's.
 *
 * It is an owner's console, not an approver's inbox. A tenant approver who must
 * supply the *second* signature on a two-person request has no discovery
 * endpoint today (the only listing routes are per-agent and owner-only), so the
 * co-signature workflow is not reachable from this view — see the component's
 * documented limitation and the tracked follow-up. What this view does show
 * correctly is the state of a half-signed request ("awaiting a second
 * approver"), so an owner can see where a two-person control stands.
 */
export function AdminAgents({ api, userLabel }: AdminAgentsProps) {
  const [agents, setAgents] = useState<Agent[]>([]);
  const [loadingAgents, setLoadingAgents] = useState(true);
  const [agentsError, setAgentsError] = useState<string | null>(null);
  const [selectedAgentId, setSelectedAgentId] = useState<string | null>(null);

  const [statusFilter, setStatusFilter] = useState<ApprovalStatus>("pending");
  const [approvals, setApprovals] = useState<ApprovalRequest[]>([]);
  const [approvalsTotal, setApprovalsTotal] = useState(0);
  const [loadingApprovals, setLoadingApprovals] = useState(false);
  const [approvalsError, setApprovalsError] = useState<string | null>(null);

  // -- co-signature inbox (cross-owner) ---------------------------------
  // Independent of the owner-scoped agent list: a tenant approver may co-sign a
  // request for an agent they do not own, so this must load even when the caller
  // owns no agents at all.
  const [coSignable, setCoSignable] = useState<ApprovalRequest[]>([]);
  const [coSignableTotal, setCoSignableTotal] = useState(0);
  const [loadingCoSignable, setLoadingCoSignable] = useState(true);
  const [coSignableError, setCoSignableError] = useState<string | null>(null);

  const [actionError, setActionError] = useState<string | null>(null);
  const [actionNotice, setActionNotice] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  // -- open-request form -------------------------------------------------
  const [openCapability, setOpenCapability] = useState<AgentCapability>("delete_note");
  const [openResourceRef, setOpenResourceRef] = useState("");
  const [opening, setOpening] = useState(false);

  const selectedAgent = useMemo(
    () => agents.find((agent) => agent.id === selectedAgentId) ?? null,
    [agents, selectedAgentId],
  );

  const loadAgents = useCallback(async () => {
    setLoadingAgents(true);
    setAgentsError(null);
    try {
      const result = await api.listAgents();
      setAgents(result.items);
      setSelectedAgentId((current) => {
        if (current && result.items.some((agent) => agent.id === current)) return current;
        return result.items[0]?.id ?? null;
      });
    } catch (error) {
      setAgentsError(describeAgentsError(error));
    } finally {
      setLoadingAgents(false);
    }
  }, [api]);

  useEffect(() => {
    void loadAgents();
  }, [loadAgents]);

  // Guards against a stale response: switching agent or status mid-load must not
  // let an earlier request overwrite the newer queue.
  const latestRequest = useRef<string | null>(null);

  const loadApprovals = useCallback(
    async (agentId: string, status: ApprovalStatus) => {
      const token = `${agentId}:${status}`;
      latestRequest.current = token;
      setLoadingApprovals(true);
      setApprovalsError(null);
      // Clear the previous queue so it cannot flash while the new one loads.
      setApprovals([]);
      setApprovalsTotal(0);
      try {
        const page = await api.listApprovalRequests(agentId, status);
        if (latestRequest.current !== token) return;
        setApprovals(page.items);
        setApprovalsTotal(page.meta.total);
      } catch (error) {
        if (latestRequest.current !== token) return;
        setApprovalsError(describeApprovalsError(error));
      } finally {
        if (latestRequest.current === token) setLoadingApprovals(false);
      }
    },
    [api],
  );

  useEffect(() => {
    if (selectedAgent) void loadApprovals(selectedAgent.id, statusFilter);
  }, [selectedAgent, statusFilter, loadApprovals]);

  const refreshQueue = useCallback(async () => {
    if (selectedAgent) await loadApprovals(selectedAgent.id, statusFilter);
  }, [selectedAgent, statusFilter, loadApprovals]);

  const loadCoSignable = useCallback(async () => {
    setLoadingCoSignable(true);
    setCoSignableError(null);
    try {
      const page = await api.listCoSignableApprovals();
      setCoSignable(page.items);
      setCoSignableTotal(page.meta.total);
    } catch (error) {
      setCoSignableError(describeCoSignableError(error));
    } finally {
      setLoadingCoSignable(false);
    }
  }, [api]);

  useEffect(() => {
    void loadCoSignable();
  }, [loadCoSignable]);

  const handleOpen = useCallback(async () => {
    if (!selectedAgent) return;
    const resourceRef = openResourceRef.trim();
    if (!resourceRef) {
      setActionError("A resource reference is required (e.g. note:1234).");
      return;
    }
    // Submit the capability the form is *actually* showing, not the raw state.
    // The select falls back to the agent's first openable capability when the
    // selection is not held, so resolving here keeps display and submit in sync.
    const capability = resolveOpenCapability(selectedAgent, openCapability);
    if (!capability) {
      setActionError("This agent holds no sensitive capabilities to request approval for.");
      return;
    }
    setOpening(true);
    setActionError(null);
    setActionNotice(null);
    try {
      await api.openApprovalRequest(selectedAgent.id, {
        capability,
        resource_ref: resourceRef,
      });
      setOpenResourceRef("");
      setActionNotice("Approval request opened.");
      await refreshQueue();
    } catch (error) {
      setActionError(describeActionError(error, "open the approval request"));
    } finally {
      setOpening(false);
    }
  }, [api, selectedAgent, openCapability, openResourceRef, refreshQueue]);

  const handleDecision = useCallback(
    async (approval: ApprovalRequest, approve: boolean, refresh = refreshQueue) => {
      setBusyId(approval.id);
      setActionError(null);
      setActionNotice(null);
      try {
        const updated = await api.decideApprovalRequest(approval.id, { approve });
        setActionNotice(describeDecisionResult(updated, approve));
        await refresh();
      } catch (error) {
        setActionError(describeActionError(error, approve ? "approve" : "deny"));
      } finally {
        setBusyId(null);
      }
    },
    [api, refreshQueue],
  );

  const handleRevoke = useCallback(
    async (approval: ApprovalRequest) => {
      setBusyId(approval.id);
      setActionError(null);
      setActionNotice(null);
      try {
        await api.revokeApprovalRequest(approval.id);
        setActionNotice("Approval revoked before use.");
        await refreshQueue();
      } catch (error) {
        setActionError(describeActionError(error, "revoke the approval"));
      } finally {
        setBusyId(null);
      }
    },
    [api, refreshQueue],
  );

  const handleCoSign = useCallback(
    (approval: ApprovalRequest, approve: boolean) =>
      handleDecision(approval, approve, loadCoSignable),
    [handleDecision, loadCoSignable],
  );

  const ownedAgentsBody = loadingAgents ? (
    <p className="admin__loading">Loading your agents…</p>
  ) : agentsError ? (
    <Banner tone="error" onDismiss={() => void loadAgents()}>
      {agentsError}
    </Banner>
  ) : agents.length === 0 ? (
    <EmptyState title="No agents yet">
      You have not registered any agents. An agent acts on your behalf within a
      fixed capability ceiling; once one exists, its sensitive actions queue here
      for your approval.
    </EmptyState>
  ) : (
    <div className="agents__layout">
        <aside className="agents__list" aria-label="Your agents">
          <h3 className="agents__list-title">Your agents</h3>
          <ul className="agents__items">
            {agents.map((agent) => (
              <li key={agent.id}>
                <button
                  type="button"
                  className={`agents__item${
                    agent.id === selectedAgentId ? " agents__item--active" : ""
                  }`}
                  aria-pressed={agent.id === selectedAgentId}
                  onClick={() => setSelectedAgentId(agent.id)}
                >
                  <span className="agents__item-name">{agent.display_name}</span>
                  <span className="agents__item-meta">
                    {agent.status === "revoked" ? "Revoked" : "Active"} ·{" "}
                    {agent.capabilities.length} cap.
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </aside>

        <div className="agents__detail">
          {selectedAgent ? (
            <>
              <header className="agents__detail-header">
                <h2 className="agents__detail-title">{selectedAgent.display_name}</h2>
                <p className="agents__detail-sub">
                  Runtime identity <code>{selectedAgent.runtime_identity}</code> ·{" "}
                  {selectedAgent.status === "revoked" ? "Revoked" : "Active"}
                </p>
                <p className="agents__detail-sub">
                  Ceiling:{" "}
                  {selectedAgent.capabilities
                    .map((cap) => AGENT_CAPABILITY_LABELS[cap])
                    .join(", ")}
                </p>
              </header>

              {selectedAgent.status === "revoked" ? (
                <Banner tone="notice">
                  This agent is revoked. Existing approvals are no longer live
                  authority, and no new request should be opened for it.
                </Banner>
              ) : (
                <OpenRequestForm
                  agent={selectedAgent}
                  capability={openCapability}
                  resourceRef={openResourceRef}
                  busy={opening}
                  onCapabilityChange={setOpenCapability}
                  onResourceRefChange={setOpenResourceRef}
                  onSubmit={() => void handleOpen()}
                />
              )}

              {actionError ? (
                <Banner tone="error" onDismiss={() => setActionError(null)}>
                  {actionError}
                </Banner>
              ) : null}
              {actionNotice ? (
                <Banner tone="notice" onDismiss={() => setActionNotice(null)}>
                  {actionNotice}
                </Banner>
              ) : null}

              <div className="agents__filters">
                <label className="audit__filter">
                  <span>Show</span>
                  <select
                    value={statusFilter}
                    onChange={(event) => setStatusFilter(event.target.value as ApprovalStatus)}
                  >
                    {APPROVAL_STATUS_ORDER.map((value) => (
                      <option key={value} value={value}>
                        {APPROVAL_STATUS_LABELS[value]}
                      </option>
                    ))}
                  </select>
                </label>
                <span className="agents__count" aria-live="polite">
                  {approvalsTotal} {approvalsTotal === 1 ? "request" : "requests"}
                </span>
              </div>

              {approvalsError ? (
                // Dismiss re-queries rather than merely hiding the banner, so a
                // failed read is not silently shown as an empty queue.
                <Banner tone="error" onDismiss={() => void refreshQueue()}>
                  {approvalsError}
                </Banner>
              ) : null}

              {loadingApprovals ? (
                <p className="admin__loading">Loading approvals…</p>
              ) : approvalsError ? null : approvals.length === 0 ? (
                <EmptyState title={`No ${APPROVAL_STATUS_LABELS[statusFilter].toLowerCase()} approvals`}>
                  This agent has no approval requests in this state.
                </EmptyState>
              ) : (
                <table className="admin__table">
                  <thead>
                    <tr>
                      <th scope="col">Requested</th>
                      <th scope="col">Action</th>
                      <th scope="col">Resource</th>
                      <th scope="col">State</th>
                      <th scope="col">Controls</th>
                    </tr>
                  </thead>
                  <tbody>
                    {approvals.map((approval) => (
                      <tr key={approval.id} className="admin__row">
                        <td>
                          <time dateTime={approval.requested_at}>
                            {formatInstant(approval.requested_at)}
                          </time>
                        </td>
                        <td>{AGENT_CAPABILITY_LABELS[approval.capability]}</td>
                        <td>
                          <span className="admin__member-title">{approval.resource_ref}</span>
                        </td>
                        <td>
                          <ApprovalState approval={approval} userLabel={userLabel} />
                        </td>
                        <td>
                          <ApprovalControls
                            approval={approval}
                            busy={busyId === approval.id}
                            onApprove={() => void handleDecision(approval, true)}
                            onDeny={() => void handleDecision(approval, false)}
                            onRevoke={() => void handleRevoke(approval)}
                          />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </>
          ) : null}
        </div>
      </div>
  );

  return (
    <section className="agents">
      <CoSignatureInbox
        approvals={coSignable}
        total={coSignableTotal}
        loading={loadingCoSignable}
        error={coSignableError}
        busyId={busyId}
        userLabel={userLabel}
        onReload={() => void loadCoSignable()}
        onDecision={(approval, approve) => void handleCoSign(approval, approve)}
      />
      {ownedAgentsBody}
    </section>
  );
}

interface CoSignatureInboxProps {
  approvals: ApprovalRequest[];
  total: number;
  loading: boolean;
  error: string | null;
  busyId: string | null;
  userLabel: (userId: string) => string;
  onReload: () => void;
  onDecision: (approval: ApprovalRequest, approve: boolean) => void;
}

/**
 * Half-signed two-person requests awaiting the caller's second signature,
 * across every owner the caller may approve for (NEX-130).
 *
 * Rendered independently of the owner-scoped agent list on purpose: the whole
 * point of a co-signature inbox is that the request belongs to *someone else's*
 * agent. A caller who owns no agents can still be the required second approver,
 * so this section must appear even when the "Your agents" pane is empty.
 *
 * The server returns an empty page (not an error) to a caller with no
 * co-signing authority, so "nothing to sign" is the honest, non-leaking default.
 */
function CoSignatureInbox({
  approvals,
  total,
  loading,
  error,
  busyId,
  userLabel,
  onReload,
  onDecision,
}: CoSignatureInboxProps) {
  return (
    <section className="agents__inbox" aria-label="Awaiting your co-signature">
      <header className="agents__inbox-header">
        <h2 className="agents__inbox-title">Awaiting your co-signature</h2>
        <span className="agents__count" aria-live="polite">
          {total} {total === 1 ? "request" : "requests"}
        </span>
      </header>
      <p className="agents__inbox-sub">
        Two-person approvals another owner has signed once, where you are the
        required second, different approver.
      </p>

      {error ? (
        // Dismiss re-queries rather than merely hiding the banner, so a failed
        // read is never shown as an empty inbox.
        <Banner tone="error" onDismiss={onReload}>
          {error}
        </Banner>
      ) : loading ? (
        <p className="admin__loading">Loading requests awaiting your signature…</p>
      ) : approvals.length === 0 ? (
        <EmptyState title="Nothing to co-sign">
          No two-person approvals are waiting on your second signature right now.
        </EmptyState>
      ) : (
        <table className="admin__table">
          <thead>
            <tr>
              <th scope="col">Requested</th>
              <th scope="col">Action</th>
              <th scope="col">Resource</th>
              <th scope="col">State</th>
              <th scope="col">Controls</th>
            </tr>
          </thead>
          <tbody>
            {approvals.map((approval) => (
              <tr key={approval.id} className="admin__row">
                <td>
                  <time dateTime={approval.requested_at}>
                    {formatInstant(approval.requested_at)}
                  </time>
                </td>
                <td>{AGENT_CAPABILITY_LABELS[approval.capability]}</td>
                <td>
                  <span className="admin__member-title">{approval.resource_ref}</span>
                </td>
                <td>
                  <ApprovalState approval={approval} userLabel={userLabel} />
                </td>
                <td>
                  <ApprovalControls
                    approval={approval}
                    busy={busyId === approval.id}
                    onApprove={() => onDecision(approval, true)}
                    onDeny={() => onDecision(approval, false)}
                    onRevoke={() => undefined}
                  />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

interface OpenRequestFormProps {
  agent: Agent;
  capability: AgentCapability;
  resourceRef: string;
  busy: boolean;
  onCapabilityChange: (capability: AgentCapability) => void;
  onResourceRefChange: (value: string) => void;
  onSubmit: () => void;
}

/**
 * The form to open a new approval request. Only capabilities the agent actually
 * holds AND that are sensitive are offered — opening a request the agent could
 * never spend, or for a benign capability, is refused by the server, so the UI
 * does not invite it.
 */
function OpenRequestForm({
  agent,
  capability,
  resourceRef,
  busy,
  onCapabilityChange,
  onResourceRefChange,
  onSubmit,
}: OpenRequestFormProps) {
  const options = openableCapabilities(agent);

  if (options.length === 0) {
    return (
      <p className="agents__no-sensitive">
        This agent holds no sensitive capabilities, so nothing it does needs your
        approval.
      </p>
    );
  }

  // The value the select shows. `resolveOpenCapability` is the single source of
  // truth the submit handler also uses, so the two cannot disagree. The early
  // return above guarantees at least one option here.
  const value = resolveOpenCapability(agent, capability) ?? options[0];

  return (
    <form
      className="agents__open"
      onSubmit={(event) => {
        event.preventDefault();
        onSubmit();
      }}
    >
      <h3 className="agents__open-title">Request approval for an action</h3>
      <div className="agents__open-row">
        <label className="audit__filter">
          <span>Action</span>
          <select
            value={value}
            onChange={(event) => onCapabilityChange(event.target.value as AgentCapability)}
          >
            {options.map((cap) => (
              <option key={cap} value={cap}>
                {AGENT_CAPABILITY_LABELS[cap]}
              </option>
            ))}
          </select>
        </label>
        <label className="audit__filter audit__filter--grow">
          <span>Resource</span>
          <input
            type="text"
            className="admin__input"
            value={resourceRef}
            placeholder="note:1234"
            onChange={(event) => onResourceRefChange(event.target.value)}
          />
        </label>
        <button type="submit" className="button" disabled={busy}>
          {busy ? "Opening…" : "Open request"}
        </button>
      </div>
    </form>
  );
}

function ApprovalState({
  approval,
  userLabel,
}: {
  approval: ApprovalRequest;
  userLabel: (userId: string) => string;
}) {
  const second = isAwaitingSecondSignature(approval);
  return (
    <div className="agents__state">
      <span className={`agents__status agents__status--${approval.status}`}>
        {APPROVAL_STATUS_LABELS[approval.status]}
      </span>
      <span className="admin__member-title">{approvalProgressLabel(approval)}</span>
      {approval.decided_by_user_id ? (
        <span className="admin__member-title">
          First: {userLabel(approval.decided_by_user_id)}
        </span>
      ) : null}
      {second ? (
        <span className="admin__member-title">Needs a different approver</span>
      ) : null}
      {approval.revoke_reason ? (
        <span className="admin__member-title">Revoked: {approval.revoke_reason}</span>
      ) : null}
    </div>
  );
}

function ApprovalControls({
  approval,
  busy,
  onApprove,
  onDeny,
  onRevoke,
}: {
  approval: ApprovalRequest;
  busy: boolean;
  onApprove: () => void;
  onDeny: () => void;
  onRevoke: () => void;
}) {
  const showDecide = canDecide(approval);
  const showRevoke = canRevoke(approval);
  if (!showDecide && !showRevoke) {
    return <span className="agents__muted">—</span>;
  }
  return (
    <div className="agents__controls">
      {showDecide ? (
        <>
          <button type="button" className="button" disabled={busy} onClick={onApprove}>
            Approve
          </button>
          <button
            type="button"
            className="button button--ghost"
            disabled={busy}
            onClick={onDeny}
          >
            Deny
          </button>
        </>
      ) : null}
      {showRevoke ? (
        <button
          type="button"
          className="button button--ghost"
          disabled={busy}
          onClick={onRevoke}
        >
          Revoke
        </button>
      ) : null}
    </div>
  );
}

/** Format an ISO instant for display, falling back to the raw value. */
function formatInstant(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString();
}

function describeAgentsError(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 401) return "Select a demo identity to view your agents.";
    return error.message;
  }
  return "Could not load your agents.";
}

function describeApprovalsError(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 404) return "This agent could not be found.";
    return error.message;
  }
  return "Could not load this agent's approvals.";
}

function describeCoSignableError(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 401) return "Select a demo identity to view your co-signature inbox.";
    return error.message;
  }
  return "Could not load requests awaiting your co-signature.";
}

function describeActionError(error: unknown, verb: string): string {
  if (error instanceof ApiError) {
    if (error.status === 404) return "This agent or approval could not be found.";
    if (error.status === 422) return error.message;
    return error.message;
  }
  return `Could not ${verb}.`;
}

/** What to tell the reviewer after a decision, accounting for the second-signature case. */
function describeDecisionResult(updated: ApprovalRequest, approved: boolean): string {
  if (!approved) return "Approval denied.";
  if (isAwaitingSecondSignature(updated)) {
    return "Your approval is recorded. This action needs a second, different approver before it is authorised.";
  }
  return "Approval granted.";
}
