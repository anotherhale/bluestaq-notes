# CAC / PKI authentication

This document describes the CAC login path, the configuration it requires, a
local/demo deployment, and a manual CAC hardware test procedure.

CAC authentication is **off by default**. It is an additional browser login
mechanism that resolves a verified certificate identity to an **existing**
account. It does not create users, change permissions, or bypass tenant
membership.

## Flow

```text
Browser ──TLS client cert──▶ Trusted ingress (nginx / ALB)
                                 │  validates chain, validity, purpose
                                 │  strips client-supplied identity headers
                                 │  sets X-Client-Certificate / X-Client-Cert-Verified
                                 │  adds X-CAC-Ingress-Auth (shared secret)
                                 ▼
                         Bluestaq API  GET /api/v1/auth/cac/login
                                 │  CacIdentityProvider
                                 │    1. source address ∈ cac_trusted_ingress_addresses
                                 │    2. ingress secret matches (constant time)
                                 │    3. certificate re-validated (chain, dates, EKU, revocation)
                                 │    4. EDIPI → peppered opaque subject
                                 │    5. external_identities lookup → existing user
                                 │    6. user active + tenant access
                                 ▼
                         Session cookie (same session infrastructure as OIDC)
                                 │  303 redirect to /
                                 ▼
                         Existing Bluestaq workspace
```

The browser owns certificate selection and PIN entry. The application never
sees the PIN or the private key.

## Architecture

| Concern | Location |
| --- | --- |
| X.509 validation | `infrastructure/identity/cac/certificate.py` |
| EDIPI extraction + peppered hash | `infrastructure/identity/cac/subject.py` |
| Assertion trust + identity lookup | `infrastructure/identity/cac/provider.py` |
| Login use case | `application/use_cases/authentication.py` (`EstablishSession`) |
| Session cookie | existing session infrastructure, unchanged |
| Administrative association | `POST /api/v1/organizations/{org}/members/{user}/cac-identity` |
| Login discovery | `GET /api/v1/auth/methods` |
| Login entry point | `GET /api/v1/auth/cac/login` |

The domain and application layers contain no X.509 or CAC types. The provider
returns the same `Principal` every other authentication path returns, so
authorization and tenant rules are unchanged.

## Trust rules

- A CAC assertion is accepted only when the request's source address is in
  `CAC_TRUSTED_INGRESS_ADDRESSES` **and** the `X-CAC-Ingress-Auth` header
  matches `CAC_INGRESS_SHARED_SECRET` using a constant-time comparison.
- A client-supplied `X-Client-Certificate` or `X-Client-Cert-Verified` header
  alone never authenticates. The routing provider treats any CAC assertion
  header as authoritative: a forged assertion fails closed and is never
  downgraded to demo authentication.
- The forwarded certificate is re-validated. The service does not merely trust
  the ingress's `SUCCESS` flag.
- A valid certificate is **not** an entitlement. Without an existing
  `external_identities` association, the login is denied (no auto-provisioning).
- The associated user must be active and hold tenant access.
- The EDIPI is hashed with `CAC_IDENTITY_PEPPER`; the raw identifier is never
  stored, returned by the API, or logged. API responses expose only
  `provider="cac"` and an opaque `subject` (`cac:v1:...`).

## Configuration

All settings are environment variables (case-insensitive). CAC stays inert
unless `AUTH_CAC_ENABLED=true`.

| Variable | Default | Purpose |
| --- | --- | --- |
| `AUTH_CAC_ENABLED` | `false` | Enable the CAC provider and routes. |
| `CAC_PROVIDER_NAME` | `cac` | Provider key stored on the external identity. |
| `CAC_TRUSTED_CA_BUNDLE_PATH` | unset | PEM bundle with trusted roots/intermediates. Required unless development certificates are allowed. |
| `CAC_TRUSTED_INGRESS_ADDRESSES` | empty | IP, CIDR, or literal test-client name allowed to assert a certificate. Empty means nobody. Wildcards are refused in production. |
| `CAC_INGRESS_SHARED_SECRET` | unset | Secret the ingress must present. At least 32 characters. |
| `CAC_INGRESS_SECRET_HEADER` | `X-CAC-Ingress-Auth` | Header carrying the ingress secret. |
| `CAC_CERTIFICATE_HEADER` | `X-Client-Certificate` | Header carrying the URL-encoded PEM certificate. |
| `CAC_CERTIFICATE_VERIFIED_HEADER` | `X-Client-Cert-Verified` | Header the ingress sets to `SUCCESS`. |
| `CAC_IDENTITY_PEPPER` | unset | Secret used to derive the opaque subject. At least 32 characters. |
| `CAC_IDENTITY_SOURCE` | `subject_cn` | `subject_cn`, `san_other_name`, `san_upn`, or `subject_dn`. |
| `CAC_EDIPI_PATTERN` | `(\d{10})` | Regex with exactly one capture group selecting the EDIPI. |
| `CAC_CLOCK_SKEW_SECONDS` | `60` | Tolerance for certificate time checks. Bounded to 0–300. |
| `CAC_REQUIRE_CLIENT_AUTH_EKU` | `true` | Require the clientAuth EKU and digitalSignature usage. |
| `CAC_REVOCATION_MODE` | `none` | `none` or `crl`. |
| `CAC_REVOCATION_FAILURE_MODE` | `fail_closed` | What to do when revocation cannot be determined. |
| `CAC_CRL_PATH` | unset | PEM CRL file. Required when `CAC_REVOCATION_MODE=crl`. Must be issued by the CA that issued the client certificate; the signature is verified against that CA. |
| `CAC_REVOKED_SERIALS` | empty | JSON/comma list of hex serials to reject. Useful for demos/tests. |
| `CAC_ALLOW_DEVELOPMENT_CERTIFICATE` | `false` | Accept a self-signed certificate and skip the CA bundle requirement. **Refused in production.** |
| `SESSION_COOKIE_NAME` | `notes_session` | Session cookie name. |
| `SESSION_COOKIE_SECURE` | `true` | Force `Secure` on the cookie. Set `false` only for local HTTP demos. |

