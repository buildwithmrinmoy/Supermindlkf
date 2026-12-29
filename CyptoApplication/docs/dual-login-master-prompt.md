# Demo and Niyam login: research, approval scope and master prompt

Status: approved by the user, including the API-key fallback, followed by authorization to push the completed work for deployment. The supported Demo and API-key connection scope is implemented. Direct provider password/PIN login and authoritative live balance integration remain unavailable pending official integration contracts. See `dual-access-guide.md` for the delivered behavior and capability matrix. The original proposal below is retained as design history.

December 28 follow-up: the user reported a 401 caused by the local portal-password gate inside Connect Niyam. The corrected flow verifies API key/secret possession directly with Niyam and grants a bounded session for one connection, without collecting provider passwords, using a portal PIN, or offering registration in this flow. Existing portal password/PIN sign-in remains separate. Exact existing-credential matches, single-account enforcement, credential binding, revalidation, and portal-management restrictions replace the earlier fallback's mandatory local sign-in. See the guide and `tests/test_niyam_access.py` for the delivered constraints.

## Intended experience

The login screen offers two clear choices:

1. **Try Demo** — enter an isolated simulated trading workspace without Niyam credentials.
2. **Connect Niyam** — access the user's actual Niyam trading account using an officially supported integration. Where Niyam supports third-party credential authentication, accept its login identifier/password and request its PIN or other challenge only when Niyam requires it.

Niyam controls exchange identity verification, authorization, account data and exchange order outcomes. The portal still owns its interface, custom strategies, scheduling, preferences and demo simulator. Connecting an account does not automatically make every Niyam website feature available here.

## Research findings and feasibility boundary

Research date: 28 December 2026.

- Niyam's official public website describes OTP-based two-factor verification on login and sensitive actions. This does not establish that its challenge is a four-digit PIN, or that it permits third-party password authentication.
- Searches and the accessible official pages did not establish a documented third-party password-login, PIN-challenge, OAuth/OIDC or identity/profile API contract. The public sign-in page and support site were not accessible through the research browser. This is an unverified dependency, not proof that such APIs do not exist.
- Search results for Nami Exchange, Niyam Markets, Niyam Crypto and unrelated Niyam products are not evidence for this exchange. Do not substitute their APIs.
- The current repository signs supported private exchange requests with an API key/secret. Its exchange client implements prices/candles, exchange information, positions, leverage, market orders and fills. It contains no Niyam username/password authentication method, provider challenge handler or wallet-balance method.
- Current `/api/auth/login` verifies the portal's own password and always requires the portal's four-digit PIN. `/verify-pin` verifies the portal's stored PIN hash. Neither verifies Niyam credentials.
- `.env` keys are used to seed an operator trading account when the first user is created. They do not prove the identity of an arbitrary visitor and must never be assigned to demo visitors or newly authenticated users by default.
- Private credentials are stored per account in encrypted database fields. Existing live margin calculations rely on a locally configured balance; making Niyam authoritative requires a verified balance/margin endpoint and carefully distinguishing total equity from available margin.

**Approval boundary:** direct Niyam password/PIN login depends on official documentation or provider-confirmed third-party support. Do not invent an endpoint, collect credentials into a nonfunctional form, automate the exchange website, copy browser cookies, or infer API permission from an undocumented website request. Existing API keys cannot verify a Niyam password or tell this portal whether that user's PIN is enabled.

If direct login is unavailable, the proposed fallback is the same two-choice UI with **Connect Niyam via API keys**, explicitly described as account connection rather than Niyam password sign-in. Retain authenticated local portal account ownership for this fallback. If the user approves only literal Niyam password login and rejects this fallback, implement independent approved Demo work and leave the direct-login option honestly unavailable until the API contract is supplied.

## Master implementation prompt

You are implementing an approved authentication upgrade to the existing SuperMind LKF application in `CyptoApplication`. Deliver a polished two-choice entry screen and complete backend behavior, preserving the deployed Strategy Bot workspace, six strategy types, shared targets, column preferences, scheduling and order reconciliation.

Use the existing FastAPI, SQLAlchemy, Jinja, JavaScript, Redis and deployment workflow. Inspect applicable repository instructions and the current authentication, account ownership, credentials, scheduler and order paths before editing. This is an integration and identity change, not merely two new buttons.

### 1. Establish the official Niyam integration contract first

Create a capability matrix from official provider documentation or an approved integration specification. For each capability, record the source URL/document, method/path, authentication type, permitted scopes, identity fields, response/error examples, session lifetime and implementation status.

