# Strategy Bot upgrade: approval plan and implementation prompt

Status: approved by the user and implemented. The user subsequently selected all modes with HIGH/LOW combined, authorized bounded additions on Fixed Min intervals, accepted the recommended price-difference calculation, and authorized documented recommendations for unfamiliar legacy controls. See [the delivered workspace guide](strategy-workspace.md) for final behavior, setup and the complete column mapping. The original proposal below is retained as design history.

## 1. Requested outcome

Rebuild the Strategy Bot section as a modern trading workspace using the supplied legacy screenshots as the feature reference. Opening Strategy Bot must reveal the trading grid and strategy tools. Selecting CMP or another strategy opens its configuration dialog. The work includes real persisted settings, backend execution, scheduled entries, fee previews and customizable top-grid columns.

Keep the existing application design language while improving spacing, legibility, validation and interaction. Do not reproduce the tiny fonts and cramped layout of the legacy Windows window.

## 2. Findings from the existing application

- `app/templates/strategy.html` currently contains account bot controls and recent signal tables. It has no legacy-style strategy dialog or instrument configuration grid.
- `app/models.py` has one BotConfig per account, enforced by a unique account_id. A multi-row strategy workspace requires a deliberate new strategy model rather than pretending the existing config already supports multiple strategies.
- `app/engine/strategy.py` uses the existing EMA/RSI/range/funding scoring engine. These rules are not evidence for the legacy CMP/ATP/FIXED/HIGH/LOW/REVERSE rules.
- `app/engine/executor.py` manages an existing open position before considering an entry and uses account-level runtime state. Recurring entries and independent strategy state require explicit design.
- `app/services/scheduler.py` runs a server-side global tick. A polling tick is not the same as an exact recurring entry schedule. Inspection found no enforcement of cycle_interval_seconds in the scheduler/executor execution path.
- `app/services/contracts.py` parses takerFee but does not expose makerFee in ContractSpec. Fee percentages from the exchange are converted to fractional rates.
- `app/services/scheduler.py` already computes ATP as a 60-minute or current IST-hour volume-weighted average. This does not establish the legacy software's ATP definition.
- `app/routers/preferences.py` and UserPreference already provide per-user persisted preferences. Extend their validated schema and merge behavior for top-grid settings.
- Existing authentication, account ownership, PIN checks, dry-run/live separation, exchange contract validation and account execution locks must continue to apply.

## 3. Decisions requiring approval

1. **Type names and rules:** the screenshot appears to list ATP, CLOSE, CMP, FIXED, HIGH, LOW and REVERSE, while the request says six types. Working proposal: six main types are ATP, CMP, FIXED, HIGH, LOW and REVERSE; confirm whether CLOSE is an additional type or another action. Names alone do not define entry rules, reference windows, crossing direction, reversal behavior or re-arming. These must be confirmed before the affected mode can execute live.
2. **Fixed Min with an existing position:** proposed default is one entry attempt every N elapsed minutes after activation, with the first attempt after N minutes. Existing position/exposure rules may block an attempt and must produce a visible reason. Adding to an existing position every interval requires explicit approval of pyramiding, maximum exposure and position accounting. Do not silently close and reopen positions or bypass limits to satisfy a timer.
3. **Percentage basis:** proposed Fixed Difference calculation uses the strategy's selected reference price. Editing percentage changes the price difference; editing the difference changes percentage. Estimated currency effect is shown separately as difference × effective base quantity. Confirm if the requested editable money value instead means total position profit, margin percentage, or order notional.
4. **Fee estimate:** implement the requested 25% surcharge as a custom estimate, with a configurable rate and a clear label. Niyam's published fee page currently states 18% GST, so 25% must not be presented as the exchange's official tax rate. Actual fees remain based on exchange records.

## 4. Workspace and interaction

Opening Strategy Bot shows:

1. Toolbar: account selector, instrument search/add, Add Strategy, Manage Columns, and existing relevant bulk bot controls.
2. Main instrument/strategy summary grid with live values, sticky identifying columns, horizontal scrolling, row selection and meaningful empty/loading/error states.
3. Six strategy choices, subject to confirmation in section 3, visible without navigating to another page.
4. Selected-row details and strategy/order activity below the main grid. Distinguish entry and exit activity clearly while using a single shared Buy & Sell Target setting.
5. Execution log with time, strategy, instrument, event, reason, order status and error details.

Selecting a mode or clicking an existing strategy opens a configuration dialog scoped to the selected account, instrument and strategy. Clicking a mode must not place an order. Editing and saving settings must not start trading.

