"""Analytics aggregation service powering Bar Graphs, Equity Curve, KPIs, and CSV Export."""

import csv
import io
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import and_, desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import StrategySignal, Trade, TradingAccount
from app.services.signal_explainer import reason_text
from app.services.currency import quote_currency, quote_to_inr


def _period_start_ms(period: str) -> Optional[int]:
    now = datetime.now(timezone.utc)
    mapping = {
        "24H": timedelta(hours=24),
        "7D": timedelta(days=7),
        "30D": timedelta(days=30),
        "90D": timedelta(days=90),
    }
    delta = mapping.get(period.upper())
    if delta is None:
        return None
    return int((now - delta).timestamp() * 1000)


def _split_convertible(trades, usd_inr: Optional[float]) -> tuple[list, int]:
    kept = [t for t in trades if quote_to_inr(t.symbol, usd_inr) is not None]
    return kept, len(trades) - len(kept)


async def compute_analytics_overview(
    db: AsyncSession,
    user_id: int,
    account_id: Optional[int] = None,  # None => all user accounts combined
    period: str = "7D",
    mode: str = "both",  # "live" | "dry_run" | "both"
    symbol: str = "ALL",
    usd_inr: Optional[float] = None,
) -> Dict[str, Any]:
    """All money figures are INR. USDT trades use the live rate, or are left out without one."""
    # Fetch all accounts owned by the user (12-20 accounts)
    acct_res = await db.execute(
        select(TradingAccount)
        .where(TradingAccount.user_id == user_id)
        .order_by(TradingAccount.id.asc())
    )
    user_accounts = acct_res.scalars().all()
    acct_map = {a.id: a for a in user_accounts}
    if not acct_map:
        return _empty_analytics(period, "ALL_ACCOUNTS" if account_id is None else "ACTIVE_ACCOUNT")

    target_ids = (
        [account_id]
        if account_id is not None and account_id in acct_map
        else list(acct_map.keys())
    )
    start_ms = _period_start_ms(period)

    # Query closed trades for filtered KPIs, daily bars, equity curve, symbol breakdown
    trade_filters = [
        Trade.account_id.in_(target_ids),
        Trade.status == "CLOSED",
    ]
    if start_ms is not None:
        trade_filters.append(Trade.closed_at_ms >= start_ms)
    if mode == "live":
        trade_filters.append(Trade.is_dry_run.is_(False))
    elif mode == "dry_run":
        trade_filters.append(Trade.is_dry_run.is_(True))
    if symbol.upper() != "ALL":
        trade_filters.append(Trade.symbol == symbol.upper())

    trades_res = await db.execute(
        select(Trade).where(and_(*trade_filters)).order_by(Trade.closed_at_ms.asc())
    )
    closed_trades, unconverted = _split_convertible(trades_res.scalars().all(), usd_inr)

    # Query all-account trades for the Multi-Account Comparison Bar Graph
    all_acct_filters = [
        Trade.account_id.in_(list(acct_map.keys())),
        Trade.status == "CLOSED",
    ]
    if start_ms is not None:
        all_acct_filters.append(Trade.closed_at_ms >= start_ms)
    if mode == "live":
        all_acct_filters.append(Trade.is_dry_run.is_(False))
    elif mode == "dry_run":
        all_acct_filters.append(Trade.is_dry_run.is_(True))
    if symbol.upper() != "ALL":
        all_acct_filters.append(Trade.symbol == symbol.upper())

    all_trades_res = await db.execute(select(Trade).where(and_(*all_acct_filters)))
    all_acct_trades, _ = _split_convertible(all_trades_res.scalars().all(), usd_inr)

    # KPIs & Series Aggregation
    net_pnl = 0.0
    gross_pnl = 0.0
    total_fees = 0.0
    wins = 0
    losses = 0
    gross_wins = 0.0
    gross_losses = 0.0
    roe_sum = 0.0

    daily_map: Dict[str, Dict[str, Any]] = defaultdict(
        lambda: {
            "date": "",
            "gross_pnl": 0.0,
            "fees": 0.0,
            "net_pnl": 0.0,
            "trades": 0,
            "wins": 0,
            "losses": 0,
        }
    )
    symbol_map: Dict[str, Dict[str, Any]] = defaultdict(
        lambda: {
            "symbol": "",
            "trades": 0,
            "wins": 0,
            "losses": 0,
            "hold_ms_sum": 0,
            "gross_pnl": 0.0,
            "fees": 0.0,
            "net_pnl": 0.0,
            "roe_sum": 0.0,
        }
    )
    exit_counts = {"TAKE_PROFIT": 0, "STOP_LOSS": 0, "MANUAL_CLOSE": 0}
    equity_curve: List[Dict[str, Any]] = []
    running_equity = 0.0
    peak_equity = 0.0
    max_drawdown = 0.0

    for t in closed_trades:
        rate = quote_to_inr(t.symbol, usd_inr) or 0.0
        t_gross = float(t.pnl_realized or 0.0) * rate
        t_fees = (float(t.fee_entry or 0.0) + float(t.fee_exit or 0.0)) * rate
        t_net = float(t.pnl_net) * rate if t.pnl_net is not None else t_gross - t_fees
        t_roe = float(t.roe_pct or 0.0)

        gross_pnl += t_gross
        total_fees += t_fees
        net_pnl += t_net
        roe_sum += t_roe

        if t_net > 0:
            wins += 1
            gross_wins += t_net
        else:
            losses += 1
            gross_losses += abs(t_net)

        running_equity += t_net
        if running_equity > peak_equity:
            peak_equity = running_equity
        dd = running_equity - peak_equity
        if dd < max_drawdown:
            max_drawdown = dd

        closed_ms = int(t.closed_at_ms or t.opened_at_ms)
        day_str = datetime.fromtimestamp(closed_ms / 1000.0, tz=timezone.utc).strftime(
            "%Y-%m-%d"
        )
        equity_curve.append(
            {
                "timestamp_ms": closed_ms,
                "label": datetime.fromtimestamp(
                    closed_ms / 1000.0, tz=timezone.utc
                ).strftime("%m-%d %H:%M"),
                "cumulative_net_pnl": round(running_equity, 2),
            }
        )

        d_row = daily_map[day_str]
        d_row["date"] = day_str
        d_row["gross_pnl"] += t_gross
        d_row["fees"] += t_fees
        d_row["net_pnl"] += t_net
        d_row["trades"] += 1
        if t_net > 0:
            d_row["wins"] += 1
        else:
            d_row["losses"] += 1

        s_row = symbol_map[t.symbol]
        s_row["symbol"] = t.symbol
        s_row["trades"] += 1
        if t_net > 0:
            s_row["wins"] += 1
        else:
            s_row["losses"] += 1
        s_row["hold_ms_sum"] += max(0, closed_ms - int(t.opened_at_ms))
        s_row["gross_pnl"] += t_gross
        s_row["fees"] += t_fees
        s_row["net_pnl"] += t_net
        s_row["roe_sum"] += t_roe

        ex = t.exit_reason or "MANUAL_CLOSE"
        if ex in exit_counts:
            exit_counts[ex] += 1
        else:
            exit_counts["MANUAL_CLOSE"] += 1

    total_trades = len(closed_trades)
    win_rate_pct = (wins / total_trades * 100.0) if total_trades > 0 else 0.0
    profit_factor = (
        (gross_wins / gross_losses)
        if gross_losses > 0
        else (gross_wins if gross_wins > 0 else 0.0)
    )
    avg_roe_pct = (roe_sum / total_trades) if total_trades > 0 else 0.0

    daily_bars = [
        {
            "date": k,
            "gross_pnl": round(v["gross_pnl"], 2),
            "fees": round(v["fees"], 2),
            "net_pnl": round(v["net_pnl"], 2),
            "trades": v["trades"],
            "wins": v["wins"],
            "losses": v["losses"],
        }
        for k, v in sorted(daily_map.items())
    ]

    # Multi-account bar graph aggregation
    acct_agg: Dict[int, Dict[str, Any]] = {
        aid: {
            "account_id": aid,
            "label": acct.label,
            "net_pnl": 0.0,
            "gross_pnl": 0.0,
            "fees": 0.0,
            "roe_sum": 0.0,
            "wins": 0,
            "trades": 0,
        }
        for aid, acct in acct_map.items()
    }
    for t in all_acct_trades:
        if t.account_id not in acct_agg:
            continue
        row = acct_agg[t.account_id]
        rate = quote_to_inr(t.symbol, usd_inr) or 0.0
        t_gross = float(t.pnl_realized or 0.0) * rate
        t_fees = (float(t.fee_entry or 0.0) + float(t.fee_exit or 0.0)) * rate
        t_net = float(t.pnl_net) * rate if t.pnl_net is not None else t_gross - t_fees
        row["gross_pnl"] += t_gross
        row["fees"] += t_fees
        row["net_pnl"] += t_net
        row["roe_sum"] += float(t.roe_pct or 0.0)
        row["trades"] += 1
        if t_net > 0:
            row["wins"] += 1

    account_bars = sorted(
        [
            {
                "account_id": v["account_id"],
                "label": v["label"],
                "net_pnl": round(v["net_pnl"], 2),
                "gross_pnl": round(v["gross_pnl"], 2),
                "fees": round(v["fees"], 2),
                "avg_roe_pct": round(
                    v["roe_sum"] / v["trades"], 2
                )
                if v["trades"] > 0
                else 0.0,
                "win_rate_pct": round(v["wins"] / v["trades"] * 100.0, 1)
                if v["trades"] > 0
                else 0.0,
                "trades": v["trades"],
            }
            for v in acct_agg.values()
        ],
        key=lambda x: x["net_pnl"],
        reverse=True,
    )

    # Decision & Hold-Reason Bar Graph from StrategySignals
    sig_filters = [StrategySignal.account_id.in_(target_ids)]
    if start_ms is not None:
        sig_filters.append(StrategySignal.timestamp_ms >= start_ms)
    if symbol.upper() != "ALL":
        sig_filters.append(StrategySignal.symbol == symbol.upper())

    sig_res = await db.execute(select(StrategySignal).where(and_(*sig_filters)))
    signals = sig_res.scalars().all()
    dist_counts: Dict[str, int] = defaultdict(int)
    for sig in signals:
        if sig.decision in ("LONG", "SHORT"):
            dist_counts[sig.decision] += 1
        else:
            dist_counts[f"HOLD:{reason_text(sig.reason)}"] += 1

    decision_distribution = [
        {"label": k, "count": v}
        for k, v in sorted(dist_counts.items(), key=lambda kv: kv[1], reverse=True)
    ]

    symbol_breakdown = [
        {
            "symbol": v["symbol"],
            "trades": v["trades"],
            "wins": v["wins"],
            "losses": v["losses"],
            "win_rate_pct": round(v["wins"] / v["trades"] * 100.0, 1)
            if v["trades"] > 0
            else 0.0,
            "avg_hold_seconds": round(v["hold_ms_sum"] / v["trades"] / 1000.0, 1)
            if v["trades"] > 0
            else 0.0,
            "gross_pnl": round(v["gross_pnl"], 2),
            "total_fees": round(v["fees"], 2),
            "net_pnl": round(v["net_pnl"], 2),
            "avg_roe_pct": round(v["roe_sum"] / v["trades"], 2)
            if v["trades"] > 0
            else 0.0,
        }
        for v in sorted(
            symbol_map.values(), key=lambda item: item["net_pnl"], reverse=True
        )
    ]

    return {
        "scope": "ALL_ACCOUNTS" if account_id is None else "ACTIVE_ACCOUNT",
        "period": period.upper(),
        "mode": mode,
        "unconverted_usdt_trades": unconverted,
        "kpis": {
            "net_pnl": round(net_pnl, 2),
            "gross_pnl": round(gross_pnl, 2),
            "total_fees": round(total_fees, 2),
            "win_rate_pct": round(win_rate_pct, 1),
            "profit_factor": round(profit_factor, 2),
            "avg_roe_pct": round(avg_roe_pct, 2),
            "max_drawdown": round(max_drawdown, 2),
            "total_trades": total_trades,
            "wins": wins,
            "losses": losses,
        },
        "daily_pnl_bars": daily_bars,
        "account_comparison_bars": account_bars,
        "decision_distribution": decision_distribution,
        "equity_curve": equity_curve,
        "exit_mode_breakdown": exit_counts,
        "symbol_breakdown": symbol_breakdown,
    }