Verify these independently:

- Password login or provider-hosted authorization, if available.
- PIN/OTP/TOTP challenges: challenge type, length, expiry, attempts and resend behavior.
- Account identity and ownership, including any immutable provider subject/account ID.
- Access-token refresh, expiry, revocation, logout and disconnect behavior.
- API-key linkage, identity lookup, permissions and IP restrictions.
- Balance, total equity, available trading margin, positions, open orders, fills and contract limits.
- Read/trade permissions and whether additional authentication is required for particular operations.

A successful positions request verifies private API access; it does not by itself prove that a particular entered email/password is valid. Treat undocumented or unavailable capabilities as unavailable. Do not probe possible authentication paths or submit real passwords while researching.

Prefer an officially supported provider-hosted authorization flow if available. Use its documented client registration and redirect requirements. Implement in-portal password submission only if Niyam explicitly supports this integration pattern. Never claim OAuth/OIDC exists without confirming it.

If provider access is a blocker, complete the matrix and the independent approved work, and name the exact missing contract. Do not silently substitute a local password check and label it Niyam login.

### 2. Build a clear two-choice login screen

Use two accessible, responsive choices with short explanations:

- **Try Demo**: “Explore strategies with virtual funds. No Niyam account needed.”
- **Connect Niyam**: “Connect your account to view and manage supported trading features.”

Keep the primary action and current step obvious. Support password-manager autofill, reveal/hide password, keyboard navigation, mobile layouts, focused validation, loading states, retry, back navigation and session-expired states. Clear passwords and challenge values when leaving the flow. Preserve a validated same-origin return URL.

Only show a Niyam password form when that authentication capability is actually enabled and supported. If provider-hosted login is used, explain the handoff and return to the portal afterward. If only API-key connection is available, label the form API key/API secret, never Niyam login/password.

Keep existing operator/admin access available through a clearly labeled secondary route. Do not expose operator credentials, display shared default passwords or make a demo visitor an operator.

### 3. Implement genuine isolated Demo access

- Create a separate guest/demo identity with a random, server-issued session and an isolated virtual account. Do not log every visitor into the existing operator account or one shared demo user.
- Recommend starting virtual equity of INR 100,000, clearly labeled and configurable. Separate virtual cash, reserved margin, equity, unrealized P/L, realized P/L and estimated fees.
- Enable the current charts, strategy editor, six strategy modes, interval scheduling, targets, column manager, simulated orders, positions and reports against the demo ledger.
- Public market data may come from Niyam when available. Identify it as live market data with simulated execution. Offer an explicitly labeled offline sample only if approved; never present generated sample prices as live.
- All private exchange operations must be impossible for a demo session. Enforce this in backend authorization and broker dispatch, including manual orders, start/run-once/bulk actions, worker jobs, reconciliation and connection testing.
- Demo identities must never read, decrypt, inherit or use `.env` or stored real-account credentials. A `dry_run` toggle in the browser or a forged account ID must not change this boundary.
- Separate demo positions, trades, balances, signals, strategy state, preferences, Redis keys and reports by identity/mode. Use a distinct simulation ledger/provider boundary rather than only a client-side badge.
- Provide Reset Demo with clear scope; it resets only that demo visitor's virtual state. Reset/expiry must also stop that visitor's scheduled simulation jobs.
- Use defined session expiry and storage retention; guest expiration must not leave unbounded scheduler jobs or persistent accounts.
- Display DEMO persistently in the header and order dialog. Do not allow a Demo-to-Live switch; connecting a real account creates a separately authenticated context.

Existing Dry-Run on a trusted connected account is not the same as public Demo access. Preserve it as a separate authenticated execution option, and keep that distinction visible.

### 4. Implement provider-controlled Niyam authentication when supported

Use a backend flow such as:

`Choose Niyam → authenticate with provider → required challenge, if any → verify provider identity/permissions → create portal session → load account data`

These are internal flow stages, not assumed Niyam endpoint names or JSON fields.

