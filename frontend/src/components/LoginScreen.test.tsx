import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { ApiError } from "../api/errors";
import { LoginScreen } from "./LoginScreen";

const identities = [
  { id: "u1", email: "alice@example.com", display_name: "Alice" },
  { id: "u2", email: "bob@example.com", display_name: "Bob" },
];

const baseProps = {
  authMethods: { cac_enabled: false, oidc_login_enabled: false, demo_enabled: false },
  demoEnabled: false,
  identities: [],
  error: null,
  loginUrl: (provider: "cac" | "oidc") => `/api/v1/auth/${provider}/login`,
  onSelectIdentity: () => {},
  onDismissError: () => {},
};

describe("LoginScreen", () => {
  it("offers a full-page CAC login when the deployment enables it", () => {
    render(
      <LoginScreen
        {...baseProps}
        authMethods={{ cac_enabled: true, oidc_login_enabled: false, demo_enabled: false }}
      />,
    );

    const link = screen.getByRole("link", { name: /log in with cac/i });
    expect(link).toHaveAttribute("href", "/api/v1/auth/cac/login");
    expect(screen.queryByLabelText(/development identity/i)).not.toBeInTheDocument();
  });

  it("offers CAC, SSO, and the demo selector when all are configured", () => {
    render(
      <LoginScreen
        {...baseProps}
        authMethods={{ cac_enabled: true, oidc_login_enabled: true, demo_enabled: true }}
        demoEnabled
        identities={identities}
      />,
    );

    expect(screen.getByRole("link", { name: /log in with cac/i })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /log in with sso/i })).toHaveAttribute(
      "href",
      "/api/v1/auth/oidc/login",
    );
    // A demo selector may coexist, but the browser logins are offered first.
    expect(screen.getByLabelText(/development identity/i)).toBeInTheDocument();
  });

  it("selects the first demo identity and reports the choice", async () => {
    const onSelectIdentity = vi.fn();
    render(
      <LoginScreen
        {...baseProps}
        authMethods={{ cac_enabled: false, oidc_login_enabled: false, demo_enabled: true }}
        demoEnabled
        identities={identities}
        onSelectIdentity={onSelectIdentity}
      />,
    );

    await userEvent.click(screen.getByRole("button", { name: /continue/i }));
    expect(onSelectIdentity).toHaveBeenCalledWith("u1");
  });

  it("reports that nothing is configured rather than showing a dead form", () => {
    render(<LoginScreen {...baseProps} />);
    expect(screen.getByText(/no login mechanism is configured/i)).toBeInTheDocument();
  });

  it("shows a login error and lets the user dismiss it", async () => {
    const onDismissError = vi.fn();
    render(
      <LoginScreen
        {...baseProps}
        error={
          new ApiError({ message: "Your CAC could not be verified.", status: 401 })
        }
        onDismissError={onDismissError}
      />,
    );

    expect(screen.getByRole("alert")).toHaveTextContent(/cac could not be verified/i);
    await userEvent.click(screen.getByRole("button", { name: /dismiss message/i }));
    expect(onDismissError).toHaveBeenCalled();
  });
});
