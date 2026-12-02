import { useEffect, useState } from "react";

import type { ExternalIdentity, Membership } from "../api/types";

/**
 * Mirrors `ProviderSubject` in the backend (`domain/identity/value_objects.py`).
 * A longer value is refused with a 422, so the field stops it locally instead of
 * letting the operator type a subject the server will reject.
 */
const MAX_IDENTITY_PROVIDER_LENGTH = 64;
const MAX_IDENTITY_SUBJECT_LENGTH = 255;
const MAX_EDIPI_LENGTH = 32;

interface MemberIdentitiesPanelProps {
  member: Membership;
  userLabel: (userId: string) => string;
  /** Whether the caller may link/unlink for *this* member (rank guard applied). */
  canEdit: boolean;
  load: (member: Membership) => Promise<ExternalIdentity[]>;
  link: (member: Membership, provider: string, subject: string) => Promise<ExternalIdentity>;
  /** Associate a CAC by its EDIPI. Present only when CAC is configured. */
  linkCac?: ((member: Membership, edipi: string) => Promise<ExternalIdentity>) | undefined;
  cacEnabled?: boolean | undefined;
  unlink: (member: Membership, identityId: string) => Promise<number>;
}

/**
 * The external IdP logins attached to one member.
 *
 * A link is login authority: the subject at that provider becomes this account.
 * The panel therefore shows exactly which subjects can do that, and unlinking is
 * deliberate (it revokes the sessions minted through the link). Reads are gated
 * on `manage_memberships` by the server, so this panel is only rendered for a
 * caller who holds it.
 */
export function MemberIdentitiesPanel({
  member,
  userLabel,
  canEdit,
  load,
  link,
  linkCac,
  cacEnabled = false,
  unlink,
}: MemberIdentitiesPanelProps) {
  const [identities, setIdentities] = useState<ExternalIdentity[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [provider, setProvider] = useState("");
  const [subject, setSubject] = useState("");
  const [edipi, setEdipi] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [noticeError, setNoticeError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    load(member)
      .then((items) => {
        if (!cancelled) setIdentities(items);
      })
      .catch((error: unknown) => {
        if (cancelled) return;
        // A failed read is unknown, not empty: say so instead of implying the
        // member has no linked logins.
        setIdentities(null);
        setLoadError(error instanceof Error ? error.message : "Could not load identities.");
      });
    return () => {
      cancelled = true;
    };
  }, [member, load]);

  const label = userLabel(member.user_id);

  const onLink = () => {
    if (!provider.trim() || !subject.trim()) return;
    setBusy(true);
    setNotice(null);
    setNoticeError(null);
    void link(member, provider.trim(), subject.trim())
      .then((identity) => {
        setIdentities((current) => {
          const next = current ?? [];
          return next.some((item) => item.id === identity.id) ? next : [...next, identity];
        });
        setProvider("");
        setSubject("");
        setNotice(`Linked ${identity.provider} identity.`);
      })
      .catch((error: unknown) => {
        setNoticeError(error instanceof Error ? error.message : "Could not link that identity.");
      })
      .finally(() => setBusy(false));
  };

  const onLinkCac = () => {
    const value = edipi.trim();
    if (!linkCac || !value) return;
    setBusy(true);
    setNotice(null);
    setNoticeError(null);
    void linkCac(member, value)
      .then((identity) => {
        setIdentities((current) => {
          const next = current ?? [];
          return next.some((item) => item.id === identity.id) ? next : [...next, identity];
        });
        setEdipi("");
        setNotice("Associated CAC identity.");
      })
      .catch((error: unknown) => {
        setNoticeError(
          error instanceof Error ? error.message : "Could not associate that CAC.",
        );
      })
      .finally(() => setBusy(false));
  };

  const onUnlink = (identity: ExternalIdentity) => {
    if (
      !window.confirm(
        `Unlink ${identity.provider} / ${identity.subject} from ${label}? ` +
          "Any session created through it is revoked.",
      )
    ) {
      return;
    }
    setBusy(true);
    setNotice(null);
    setNoticeError(null);
    void unlink(member, identity.id)
      .then((revoked) => {
        setIdentities((current) => (current ?? []).filter((item) => item.id !== identity.id));
        setNotice(
          revoked === 1
            ? "Unlinked. 1 live session was revoked."
            : `Unlinked. ${revoked} live sessions were revoked.`,
        );
      })
      .catch((error: unknown) => {
        setNoticeError(
          error instanceof Error ? error.message : "Could not unlink that identity.",
        );
      })
      .finally(() => setBusy(false));
  };

  return (
    <div className="admin__identities" aria-label={`External identities for ${label}`}>
      <p className="admin__identities-title">
        External identities — {label}
        <span className="admin__muted">
          {" "}
          A linked identity can sign in as this account.
        </span>
      </p>

      {loadError ? (
        <p className="admin__error" role="alert">
          Could not load identities: {loadError}
        </p>
      ) : identities === null ? (
        <p className="admin__muted">Loading identities…</p>
      ) : identities.length === 0 ? (
        <p className="admin__muted">No external identities are linked.</p>
      ) : (
        <ul className="admin__identity-list">
          {identities.map((identity) => (
            <li key={identity.id} className="admin__identity">
              <span className="admin__identity-provider">{identity.provider}</span>
              <code className="admin__identity-subject">{identity.subject}</code>
              {canEdit ? (
                <button
                  type="button"
                  className="admin__team-remove"
                  aria-label={`Unlink ${identity.provider} identity from ${label}`}
                  disabled={busy}
                  onClick={() => onUnlink(identity)}
                >
                  Unlink
                </button>
              ) : null}
            </li>
          ))}
        </ul>
      )}

      {canEdit ? (
        <form
          className="admin__identity-form"
          aria-label={`Link an identity to ${label}`}
          onSubmit={(event) => {
            event.preventDefault();
            onLink();
          }}
        >
          <input
            className="admin__input"
            aria-label="Identity provider"
            placeholder="provider (e.g. okta)"
            value={provider}
            maxLength={MAX_IDENTITY_PROVIDER_LENGTH}
            disabled={busy}
            onChange={(event) => setProvider(event.target.value)}
          />
          <input
            className="admin__input"
            aria-label="Identity subject"
            placeholder="subject (the IdP user id)"
            value={subject}
            maxLength={MAX_IDENTITY_SUBJECT_LENGTH}
            disabled={busy}
            onChange={(event) => setSubject(event.target.value)}
          />
          <button
            type="submit"
            className="button"
            disabled={busy || !provider.trim() || !subject.trim()}
          >
            Link identity
          </button>
        </form>
      ) : (
        <p className="admin__muted">
          {`You cannot change the identities of ${label}: the account outranks yours.`}
        </p>
      )}

      {canEdit && cacEnabled && linkCac ? (
        <form
          className="admin__identity-form"
          aria-label={`Associate a CAC with ${label}`}
          onSubmit={(event) => {
            event.preventDefault();
            onLinkCac();
          }}
        >
          <input
            className="admin__input"
            aria-label="CAC EDIPI"
            placeholder="EDIPI (the certificate's person identifier)"
            value={edipi}
            maxLength={MAX_EDIPI_LENGTH}
            disabled={busy}
            onChange={(event) => setEdipi(event.target.value)}
          />
          <button type="submit" className="button" disabled={busy || !edipi.trim()}>
            Associate CAC
          </button>
        </form>
      ) : null}

      {notice ? (
        <p className="admin__muted" role="status">
          {notice}
        </p>
      ) : null}
      {noticeError ? (
        <p className="admin__error" role="alert">
          {noticeError}
        </p>
      ) : null}
    </div>
  );
}