- Send credentials only through the officially supported authentication channel over TLS. Do not store Niyam passwords, PINs or OTPs in the database, logs, URLs, browser storage, telemetry or analytics.
- Keep challenge state server-side and bind it to the initiating browser/session and provider identity. Restrict a pre-authentication session to challenge endpoints.
- Render a four-digit numeric PIN only if Niyam's documented response/policy explicitly requires a four-digit PIN for that authentication transaction.
- If Niyam requires an OTP, TOTP or another challenge, render that documented challenge instead. Do not rename an OTP as a PIN or assume its length.
- Skip the PIN/challenge screen only after the backend has verified that the provider completed authentication without it. Never trust a browser flag such as `has_pin=false`.
- Enforce documented expiry, retry/resend rules and server-side throttling. Present useful messages for invalid credentials, expired challenge, unavailable provider and revoked authorization without exposing account existence or secrets.
- Establish the connected identity using verified provider claims/account identifiers. Do not link an existing account merely because an unverified email string matches.
- Revalidate grants and scopes as required by Niyam. Expired or revoked provider authorization must not silently fall back to `.env` keys, a different user's account or local authentication.
- Store only the provider credentials/grants necessary for the approved connection, encrypted server-side with a documented lifecycle. Keep tokens and API secrets out of client-readable session contents.

### 5. Resolve the local PIN and session policy deliberately

Refactor the existing assumption that every session must complete the portal's own PIN step. Avoid inserting synthetic local passwords or a shared PIN into Niyam identities to satisfy current database fields.

Use an explicit session policy:

- Guest Demo: demo identity, no Niyam PIN and no private exchange grant.
- Official Niyam authentication: provider-confirmed authentication and its required challenges; do not additionally force a portal four-digit PIN when the approved policy does not require it.
- Existing local operator login: preserve its existing portal password/PIN policy and label that PIN as a portal PIN.
- API-key fallback: local portal authentication plus an explicitly owned API connection; no claim that Niyam validated the portal password.

Apply authorization to the resolved identity, session mode, owned account and connection permissions on every backend path. Update page guards, API dependencies, idle locking, reconnect screens and WebSocket subscriptions consistently. A missing PIN hash must never automatically authorize a session.

Use server-managed revocation or a compatible revocation mechanism, session rotation after authentication, secure HttpOnly cookies, appropriate SameSite/CSRF protection, bounded absolute/idle lifetimes, safe redirects and authenticated logout. Cross-tab logout should invalidate the session rather than only change one browser view. Preserve existing sessions through migration where appropriate, or provide a deliberate reauthentication transition.

### 6. Make Niyam authoritative for real exchange operations

- Use verified API responses for live identity, available margin/balance, positions, orders, fills, fees and contract constraints where the official API supplies them.
- Distinguish total equity from available margin. Do not subtract locally reserved margin from a provider value that already represents available margin.
- Remove manually entered balances as the live authorization source. Preserve legacy cached balances as historical/migration data, and use manual virtual balances only in demo/simulation contexts.
- Show freshness and unavailable data honestly. Missing required balance/permission data blocks new entries, while position display and independently authorized protective exits remain available where supported.
- Verify read access and trading permissions without placing an order just to test a connection. Signing in or connecting must not start a bot or switch it to live mode.
- Preserve durable entry slots, account locks, configured exposure limits, strict fill verification, partial/unknown-outcome handling and existing reconciliation. Never automatically retry a state-changing order because a provider session refreshed.
- Expose only documented, authorized exchange capabilities. Account funding, KYC, withdrawals and unrelated profile controls are not assumed available; use an official-site link or an unavailable state when not supported.
- Keep user-defined strategies, scheduling, preferences, audit records and the demo simulator in this application. “API controlled” does not mean Niyam runs our custom strategy code.
- Keep browser logout separate from disconnecting a broker grant. Define background automation behavior explicitly and preserve ownership of managed open positions. Provider revocation or loss of a usable grant must stop new entries and clearly report whether automatic exits remain possible.

### 7. Handle existing `.env` keys and accounts correctly

- Keep the configured operator connection scoped to its existing authenticated owner. Do not attach it to a demo visitor or any Niyam-login identity automatically.
- Inventory the distinction between environment seed keys and the encrypted keys already stored in TradingAccount. Do not overwrite stored credentials on every startup.
- Validate an existing connection with supported read-only endpoints. Show masked identity and connection status, and determine whether a verified provider identifier is available before attempting cross-login account linking.
- For any approved API-key fallback, require the owning portal identity and protect account linking/replacement against account takeover. A supplied key is a private connection credential, not proof of a claimed password login.
- Preserve historical trades, strategy definitions, column preferences, runtime state and encryption compatibility during migration.

### 8. Design the implementation for the current codebase

Inspect and update, as justified:

