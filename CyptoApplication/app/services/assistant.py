"""Plain-text status assistant answering live queries from DB state (zero hallucinations)."""

from typing import Optional

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.engine.executor import compute_stage3_metrics
from app.models import StrategySignal, Trade, TradingAccount
from app.services.analytics import compute_analytics_overview
from app.services.currency import quote_to_inr
from app.services.scheduler import bot_scheduler
from app.services.signal_explainer import reason_text


def _signed_inr(value: float) -> str:
    amount = round(value, 2)
    sign = "-" if amount < 0 else "+" if amount > 0 else ""
    return f"{sign}₹{abs(amount):,.2f}"


async def answer_status_query(
    db: AsyncSession,
    user_id: int,
    query: str,
    account_id: Optional[int] = None,
) -> str:
    q = query.strip().lower()

    acct_stmt = (
        select(TradingAccount)
        .options(
            selectinload(TradingAccount.bot_config),
            selectinload(TradingAccount.runtime_state),
        )
        .where(TradingAccount.user_id == user_id)
        .order_by(TradingAccount.id.asc())
    )
    accts = (await db.execute(acct_stmt)).scalars().all()
    if not accts:
        return "No trading accounts are configured yet. Add a Niyam account in the Accounts tab."

    active_acct = next((a for a in accts if a.id == account_id), accts[0])

    # Query 1: Why HOLD / last decision / score breakdown
    if any(k in q for k in ("hold", "why", "signal", "score", "decision", "indicator")):
        sig_res = await db.execute(
            select(StrategySignal)
            .where(StrategySignal.account_id == active_acct.id)
            .order_by(desc(StrategySignal.id))
            .limit(1)
        )
        sig = sig_res.scalar_one_or_none()
        if sig is None:
            rt = active_acct.runtime_state
            return (
                f"{active_acct.label}: no signal recorded yet. "
                f"{reason_text(rt.last_reason if rt else 'NOT_STARTED')}"
            )
        return (
            f"{active_acct.label} ({sig.symbol}) latest decision: {sig.decision}. "
            f"{reason_text(sig.reason)} "
            f"Points: buy {sig.s_long}/5, sell {sig.s_short}/5 (4 of 5 needed). "
            f"Indicators: Price={float(sig.price):,.2f}, EMA9={float(sig.ema_9 or 0):,.2f}, "
            f"EMA21={float(sig.ema_21 or 0):,.2f}, Spread={float(sig.spread_pct or 0):.3f}%, "
            f"RSI14={float(sig.rsi_14 or 0):.1f}, RangeR={float(sig.range_r or 0):.2f}, "
            f"Funding={float(sig.funding_rate):.5f}."
        )

    # Query 2: Open positions / unrealized PnL
    if any(k in q for k in ("open", "position", "unrealized", "roe", "fee", "threshold")):
        open_res = await db.execute(
            select(Trade).where(
                Trade.account_id.in_([a.id for a in accts]),
                Trade.status == "OPEN",
            )
        )
        open_trades = open_res.scalars().all()
        if not open_trades:
            return f"Zero open positions across all {len(accts)} accounts."
        lines = []
        acct_lookup = {a.id: a.label for a in accts}
        usd_inr = await bot_scheduler.market.get_usd_inr_rate()
        for t in open_trades[:8]:
            rate = quote_to_inr(t.symbol, usd_inr)
            if rate is None:
                lines.append(f"{t.symbol} {t.side}: live USD/INR rate unavailable.")
                continue
            ticker = await bot_scheduler.market.get_ticker_cached(t.symbol)
            mark = float(ticker.get("markPrice") or t.entry_price)
            m = compute_stage3_metrics(
                side=t.side,
                entry_price=float(t.entry_price),
                mark_price=mark,
                quantity=float(t.quantity),
                margin_used=float(t.margin_used),
                fallback_fee_paid=float(t.fee_entry),
            )
            lines.append(
                f"{acct_lookup.get(t.account_id)} · {t.symbol} {t.side}: "
                f"Unrealized {_signed_inr(m.pnl_unrealized * rate)} (ROE {m.roe_pct:+.2f}%), "
                f"Fee Hurdle ₹{m.f_threshold * rate:,.2f}, Net Est {_signed_inr(m.pnl_net_est * rate)}"
            )
        return "\n".join(lines)

    # Query 3: Performance / PnL / Analytics / Best Account
    if any(k in q for k in ("pnl", "profit", "loss", "analytics", "win", "best", "summary")):
        overview = await compute_analytics_overview(
            db=db, user_id=user_id, account_id=None, period="7D",
            usd_inr=await bot_scheduler.market.get_usd_inr_rate(),
        )
        kpis = overview["kpis"]
        top_acct = (
            overview["account_comparison_bars"][0]
            if overview["account_comparison_bars"]
            else None
        )
        top_str = (
            f" Top account: {top_acct['label']} ({_signed_inr(top_acct['net_pnl'])})."
            if top_acct
            else ""
        )
        return (
            f"7D Combined ({len(accts)} accounts): Net PnL {_signed_inr(kpis['net_pnl'])} "
            f"(Gross {_signed_inr(kpis['gross_pnl'])}, Fees ₹{kpis['total_fees']:,.2f}), "
            f"Win Rate {kpis['win_rate_pct']:.1f}% across {kpis['total_trades']} closed trades, "
            f"Profit Factor {kpis['profit_factor']:.2f}.{top_str}"
        )

    # Default: Active Account Status & Fleet Overview
    running_count = sum(
        1 for a in accts if a.bot_config and a.bot_config.bot_enabled
    )
    cfg = active_acct.bot_config
    rt = active_acct.runtime_state
    return (
        f"Fleet: {running_count}/{len(accts)} bots active. "
        f"Selected: {active_acct.label} | Symbol {cfg.symbol if cfg else 'BTCINR'} | "
        f"{'Dry-Run' if (cfg and cfg.dry_run) else 'Live'} | "
        f"Leverage {cfg.leverage if cfg else 5}x | "
        f"Losses in a row {rt.l_consecutive if rt else 0}/{cfg.max_consecutive_losses if cfg else 3}. "
        f"Ask about 'why HOLD', 'open PnL', or '7D analytics summary'."
    )
