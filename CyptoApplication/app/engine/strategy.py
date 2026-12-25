"""Stage 1: Niyam Algo Trading Bot Direction Selection Engine.

Implements every mathematical rule from the specification:
- Warm-Up Guard (t >= 21, P_i > 0)
- Factor A: EMA_9 vs EMA_21 & +/-0.15% Dead-Zone Filter (Weight: 2)
- Factor B: RSI-14 Momentum (Weight: 1 + Exhaustion Block >68 / <32)
- Factor C1: 24-Hour Range Guard R (Weight: 1 + S/R Block >0.85 / <0.15)
- Factor C2: Perpetual Funding Rate Bias f (Weight: 1)
- Final Decision Matrix (Max Score = 5 per side)
"""

from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional


@dataclass
class Stage1Result:
    symbol: str
    decision: str  # "LONG" | "SHORT" | "HOLD"
    reason: str
    s_long: int
    s_short: int
    block_long: bool
    block_short: bool
    price: float
    ema_9: Optional[float]
    ema_21: Optional[float]
    spread_pct: Optional[float]
    rsi_14: Optional[float]
    range_r: Optional[float]
    funding_rate: float
    timestamp_ms: int

    def to_api_dict(self) -> Dict[str, Any]:
        return {
            "symbol": self.symbol,
            "decision": self.decision,
            "reason": self.reason,
            "scores": {"long": self.s_long, "short": self.s_short},
            "blocked": {"long": self.block_long, "short": self.block_short},
            "indicators": {
                "price": round(self.price, 6),
                "ema_9": round(self.ema_9, 6) if self.ema_9 is not None else None,
                "ema_21": round(self.ema_21, 6) if self.ema_21 is not None else None,
                "spread_pct": (
                    round(self.spread_pct, 4) if self.spread_pct is not None else None
                ),
                "rsi_14": round(self.rsi_14, 2) if self.rsi_14 is not None else None,
                "range_r": round(self.range_r, 4) if self.range_r is not None else None,
                "funding_rate": round(self.funding_rate, 6),
            },
            "timestamp_ms": self.timestamp_ms,
        }

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def compute_ema(prices: List[float], period: int) -> float:
    """Compute exact EMA_n(t):
    EMA_n(n) = (1/n) * sum(P_1..P_n)
    EMA_n(i) = (P_i - EMA_n(i-1)) * (2 / (n + 1)) + EMA_n(i-1) for i > n
    """
    if len(prices) < period:
        raise ValueError(f"Need at least {period} prices for EMA_{period}")
    ema = sum(prices[:period]) / float(period)
    k = 2.0 / (period + 1.0)
    for price in prices[period:]:
        ema = (price - ema) * k + ema
    return ema


def compute_ema_series(prices: List[float], period: int) -> List[Optional[float]]:
    """Return full aligned EMA series for chart overlays."""
    out: List[Optional[float]] = [None] * len(prices)
    if len(prices) < period:
        return out
    ema = sum(prices[:period]) / float(period)
    out[period - 1] = ema
    k = 2.0 / (period + 1.0)
    for idx in range(period, len(prices)):
        ema = (prices[idx] - ema) * k + ema
        out[idx] = ema
    return out


def compute_rsi_14(prices: List[float]) -> float:
    """Compute RSI-14 over the most recent 14 price changes delta_i = P_i - P_{i-1}."""
    if len(prices) < 15:
        return 50.0
    recent = prices[-15:]
    deltas = [recent[i] - recent[i - 1] for i in range(1, len(recent))]
    gains = [max(d, 0.0) for d in deltas]
    losses = [max(-d, 0.0) for d in deltas]
    avg_gain = sum(gains) / 14.0
    avg_loss = sum(losses) / 14.0

    if avg_loss == 0.0 and avg_gain > 0.0:
        return 100.0
    if avg_loss == 0.0 and avg_gain == 0.0:
        return 50.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


