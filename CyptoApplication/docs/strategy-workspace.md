# Strategy Bot workspace

Open **Strategy Bot**, choose a type, configure the trade and save it. Saving leaves entries paused. Review the entry rule in the preview and use **Start** when ready. The account's existing Live / Dry-Run setting determines the execution mode; starting live trading requires confirmation.

The main grid shows strategies, prices, exposure, P/L and the next scheduled attempt. Click a row for its open entries and activity. Use **Manage columns** to show, hide, rename and reorder the main grid's columns; search matches original names as well as renamed labels. Preferences persist per user. The Strategy identifying column stays visible. Lower entry and activity tables are independent.

Keyboard shortcuts: `/` focuses search, `N` opens a new strategy, Enter opens a focused grid row, and Escape closes a dialog (with a discard prompt when needed). Native dialogs retain keyboard focus. Desktop has a persistent trade preview and fee footer; mobile stacks the form while keeping Save accessible.

![Desktop workspace](screenshots/strategy-upgrade/workspace-desktop.png)
![Strategy editor](screenshots/strategy-upgrade/strategy-editor-desktop.png)

## Entry rules

The user authorized recommended definitions because the legacy software's proprietary algorithms were unavailable. These are explicit workspace definitions, not a claim of identical legacy trading results. Every editor displays its entry rule, and the rule must be reviewed before starting.

| Type | Reference and behavior |
| --- | --- |
| CMP | Market price captured when the strategy starts. |
| ATP | Existing application's rolling 60-minute volume-weighted typical price. |
| FIXED | Entered reference price. |
| HIGH / LOW | Combined mode: 24-hour low for buying, 24-hour high for selling. |
| REVERSE | Activation price, updated after successful exits; buy above the upper band and sell below the lower band. |
| CLOSE | Close of the last fully completed one-minute candle. |

For ordinary price triggers, buy below reference minus Fixed Difference; sell above reference plus Fixed Difference. REVERSE inverts these bands. BOTH permits either direction but never adds opposite orders to a currently owned basket. CMP initially defaults to a timed buy; the other types initially default to price-triggered BOTH. All can be configured in the editor.

**Fixed Min** makes one entry attempt every configured N minutes, anchored to activation. A single selected side trades at market on the due interval. Enable **Pending Order Only** to also require its price band. BOTH always uses the price bands to select a side. The first attempt is after N minutes; missed intervals after an outage are skipped. Failed guards create a visible skipped event, not a forced trade.

Same-side additions are supported. The default is at most **three open entries** and **ten lifetime entries**, with fixed order sizes. Optional quantity increases default to zero and require a maximum entry size. Opposite-side additions and sharing a net position with another strategy/manual trade are blocked. Live additions require the exchange's reported quantity to match tracked exposure.

Each layer has its own target and stop by default. **Close as Net Position** instead applies the shared target and regular stop to the weighted average entry. Basket exits remain latched until all layers close, even if the price moves back. Exits are submitted one per scheduler tick. Pausing entries preserves exit monitoring. Use Positions for manual closes; those use the same durable execution records.

## Linked amounts and fees

Recommended linked amount: **price difference per unit**. Editing percentage recalculates the amount, and editing the amount recalculates percentage. Estimated total money movement appears separately in the preview. The advanced setting also permits interpreting the linked amount as estimated total profit; the label changes accordingly.

```
price_difference = reference_price × percentage / 100
percentage = 100 × price_difference / reference_price
estimated_money_movement = price_difference × effective_quantity
```

Fixed Difference uses the selected entry reference. The shared target uses each actual entry price at execution, or basket average for net targets. Percentage price movement and leveraged return on margin are distinct. The last edited unit remains authoritative when quotes change. The backend uses Decimal for financial previews and stored quantities.

There is one **Buy & Sell Target** setting. The optional Buy Tgt and Sell Tgt grid columns both display this same value. There are no independent buy-target and sell-target editor inputs.

Maker and taker alternatives appear immediately to the left of Save on desktop and above the actions on mobile:

```
round_trip_estimate = notional × fee_rate × 2 × (1 + custom_surcharge / 100)
```

