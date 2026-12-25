"""Unit tests for Stage 1 Niyam Algo Trading Bot mathematical specification."""

from app.engine.strategy import compute_ema, compute_rsi_14, evaluate_stage1


def test_warmup_guard_requires_21_positive_samples():
    res = evaluate_stage1(
        symbol="BTCUSDT",
        prices=[100.0 + i for i in range(20)],
        high_24h=130.0,
        low_24h=95.0,
        funding_rate=0.0,
        timestamp_ms=1766564000000,
    )
    assert res.decision == "HOLD"
    assert res.reason == "WARMUP_INSUFFICIENT"
    assert res.s_long == 0
    assert res.s_short == 0


def test_warmup_rejects_non_positive_price():
    prices = [100.0 + i for i in range(21)]
    prices[5] = 0.0
    res = evaluate_stage1("BTCUSDT", prices, 130.0, 95.0, 0.0, 1766564000000)
    assert res.decision == "HOLD"
    assert res.reason == "WARMUP_INSUFFICIENT"


def test_dead_zone_ema_spread_returns_hold():
    # Flat prices -> EMA_9 == EMA_21 -> spread_pct == 0.0 (inside +/-0.15%)
    prices = [50000.0] * 25
    res = evaluate_stage1("BTCUSDT", prices, 51000.0, 49000.0, 0.0, 1766564000000)
    assert res.decision == "HOLD"
    assert res.reason == "DEAD_ZONE_EMA_SPREAD"
    assert res.spread_pct == 0.0


def test_confirmed_long_signal_scores_5_of_5():
    # Oscillating uptrend: gains ~0.9, pullbacks ~0.45 -> RSI_14 ~60 (in [45, 68]) and EMA_9 > EMA_21 > +0.15%
    prices = [100.0]
    for i in range(1, 26):
        step = 0.9 if i % 2 == 1 else -0.45
        prices.append(round(prices[-1] + step, 4))
    p_t = prices[-1]
    res = evaluate_stage1(
        symbol="BTCUSDT",
        prices=prices,
        high_24h=p_t + 5.0,
        low_24h=p_t - 5.0,
        funding_rate=-0.0003,
        timestamp_ms=1766564000000,
    )
    assert res.spread_pct is not None and res.spread_pct > 0.15
    assert 45.0 <= res.rsi_14 <= 68.0
    assert res.s_long == 5
    assert res.s_short == 0
    assert res.decision == "LONG"


def test_confirmed_short_signal_scores_5_of_5():
    # Oscillating downtrend: drops ~0.9, bounces ~0.45 -> RSI_14 ~40 (in [32, 55]) and EMA_9 < EMA_21 < -0.15%
    prices = [120.0]
    for i in range(1, 26):
        step = -0.9 if i % 2 == 1 else 0.45
        prices.append(round(prices[-1] + step, 4))
    p_t = prices[-1]
    res = evaluate_stage1(
        symbol="BTCUSDT",
        prices=prices,
        high_24h=p_t + 5.0,
        low_24h=p_t - 5.0,
        funding_rate=0.0003,
        timestamp_ms=1766564000000,
    )
    assert res.spread_pct is not None and res.spread_pct < -0.15
    assert 32.0 <= res.rsi_14 <= 55.0
    assert res.s_short == 5
    assert res.s_long == 0
    assert res.decision == "SHORT"


def test_rsi_overbought_blocks_long():
    # Pure monotonic surge -> AvgLoss == 0 -> RSI_14 == 100 > 68 -> block LONG
    prices = [100.0 + i * 1.5 for i in range(25)]
    p_t = prices[-1]
    res = evaluate_stage1("BTCUSDT", prices, p_t + 50.0, 90.0, 0.0, 1766564000000)
    assert res.rsi_14 == 100.0
    assert res.block_long is True
    assert res.decision == "HOLD"
    assert res.reason == "RSI_EXHAUSTION_BLOCK"


def test_range_sr_blocks_short_near_support():
    # Monotonic drop with small bounce so RSI in [32, 55], but price near 24h low (R < 0.15)
    prices = [120.0] * 10 + [120.0 - i * 0.6 for i in range(1, 15)] + [112.2]
    p_t = prices[-1]
    res = evaluate_stage1("BTCUSDT", prices, high_24h=130.0, low_24h=p_t - 0.1, funding_rate=0.0, timestamp_ms=1766564000000)
    assert res.range_r is not None and res.range_r < 0.15
    assert res.block_short is True
    assert res.decision == "HOLD"


def test_rsi_zero_deltas_returns_50():
    assert compute_rsi_14([100.0] * 20) == 50.0


def test_ema_exact_seed_and_step():
    prices = [float(i) for i in range(1, 12)]
    ema9_at_9 = sum(prices[:9]) / 9.0
    k = 2.0 / 10.0
    ema9_10 = (prices[9] - ema9_at_9) * k + ema9_at_9
    ema9_11 = (prices[10] - ema9_10) * k + ema9_10
    assert abs(compute_ema(prices, 9) - ema9_11) < 1e-9