def evaluate_stage1(
    symbol: str,
    prices: List[float],
    high_24h: Optional[float],
    low_24h: Optional[float],
    funding_rate: Optional[float],
    timestamp_ms: int,
) -> Stage1Result:
    """Execute Stage 1 Long vs. Short Direction Selection pipeline."""
    valid_prices = [float(p) for p in prices if p is not None and float(p) > 0.0]
    p_t = valid_prices[-1] if valid_prices else 0.0
    f = float(funding_rate) if funding_rate is not None else 0.0

    # Warm-Up Guard: Require t >= 21 valid positive price samples
    if len(valid_prices) < 21 or len(valid_prices) != len(prices):
        return Stage1Result(
            symbol=symbol,
            decision="HOLD",
            reason="WARMUP_INSUFFICIENT",
            s_long=0,
            s_short=0,
            block_long=False,
            block_short=False,
            price=p_t,
            ema_9=None,
            ema_21=None,
            spread_pct=None,
            rsi_14=None,
            range_r=None,
            funding_rate=f,
            timestamp_ms=timestamp_ms,
        )

    s_long = 0
    s_short = 0
    block_long = False
    block_short = False

    # Factor A — EMA Trend & Dead-Zone Filter (Weight: 2 points)
    ema_9 = compute_ema(valid_prices, 9)
    ema_21 = compute_ema(valid_prices, 21)
    spread_pct = ((ema_9 - ema_21) / ema_21) * 100.0

    active_trend: Optional[str] = None
    if spread_pct > 0.15 and p_t > ema_21:
        s_long += 2
        active_trend = "LONG"
    elif spread_pct < -0.15 and p_t < ema_21:
        s_short += 2
        active_trend = "SHORT"

    # Factor B — RSI-14 Momentum (Weight: 1 point + Exhaustion Block)
    rsi_14 = compute_rsi_14(valid_prices)
    if 45.0 <= rsi_14 <= 68.0:
        s_long += 1
    if 32.0 <= rsi_14 <= 55.0:
        s_short += 1
    if rsi_14 > 68.0:
        block_long = True
    if rsi_14 < 32.0:
        block_short = True

    # Factor C1 — 24-Hour Range Guard (Weight: 1 point + S/R Block)
    if high_24h is not None and low_24h is not None and high_24h > low_24h:
        raw_r = (p_t - low_24h) / (high_24h - low_24h)
        range_r = max(0.0, min(1.0, raw_r))
    else:
        range_r = 0.50

    if 0.15 <= range_r <= 0.85:
        if active_trend == "LONG":
            s_long += 1
        elif active_trend == "SHORT":
            s_short += 1
    if range_r > 0.85:
        block_long = True
    if range_r < 0.15:
        block_short = True

    # Factor C2 — Perpetual Funding Rate Bias (Weight: 1 point)
    if f < -0.0002:
        s_long += 1
    elif f > 0.0002:
        s_short += 1
    else:
        if active_trend == "LONG":
            s_long += 1
        elif active_trend == "SHORT":
            s_short += 1

    # Final Decision Matrix (Max Score = 5 per side)
    if s_long >= 4 and s_short <= 1 and not block_long:
        decision = "LONG"
        reason = "SIGNAL_CONFIRMED_LONG"
    elif s_short >= 4 and s_long <= 1 and not block_short:
        decision = "SHORT"
        reason = "SIGNAL_CONFIRMED_SHORT"
    else:
        decision = "HOLD"
        if active_trend is None:
            reason = "DEAD_ZONE_EMA_SPREAD"
        elif (active_trend == "LONG" and block_long) or (
            active_trend == "SHORT" and block_short
        ):
            if rsi_14 > 68.0 or rsi_14 < 32.0:
                reason = "RSI_EXHAUSTION_BLOCK"
            else:
                reason = "RANGE_SR_BLOCK"
        elif s_long > 1 and s_short > 1:
            reason = "CONFLICTING_SIGNALS"
        else:
            reason = "INSUFFICIENT_SCORE"

    return Stage1Result(
        symbol=symbol,
        decision=decision,
        reason=reason,
        s_long=s_long,
        s_short=s_short,
        block_long=block_long,
        block_short=block_short,
        price=p_t,
        ema_9=ema_9,
        ema_21=ema_21,
        spread_pct=spread_pct,
        rsi_14=rsi_14,
        range_r=range_r,
        funding_rate=f,
        timestamp_ms=timestamp_ms,
    )