Use a readable two-column dialog on desktop and a stacked layout on small screens. Group fields into General, Entry & Timing, Targets & Exits, Position Limits and Advanced. Keep essential controls visible; make the long legacy advanced section collapsible. Use labeled controls, keyboard navigation, managed modal focus, Escape handling and return focus to the opening control. Confirm before discarding unsaved edits.

Dialog footer layout:

`Maker round trip: … | Taker round trip: … | Custom surcharge: 25%     Cancel   Save`

The fee summary must sit immediately to the left of Save on desktop and immediately above the actions on narrow screens. A missing rate displays unavailable, never a fabricated zero.

## 5. Legacy feature inventory

Create a traceability checklist for every screenshot control and column. Record: original label, readable confidence, modern label, data type, unit, default, validation, persisted field, execution meaning and verification. Values or meanings that cannot be read reliably remain explicitly unresolved.

Visible general controls to account for:

- Direction: BUY, SELL, BOTH.
- Strategy Type; quantity and lot/contract conversion where relevant.
- Fixed Difference; Fixed Price; Fixed Min scheduling.
- One shared Buy & Sell Target instead of independent Buy Target and Sell Target inputs.
- Target 1 and trailing-related fields where confirmed.
- Square-off time, order count and cut-stoploss controls.
- Divisor and visible mode toggles, including HL, Strategy, CMP ByTime and Pending Orders Only, subject to exact label/meaning confirmation.

Advanced controls visible in the screenshots include start quantity, start seconds, fixed minimum, close-extra-position options, minimum/maximum lot, close-extra basis, fixed-point/percentage values, fixed-min difference, close-target percentage, Close as Net Position, M2S minimum, maximum position range, stop loss, product mode, stop-loss target/position options, initial stop-loss and trailing time, position-cut extra, After Every Min, Cut Profit percentage, margin/average values and second-average lot. Several small abbreviations (including SSQ/P2S/M2S-related labels) need confirmation; do not assign invented meanings to them.

Legacy fields unsupported by a crypto perpetual contract, such as expiry or strike, must be conditionally unavailable with a useful explanation. Do not invent instrument data. Any visible control with unresolved semantics may be documented in the design but must not be presented as an executable, working feature.

## 6. Fixed Min execution contract

- Fixed Min is a recurring order schedule, not just a chart candle interval or signal refresh interval.
- Proposed timing: activation at T0 with interval N creates slots T0 + N minutes, T0 + 2N minutes, and so on. Use a persisted anchor; delayed execution must not cause cumulative drift.
- The backend owns scheduling. Orders continue when the browser closes. The UI only renders the server's next due time and countdown.
- Persist last attempted slot, last filled slot, next due time and schedule state per strategy.
- Use a database uniqueness constraint for strategy + scheduled slot and an execution record with a stable client order identifier where the exchange supports one. Reconcile uncertain exchange results before retrying. Account locks alone are insufficient across restart and crash boundaries.
- Recheck enabled state and the current configuration inside the lock before submission. Scheduled order checks must include account ownership/status, fresh price, quantity/contract limits, available margin, exposure and existing applicable loss limits.
- Default restart/outage behavior: log missed slots and resume at the next future slot, without submitting a burst of catch-up orders.
- Show Scheduled, Submitted, Filled, Partially Filled, Rejected, Skipped or Needs Reconciliation, with a concrete reason. An interval guarantees a scheduled attempt, not an exchange fill.
- Separate time-driven entry behavior from optional indicator filters. Do not accidentally require the old 4-of-5 signal score for a fixed-time strategy unless that behavior has been approved.
- Continue position exit monitoring independently of entry timing. Turning entry scheduling off must not unintentionally orphan an existing position.
- BOTH permits buy and sell behavior under the strategy's confirmed rules. It does not automatically mean two opposite market orders at every interval. Confirm deterministic side selection for time-driven BOTH before enabling it.

## 7. Percentage and amount synchronization

Proposed variables: reference price P > 0; percentage p; price difference d; effective base quantity q.

```
d = P × p / 100
p = d / P × 100
estimated currency movement = d × q
```

Example: P = 100,000, p = 0.50% gives d = 500. Editing d to 750 gives p = 0.75%. For q = 0.02, these imply currency movements of 10 and 15 respectively, before fees.

If the approved editable amount is total position currency movement A instead, use A = P × q × p / 100 and p = 100 × A / (P × q), with the actual contract multiplier incorporated into q. Label the selected interpretation explicitly.