- `templates/login.html`, login styling/scripts and header mode presentation.
- `routers/auth.py`, `dependencies.py`, `security.py`, `schemas.py` and login/page guards.
- `models.py`, additive migrations and the startup/WSGI schema path. New provider/guest identities must not corrupt existing mandatory local password/PIN fields.
- `routers/accounts.py`, credential ownership/linking and read-only connection checks.
- `services/niyam_client.py`, a verified provider authentication adapter and a separate demo trading provider/ledger.
- Manual order preparation, entry/exit execution, workspace/indicator bot routes, worker dispatch, balances and analytics.
- Redis/session/challenge storage and connection/mode-scoped cache keys.
- Tests, `.env.example` placeholders and deployment documentation. Never put real credentials in example files or test fixtures.

Keep provider authentication separate from exchange trading credentials and from simulated execution. Reuse the current stack; do not introduce a new framework without a concrete requirement.

### 9. Verification and acceptance criteria

Test at least these cases with isolated fixtures and no real orders:

1. Both login choices are clear on desktop/mobile; keyboard navigation, password managers, errors and return URLs work.
2. Two demo visitors cannot access each other's state. Neither can read operator accounts, real balances, private API data or encrypted credentials.
3. Demo attempts against every private/mode-changing endpoint and background execution path are rejected or routed exclusively to simulation, regardless of a forged account ID or `dry_run=false` payload.
4. Reset/expiry touches only the current demo ledger and its jobs. Demo data never appears in real account reports or P/L.
5. An official provider no-challenge response reaches the portal without a fabricated PIN step; an actual four-digit PIN challenge gets exactly that step; OTP/TOTP gets its proper supported step.
6. Challenge expiry, throttling, replay, cross-session use, resend, wrong codes and missing provider identity cannot create an authenticated real-account session.
7. Invalid or revoked tokens cannot access private account data or submit orders. Refresh does not duplicate an order. Logout invalidates the appropriate session.
8. Entering a Niyam password is never checked against the portal's local password hash. No Niyam secret appears in logs, HTML, browser storage or screenshots.
9. The API-key fallback, if approved, remains clearly labeled and cannot be mistaken for provider password authentication. Missing official direct-login support is reported accurately.
10. Existing `.env` keys remain operator-owned. Existing database keys, accounts and historical trades survive migration; no credentials are silently replaced.
11. Live balances/margin come from a verified endpoint with correct currency, freshness and accounting semantics. Missing data is not rendered as an authoritative zero or replaced by a manual balance.
12. Existing Strategy Bot features, scheduling, entry caps, exits, unknown-order reconciliation, column preferences and local operator authentication retain regression coverage.
13. cPanel/Passenger, the dedicated worker and shared Redis use the same ownership/mode policy. Neither browser logout nor an application restart assigns background trading to a demo identity or loses ownership of real positions.

Produce the capability matrix, migration plan, implemented changes, screenshots, test results and remaining provider-dependent gaps. Do not claim completion of direct Niyam login on the strength of mocked endpoints alone. Testing fixtures demonstrate our implementation of a verified contract; they do not establish that Niyam offers that contract.

### 10. Delivery sequence and approval

1. Obtain the user's approval of this proposal and the conditional API-key fallback.
2. Verify or obtain the official provider authentication/capability contract before implementing the direct-login branch.
3. Add identity/session foundations and non-destructive migrations.
4. Implement isolated Demo and its complete broker/worker boundary.
5. Implement the officially supported Niyam connection flow and challenge handling; do not fabricate an unavailable branch.
6. Integrate provider-authoritative live account data and regressions across existing trading flows.
7. Complete browser/API tests and present a reviewable result. Commit, push and deploy only when the user requests that step.

If the provider contract is unavailable after approval, report that exact limitation while completing the independent approved work. Ask the user for official integration documentation or a provider support confirmation; never ask them to paste a real Niyam password, PIN or OTP into the chat.

## Sources

- Niyam Exchange official site: https://niyam.exchange/ — describes OTP-based two-factor login; does not establish a third-party password/PIN API contract.
- Official sign-in link: https://niyam.exchange/auth/signin — linked from Niyam's site; inaccessible through this research browser, so no conclusions about its implementation were drawn.
- Official support link: https://support.niyam.exchange/ — inaccessible through this research browser; private integration guidance may still be available through the provider.
- OWASP Authentication Cheat Sheet: https://cheatsheetseries.owasp.org/cheatsheets/Authentication_Cheat_Sheet.html — authentication, challenge handling, throttling, identity linking and session transitions.
- OWASP Session Management Cheat Sheet: https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html — cookie properties, session lifecycle and server-side controls.
- Primary implementation evidence: current `routers/auth.py`, `dependencies.py`, `security.py`, `services/seed.py`, `services/niyam_client.py`, account ownership code and order preparation/execution paths in this repository. No `.env` values or real credentials were read during this planning task.
