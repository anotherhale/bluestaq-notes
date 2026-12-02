import { useEffect, useState } from "react";

import type { ApiError } from "../api/errors";
import type { AuthMethods, DemoIdentity } from "../api/types";
import { Banner } from "./Banner";

interface LoginScreenProps {
  authMethods: AuthMethods;
  demoEnabled: boolean;
  identities: DemoIdentity[];
  error: ApiError | null;
  /** Absolute URL for a full-page login navigation. */
  loginUrl: (provider: "cac" | "oidc") => string;
  onSelectIdentity: (userId: string) => void;
  onDismissError: () => void;
}

/**
 * The pre-authentication screen.
 *
 * CAC and OIDC are full-page navigations, not fetches: the browser's
 * certificate/PIN UI runs during the TLS handshake, and the IdP owns the
 * redirect. The development identity selector is the only in-page login.
 */
export function LoginScreen({
  authMethods,
  demoEnabled,
  identities,
  error,
  loginUrl,
  onSelectIdentity,
  onDismissError,
}: LoginScreenProps) {
  const [selected, setSelected] = useState(identities[0]?.id ?? "");

  useEffect(() => {
    if (!identities.some((identity) => identity.id === selected)) {
      setSelected(identities[0]?.id ?? "");
    }
  }, [identities, selected]);

  const hasBrowserLogin = authMethods.cac_enabled || authMethods.oidc_login_enabled;
  const hasDemoLogin = demoEnabled && identities.length > 0;

  return (
    <div className="login">
      <div className="login__card">
        <p className="login__brand">Bluestaq Notes</p>
        <h1 className="login__title">Sign in to your workspace</h1>
        <p className="login__subtitle">
          Use your organization account. Your notes, folders and permissions stay exactly as
          they are.
        </p>

        {error ? (
          <Banner tone="error" onDismiss={onDismissError}>
            {error.message}
          </Banner>
        ) : null}

        {authMethods.cac_enabled ? (
          <a className="button button--primary login__action" href={loginUrl("cac")}>
            Log in with CAC
          </a>
        ) : null}

        {authMethods.oidc_login_enabled ? (
          <a className="button login__action" href={loginUrl("oidc")}>
            Log in with SSO
          </a>
        ) : null}

        {hasDemoLogin ? (
          <form
            className="login__demo"
            onSubmit={(event) => {
              event.preventDefault();
              if (selected) onSelectIdentity(selected);
            }}
          >
            <label className="login__label" htmlFor="login-demo-identity">
              Development identity
            </label>
            <select
              id="login-demo-identity"
              className="login__select"
              value={selected}
              onChange={(event) => setSelected(event.target.value)}
            >
              {identities.map((identity) => (
                <option key={identity.id} value={identity.id}>
                  {identity.display_name} ({identity.email})
                </option>
              ))}
            </select>
            <button type="submit" className="button" disabled={!selected}>
              Continue
            </button>
          </form>
        ) : null}

        {!hasBrowserLogin && !hasDemoLogin ? (
          <p className="login__empty" role="status">
            No login mechanism is configured for this deployment.
          </p>
        ) : null}

        {authMethods.cac_enabled ? (
          <p className="login__note">
            Your CAC PIN is entered in your operating system or browser. Bluestaq receives
            only a verified certificate identity from the trusted ingress; the certificate
            must already be associated with an existing account.
          </p>
        ) : null}
      </div>
    </div>
  );
}