The custom surcharge defaults to the requested **25%**. Niyam's [published fee structure](https://niyam.exchange/fee-structure) states 18% GST, so the product labels 25% as a custom estimate. Actual exchange-fill fees and existing P/L accounting do not receive that custom surcharge. Maker and taker totals are alternatives; they are not added together. Execution uses market orders and taker pricing. Funding, slippage and liquidation charges are excluded. A missing maker rate displays Unavailable.

## Complete top-column mapping

All supplied labels are available in Manage Columns. A compact useful subset is visible by default; enable the rest as needed. Units and explanations are also available alongside the editor controls. The meanings below are recommended replacements authorized by the user.

| Original top-column label | Workspace meaning |
| --- | --- |
| Qty | Effective next-entry base quantity after start size, increases, divisor and maximum entry cap. |
| SSQ Start Qty | Optional quantity for the first entry; zero uses ordinary quantity. |
| Fixed Min | Recurring interval in minutes, or Price trigger when disabled. |
| Max Po Range | Maximum total open base quantity; zero uses entry-count limits only. |
| Po Cut at Extra | Extra quantity tolerated above Max Po Range before Close Extra Po closes a layer. |
| Strant Second | Delay in seconds after activation before entries are eligible. |
| Fixed Diff | Entry-band price distance, linked to percentage. |
| Is HL | Whether the strategy type is HIGH / LOW. |
| IsEvery | Whether Fixed Min scheduling is enabled. |
| Cmp By Time | Whether this is CMP with Fixed Min enabled. |
| ITC % | Initial price-stop percentage for the oldest open layer; zero uses ordinary StopLoss. |
| Buy Tgt / Sell Tgt | Read-only aliases of the single shared Buy & Sell Target. |
| Tgt 1 | Profit percentage required to activate trailing/profit locking. |
| Divides | Quantity divisor, applied before maximum entry quantity. |
| StopLoss | Hard price-stop percentage; zero disables it. |
| After Every Min | Alias of the recurring Fixed Min interval. There is one scheduling clock. |
| Diff 1st/Adv buy | Minimum absolute price movement from the latest layer for additional buy entries. |
| Diff 2nd/Adv Sell | Equivalent movement gate for additional sell entries. |
| Fixed Price | Entered reference for FIXED. |
| No. of Orders | Lifetime entry limit, preserved across restarts. |
| Mis/CNC | Perpetual: equity MIS/CNC settlement modes do not apply to these crypto contracts. |
| Cut Profit % | Basket profit trigger based on weighted average entry price. |
| Incre Lot | Optional quantity increase per lifetime successful entry count; zero by default. |
| Max Incre Lot | Maximum final base quantity of any one entry. |
| Average % | Minimum absolute movement from the latest open layer before adding another. |
| Sq off Time | Close owned layers and stop new entries at the specified IST time on the activation day. A deadline remains due after a restart. |
| Extra Orders (M25 P25) | Extra entries allowed beyond No. of Orders, without changing one-attempt-per-interval behavior. |
| SL TGT | Enable the shared target exit. |
| Initial 1 SLTT | Initial holding seconds before trailing exits become eligible. Hard stops stay active. |
| Pending Order Only | Require price bands for single-side timed entries too; this is a server trigger, not a resting exchange limit order. |
| SLTT Second | Additional holding seconds before a trailing exit is eligible. |
| MST ITC - TC % | Once activated and exceeded, lock this entry-price profit percentage on retracement. Zero disables profit locking. |
| Cut SL | Enable the configured hard stop. |
| Margin % | Cap total account margin plus the next entry fee as a percentage of configured account equity. |
| Margin Counter | Alias of maximum simultaneous open entries. |
| SSQ Timer | Minimum seconds between successful entries. |
| SSQ % | Minimum movement from the latest open entry before adding another layer. |
| FM % | Minimum movement from activation price required for timed entries; zero disables the filter. |
| Close Extra Po | Close oldest layers if exposure exceeds Max Po Range plus Po Cut at Extra. |
| Close Restart % | After an exit, require this movement from the last exit price before a fresh basket starts. |
| Close as Net Position | Evaluate shared target/regular stop on weighted basket entry instead of individual entries. |
| Close Tgt % | Alternative basket profit threshold; Cut Profit % takes priority when both are supplied. |
| Save | Opens the configuration dialog to edit and save that row. Saving never submits an order. |

