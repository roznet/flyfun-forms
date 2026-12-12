# Security Audit Report: FlightForms (fixed findings)

Security audits were run on 2026-03-11, 2026-10-02 and 2026-12-12. Their scope was the Python backend (FastAPI), the deploy and CI config, the iOS/macOS app, the Android app, and the shared `flyfun-common` library that the backend and apps use for auth, with a focus on protecting passport and travel-document data and the shared FlyFun account. This file lists the findings that are fixed and deployed. Open findings are tracked privately and are added here once fixed and deployed; privacy-relevant ones are listed in [`legal/GDPR.md`](./legal/GDPR.md).

To report a vulnerability, see [`SECURITY.md`](./SECURITY.md).

---

## Summary

The server keeps no passport or passenger data: it fills a form from the request and returns it without storing the personal details. The apps keep that data on the device, in the user's private iCloud database on iOS and macOS, and in app-private storage with backup and device transfer disabled on Android. Sign-in uses the shared FlyFun account, with the session token kept in the Keychain (iOS/macOS) or encrypted with a Keystore key (Android).

---

## December 2026 audit

| ID | Severity | Finding | Fixed |
|----|----------|---------|-------|
| D1 | Medium | Deleting the account from another FlyFun app left FlightForms' usage records behind. They are now removed. | #57 (deployed 2026-12-12) |
| D2 | Medium | The account export left out the sign-up record (email, IP address, time) added in `flyfun-common` 0.6.17. | #57 (deployed 2026-12-12) |
| D3 | Medium | The account export and account deletion accepted API and connected-app tokens. They now need a signed-in session, and connected-app (`mcp`) tokens have no access to FlightForms. | `flyfun-common` 0.6.18, #58 (deployed 2026-12-12) |
| D4 | Medium | "Log out everywhere" did not revoke API tokens or connected apps, and a connected app's refresh token kept working after the app was revoked. Both now end every credential the account issued. | `flyfun-common` 0.6.18 (deployed on forms and weather 2026-12-12) |
| D6 | Low | The command-line client wrote the output file under a name chosen by the server, unchecked. | #57 |
| D7 | Low | Responses carrying passenger data did not set `Cache-Control: no-store`. | #57 (deployed 2026-12-12) |
| N17 | Low | The Claude GitHub workflows had a write token, broad tools and full log output, with actions pinned by tag. | #57 |
| §10 | Medium | Starlette's session cookie was signed with the JWT signing key. It now has its own derived key. | #57 (deployed 2026-12-12) |
| §15 | Low | Server dependencies were not locked. The image now installs a hash-pinned lock file, and CI runs the Python tests. | #57 (deployed 2026-12-12) |
| §17 | Low | `/validate`, `/email-text` and `/airports` had no rate limit. | #57 (deployed 2026-12-12) |

---

## October 2026 audit

| ID | Severity | Finding | Fixed |
|----|----------|---------|-------|
| N1 | High | Magic-link sign-in could resolve to a different account (unescaped `LIKE` wildcards, accent-insensitive collation). Forms does not mount magic-link sign-in, but shares the account. | `flyfun-common` 0.6.8 |
| N2 | High | An API-token scope that an app had not registered was given full access there. Scopes are now deny-by-default. | `flyfun-common` 0.6.9 |
| N3 | High | Script injection on the OAuth server's redirect pages through a client's `redirect_uri` (not mounted on forms). | `flyfun-common` 0.6.8 |
| N5 | High | The suggested "Move my data" passphrase is short by design; users can set their own. | Accepted (2026-10-03) |
| N6 | Medium | Sliding-session renewal could revive a session revoked by "log out everywhere". | `flyfun-common` 0.6.9 |
| N8 | Medium | A malformed date of birth could reach the server log through an error traceback. Dates are now validated, and unhandled errors are logged without their message. | `56f8f25` (2026-10-03) |
| N9 | Medium | No request body size limit. Now capped at 1 MB in Caddy and in the app. | `56f8f25`, `739c383` (2026-10-03) |
| N11 | Low-Med | The legacy native sign-in branch returned the session token in the callback URL. Removed. | `flyfun-common` 0.6.9 |
| N12 | Low | The container port was published on all interfaces, bypassing Caddy. Now loopback only. | `739c383` (2026-10-03) |

Library fixes are deployed with forms on `flyfun-common` 0.6.16 (verified 2026-12-12).

---

## March 2026 audit

| ID | Severity | Finding | Fixed |
|----|----------|---------|-------|
| §1 | Critical | The iOS app wrote the full form request, passport details included, to the debug log. | `f78ee45` (2026-03-11) |
| §3 | High | The iOS app received its session JWT in the OAuth callback URL (H8). | `f63cd94` (2026-07-05): one-time code exchange bound to `state` |
| §5 | High | Legacy person ID fields kept passport data in a second place after migration to travel documents. | `5ddac3f` (2026-03-11) |
| §11 | Medium | The server could start in production with the placeholder `JWT_SECRET`. | `5ddac3f` (2026-03-11) |
| §12 | High | ICAO airport codes in requests were not validated. | `f78ee45` (2026-03-11) |
| §13 | Medium | Template loading did not check that the path stayed within the templates directory. | `f78ee45` (2026-03-11) |
| §14 | Medium | Responses lacked standard HTTP security headers. | `f78ee45` (2026-03-11) |
| §16 | Low | Generated forms containing passport data were left in the temporary directory. | 2026-09-26 (re-fixed after a regression) |
| §17 | Low | `/generate` had no rate limit. | 2026-09-26 |
| §18 | Low | Error messages exposed internal template and filler names. | `f78ee45` (2026-03-11) |

---

## Verified as sound (October 2026)

**Server:** the GDPR export is scoped to the signed-in user and excludes secrets; account deletion removes usage, preferences, tokens and OAuth grants; the container runs as non-root.

**Auth (`flyfun-common`):** JWTs are HS256-pinned with required `sub` and `exp`; exchange codes and link tickets cannot be used as sessions; API tokens are 256-bit and stored hashed; OAuth login checks `state`, `nonce` and a verified email; `next` redirects are restricted to relative paths; Stripe webhooks verify their signatures.

**iOS/macOS:** the JWT is in the Keychain (this device only); CloudKit uses the private database only; there are no analytics or crash SDKs and no ATS exceptions; scans are never saved; debug and UI-test bypasses are compiled out of release builds.

**Android:** backup and device transfer are disabled; the token is encrypted with a non-exportable Keystore key; only the launcher activity is exported; the FileProvider is limited to generated forms; nothing is written to external storage; no personal data is logged; the web-form WebView data is cleared on exit.