Startup fails closed when CAC is enabled without a trust anchor, trusted ingress,
shared secret, or identity pepper. This is deliberate: a half-configured CAC
deployment must not boot.

## Local / demo deployment

The demo below uses nginx as the trusted ingress and a local test CA. It proves
the full browser → ingress → API path without a physical CAC.

### 1. Generate a test CA and client certificate

```bash
mkdir -p .demo-cac && cd .demo-cac

openssl req -x509 -newkey rsa:2048 -nodes -days 2 \
  -keyout ca.key -out ca.pem \
  -subj "/CN=Bluestaq Demo CAC CA"

openssl req -newkey rsa:2048 -nodes \
  -keyout client.key -out client.csr \
  -subj "/CN=1234567890"

cat > client.ext <<'EXT'
basicConstraints = CA:FALSE
keyUsage = digitalSignature
extendedKeyUsage = clientAuth
subjectAltName = otherName:1.3.6.1.4.1.311.20.2.3;UTF8:1234567890
EXT

openssl x509 -req -in client.csr -CA ca.pem -CAkey ca.key -CAcreateserial \
  -days 2 -out client.pem -extfile client.ext
```

`1234567890` is the demo EDIPI. It is only an example; use a value that does not
collide with a real person's identifier.

### 2. nginx ingress

```nginx
server {
  listen 8443 ssl;
  server_name localhost;

  ssl_certificate     /etc/nginx/certs/server.pem;
  ssl_certificate_key /etc/nginx/certs/server.key;
  ssl_client_certificate /etc/nginx/certs/ca.pem;
  ssl_verify_client on;
  # DoD chains normally have a root plus one or more intermediates.
  ssl_verify_depth 3;

  location / {
    # Overwrite, never append: a client-supplied identity header must not survive.
    proxy_set_header X-Client-Certificate   $ssl_client_escaped_cert;
    proxy_set_header X-Client-Cert-Verified $ssl_client_verify;
    proxy_set_header X-CAC-Ingress-Auth     "replace-with-a-32+-character-secret";

    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_pass http://api:8000;
  }
}
```

`$ssl_client_escaped_cert` is URL-encoded PEM; the provider unquotes it before
validation. `ssl_verify_client on` makes nginx reject a missing certificate
before the request reaches the API.

The API must see the ingress's source address. In Docker Compose, that is the
nginx container's address; list it in `CAC_TRUSTED_INGRESS_ADDRESSES`.

### 3. Backend environment

```bash
AUTH_CAC_ENABLED=true
AUTH_DEMO_ENABLED=false                 # optional; leave demo on only for a local demo
ENVIRONMENT=development
CAC_TRUSTED_CA_BUNDLE_PATH=/run/secrets/cac-ca.pem
CAC_TRUSTED_INGRESS_ADDRESSES=172.18.0.0/16
CAC_INGRESS_SHARED_SECRET=replace-with-a-32+-character-secret
CAC_IDENTITY_PEPPER=replace-with-a-different-32+-character-secret
CAC_IDENTITY_SOURCE=san_other_name
CAC_EDIPI_PATTERN=(\d{10})
CAC_REVOCATION_MODE=none
SESSION_COOKIE_SECURE=false             # local HTTP demo only
```

For a single-host demo without a reverse proxy, set
`CAC_ALLOW_DEVELOPMENT_CERTIFICATE=true` and `CAC_TRUSTED_INGRESS_ADDRESSES=127.0.0.1,::1,testclient`.
This is refused in production.

### 4. Associate the certificate with an existing user

Sign in as an organization administrator (demo identity or OIDC), then use
**Admin → Members → Identities → Associate CAC**, or call the API:

```bash
curl -X POST \
  -H "X-Demo-User-ID: 11111111-1111-1111-1111-111111111111" \
  -H "Content-Type: application/json" \
  -d '{"edipi":"1234567890"}' \
  http://127.0.0.1:8000/api/v1/organizations/<org-id>/members/<user-id>/cac-identity
```

The response contains an opaque `subject`; the EDIPI is not returned.

