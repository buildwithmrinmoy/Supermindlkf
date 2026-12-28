# Demo and Niyam connection

The login screen now offers **Try Demo** and **Connect Niyam**. Existing portal password/PIN sign-in remains available. These are distinct access paths; the portal does not pretend that a local password authenticates a Niyam account.

![Login](screenshots/dual-access/login-desktop.png)

## Try Demo

- One click creates a separate guest identity, account and virtual ledger. No password, PIN or exchange API key is required.
- Initial virtual balance: INR 100,000 by default, configurable through `DEMO_STARTING_BALANCE_INR`.
- Guest sessions last two hours by default. Public market prices are used when available; orders, margin and fees are simulated. Unavailable market data is not replaced with prices presented as live.
- All existing strategy modes, settings, column preferences and manual simulation flows remain available. Automatic strategy execution still requires the server scheduler/worker.
- The banner and order preview identify Demo. Demo cannot switch to Live, attach/edit private credentials, test private API access, read another account, or use the operator's `.env` credentials.
- **Reset demo** removes only the current guest's simulated strategies, entries, orders, activity and preferences and restores its starting virtual balance. It never resets a real account.
- **Exit demo** ends its session and stops its simulation jobs. Expiry also blocks backend/worker execution. Guest ledgers are eligible for removal 24 hours after expiry.

Demo is different from an authenticated real-account user's Dry-Run mode. Connecting a real account does not convert any demo trade or strategy into a real order.

![Demo](screenshots/dual-access/demo-workspace.png)

## Connect Niyam

1. Choose Connect Niyam.
2. Sign into your existing portal account. Connect Niyam is sign-in only and has no Create Account section. The password and four-digit PIN in this step are explicitly **portal** credentials.
3. In My Account, connect your own Niyam API key/secret. Existing stored keys remain attached to their existing owner; `.env` seed keys are never copied into new guest or user accounts.
4. Use **Test API** to verify unsigned market access and signed positions access without placing a test order.
5. The Positions page includes a separate **Positions reported by Niyam** read-only snapshot. Refreshing it reads the account's private positions, including positions not created by this portal. Missing response fields display Unavailable. The original managed-position table remains separate.

Direct Niyam password/PIN login is **not implemented**, because an official third-party authentication contract has not been verified. No Niyam password or OTP is requested, stored or checked against a local password. The public Niyam site mentions OTP verification; this does not establish a four-digit-PIN or partner-login API.

## Live entry limitation

An official Niyam balance/available-margin API contract was not established during research. As approved, live entries now fail closed instead of authorizing real orders using a manually typed local balance. The Dashboard displays an unavailable live balance honestly. Existing encrypted connection keys, historical simulation balances and trades are preserved.

Private position/fill reads, existing managed positions, independently authorized protective exits, and Dry-Run remain available. The missing balance contract does not invent a zero balance or turn a simulated balance into live funds.

`services/balances.py` defines an explicit `BalanceSnapshot(equity_inr, available_inr)` integration boundary. Its production fetch raises `LiveBalanceUnavailable` until a verified provider adapter is implemented. When such an adapter is added, its available margin must already reflect exchange reservations; local margin must not be subtracted a second time. No setting allows arbitrary unaudited URL substitution or manual live balance fallback.

## Capability matrix

| Capability | Evidence/status | Delivered behavior |
| --- | --- | --- |
| Public prices, candles and contract limits | Existing repository integration | Available through existing public market service; outages are visible. |
| Private positions/fills | Existing signed-key repository integration | Account-owned API connection/read flows; permission/IP/API errors remain visible. |
| Market orders, leverage and tracked exits | Existing repository integration | Existing guards retained; Demo cannot reach private execution; live new entries require verified funds. |
| Third-party password login | Official contract unverified | Disabled. API-key connection is explicitly labeled as such. |
| Provider PIN/OTP challenge | Public site mentions OTP; no partner challenge contract verified | No invented provider PIN screen. Existing portal PIN is labeled Portal PIN. |
| Provider OAuth/OIDC or immutable subject lookup | Unverified | No fabricated identity or automatic linking based on an entered email. |
| Authoritative live equity/available margin | Official contract unverified | Display unavailable and block new live entries; no manual balance authorization. |
| KYC, funding, withdrawals, provider account settings | Not integrated | No claim of full Niyam website access. |

The capability endpoint is `/api/auth/capabilities`. API-key validation proves access granted to that key; it does not verify a user's Niyam password or establish trading permissions that were not exercised/declared by the provider.

## Identity and execution boundaries

New additive tables `demo_identities` and `revoked_sessions` are created by the existing `init_db()` / Passenger missing-table bridge. Existing user password/PIN columns, accounts, encryption keys and trade tables are not altered. Demo user rows carry non-authenticatable sentinel hashes and credentials; they cannot log in through the portal password route or decrypt exchange credentials.

Session revocation is persisted in the database, so logout survives worker/cache restarts. PIN verification rotates the session and preserves its original absolute expiry. Protected pages and APIs validate the actual identity and mode. WebSockets revalidate sessions and filter account updates to the current owner. Cross-origin mutations are rejected, password attempts are throttled, and credential/challenge values remain outside URLs/storage/logging.

Mode checks apply to account management, manual order preparation, bot configuration, worker execution, trade entry/exit and reconciliation. Even a corrupted demo Live flag is rejected before private execution. Reset uses the account execution lock. Expiry is checked by the worker as well as the HTTP session; it does not depend on the browser staying open.

Browser logout from a real portal session does not close real positions or revoke the independently stored exchange API keys. Demo logout stops only that guest's simulated automation. Existing live protective exits continue to require valid exchange access and contract/position reconciliation.

## Deployment and configuration

Optional settings (defaults shown):

```
DEMO_ENABLED=true
DEMO_SESSION_SECONDS=7200
DEMO_STARTING_BALANCE_INR=100000
```

The existing cPanel push workflow restarts Passenger and creates missing tables on the next request. Automatic trading/simulation still needs the separate scheduler described in `strategy-workspace.md`. Run only one scheduler with shared Redis in a multi-process deployment; the default in-memory development fallback does not provide distributed execution locks or shared throttling.

Demo cleanup runs on scheduler ticks and when a new demo is created. Without a scheduler, expired ledgers cannot execute because all execution boundaries check expiry; retained records are cleaned on a later demo creation. No production keys were read or live orders placed during implementation.

## Verification

- Full Python regression suite, including real API routes for guest isolation, forged Live flags, worker enforcement, reset/expiry, persisted logout, WebSocket ownership and provider-balance failure.
- Existing JavaScript formula tests and syntax checks.
- Offline real-route browser server: `python -m uvicorn tests.access_browser_fixture:app --host 127.0.0.1 --port 8769`; run `tests/access_browser.cjs` with Playwright installed or `PLAYWRIGHT_MODULE` set. This fixture overrides credentials/DB and forbids exchange network traffic.
- Browser checks cover both choices, Demo without PIN, demo strategy saving/reset, mobile layout, forged Live rejection, portal PIN and the API-key setup path. Screenshots contain fixture data only.

## Research references

- [Niyam official site](https://niyam.exchange/) and its sign-in/support links: source of the public OTP statement, not evidence of a partner password API.
- [OWASP Authentication](https://cheatsheetseries.owasp.org/cheatsheets/Authentication_Cheat_Sheet.html) and [Session Management](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html): identity separation, authentication throttling, cookies and session lifecycle.
- `dual-login-master-prompt.md`: approved scope, unresolved provider contracts and implementation requirements.