- Render percentage and editable amount beside each other with currency/unit labels.
- Persist the last edited unit as the source of truth. Do not run mutually recursive input handlers.
- Use Decimal arithmetic in the authoritative backend calculation; round displayed amounts and executable prices according to contract precision.
- Handle empty editing states without snapping to zero. Reject invalid, negative or non-finite inputs as appropriate to the approved field rules.
- With a live reference price, retain the last edited unit and recompute the other. Show the reference source and time; never overwrite the input currently being edited.
- Shared Buy & Sell Target: use one persisted value for both directions. If approved as price distance d from entry E, long target = E + d and short target = E - d. Percentage price movement, currency profit and leveraged ROE are distinct units.
- Changing quantity or leverage must recalculate only the quantities that mathematically depend on them. Leverage does not multiply price percentage or notional-based trading fees.

## 8. Maker/taker estimates

The requested formula is interpreted as a one-way estimated fee doubled for entry and exit, then a 25% surcharge applied to that doubled fee:

```
N = reference price × effective base quantity
one_way_fee = N × fee_rate
round_trip_base_fee = one_way_fee × 2
custom_surcharge = round_trip_base_fee × 0.25
estimated_round_trip_total = round_trip_base_fee × 1.25
```

Calculate maker and taker alternatives separately. Do not add them together as though both apply to every fill. If entry and exit notionals or fee roles differ, calculate each leg separately and then apply the configured surcharge to their sum.

Illustrative arithmetic only: N = 10,000; maker = 0.02% yields 5.00 total at 25%; taker = 0.05% yields 12.50 total at 25%. Use live verified contract/account rates in the application, not these example rates as constants.

- Extend ContractSpec, cache serialization and public response schemas to include maker rate, rate source and freshness as available.
- Distinguish custom estimated surcharge from published GST and actual charged fees. Preserve historical fee assumptions with the saved strategy revision.
- Current execution uses market orders: taker is the execution estimate; maker remains an alternative estimate. Do not claim a market order will earn maker pricing.
- Exclude funding, slippage and liquidation charges from this total and label that scope concisely.
- Preview and execution use the same validated quantity, contract multiplier, rate units and currency conversion rules.
- Keep custom preview assumptions out of actual exchange-fill accounting. Reconcile actual fees from exchange records.

## 9. Manage Columns: main top grid only

Provide a Manage Columns button beside the main instrument-grid toolbar. It must not alter the lower strategy/order tables.

Include search, show/hide checkboxes, Select All, Deselect All, Move Up/Down, drag-to-reorder, editable display names, Reset Defaults, Cancel and Save. These cover the legacy screenshot's visibility, ordering and renaming behavior.

Start the column inventory from readable legacy headers: Active, Symbol, Strike, Series, Expiry Date, Strategy, Conf, Qty, Fixed Min and related fixed-min limits, Net Qty, LTP, Br Cut, P/L, Buyer, Seller, ATP, High, Low, Close Price, targets, Clear, Merge, Net Change, Divisor, buy/sell quantities and averages, maximum quantities, product, Fixed Diff, closing strategy, maximum buy/sell positions, profit/loss limits, shifted contract, margin used and last average. Preserve ambiguous abbreviations in the inventory until their meanings are confirmed.

- Columns must have stable internal IDs independent of displayed names.
- Persist visible IDs, order and display labels per user through the existing preference system. Preserve unrelated settings during merge.
- Provide safe handling for renamed, missing and newly introduced column IDs. Escape user-provided labels.
- Keep a usable minimum identifying column visible, or render a clear empty-grid instruction with a persistent Manage Columns control.
- Cancel discards only the unsaved column edits. Save survives refresh, logout/login and a second browser session for the same user.
- Show legitimate unavailable values as an em dash with contextual help rather than fake zero values.

## 10. Backend and delivery plan

Phase 1 — Confirm semantics and create a feature matrix. Resolve the type count, exact entry/exit rules, reference price, timer side selection, existing-position behavior and unclear legacy fields. Obtain approval of the design and formulas.

Phase 2 — Add strategy definitions and per-strategy runtime/execution records with migrations. Use explicit strategy IDs, account ownership, type, configuration revision, direction, shared target, timing, limits and status. Preserve existing bot configurations and existing trade history. Define strategy attribution of positions and prevent conflicting strategies on a netted account/symbol unless compatible allocation has been implemented and approved.

Phase 3 — Add typed strategy CRUD, validation, preview and start/stop endpoints. Use per-mode validators and dedicated deterministic entry/exit evaluators. Keep the current indicator strategy available through a compatible path. Add optimistic revision checks so an old browser tab cannot silently overwrite a newer strategy.