Optional advanced filters can skip a timed attempt. All such skips include a reason in execution activity. The default keeps increases, extra movement gates and basket profit overrides disabled. Contract quantity steps, leverage limits, available margin, exposure limits, loss limits and ownership apply on the server.

## Execution records and recovery

Each entry slot has a unique durable database identity. An intent is committed before sending an order. Repeated ticks cannot resubmit a claimed slot; a restart preserves anchors, next due times, entry counts and trailing peaks. Order details retain the settings revision and fee assumptions used for that attempt.

Live fills must confirm the full requested quantity before accounting is finalized. Unknown/partial outcomes pause automation for the account. **Recheck exchange fills** reads the recorded order ID, verifies full matching fills and resulting exposure, and reconstructs accounting without sending another order. The strategy stays paused after reconciliation. Outcomes where Niyam did not return an order ID, or where positions differ from tracked exposure, require manual reconciliation against Niyam's pending orders, fills and positions; the application deliberately offers no blind retry or unverified reset.

The old indicator bot and all its bulk controls/signals remain in the expandable section below the workspace. Its execution cannot take over workspace-owned positions.

## Running the scheduler

ASGI deployments use the existing application scheduler. The new tables are additive and created through the existing `init_db()` startup convention; existing account configurations and trade tables are not altered. WSGI's existing CreateMissingTables bridge also creates the new tables.

Passenger/WSGI does not start the scheduler. Run **one** dedicated worker with the same database, encryption settings and a shared Redis instance:

```
cd CyptoApplication
python -m app.worker
```

Do not run this worker alongside an already enabled ASGI scheduler. Multi-process deployments must use shared Redis with memory fallback disabled for distributed account locks. The heartbeat lets the UI report execution offline instead of implying that scheduled orders or exits are active. Quotes/schedules are limited by the existing server tick and exchange availability; they are not hard real-time fill guarantees.

If the demo shows **Automatic execution is offline**, check the same scheduler setup: simulated orders still require a running scheduler. On Passenger, restart the web application after deploying so its first-request initialization connects to shared Redis, and run the dedicated worker with `BOT_SCHEDULER_ENABLED=true` and `REDIS_ALLOW_MEMORY_FALLBACK=false`. The web application must use the same Redis URL and database as the worker, with memory fallback disabled too. Allow a scheduler tick (five seconds by default), then refresh the strategy page. Saving settings alone does not start the worker. If Redis is required but unavailable, Passenger returns HTTP 503 and retries initialization instead of using isolated account locks.

No worker was started against real accounts during development, and no live orders were placed.

The cPanel deployment workflow starts one dedicated worker using the virtualenv identified by `CPANEL_PIP_BIN`. It requires shared Redis, uses a host file lock to prevent duplicate launches, and checks the Redis heartbeat before reporting deployment success. Inspect `tmp/trading-worker.log` on the server if readiness fails. cPanel may terminate background processes; this launch does not provide process supervision or a 24/7 guarantee. VPS migration should use a supervised worker. The worker covers enabled strategies across portal and demo accounts; a deployment never enables a strategy by itself.

## Verification

- `python -m pytest -q -p no:cacheprovider --basetemp=.test-tmp-strategy`
- `node --test tests/test_formula.mjs`
- `node --check app/static/js/strategy_bot.js`
- Offline browser fixture: `python -m uvicorn tests.strategy_browser_fixture:app --host 127.0.0.1 --port 8768`, then `node tests/strategy_browser.cjs` with Playwright installed or its module path set through `PLAYWRIGHT_MODULE`.

The browser fixture serves real templates/static files and intercepts every API request. It exercises all six dialogs, linked editing, saving without an order, modal focus, saved column labels/visibility, and desktop/mobile layouts. Captured screenshots contain fixture data only.