def _empty_analytics(period: str, scope: str) -> Dict[str, Any]:
    return {
        "scope": scope,
        "period": period.upper(),
        "mode": "both",
        "kpis": {
            "net_pnl": 0.0,
            "gross_pnl": 0.0,
            "total_fees": 0.0,
            "win_rate_pct": 0.0,
            "profit_factor": 0.0,
            "avg_roe_pct": 0.0,
            "max_drawdown": 0.0,
            "total_trades": 0,
            "wins": 0,
            "losses": 0,
        },
        "daily_pnl_bars": [],
        "account_comparison_bars": [],
        "decision_distribution": [],
        "equity_curve": [],
        "exit_mode_breakdown": {"TAKE_PROFIT": 0, "STOP_LOSS": 0, "MANUAL_CLOSE": 0},
        "symbol_breakdown": [],
    }


async def export_trades_csv(
    db: AsyncSession,
    user_id: int,
    account_id: Optional[int] = None,
    period: str = "ALL",
) -> str:
    acct_res = await db.execute(
        select(TradingAccount).where(TradingAccount.user_id == user_id)
    )
    acct_map = {a.id: a.label for a in acct_res.scalars().all()}
    target_ids = (
        [account_id]
        if account_id is not None and account_id in acct_map
        else list(acct_map.keys())
    )
    filters = [Trade.account_id.in_(target_ids), Trade.status == "CLOSED"]
    start_ms = _period_start_ms(period)
    if start_ms is not None:
        filters.append(Trade.closed_at_ms >= start_ms)

    res = await db.execute(
        select(Trade).where(and_(*filters)).order_by(desc(Trade.closed_at_ms))
    )
    trades = res.scalars().all()

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "trade_id",
            "account_label",
            "symbol",
            "side",
            "mode",
            "leverage",
            "quantity",
            "entry_price",
            "exit_price",
            "fee_entry",
            "fee_exit",
            "pnl_realized",
            "pnl_net",
            "roe_pct",
            "exit_reason",
            "opened_at_utc",
            "closed_at_utc",
            "currency",
        ]
    )
    for t in trades:
        opened = datetime.fromtimestamp(t.opened_at_ms / 1000.0, tz=timezone.utc).isoformat()
        closed = (
            datetime.fromtimestamp(t.closed_at_ms / 1000.0, tz=timezone.utc).isoformat()
            if t.closed_at_ms
            else ""
        )
        writer.writerow(
            [
                t.id,
                acct_map.get(t.account_id, str(t.account_id)),
                t.symbol,
                t.side,
                "DRY_RUN" if t.is_dry_run else "LIVE",
                t.leverage,
                float(t.quantity),
                float(t.entry_price),
                float(t.exit_price or 0),
                float(t.fee_entry),
                float(t.fee_exit),
                float(t.pnl_realized or 0),
                float(t.pnl_net or 0),
                float(t.roe_pct or 0),
                t.exit_reason or "",
                opened,
                closed,
                quote_currency(t.symbol),
            ]
        )
    return buf.getvalue()