### 5. Sign in with the certificate

Open `https://localhost:8443/`, choose **Log in with CAC**, and select
`client.pem`. With `curl`:

```bash
curl -k --cert .demo-cac/client.pem --key .demo-cac/client.key \
  -c cookies.txt -D - https://localhost:8443/api/v1/auth/cac/login
curl -k -b cookies.txt https://localhost:8443/api/v1/me
```

A successful login returns `303` with a `Set-Cookie: notes_session=...` header,
and `/api/v1/me` returns the associated existing user.

## Manual CAC hardware test procedure

Use this when a physical CAC, reader, and DoD middleware are available.

### Prerequisites

- CAC reader supported by the OS (e.g. SCR3310, Identiv, Gemalto).
- Smart-card middleware installed and running: ActivClient (Windows), or
  OpenSC/pcscd (macOS/Linux), plus the DoD certificate chain.
- A browser that can see the middleware's certificate store. Firefox may need
  its own PKCS#11 module; Chrome/Edge use the OS store.
- A TLS ingress configured with `ssl_verify_client on` and a CA bundle that
  includes the DoD root/intermediate CAs.
- An existing Bluestaq account, active, with tenant membership.
- The account's CAC EDIPI already associated by an administrator.

### Steps

1. Confirm the middleware can read the card: open the OS certificate viewer and
   verify the authentication certificate is present, unexpired, and has
   `Client Authentication` in its EKU.
2. Confirm the ingress trusts the issuing chain. A browser will not offer a
   certificate whose issuer is not trusted for client authentication.
3. Sign in as an administrator through OIDC or the approved admin path.
4. Open **Admin → Members → Identities** for the target member and enter the
   EDIPI under **Associate CAC**. Confirm the new `cac` identity appears.
5. Sign out.
6. Open the Bluestaq URL over HTTPS and choose **Log in with CAC**.
7. Select the CAC authentication certificate when the browser prompts.
8. Enter the CAC PIN in the operating system/middleware prompt. The PIN never
   reaches Bluestaq.
9. Confirm the browser lands on the existing workspace and that the user's
   notes, folders, stars, shares, and role are unchanged.
10. Sign out. Confirm `/api/v1/me` returns `401` with the old cookie and that a
    new CAC login is required.

### Negative checks

- Remove the card or cancel the certificate prompt: the ingress refuses the
  request and no session is created.
- Use an expired or revoked certificate: the ingress or the provider rejects it.
- Use a certificate from an untrusted issuer: rejected.
- Use a valid certificate whose EDIPI is not associated: `401`, no account is
  created.
- Use an associated certificate for a suspended/disabled user: `401`.
- Send a forged `X-Client-Certificate`/`X-Client-Cert-Verified` header directly
  to the API: rejected because the source is not the trusted ingress or the
  shared secret is absent.
- Reuse a session cookie after logout: rejected.

## Failure behavior

| Condition | Result |
| --- | --- |
| CAC disabled | `/auth/cac/login` and the association route return `404`; `/auth/methods` reports `cac_enabled=false`. |
| Missing certificate | Ingress rejects, or provider returns `401`. |
| Expired / not-yet-valid certificate | `401`. |
| Untrusted issuer | `401`. |
| Missing/invalid clientAuth EKU | `401`. |
| Revoked certificate (CRL or configured serial) | `401`. |
| Revocation undetermined with `fail_closed` | `401`. |
| Forged identity headers | `401`; never falls through to demo. |
| Unknown certificate identity | `401`; no auto-provisioning. |
| Inactive user | `401`. |
| User without tenant membership | `401`. |
| Valid certificate + associated active user | `303` + session cookie. |

## Operational notes

- Never log the certificate, private key, PIN, EDIPI, or the derived subject.
  Provider errors are deliberately coarse; the API returns a generic `401`.
- Rotate `CAC_INGRESS_SHARED_SECRET` and `CAC_IDENTITY_PEPPER` like any other
  secret. Rotating the pepper changes every derived subject and requires
  re-association; plan it as a migration.
- A CRL is a snapshot. If you enable `CAC_REVOCATION_MODE=crl`, refresh the file
  out of band and keep `CAC_REVOCATION_FAILURE_MODE=fail_closed` unless you have
  an explicit, documented reason not to. The CRL must be issued by the CA that
  issued the client certificate: a CRL from another authority does not cover the
  certificate and, with `fail_closed`, refuses the login. Its signature is
  verified against that CA, so a replaced file carrying the right issuer name but
  the wrong key is refused rather than trusted as "not revoked".
- The ingress must overwrite identity headers, not append them. Never expose the
  API directly to a network where a client can reach it without passing through
  the trusted ingress.

## Known dependencies for a real hardware demonstration

An actual CAC login cannot be completed in this repository alone. It requires:

- physical CAC hardware and a supported reader;
- DoD-approved smart-card middleware and the DoD certificate chain;
- a TLS ingress that requests and validates client certificates;
- network access from the browser to that ingress;
- an existing account whose EDIPI an administrator has associated.

Without those, the local demo above exercises the same code path with a test
certificate and nginx.