Phase 4 — Implement backend scheduling, execution reconciliation, limits and observable status. Extend exchange fee metadata and shared financial previews. Reuse existing locks and order infrastructure with the necessary durable idempotency protections.

Phase 5 — Build the main workspace, configuration dialogs, synchronized inputs, fee footer, column manager and live updates. Add targeted CSS and a dedicated strategy JavaScript module instead of further expanding unrelated chart code.

Phase 6 — Verify migrations, formulas, modes, scheduling and UI with dry-run exchange fixtures. Present the finished changes and validation evidence for review. Never place a live order as part of development validation.

Likely files: models.py, schemas.py, routers/bot.py or a dedicated strategy router, routers/preferences.py, services/scheduler.py, services/contracts.py, engine/executor.py, dedicated strategy evaluators and fee/calculation services, templates/strategy.html, a new static/js/strategy_bot.js, focused stylesheet changes, migration scripts and tests. Inspect the repository's migration/startup convention before choosing the migration mechanism; create_all alone will not alter existing columns.

## 11. Acceptance criteria

- Opening Strategy Bot shows the approved workspace and all approved type choices; each opens the correct editable dialog.
- Every readable legacy field/column has an implemented behavior or an explicit, approved unresolved/inapplicable entry in the traceability matrix. No silent omissions or decorative working-looking controls.
- Saving and reloading preserve all settings. Saving does not start an order.
- A configured 3-minute schedule produces one due attempt per slot, continues with the browser closed, and creates no duplicate order under concurrent workers, repeated ticks or restart.
- Missed intervals, rejected submissions, partial fills and uncertain submissions have deterministic tested handling.
- Open-position behavior matches the approved policy. Different strategies cannot unknowingly interfere with the same net position.
- Editing 0.50% at price 100,000 produces 500; editing 750 produces 0.75%, under the proposed price-distance interpretation.
- One shared target governs long and short exits consistently; there are no independent Buy Target/Sell Target inputs.
- Fee examples produce 5.00 maker and 12.50 taker totals for the sample inputs at 25%; stale/missing rates, quantity steps and different leg fees have coverage.
- Fee totals appear beside Save and are explicitly estimates. Actual fee history is unchanged by the custom surcharge setting.
- Manage Columns changes only the main grid and persists visibility, order and labels per user.
- Account isolation, validation, live/dry-run behavior, current indicator execution and manual orders retain meaningful regression coverage.
- Dialogs and column controls work by keyboard; desktop and narrow-screen layouts remain usable. Live updates do not erase unsaved edits or keyboard focus.

## 12. Implementation prompt

Implement the approved Strategy Bot upgrade in this repository using sections 1–11 as the specification and the supplied screenshots as visual/feature references. Inspect repository instructions and current architecture first. Stay within the existing FastAPI, SQLAlchemy, Jinja and JavaScript workflow unless an approved requirement needs a change.

Start with a traceability matrix and resolve section 3 before implementing any affected live-executable behavior. Preserve legacy fields faithfully, improve their presentation and give every setting a validated persisted representation and a defined runtime effect. Do not guess proprietary strategy rules from names or blur. An unresolved strategy rule blocks enabling that mode, not independent work on confirmed features.

Implement the complete flow from grid and dialog through schema validation, storage, preview, scheduler, execution and visible results. Use the approved shared target, bidirectional percentage/amount math, custom fee formula and top-grid-only column preferences. Preserve existing security and order safeguards. Protect scheduled execution with durable slot identity and reconciliation; never rely on the browser or a timer refresh to submit orders.

Add non-destructive data migrations and focused tests for financial calculations, schedule boundaries, duplicates, restarts, existing positions, ownership, configuration revision conflicts and UI behavior. Run the appropriate existing regression checks. Provide a concise completion report with changed files, screenshots if available, validation results and any remaining blockers. Keep live-order submission out of development verification.

Do not begin this implementation until the user approves this proposal. Approval of the general layout does not resolve explicitly unanswered execution semantics.

## Research sources

- Niyam published fee structure: https://niyam.exchange/fee-structure — distinguishes maker/taker fees and publishes 18% GST separately. The requested 25% is therefore modeled as a custom estimate.
- W3C modal dialog interaction guidance: https://www.w3.org/WAI/ARIA/apg/patterns/dialog-modal/ — keyboard focus, close controls and modal behavior.
- Primary product evidence: the user's five supplied legacy screenshots and the inspected local application files listed above. Screenshots establish visible controls, not undocumented trading algorithms.
